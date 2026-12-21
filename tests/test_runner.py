import asyncio
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime

from aiohttp.test_utils import TestServer
from conftest import url

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow, Previous, check_one, run_checks
from indexer.errors import ErrorCode
from indexer.net.domains import registrable_domain
from indexer.net.fetch import FetchResult


class ExplodingFetcher:
    async def fetch(self, raw_url: str, headers: Mapping[str, str] | None = None) -> FetchResult:
        if "boom" in raw_url:
            raise RuntimeError("bug")
        return FetchResult(url=raw_url, http_status=200, body=b"<rss><channel/></rss>")


async def test_one_row_per_url_even_when_fetcher_crashes() -> None:
    urls = ["https://a.example/feed", "https://boom.example/feed", "https://c.example/x"]
    seen: list[CheckRow] = []

    async def on_row(row: CheckRow) -> None:
        seen.append(row)

    rows = await run_checks(urls, ExplodingFetcher(), on_row=on_row)
    assert [r.url for r in rows] == urls
    assert len(seen) == 3
    assert rows[1].error == "internal_error"
    assert rows[0].error is None and rows[0].item_count == 0


async def test_end_to_end_rows(make_fetcher, server: TestServer) -> None:
    urls = [
        url(server, "/feed.xml"),
        url(server, "/chain/2"),
        url(server, "/status/404"),
        "not a url",
        "http://127.0.0.2/",
        url(server, "/gzip-bomb"),
        url(server, "/moved-page"),
    ]
    async with make_fetcher() as fetcher:
        rows = await run_checks(urls, fetcher)
    by_url = {r.url: r for r in rows}
    assert len(rows) == len(urls)

    ok = by_url[urls[0]]
    assert (ok.error, ok.item_count, ok.ttl, ok.file_size) == (None, 3, 60, ok.file_size)
    assert ok.file_size and ok.file_size > 0
    assert ok.last_item_date is not None

    atom = by_url[urls[1]]
    assert atom.error is None and atom.redirected and atom.item_count == 2

    assert by_url[urls[2]].error == "http_4xx" and by_url[urls[2]].http_status == 404
    assert by_url[urls[3]].error == "invalid_url"
    assert by_url[urls[4]].error == "blocked_ip"
    assert by_url[urls[5]].error == "too_large"

    assert (ok.feed_kind, ok.site_url, ok.ip_address) == (
        "rss",
        "https://example.com/",
        "127.0.0.1",
    )
    assert atom.feed_kind == "atom" and atom.first_redirect_status == 302

    assert by_url[urls[6]].error == "not_a_feed"


def test_registrable_domain() -> None:
    assert registrable_domain("feeds.bbci.co.uk") == "bbci.co.uk"
    assert registrable_domain("www.example.com") == "example.com"
    assert registrable_domain("alice.github.io") == "alice.github.io"
    assert registrable_domain("Example.COM.") == "example.com"
    assert registrable_domain("8.8.8.8") is None
    assert registrable_domain(None) is None


class OneFeedFetcher:
    BODY = (
        "<rss><channel>"
        + "".join(
            f"<item><title>{t}</title><link>https://a.example/{i}</link>"
            f"<description>{'words ' * 10}</description>"
            f"<category>{t.split()[0]}</category></item>"
            for i, t in enumerate(
                ("Rust tips", "Hallo Welt", "Rust news", "Hallo again", "Python notes")
            )
        )
        + "</channel></rss>"
    ).encode()

    async def fetch(self, raw_url: str, headers: Mapping[str, str] | None = None) -> FetchResult:
        return FetchResult(url=raw_url, http_status=200, body=self.BODY)


async def test_topics_come_from_the_english_items_only() -> None:
    class Languages:
        def post_languages(self, texts: Sequence[str]) -> list[str | None]:
            return ["de" if t.startswith("Hallo") else "en" for t in texts]

    class Model:
        def __init__(self) -> None:
            self.seen: list[str] = []

        def post_topics(self, texts: Sequence[str]) -> list[list[str]]:
            self.seen.extend(texts)
            return [["rust"], ["python", "rust"]]

    model = Model()
    urls = ["https://a.example/feed"]
    (row,) = await run_checks(urls, OneFeedFetcher(), languages=Languages(), topics=model)
    assert row.language == "de, en"  # from every item
    # topics: from the recent posts (the 3 the posts branch publishes), the English ones only
    assert [p.title for p in row.recent_posts] == ["Rust tips", "Hallo Welt", "Rust news"]
    assert model.seen == [f"Rust tips. {'words ' * 9}words", f"Rust news. {'words ' * 9}words"]
    assert row.topics == "rust, python"  # the posts', each once, stored comma separated
    # each post keeps its own; the German one between them has none
    assert [p.topics for p in row.recent_posts] == [("rust",), (), ("python", "rust")]

    (plain,) = await run_checks(urls, OneFeedFetcher())
    assert plain.language is None and plain.topics is None  # no language model: neither runs
    assert [p.topics for p in plain.recent_posts] == [None] * 3  # not assigned: unknown
    assert plain.item_texts[0].startswith("Rust tips.")  # kept on the row for proposals


async def test_no_english_items_no_topics() -> None:
    class German:
        def post_languages(self, texts: Sequence[str]) -> list[str | None]:
            return ["de" for _ in texts]

    class Model:
        def post_topics(self, texts: Sequence[str]) -> list[list[str]]:
            raise AssertionError("not called without English items")

    (row,) = await run_checks(
        ["https://a.example/feed"], OneFeedFetcher(), languages=German(), topics=Model()
    )
    assert row.language == "de" and row.topics is None
    assert [p.topics for p in row.recent_posts] == [()] * 3


async def test_cpu_work_never_blocks_the_event_loop() -> None:
    """Slow language detection runs off the loop: other fetches' clocks are not held up."""

    class SlowLanguages:
        thread = ""

        def post_languages(self, texts: Sequence[str]) -> list[str | None]:
            SlowLanguages.thread = threading.current_thread().name
            time.sleep(0.3)  # holds its thread, not the loop
            return ["en" for _ in texts]

    gaps: list[float] = []

    async def ticker() -> None:  # runs while the slow call does: 0.4 s of 20 ms ticks
        last = time.monotonic()
        for _ in range(20):
            await asyncio.sleep(0.02)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    urls = ["https://a.example/feed"]
    (row,), _ = await asyncio.gather(
        run_checks(urls, OneFeedFetcher(), languages=SlowLanguages()), ticker()
    )
    assert row.language == "en" and SlowLanguages.thread.startswith("indexer-cpu")
    assert max(gaps) < 0.2  # on the loop, one gap would be the whole 0.3 s


class NotModifiedFetcher:
    def __init__(self) -> None:
        self.sent: Mapping[str, str] | None = None

    async def fetch(self, raw_url: str, headers: Mapping[str, str] | None = None) -> FetchResult:
        self.sent = headers
        return FetchResult(url=raw_url, final_url=raw_url, http_status=304, not_modified=True)


async def test_a_304_carries_the_previous_check_over() -> None:
    fetcher = NotModifiedFetcher()
    newest = datetime(2026, 11, 30, tzinfo=UTC)
    oldest = datetime(2026, 9, 1, tzinfo=UTC)
    posts = (RecentPost("https://a.example/p", "P", None, "2026-11-30"),)
    previous = Previous(
        '"v1"', "Mon, 01 Dec 2026 10:00:00 GMT", newest, 12, 3456, 60, oldest, posts
    )
    row = await check_one(fetcher, "https://a.example/feed", previous=previous)
    assert fetcher.sent == {
        "If-None-Match": '"v1"',
        "If-Modified-Since": "Mon, 01 Dec 2026 10:00:00 GMT",
    }
    assert row.error is None and row.not_modified and row.http_status == 304
    assert (row.last_item_date, row.item_count, row.file_size, row.ttl) == (newest, 12, 3456, 60)
    assert (row.etag, row.last_modified) == ('"v1"', "Mon, 01 Dec 2026 10:00:00 GMT")
    assert row.title is None and row.item_texts == ()  # nothing parsed
    assert (row.oldest_item_date, row.recent_posts) == (oldest, posts)


async def test_no_validators_no_conditional_fetch() -> None:
    fetcher = NotModifiedFetcher()
    await check_one(fetcher, "https://a.example/feed", previous=Previous(item_count=3))
    assert fetcher.sent is None


async def test_at_most_in_flight_urls_are_checked_at_once() -> None:
    now = peak = 0

    class CountingFetcher:
        async def fetch(
            self, raw_url: str, headers: Mapping[str, str] | None = None
        ) -> FetchResult:
            nonlocal now, peak
            if raw_url.endswith("/robots.txt"):  # before each feed: counted with it
                return FetchResult(url=raw_url, http_status=404, error=ErrorCode.HTTP_4XX)
            now += 1
            peak = max(peak, now)
            await asyncio.sleep(0.01)
            return FetchResult(url=raw_url, http_status=200, body=b"<rss><channel/></rss>")

    async def on_row(row: CheckRow) -> None:
        nonlocal now
        await asyncio.sleep(0.01)  # a slow store still holds the slot
        now -= 1

    urls = [f"https://h{i}.example/feed" for i in range(30)]
    rows = await run_checks(urls, CountingFetcher(), on_row=on_row, in_flight=4)
    assert [r.url for r in rows] == urls and all(r.error is None for r in rows)
    assert peak == 4
