"""Shared candidate-URL handling: validation, de-duplication and domain exclusion."""

from pathlib import Path

import pytest

from indexer.net.urls import (
    KnownFeeds,
    drop_excluded,
    feed_key,
    read_url_file,
    strip_session,
    valid_urls,
)


def test_valid_urls_canonicalizes_dedupes_and_counts_invalid() -> None:
    valid, invalid = valid_urls(
        [
            "https://A.example/feed",
            "https://a.example/feed",  # same URL once the host is lower-cased
            "ftp://a.example/feed",
            "http://127.0.0.1/feed",  # a non-public IP literal
            "https://user:pw@a.example/",
            "not a url",
            "https://b.example:443/rss",
        ]
    )
    assert valid == [
        ("https://a.example/feed", "a.example"),
        ("https://b.example/rss", "b.example"),
    ]
    assert invalid == 4


def test_drop_excluded_matches_registrable_domains_only() -> None:
    valid, _ = valid_urls(
        [
            "https://www.youtube.com/feeds/videos.xml?channel_id=1",
            "https://old.reddit.com/.rss",
            "https://notreddit.com/feed",
            "https://reddit.com.evil.example/feed",
        ]
    )
    kept, dropped = drop_excluded(valid, frozenset({"youtube.com", "reddit.com"}))
    assert [url for url, _ in kept] == [
        "https://notreddit.com/feed",
        "https://reddit.com.evil.example/feed",
    ]
    assert dropped == 2
    assert drop_excluded(valid, frozenset()) == (valid, 0)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://gb64.com/forum/app.php/feed?sid=4a54a14464f863ff21a8145560535d65",
            "https://gb64.com/forum/app.php/feed",
        ),
        ("https://x.example/f.php?a=1&PHPSESSID=abc&b=%20", "https://x.example/f.php?a=1&b=%20"),
        ("https://x.example/feed;jsessionid=ABC123?x=1", "https://x.example/feed?x=1"),
        ("https://x.example/f?session_id=1&sessionid=2", "https://x.example/f"),
        # Untouched: no session parameter, odd queries kept byte for byte.
        ("https://x.example/index.php?forums/a.14/index.rss", None),
        ("https://x.example/feed?side=1&sids=2", None),
        ("https://x.example/feed/", None),
    ],
)
def test_strip_session(url: str, expected: str | None) -> None:
    assert strip_session(url) == (expected or url)


@pytest.mark.parametrize(
    ("key", "urls"),
    [
        (
            "x.example",
            [
                "https://x.example/feed",
                "http://www.x.example/feed/atom/",
                "http://x.example:443/feed//",
                "https://x.example/rss.xml",
                "https://x.example/index.xml",
                "https://x.example/Atom.XML",
                "https://x.example/feeds/rss.php",
                "https://x.example/?feed=rss2",
                "https://x.example/feed/?type=rss",
                "https://x.example/feed?PHPSESSID=abc",
            ],
        ),
        ("x.example/blog", ["https://x.example/blog/feed", "https://x.example/blog/atom.xml"]),
        ("x.example/comments", ["https://x.example/comments/feed/"]),
        ("x.example/feed/podcast", ["https://x.example/feed/podcast/"]),
        ("x.example/Blog", ["https://x.example/Blog/feed"]),  # paths are case-sensitive
        ("blog.x.example", ["https://blog.x.example/feed"]),
        ("x.example/news.xml", ["https://x.example/news.xml"]),
        ("x.example/f?id=7", ["https://x.example/f?id=7&format=rss"]),
    ],
)
def test_feed_key(key: str, urls: list[str]) -> None:
    assert [feed_key(url) for url in urls] == [key] * len(urls)


def test_known_feeds_finds_the_url_we_have() -> None:
    known = KnownFeeds(["http://a.example/feed", "https://a.example/atom.xml"])
    assert known.find("https://a.example/atom.xml") == "https://a.example/atom.xml"  # exact first
    assert known.find("https://www.a.example/rss") == "http://a.example/feed"  # then the oldest
    assert known.find("https://b.example/feed") is None
    known.add("http://b.example/feed", works=False)
    assert known.find("http://b.example/feed") == "http://b.example/feed"
    assert known.find("https://b.example/feed") is None  # a dead URL keeps no other one out


def test_read_url_file(tmp_path: Path) -> None:
    path = tmp_path / "urls.txt"
    path.write_text(
        "# comment\n\nhttps://a.example/feed\n   \n  https://b.example/rss  \n"
        "#https://commented.example/\nhttps://a.example/feed\nnot a url\n",
        encoding="utf-8",
    )
    assert read_url_file(path) == ["https://a.example/feed", "https://b.example/rss", "not a url"]
