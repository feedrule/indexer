"""Proposals: reading WAT files, the rules, the pipeline (synthetic files, no network)."""

import gzip
import json
import random
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import pytest

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow
from indexer.net.urls import KnownFeeds
from indexer.proposals.feed_links import (
    MAX_META,
    filter_page_links,
    is_unwanted,
    scan_wat,
)
from indexer.proposals.filters import (
    Rules,
    _has_keyword,
    _is_active,
    _is_english,
    post_text_length,
    rejection,
    served_url,
)
from indexer.proposals.run import _CHECK_BATCH, Proposal, propose, with_topics
from indexer.proposals.wat import (
    _INDEX_URL,
    DATA_URL,
    CommonCrawlError,
    Fetch,
    _crawl_near,
    _wat_paths,
)

CRAWL = "CC-MAIN-2026-43"
PATH = f"crawl-data/{CRAWL}/segments/1/wat/CC-MAIN-1-00001.warc.wat.gz"


NOW = datetime(2026, 11, 16, tzinfo=UTC)
OLD = "CC-MAIN-2021-49"


KEYWORDS = frozenset({"porn", "sex", "rape", "fetish"})


def record(body: bytes, warc_type: str = "metadata") -> bytes:
    head = f"WARC/1.0\r\nWARC-Type: {warc_type}\r\nContent-Length: {len(body)}\r\n\r\n"
    return head.encode() + body + b"\r\n\r\n"


def page(
    url: str,
    links: list[dict[str, str]] | None,
    html: bool = True,
    metas: object = None,
    scripts: object = None,
    outlinks: object = None,
) -> bytes:
    response: dict[str, object] = {}
    if html:
        head: dict[str, object] = {"Link": links or []}
        if metas is not None:
            head["Metas"] = metas
        if scripts is not None:
            head["Scripts"] = scripts
        metadata: dict[str, object] = {"Head": head}
        if outlinks is not None:
            metadata["Links"] = outlinks
        response["HTML-Metadata"] = metadata
    envelope = {
        "WARC-Header-Metadata": {"WARC-Target-URI": url},
        "Payload-Metadata": {"HTTP-Response-Metadata": response},
    }
    return record(json.dumps({"Envelope": envelope}).encode())


def feed_link(href: str, kind: str = "application/rss+xml") -> dict[str, str]:
    return {"path": "LINK@/href", "url": href, "rel": "alternate", "type": kind}


def wat(*records: bytes) -> bytes:
    # Like Common Crawl: one gzip member per record, concatenated.
    return b"".join(gzip.compress(r) for r in records)


def test_scan_wat_collects_every_advertised_feed() -> None:
    data = wat(
        record(b"warcinfo", warc_type="warcinfo"),
        page(
            "https://blog.example/2026/11/post/",
            [
                feed_link("/feed/"),
                feed_link("https://blog.example/comments/feed/"),
                {"url": "/style.css", "rel": "stylesheet", "type": "text/css"},
            ],
        ),
        page("https://blog.example/about/", [feed_link("https://blog.example/feed/")]),
        page("https://www.other.example/", [feed_link("rss.xml", "application/atom+xml")]),
        page("https://shop.example/", []),
        page("https://site.example/data.json", None, html=False),
        page("https://www.youtube.com/@x", [feed_link("/feeds/videos.xml?channel_id=1")]),
        page("http://bad.example/", [feed_link("ftp://bad.example/feed")]),
        record(b"{not json"),
    )
    result = scan_wat(data, PATH, frozenset({"youtube.com"}))
    assert result.pages == 6  # HTML pages only: the JSON capture is not counted
    assert result.pages_with_feed == 3  # with a feed worth checking
    assert result.page_feeds == [  # per page; no comment feed, no YouTube, no ftp
        ["https://blog.example/feed/"],
        ["https://blog.example/feed/"],
        ["https://www.other.example/rss.xml"],  # relative href resolved
    ]


def test_filter_page_links() -> None:
    page_url = "https://s.example/blog/post/"
    links = [
        feed_link("/feed/"),
        feed_link("http://s.example/atom.xml"),  # tried on https
        feed_link("feed/"),  # relative to the page: the post's own feed, two levels deep
        feed_link("/comments/feed/"),
        feed_link("/category/news/feed/"),
        feed_link("https://board.example/rss.xml?sid=abc"),  # one URL once stripped
        feed_link("https://forum.example/feed/"),  # a forum
        feed_link("https://wiki.example/feed.php"),  # DokuWiki
        feed_link("https://board.example/app.php/feed"),  # phpBB
        feed_link("https://board.example/syndication.php?type=atom1.0"),  # MyBB
        feed_link("https://board.example/index.php?type=rss;action=.xml"),  # SMF
        feed_link("https://club.example/activity/feed/"),  # BuddyPress
        feed_link("/2021/04/03/feed/"),  # a dated post
        feed_link("/sitemap.xml"),
        feed_link("/a-very-long-path-segment-indeed/feed/"),  # over 25 characters
        feed_link("/a/b/c/d/e/f/g/feed/"),  # over 7 slashes
        feed_link("/news-and-more"),  # no feed word
        feed_link("/spip.php?page=backend"),  # SPIP
        feed_link("https://x.blogspot.com/feeds/posts/default"),  # Blogger
        feed_link("/?feed=rss2"),  # WordPress without pretty links
        feed_link("/index.php?format=feed&type=atom"),  # Joomla
        feed_link("/backend.php"),
        feed_link("/blog-feed.xml"),  # Wix
        feed_link("/blog/blog-feed.xml"),  # not at the root: not Wix's
        feed_link("/index.xml"),  # Hugo
        feed_link("/tags/rust/index.xml"),  # Hugo's tag feed
        feed_link("/feed/?type=rss"),  # Bear Blog
        feed_link("/posts_feed"),  # Pika
        feed_link("/feed_rss_created.xml"),  # MkDocs blog
        feed_link("/feeds/all.atom.xml"),  # Pelican
        feed_link("https://medium.com/feed/@alice"),  # Medium
        feed_link("/spip.php?page=article&id=3"),  # not the feed page
        feed_link("https://www.youtube.com/feeds/videos.xml"),
        feed_link("ftp://s.example/feed"),
        feed_link("   "),
        {"url": "/rss/", "rel": "alternate", "type": "Application/RSS+XML; charset=utf-8"},
        {"url": "/rss2/", "rel": "stylesheet", "type": "application/rss+xml"},
        {"url": "/style.css", "rel": "stylesheet", "type": "text/css"},
        "not a link",
    ]
    assert filter_page_links(page_url, links, frozenset({"youtube.com"})) == [
        "https://s.example/feed/",
        "https://s.example/atom.xml",
        "https://board.example/rss.xml",
        "https://s.example/spip.php?page=backend",
        "https://x.blogspot.com/feeds/posts/default",
        "https://s.example/?feed=rss2",
        "https://s.example/index.php?format=feed&type=atom",
        "https://s.example/backend.php",
        "https://s.example/blog-feed.xml",
        "https://s.example/index.xml",
        "https://s.example/feed/?type=rss",
        "https://s.example/posts_feed",
        "https://s.example/feed_rss_created.xml",
        "https://s.example/feeds/all.atom.xml",
        "https://medium.com/feed/@alice",
        "https://s.example/rss/",
    ]
    assert filter_page_links(page_url, None) == []


def test_the_page_s_own_feed_only_beside_another() -> None:
    post = "http://s.example/my-post/"
    assert filter_page_links(post, [feed_link("/feed/"), feed_link("/my-post/feed/")]) == [
        "https://s.example/feed/"  # the post's comments are dropped
    ]
    blog = "https://s.example/blog/"
    assert filter_page_links(blog, [feed_link("/blog/feed/")]) == ["https://s.example/blog/feed/"]
    home = "https://s.example/"
    assert filter_page_links(home, [feed_link("/feed/"), feed_link("/rss.xml")]) == [
        "https://s.example/feed/",
        "https://s.example/rss.xml",
    ]
    stories = [feed_link("/feed/"), feed_link("/web-stories/feed/")]
    assert filter_page_links(home, stories) == ["https://s.example/feed/"]


def test_url_rules_ignore_case() -> None:
    home = "https://s.example/"
    assert filter_page_links(home, [feed_link("/RSS")]) == ["https://s.example/RSS"]  # as written
    assert filter_page_links(home, [feed_link("/Feeds/Posts/Default")]) != []
    assert filter_page_links(home, [feed_link("/blog/Comments/feed/")]) == []
    assert filter_page_links(home, [feed_link("/?Feed=Comments-rss2")]) == []


def test_wat_paths_keeps_only_well_formed_paths_of_the_crawl() -> None:
    listing = "\n".join(
        [PATH, "crawl-data/CC-MAIN-2026-38/segments/1/wat/x.warc.wat.gz", "../../etc/passwd", ""]
    )
    assert _wat_paths(gzip.compress(listing.encode()), CRAWL) == [PATH]
    with pytest.raises(CommonCrawlError):
        _wat_paths(gzip.compress(b"nothing useful"), CRAWL)


def test_crawl_near_picks_the_crawl_that_ended_closest() -> None:
    body = json.dumps(
        [
            {"id": CRAWL, "to": "2026-10-31T00:00:00"},
            {"id": OLD, "to": "2021-12-09T00:00:00"},
            {"id": "CC-MAIN-2021-43", "to": "2021-10-28T00:00:00"},
            {"id": "CC-MAIN-2020-50", "name": "no dates"},
        ]
    ).encode()
    assert _crawl_near(body, datetime(2021, 11, 25, tzinfo=UTC)) == OLD
    with pytest.raises(CommonCrawlError):
        _crawl_near(b"[]", NOW)
    with pytest.raises(CommonCrawlError):
        _crawl_near(json.dumps([{"id": "../x", "to": "2021-01-01"}]).encode(), NOW)
    with pytest.raises(CommonCrawlError):
        _crawl_near(json.dumps([{"id": OLD, "to": "not a date"}]).encode(), NOW)


def test_scan_wat_keeps_what_the_advertising_pages_say_about_themselves() -> None:
    wordpress = {"name": "generator", "content": "WordPress 5.8.2"}
    plugin = {"name": "Generator", "content": "Powered by Slider Revolution"}
    data = wat(
        page("https://a.example/", [feed_link("/feed/")], metas=[wordpress, plugin]),
        page(
            "https://a.example/post/",
            [feed_link("/feed/")],
            metas=[{"property": "og:type", "content": "article"}, plugin],
        ),
        page(
            "https://a.example/other/",
            [feed_link("/feed/")],
            metas=[{"name": "OG:Type", "content": "article"}, {"content": "no name"}],
        ),
        page("https://b.example/", [feed_link("/feed/")], metas=[{"name": "generator"}]),
        page("https://c.example/", [feed_link("/feed/")], metas="not a list"),
        page("https://d.example/", [], metas=[wordpress]),  # no feed: nothing kept
    )
    scan = scan_wat(data, PATH)
    a = scan.advertisers["https://a.example/feed/"]
    # the first generator of each page; the most common one wins, the first seen on a tie
    assert a.generators == {"WordPress 5.8.2": 1, "Powered by Slider Revolution": 1}
    assert a.generator == "WordPress 5.8.2"
    assert a.og_type == "article"  # by property or by name, any case
    b, c = scan.advertisers["https://b.example/feed/"], scan.advertisers["https://c.example/feed/"]
    assert b.generator is b.og_type is c.generator is None  # no content, not a list
    assert set(scan.advertisers) == {f"https://{h}.example/feed/" for h in "abc"}
    long = wat(
        page(
            "https://e.example/", [feed_link("/feed/")], metas=[{**wordpress, "content": "x" * 999}]
        )
    )
    assert scan_wat(long, PATH).advertisers["https://e.example/feed/"].generator == "x" * MAX_META


def test_scan_wat_counts_phone_links_and_finds_the_wordpress_theme() -> None:
    def tel(number: str) -> dict[str, str]:
        return {"path": "A@/href", "url": number}

    style = {"url": "/wp-content/themes/Divi/style.css", "rel": "stylesheet"}
    child = {"url": "https://a.example/wp-content/themes/divi-child/style.css", "rel": "stylesheet"}
    data = wat(
        page(
            "https://a.example/",
            [feed_link("/feed/"), style, child],
            outlinks=[tel("tel:+1 (555) 010-0199"), tel("TEL:+15550100199")],
        ),
        page(
            "https://a.example/contact/",
            [feed_link("/feed/")],
            scripts=[{"path": "SCRIPT@/src", "url": "/wp-content/themes/Divi/js/custom.js"}],
            outlinks=[tel("tel:0123 456"), {"path": "A@/href", "url": "/about/"}, "not a link"],
        ),
        page("https://b.example/", [feed_link("/feed/")], scripts="not a list", outlinks=[{}]),
        page(
            "https://d.wordpress.com/",
            [
                feed_link("/feed/"),
                {
                    "url": "https://s0.wp.com/wp-content/themes/h4/global.css?m=1",
                    "rel": "stylesheet",
                },
                {"url": "https://s1.wp.com/wp-content/themes/pub/varia/style.css", "rel": "x"},
            ],
        ),
        page(
            "https://c.example/",
            [feed_link("/feed/")],
            outlinks=[tel(f"tel:{n}") for n in range(99)],  # all counted
        ),
    )
    scan = scan_wat(data, PATH)
    a = scan.advertisers["https://a.example/feed/"]
    # every tel: link on the pages, in any case, the same number twice too
    assert a.tel == 3
    assert a.theme == "Divi"  # on both pages (the child theme on one): the parent wins
    b = scan.advertisers["https://b.example/feed/"]
    assert (b.tel, b.theme) == (0, None)
    assert scan.advertisers["https://c.example/feed/"].tel == 99
    assert scan.advertisers["https://d.wordpress.com/feed/"].theme == "varia"  # not h4, not pub


def checked(
    url: str,
    days_ago: float | None,
    error: str | None = None,
    final_url: str | None = None,
    language: str | None = "en",
    title: str | None = "A Feed",
    subtitle: str | None = "About things",
) -> CheckRow:
    date = None if days_ago is None else NOW - timedelta(days=days_ago)
    return CheckRow(
        url,
        NOW,
        final_url=final_url,
        last_item_date=date,
        error=error,
        language=language,
        title=title,
        subtitle=subtitle,
        recent_posts=(RecentPost(url + "#post", "A post", "Some text. " * 100),),
    )


def test_is_active() -> None:
    assert _is_active(checked("u", 10), NOW, 365)
    assert _is_active(checked("u", 365), NOW, 365)
    assert not _is_active(checked("u", 366), NOW, 365)
    assert not _is_active(checked("u", None), NOW, 365)  # no dated items
    assert not _is_active(checked("u", 1, error="http_5xx"), NOW, 365)
    assert _is_active(checked("u", -0.5), NOW, 365)  # time zones: up to a day ahead is fine
    assert not _is_active(checked("u", -3), NOW, 365)  # a future date is not trusted


@pytest.mark.parametrize(
    ("language", "english"),
    [
        ("en", True),
        ("de, en", False),  # English must be the only language
        ("fr", False),
        (None, False),  # nothing detected
    ],
)
def test_is_english(language: str | None, english: bool) -> None:
    assert _is_english(checked("u", 1, language=language)) is english


@pytest.mark.parametrize(
    ("title", "excluded"),
    [
        ("Captured Porn Passwords", True),
        ("BestCutScenes: death fetish", True),
        ("Sex-toys shop", True),  # hyphen and underscore separate words
        ("adult_porn", True),
        ("Essex Gardening", False),  # inside another word
        ("Pornography studies", False),  # a different word: list each form
        (None, False),
    ],
)
def test_has_keyword(title: str | None, excluded: bool) -> None:
    row = CheckRow("u", NOW, title=title)
    assert _has_keyword(row, KEYWORDS) is excluded
    assert not _has_keyword(row, frozenset())


def test_has_keyword_three_times_in_the_subtitle_and_posts() -> None:
    def row(subtitle: str, *posts: str) -> CheckRow:
        return CheckRow("u", NOW, title="A blog", subtitle=subtitle, item_texts=posts)

    assert not _has_keyword(row("Porn studies", "On porn and film"), KEYWORDS)  # twice
    assert _has_keyword(row("Porn studies", "On porn and film", "Rape culture"), KEYWORDS)
    assert _has_keyword(row("", "sex sex sex"), KEYWORDS)  # every occurrence counts
    assert not _has_keyword(row("Essex", "Essex news", "Essex sport"), KEYWORDS)  # not a word
    assert not _has_keyword(row("", "sex sex sex"), frozenset())


@pytest.mark.parametrize(
    "url",
    [
        # WordPress category, tag and author feeds
        "https://gazetashqiptare.al/category/bota/rajoni/feed/",
        "https://x.example/tag/python/feed",
        "https://x.example/author/jane/feed/atom/",
        "https://x.example/blog/category/news/feed/rss2/",
        # comment feeds
        "https://x.example/comments/feed/",
        "https://x.example/blog/comments/feed",
        "https://x.example/comments/feed/atom/",
        "https://x.example/?feed=comments-rss2",
        "https://x.example/index.php?p=1&feed=comments-atom",
        "https://x.blogspot.com/feeds/comments/default",
        "https://x.blogspot.com/feeds/123456789/comments/default?alt=rss",
    ],
)
def test_archive_and_comment_feeds_are_dropped(url: str) -> None:
    assert filter_page_links("https://x.example/", [feed_link(url)]) == []


def test_served_url_is_https_after_redirects() -> None:
    assert served_url(checked("https://a.example/feed", 1)) == "https://a.example/feed"
    moved = checked("http://a.example/feed", 1, final_url="https://a.example/feed/")
    assert served_url(moved) == "https://a.example/feed/"
    assert served_url(checked("http://a.example/feed", 1)) is None  # still plain http
    down = checked("https://a.example/feed", 1, final_url="http://a.example/feed")
    assert served_url(down) is None
    with_sid = checked("http://f.example/feed?sid=abc", 1, final_url="https://f.example/feed?sid=x")
    assert served_url(with_sid) == "https://f.example/feed"
    to_yt = checked("https://a.example/feed", 1, final_url="https://www.youtube.com/feeds/x")
    assert served_url(to_yt, frozenset({"youtube.com"})) is None


async def test_proposals_checks_every_link_and_keeps_the_shortest_url_per_site() -> None:
    paths = [f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-{i:05}.warc.wat.gz" for i in range(3)]
    data = wat(
        page("https://s.example/", [feed_link("/feed/"), feed_link("/comments/feed/")]),
        page("https://s.example/a/", [feed_link("/category/news/feed/")]),  # nothing to pick
        page("https://s.example/b/", [feed_link("/feed/")]),  # the same pick: fetched once
        page("https://s.example/old/", [feed_link("/old/feed/")]),
        page("http://h.example/", [feed_link("/rss")]),  # tried on https, which redirects to http
        page("http://m0.example/", [feed_link("/feed")]),  # m0 and m1 redirect to one URL
        page("http://m1.example/", [feed_link("/feed")]),
        page("https://fr.example/", [feed_link("/fr/feed")]),
        page("https://board.example/", [feed_link("/feed?sid=1")]),  # one URL once stripped
        page("https://board.example/x", [feed_link("/feed?sid=2")]),
        page("https://a.free.fr/", [feed_link("/feed/")]),  # two users of one shared host
        page("https://b.free.fr/", [feed_link("/feed/")]),
        page("https://x.example/", [feed_link("https://feeds.feedburner.com/x")]),  # not a shape
        page(
            "https://blog.example/",
            [feed_link("/feed/")],
            metas=[
                {"name": "generator", "content": "Hugo 0.120"},
                {"property": "og:type", "content": "website"},
            ],
        ),  # shorter: kept
        page("https://blog.example/p/", [feed_link("/posts/feed/")]),
        page("https://multi.example/", [feed_link("/a/feed"), feed_link("/b/feed")]),  # both
        page("https://shared.example/", [feed_link("/feed/")]),  # no dated items
        page("https://adult.example/", [feed_link("/feed/")]),  # excluded by keyword
        page("https://untitled.example/", [feed_link("/feed/")]),  # no title
        page("https://www.youtube.com/@x", [feed_link("/feeds/videos.xml")]),
    )
    collinfo = [
        {"id": CRAWL, "to": "2026-10-31T00:00:00"},
        {"id": OLD, "to": "2021-12-09T00:00:00"},
    ]
    served = {
        _INDEX_URL: json.dumps(collinfo).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress("\n".join(paths).encode()),
    }
    downloaded: list[str] = []

    async def fetch(url: str) -> bytes:
        if url in served:
            return served[url]
        downloaded.append(url)
        return data

    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        rows = []
        for url in urls:
            if "/old/" in url:
                rows.append(checked(url, 400))  # newest item too old
            elif "shared" in url:
                rows.append(checked(url, None))
            elif "/fr/" in url:
                rows.append(checked(url, 3, language="fr"))
            elif "untitled" in url:
                rows.append(checked(url, 3, title=None))
            elif "adult" in url:
                row = checked(url, 3)
                row.title = "Free Porn Logins"
                rows.append(row)
            elif "//m0." in url or "//m1." in url:  # both redirect to one URL
                rows.append(checked(url, 3, final_url="https://new.example/feed"))
            elif "//h." in url:  # https redirects back to plain http
                rows.append(checked(url, 3, final_url="http://h.example/rss"))
            else:
                rows.append(checked(url, 30))
        return rows

    result = await propose(
        fetch,
        check,
        years_ago=5,
        active_days=365,
        exclude=frozenset({"youtube.com"}),
        keywords=KEYWORDS,
        rng=random.Random(1),
        now=NOW,
    )
    assert result.crawl == OLD
    assert len(downloaded) == 1 and downloaded[0].removeprefix(DATA_URL) in paths  # one file
    assert result.scan.paths == [downloaded[0].removeprefix(DATA_URL)]
    assert not any("/category/" in u or "/comments/" in u for u in asked)
    assert result.candidates == 16 == len(asked) == len(set(asked))
    assert all(u.startswith("https://") for u in asked)
    assert "https://board.example/feed" in asked
    assert {"https://multi.example/a/feed", "https://multi.example/b/feed"} <= set(asked)
    assert not any("youtube" in u or "feedburner" in u for u in asked)
    assert result.working == 16
    assert result.rejected == {
        "inactive": 2,  # old, shared
        "not_english": 1,
        "untitled": 1,
        "keyword": 1,
        "not_https": 1,  # h.example
    }
    urls = sorted(r.url for r in result.rows)
    assert urls[:4] == [
        "https://a.free.fr/feed/",
        "https://b.free.fr/feed/",
        "https://blog.example/feed/",
        "https://board.example/feed",
    ]
    assert urls[4:] == [
        "https://multi.example/a/feed",  # as short as /b/feed: by name
        "https://new.example/feed",
        "https://s.example/feed/",
    ]
    blog = next(row for row in result.rows if row.url == "https://blog.example/feed/")
    assert (blog.generator, blog.og_type, blog.theme) == ("Hugo 0.120", "website", None)
    for row in result.rows:
        if row is not blog:
            assert row.generator is row.og_type is None
        assert row.wat_url == downloaded[0]  # credited to the WAT file it was found in
        assert row.language == "en"
        days = 3 if row.url == "https://new.example/feed" else 30  # as the fake check said
        assert row.last_item_date == NOW - timedelta(days=days)


async def test_proposals_fails_when_a_download_fails() -> None:
    path = f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-00000.warc.wat.gz"
    served = {
        _INDEX_URL: json.dumps([{"id": OLD, "to": "2021-12-09T00:00:00"}]).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress(path.encode()),
    }

    async def fetch(url: str) -> bytes:
        if url in served:
            return served[url]
        raise CommonCrawlError("http_5xx 503")

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        raise AssertionError("nothing to check")

    with pytest.raises(CommonCrawlError, match="http_5xx 503"):  # no retries, no other file
        await propose(fetch, check, years_ago=5, active_days=365, now=NOW)


async def test_proposals_reads_several_whole_wat_files() -> None:
    paths = [f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-{i:05}.warc.wat.gz" for i in range(3)]
    served = {
        _INDEX_URL: json.dumps([{"id": OLD, "to": "2021-12-09T00:00:00"}]).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress("\n".join(paths).encode()),
    }
    files = {  # each file advertises its own site, and all of them the shared one
        DATA_URL + path: wat(
            page(f"https://f{i}.example/", [feed_link("/feed")]),
            page("https://both.example/", [feed_link("/feed")]),
        )
        for i, path in enumerate(paths)
    }
    downloaded: list[str] = []

    async def fetch(url: str) -> bytes:
        if url in served:
            return served[url]
        downloaded.append(url)
        return files[url]

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        return [checked(u, 3) for u in urls]

    result = await propose(
        fetch, check, years_ago=5, active_days=365, wat_files=2, rng=random.Random(3), now=NOW
    )
    assert len(downloaded) == len(set(downloaded)) == 2  # two distinct files, whole
    assert result.scan.paths == [u.removeprefix(DATA_URL) for u in downloaded]
    assert result.scan.size == sum(len(files[u]) for u in downloaded)
    assert result.candidates == 3  # the shared feed once
    by_url = {row.url: row.wat_url for row in result.rows}
    assert by_url["https://both.example/feed"] == downloaded[0]  # the first file it was in
    for url in downloaded:
        i = int(url[-14:-12])
        assert by_url[f"https://f{i}.example/feed"] == url


async def test_proposals_stops_once_enough_feeds_pass() -> None:
    fetch = _one_file(_CHECK_BATCH * 3)
    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        return [checked(u, 3) for u in urls]  # every feed passes

    result = await propose(fetch, check, years_ago=5, active_days=365, max_feeds=10, now=NOW)
    assert len(result.rows) == 10
    assert len(asked) == result.checked == _CHECK_BATCH  # one batch was enough
    assert result.candidates == _CHECK_BATCH * 3


async def test_proposals_min_score_drops_like_a_rule_and_checks_on() -> None:
    fetch = _one_file(_CHECK_BATCH * 3)
    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        return [checked(u, 3) for u in urls]  # every feed passes the rules

    def score(proposals: Sequence[Proposal], crawl: str) -> list[float]:
        assert crawl == OLD
        # one site in four scores well: https://s<i>.example/feed with i a multiple of 4
        return [0.9 if int(urlsplit(p.url).hostname[1:-8]) % 4 == 0 else 0.1 for p in proposals]

    want = _CHECK_BATCH // 2  # more than one batch holds (about a quarter of 200)
    result = await propose(
        fetch,
        check,
        years_ago=5,
        active_days=365,
        max_feeds=want,
        now=NOW,
        score=score,
        min_score=0.5,
    )
    assert len(result.rows) == want  # the dropped ones did not count
    assert all(p.score == 0.9 for p in result.rows)
    assert result.checked > _CHECK_BATCH  # so it went on checking
    assert result.rejected["low_score"] == result.checked - (
        sum(1 for u in asked if int(urlsplit(u).hostname[1:-8]) % 4 == 0)
    )


async def test_proposals_checks_at_most_10_feeds_per_site_shortest_first() -> None:
    links = [feed_link(f"/rss/{'s' * i}") for i in range(1, 13)]  # 12 section feeds
    path = f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-00000.warc.wat.gz"
    served = {
        _INDEX_URL: json.dumps([{"id": OLD, "to": "2021-12-09T00:00:00"}]).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress(path.encode()),
    }
    data = wat(
        page("https://news.example/", links), page("https://b.example/", [feed_link("/feed")])
    )

    async def fetch(url: str) -> bytes:
        return served.get(url, data)

    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        return [checked(u, 3) for u in urls]

    result = await propose(fetch, check, years_ago=5, active_days=365, now=NOW)
    news = sorted(u for u in asked if "news." in u)
    assert news == sorted(f"https://news.example/rss/{'s' * i}" for i in range(1, 11))
    assert "https://b.example/feed" in asked
    assert result.candidates == 13 and result.over_site_limit == 2


async def test_proposals_never_checks_a_feed_whose_pages_link_a_phone_number() -> None:
    path = f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-00000.warc.wat.gz"
    served = {
        _INDEX_URL: json.dumps([{"id": OLD, "to": "2021-12-09T00:00:00"}]).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress(path.encode()),
    }
    call = {"path": "A@/href", "url": "tel:+1 555 010 0199"}
    data = wat(
        page("https://dentist.example/", [feed_link("/feed")]),
        page("https://dentist.example/contact/", [feed_link("/feed")], outlinks=[call]),
        page("https://blog.example/", [feed_link("/feed")], outlinks=[{"url": "/about/"}]),
    )

    async def fetch(url: str) -> bytes:
        return served.get(url, data)

    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        return [checked(u, 3) for u in urls]

    result = await propose(fetch, check, years_ago=5, active_days=365, now=NOW)
    # one advertising page with a phone link is enough
    assert asked == ["https://blog.example/feed"]
    assert (result.candidates, result.phone) == (2, 1)
    assert [row.url for row in result.rows] == ["https://blog.example/feed"]


async def test_proposals_skips_known_urls_before_and_after_checking() -> None:
    fetch = _one_file(3)
    asked: list[str] = []

    async def check(urls: Sequence[str]) -> list[CheckRow]:
        asked.extend(urls)
        # s1 now redirects to a feed that is already an input
        return [
            checked(u, 3, final_url="https://moved.example/feed" if "s1." in u else None)
            for u in urls
        ]

    # both known under another URL of the same feed
    known = KnownFeeds(["http://www.s0.example/rss.xml", "https://moved.example/feed/atom/"])
    result = await propose(fetch, check, years_ago=5, active_days=365, known=known, now=NOW)
    assert "https://s0.example/feed" not in asked  # known before checking: never fetched
    assert [r.url for r in result.rows] == ["https://s2.example/feed"]
    assert result.known == 2


# Enough text for the short_text rule, for the tests of the other rules.
LONG_POST = RecentPost("https://s.example/long", "A long post", "Plenty to read. " * 70)


def test_simple_junk_rules() -> None:
    rules = Rules(NOW, 365)

    def judged(
        subtitle: str | None = "About things", *posts: RecentPost, texts: str = ""
    ) -> object:
        row = checked("https://s.example/feed/", 3, subtitle=subtitle)
        row.recent_posts = (*posts, LONG_POST) if posts else row.recent_posts
        row.item_texts = (texts,) if texts else ()
        return rejection(row, rules)

    def post(link: str, description: str | None = None) -> RecentPost:
        return RecentPost(link, "A post", description)

    assert judged() is None
    assert judged(None) is None  # no description is fine: many good blogs have none
    assert judged("x", post("https://w.example/doku.php?id=a&rev=1&do=diff")) == "wiki"
    assert judged("x", post("https://w.example/index.php?title=A&oldid=3")) == "wiki"
    assert judged("x", post("https://s.example/p/?utm_source=rss&utm_medium=rss")) == "tracking"
    footer = "Great news. The post Great news appeared first on Other Site."
    assert judged("x", post("https://s.example/p/", footer)) == "seo_footer"
    assert judged("x", texts="Big day. This article first appeared on Elsewhere") == "seo_footer"
    assert judged("x", post("https://s.example/p/", "It appeared on our first day.")) is None


def test_keywords_ignore_accents() -> None:
    assert _has_keyword(
        CheckRow("u", NOW, title="Come è organizzato un casinò online"), frozenset({"casino"})
    )
    assert _has_keyword(CheckRow("u", NOW, title="CASINÒ"), frozenset({"casinò"}))


def test_wordpress_sample_post() -> None:
    row = checked("https://s.example/feed/", 3)
    row.recent_posts = (
        RecentPost("https://s.example/?p=1", "Hello world!", "Welcome to WordPress. This is your "
                   "first post. Edit or delete it, then start writing!"),
    )  # fmt: skip
    assert rejection(row, Rules(NOW, 365)) == "sample_post"


def test_podcasts_are_dropped() -> None:
    row = checked("https://s.example/feed/", 3)
    row.media_type = "podcast"
    assert rejection(row, Rules(NOW, 365)) == "podcast"
    row.media_type = "text"
    assert rejection(row, Rules(NOW, 365)) is None


def test_free_domains_are_dropped_unchecked() -> None:
    links = [feed_link("https://maps.example.tk/rss.xml"), feed_link("https://a.example/feed/")]
    assert filter_page_links("https://a.example/", links) == ["https://a.example/feed/"]


def test_wordpress_formats_count_as_the_main_feed() -> None:
    links = [
        feed_link("https://a.example/feed/atom/"),
        feed_link("https://b.example/feed/rss2"),
        feed_link("https://c.example/blog/feed/rdf/"),
        feed_link("https://d.example/feed/"),
        feed_link("https://d.example/feed/atom/"),  # the same feed twice: kept once
    ]
    assert filter_page_links("https://x.example/", links) == [
        "https://a.example/feed/",
        "https://b.example/feed/",
        "https://c.example/blog/feed/",
        "https://d.example/feed/",
    ]


def test_repeated_posts() -> None:
    def judged(*posts: RecentPost) -> object:
        row = checked("https://s.example/feed/", 3)
        row.recent_posts = (*posts, LONG_POST)
        return rejection(row, Rules(NOW, 365))

    same = RecentPost("https://s.example/p-5/", "Invoicing errors", "PUE, PPD and REP explained")
    assert judged(same, same._replace(link="https://s.example/p-6/")) == "repeated"
    weekly = RecentPost("https://s.example/w-1/", "Friday Night Extravaganza!", "This week: A")
    assert judged(weekly, weekly._replace(link="https://s.example/w-2/", description="B")) is None
    untitled = RecentPost("https://s.example/1", None, "Same text")
    assert judged(untitled, untitled._replace(link="https://s.example/2")) is None


def test_keywords_count_recent_post_titles() -> None:
    row = checked("https://s.example/feed/", 3)
    row.recent_posts = (
        RecentPost("https://s.example/1", "Rape culture on campus", None),
        RecentPost("https://s.example/2", "Fetish fashion", None),
        RecentPost("https://s.example/3", "Porn studies", None),
    )
    assert _has_keyword(row, KEYWORDS)


def test_seo_summaries() -> None:
    def judged(*descriptions: str) -> object:
        row = checked("https://s.example/feed/", 3)
        row.recent_posts = (
            *(
                RecentPost(f"https://s.example/{i}", f"Post {i}", d)
                for i, d in enumerate(descriptions)
            ),
            LONG_POST,
        )
        return rejection(row, Rules(NOW, 365))

    farm = ("Explore legal cannabis options in BC.", "Learn about car title loans in Ocala.", "x")
    assert judged(*farm) == "seo_summary"
    assert judged("Discover how AI helps triage.", "We went hiking.", "A quiet week.") is None
    assert judged("Learning to knit, week 3.", "Explorers of the Arctic.", "x") is None  # words


def test_title_echo_and_reposts() -> None:
    def judged(*posts: tuple[str, str]) -> object:
        row = checked("https://s.example/feed/", 3)
        row.recent_posts = (
            *(RecentPost(f"https://s.example/{i}", t, d) for i, (t, d) in enumerate(posts)),
            LONG_POST,
        )
        return rejection(row, Rules(NOW, 365))

    echo = ("BiP was first AMPylated in vitro", "BiP was first AMPylated  in vitro. helix and")
    other = ("2a) A control", "2a) a control, we all also proven that")
    assert judged(echo, other, ("x", "y")) == "title_echo"
    assert judged(echo, ("x", "y"), ("z", "w")) is None  # one post only
    reposted = ("Keach dies at 85", "(Carmel Dagan's article appeared in Variety.) Stacy Keach")
    assert judged(reposted, ("x", "y")) == "reposted"


def test_posts_with_too_little_text() -> None:
    row = checked("https://s.example/feed/", 3)
    row.recent_posts = (RecentPost("https://s.example/1", "A title", None),)
    assert rejection(row, Rules(NOW, 365)) == "short_text"
    row.recent_posts = (
        RecentPost("https://s.example/1", "A", "x" * 499),
        RecentPost("https://s.example/2", "B", "y  " * 250),  # 499 characters, spaces collapsed
    )
    assert post_text_length(row.recent_posts) == 998
    assert rejection(row, Rules(NOW, 365)) == "short_text"
    row.recent_posts = (*row.recent_posts, RecentPost("https://s.example/3", None, "z z"))
    assert post_text_length(row.recent_posts) == 1001
    assert rejection(row, Rules(NOW, 365)) is None


@pytest.mark.parametrize(
    ("url", "unwanted"),
    [
        ("https://forums.veeam.com/feed", True),
        ("https://wimsbios.com/forum/feed", True),
        ("https://pregame.com/pregame-forums/rss", True),
        ("https://lib.example/recent.rss", True),  # Digital Commons
        ("https://hightechforum.org/feed/", False),  # "forum" inside a word
        ("https://magforum.wordpress.com/feed/", False),
        ("https://tal.forum2.org/xml/rss", False),
        ("https://www.gagadaily.com/rss/1-bandsintown.xml/", True),  # Invision Community
        ("https://sims4studio.com/rss/public", True),
        ("https://blog.example/feed/", False),
    ],
)
def test_unwanted_urls(url: str, unwanted: bool) -> None:
    assert is_unwanted(url) is unwanted


def test_a_redirect_to_an_unwanted_url_is_rejected() -> None:
    row = checked(
        "https://www.celestialheavens.com/forum/feed",
        3,
        final_url="https://www.celestialheavens.com/forums/app.php/feed",
    )
    assert rejection(row, Rules(NOW, 365)) == "unwanted_url"


@pytest.mark.parametrize(
    ("title", "subtitle", "business"),
    [
        ("UK Document Services", "direct to your door", True),
        ("MONDOM communications", "Boutique Communications Agency", True),
        ("My Shop...granny likes it", "Irish-made gifts", True),
        ("TBJ Incorporated", "World Leader of Custom Stainless Steel Equipment", True),
        ("MLT Aikins", "Western Canada's Law Firm", True),
        ("93.9 WKYS", "Washington DC's Hip-Hop & R&B Radio Station", True),
        ("UU Miami", "Unitarian Universalist Congregation of Miami", True),
        ("Dogtown Media", "Mobile App Development Company", True),
        ("Workshop notes", "Woodworking at home", False),  # inside a word
        ("A Feed", "About things", False),
    ],
)
def test_business_words(title: str, subtitle: str, business: bool) -> None:
    row = checked("https://s.example/feed/", 3, title=title, subtitle=subtitle)
    assert (rejection(row, Rules(NOW, 365)) == "business") is business


def test_job_boards() -> None:
    row = checked("https://jobs.example/rss/", 3, subtitle="Jobs from Joblink | Leeds")
    assert rejection(row, Rules(NOW, 365)) == "job_board"


def test_top_categories() -> None:
    from indexer.proposals.run import _top_categories

    tags = (("Recipes", "Kids"), ("recipes",), ("Kids", "kids"), (), ("  ",))
    assert _top_categories(tags) == (("kids", 2), ("recipes", 2))  # once per post, case ignored


def test_top_authors() -> None:
    from indexer.proposals.run import _top_authors

    authors = ("Jo", "admin", "jo", None, "Admin", "Jo", "Ann")
    assert _top_authors(authors) == (("Jo", 3), ("admin", 2), ("Ann", 1))  # case ignored


def test_keywords_count_categories() -> None:
    row = checked("https://s.example/feed/", 3, title="I Love Discipline")
    row.item_tags = (("otk", "punishment"), ("otk",), ("otk",))
    assert _has_keyword(row, frozenset({"otk"}))  # a category on three posts
    row.item_tags = (("otk",),)
    assert not _has_keyword(row, frozenset({"otk"}))  # once is not enough


def _one_file(feeds: int) -> Fetch:
    """A fetch serving one WAT file with `feeds` sites, each advertising a feed."""
    path = f"crawl-data/{OLD}/segments/1/wat/CC-MAIN-1-00000.warc.wat.gz"
    served = {
        _INDEX_URL: json.dumps([{"id": OLD, "to": "2021-12-09T00:00:00"}]).encode(),
        f"{DATA_URL}crawl-data/{OLD}/wat.paths.gz": gzip.compress(path.encode()),
    }
    data = wat(*(page(f"https://s{i}.example/", [feed_link("/feed")]) for i in range(feeds)))

    async def fetch(url: str) -> bytes:
        return served.get(url, data)

    return fetch


def test_with_topics_assesses_each_proposal_from_its_recent_posts() -> None:
    post = RecentPost("https://a.example/1", "Rust tips", "Async rust.", "2026-11-12")
    other = RecentPost("https://a.example/2", "Le C", "En français.", "2026-11-11")
    third = RecentPost("https://a.example/3", "C and Rust", "Both.", "2026-11-10")
    when = datetime(2026, 11, 12, tzinfo=UTC)
    posts = (post, other, third)
    feeds = [Proposal("https://a.example/feed", "w", "A", "en", when, recent_posts=posts)]
    seen: list[tuple[RecentPost, ...]] = []

    def assess(posts: Sequence[RecentPost]) -> tuple[list[list[str]], int]:
        seen.append(tuple(posts))
        return [["rust"], [], ["c", "rust"]], 3

    (out,) = with_topics(feeds, assess)
    assert (out.topics, out.penalties) == (("rust", "c"), 3) and seen == [posts]
    assert [p.topics for p in out.recent_posts] == [("rust",), (), ("c", "rust")]
    assert feeds[0].topics is None and post.topics is None  # the input is left as it was
