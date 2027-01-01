"""Check every URL concurrently. Each URL yields exactly one CheckRow, whatever happens.

The CPU work (parsing, fastText, MiniLM) runs in its own small thread pool (`_cpu`), never on
the event loop nor in asyncio's default pool: while the loop is busy, every fetch's clock (its
deadline and response time) keeps running, and DNS lookups have a pool of their own
(`feedrule_rss_client.resolver`).

A URL with a `Previous` check (its stored ETag or Last-Modified) is fetched conditionally: a 304
Not Modified answer is a success that parses nothing, and its row carries everything the previous
check found in the feed's content (`Previous`), since it has not changed: the latest successful
check stays the source of truth, whatever its status. What describes the request itself (status,
final URL, redirects, address, times) is this check's own."""

import asyncio
import functools
import logging
import os
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from feedrule_rss_client import FetchResult
from feedrule_rss_client.robots import UNREACHABLE, allows, robots_url

from indexer.check.feed import RecentPost, parse_feed
from indexer.errors import CheckError, ErrorCode
from indexer.net.domains import parent_domain_of
from indexer.net.fetch import TOKEN
from indexer.text.language import feed_languages

log = logging.getLogger(__name__)
CPU_THREADS = min(4, os.cpu_count() or 1)
_LANGUAGES = threading.Lock()  # one fastText call at a time: it was never called concurrently


@functools.cache
def _cpu_pool() -> ThreadPoolExecutor:
    return ThreadPoolExecutor(max_workers=CPU_THREADS, thread_name_prefix="indexer-cpu")


async def _cpu[T](fn: Callable[..., T], *args: object, **kwargs: object) -> T:
    """fn(*args, **kwargs) in the CPU pool."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_cpu_pool(), functools.partial(fn, *args, **kwargs))


def _post_languages(model: "SupportsLanguages", texts: Sequence[str]) -> list[str | None]:
    with _LANGUAGES:
        return model.post_languages(texts)


def _post_text(post: RecentPost) -> str:
    """A recent post as the topics read it: its title, then its description."""
    title, description = (post.title or "").strip(), (post.description or "").strip()
    return f"{title}. {description}" if title and description else title or description


def _english_posts(languages: "SupportsLanguages", posts: Sequence[RecentPost]) -> dict[int, str]:
    """The texts the topics read (`_post_text`) of the recent posts fastText calls English, by
    their position in `posts`: the clusters and MiniLM are English."""
    recent = {i: text for i, p in enumerate(posts) if (text := _post_text(p))}
    if not recent:
        return {}
    codes = _post_languages(languages, list(recent.values()))
    return {i: t for (i, t), code in zip(recent.items(), codes, strict=True) if code == "en"}


def english_posts(languages: "SupportsLanguages", posts: Sequence[RecentPost]) -> dict[int, str]:
    """The texts of the English recent posts, by their position in `posts` (`_english_posts`)."""
    return _english_posts(languages, posts)


class SupportsFetch(Protocol):
    async def fetch(
        self, raw_url: str, headers: Mapping[str, str] | None = None
    ) -> FetchResult: ...


@dataclass(frozen=True, slots=True)
class Previous:
    """A URL's latest successful check, for a conditional fetch: the validators to send, and
    its content, which a 304 (the feed unchanged) carries over."""

    etag: str | None = None
    last_modified: str | None = None
    last_item_date: datetime | None = None
    item_count: int | None = None
    file_size: int | None = None
    ttl: int | None = None
    oldest_item_date: datetime | None = None
    recent_posts: tuple[RecentPost, ...] = ()  # as stored: none once cleanup cleared them

    def headers(self) -> dict[str, str]:
        """If-None-Match and If-Modified-Since, from the validators the feed sent."""
        sent = {"If-None-Match": self.etag, "If-Modified-Since": self.last_modified}
        return {name: value for name, value in sent.items() if value}


class SupportsLanguages(Protocol):  # indexer.text.language.LanguageModel
    def post_languages(self, texts: Sequence[str]) -> list[str | None]: ...


class SupportsTopics(Protocol):  # indexer.text.topics.TopicModel
    def post_topics(self, texts: Sequence[str]) -> list[list[str]]: ...


@dataclass(slots=True)
class CheckRow:
    url: str
    checked_at: datetime
    final_url: str | None = None
    http_status: int | None = None
    parent_domain: str | None = None
    last_item_date: datetime | None = None
    oldest_item_date: datetime | None = None
    redirected: bool = False
    first_redirect_status: int | None = None
    ip_address: str | None = None
    file_size: int | None = None
    item_count: int | None = None
    fetch_time_ms: int | None = None
    response_time_ms: int | None = None
    ttl: int | None = None
    error: str | None = None
    etag: str | None = None
    last_modified: str | None = None
    feed_kind: str | None = None
    generator: str | None = None
    site_url: str | None = None
    self_url: str | None = None
    new_feed_url: str | None = None
    title: str | None = None
    subtitle: str | None = None
    language: str | None = None  # detected on the items: "de, en" (indexer.text.language)
    topics: str | None = None  # each English recent post's, put together (indexer.text.topics)
    media_type: str | None = None
    icon: str | None = None
    logo: str | None = None
    rights: str | None = None
    license: str | None = None
    recent_posts: tuple[RecentPost, ...] = ()  # stored for a few days (cleanup)
    item_texts: tuple[str, ...] = ()  # the newest posts' title and start: proposals, not stored
    item_tags: tuple[tuple[str, ...], ...] = ()  # each of item_texts' categories: proposals only
    item_authors: tuple[str | None, ...] = ()  # each of item_texts' author: proposals only
    future_dated: bool = False  # some item dated in the future (ignored): proposals only
    not_modified: bool = False  # a 304 to a conditional fetch: stored as http_status 304
    detail: str | None = None  # logged, not stored


async def check_one(
    fetcher: SupportsFetch,
    url: str,
    languages: SupportsLanguages | None = None,
    topics: SupportsTopics | None = None,
    previous: Previous | None = None,
) -> CheckRow:
    row = CheckRow(url=url, checked_at=datetime.now(UTC))
    try:
        row.parent_domain = parent_domain_of(url)
        # The site's robots.txt first: unreachable, the feed waits for its next check (with the
        # robots.txt fetch's error); disallowing it, the feed is not fetched.
        # Connection: close, so the feed gets a connection of its own: its address is noted
        # when its socket is created (a reused connection would leave ip_address empty).
        robots = await fetcher.fetch(robots_url(url), {"Connection": "close"})
        if robots.error in UNREACHABLE:
            row.error, row.detail = str(robots.error), f"robots.txt: {robots.detail}"
            return row
        if not allows(robots.body if robots.error is None else None, url, TOKEN):
            row.error = str(ErrorCode.ROBOTS_DISALLOWED)
            return row
        conditional = previous.headers() if previous is not None else {}
        res = await fetcher.fetch(url, conditional or None)
        row.final_url = res.final_url
        row.http_status = res.http_status
        row.redirected = res.redirected
        row.first_redirect_status = res.first_redirect_status
        row.ip_address = res.ip_address
        row.fetch_time_ms = res.fetch_time_ms
        row.response_time_ms = res.response_time_ms
        row.etag, row.last_modified = res.etag, res.last_modified
        if res.error is not None:
            row.error, row.detail = str(res.error), res.detail
            return row
        if res.not_modified and previous is not None:
            # Unchanged since the previous check: keep what it found, and the validators the
            # server sent with the 304 or else the ones that were sent back.
            row.not_modified = True
            row.etag = res.etag or previous.etag
            row.last_modified = res.last_modified or previous.last_modified
            row.last_item_date, row.item_count = previous.last_item_date, previous.item_count
            row.file_size, row.ttl = previous.file_size, previous.ttl
            row.oldest_item_date, row.recent_posts = (
                previous.oldest_item_date,
                previous.recent_posts,
            )
            return row
        body = res.body or b""
        row.file_size = len(body)
        try:
            info = await _cpu(parse_feed, body, res.final_url)
        except CheckError as exc:
            row.error, row.detail = str(exc.code), exc.detail
            return row
        row.item_count = info.item_count
        row.last_item_date = info.last_item_date
        row.oldest_item_date = info.oldest_item_date
        row.ttl = info.ttl
        row.feed_kind = info.kind
        row.generator = info.generator
        row.site_url = info.site_url
        row.self_url = info.self_url
        row.new_feed_url = info.new_feed_url
        row.title = info.title
        row.subtitle = info.subtitle
        row.recent_posts = info.recent_posts
        row.item_texts = info.item_texts
        row.item_tags = info.item_tags
        row.item_authors = info.item_authors
        row.future_dated = info.future_dated
        if languages is not None:
            per_post = await _cpu(_post_languages, languages, info.item_texts)
            labels = feed_languages(per_post)
            row.language = ", ".join(labels) or None
            # Topics come from the recent posts, the text the posts branch publishes, so they can
            # be checked against it. The clusters and MiniLM are English: only English posts count.
            if topics is not None:
                english = await _cpu(_english_posts, languages, info.recent_posts)
                texts = list(english.values())
                found = await _cpu(topics.post_topics, texts) if texts else []
                by_post = dict(zip(english, found, strict=True))
                row.recent_posts = tuple(
                    post._replace(topics=tuple(by_post.get(i, ())))
                    for i, post in enumerate(info.recent_posts)
                )
                # The feed's: its posts' put together, in order, each once.
                row.topics = ", ".join(dict.fromkeys(t for ts in found for t in ts)) or None
        row.media_type = info.media_type
        row.icon = info.icon
        row.logo = info.logo
        row.rights = info.rights
        row.license = info.license
    except Exception as exc:
        log.exception("internal error checking %s", url)
        row.error, row.detail = str(ErrorCode.INTERNAL_ERROR), f"{type(exc).__name__}: {exc}"
    return row


async def run_checks(
    urls: Sequence[str],
    fetcher: SupportsFetch,
    on_row: Callable[[CheckRow], Awaitable[None]] | None = None,
    languages: SupportsLanguages | None = None,
    topics: SupportsTopics | None = None,
    previous: Mapping[str, Previous] | None = None,
    in_flight: int = 100,
) -> list[CheckRow]:
    """Check every URL, at most `in_flight` at once; those in `previous` conditionally."""
    slots = asyncio.Semaphore(in_flight)

    async def one(url: str) -> CheckRow:
        async with slots:
            row = await check_one(fetcher, url, languages, topics, (previous or {}).get(url))
            if on_row is not None:
                await on_row(row)
        return row

    return list(await asyncio.gather(*(one(u) for u in urls)))
