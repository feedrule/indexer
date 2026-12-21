from collections.abc import Mapping

import pytest

from indexer.check.runner import check_one
from indexer.errors import ErrorCode
from indexer.net.fetch import FetchResult
from indexer.net.robots import allows, robots_url

FEED = "https://blog.example/feed/"


def test_robots_url_is_the_sites() -> None:
    assert (
        robots_url("https://blog.example:443/a/feed?x=1") == "https://blog.example:443/robots.txt"
    )
    assert robots_url("http://blog.example/feed") == "http://blog.example/robots.txt"


@pytest.mark.parametrize(
    ("robots", "allowed"),
    [
        (None, True),  # none (or a 4xx)
        (b"", True),
        (b"User-agent: *\nDisallow: /\n", False),
        (b"User-agent: *\nDisallow: /\nAllow: /feed/\n", True),  # the longest rule wins
        (b"User-agent: *\nDisallow: /private/\n", True),
        (b"User-agent: Feedrule-Indexer\nDisallow: /\n\nUser-agent: *\nAllow: /\n", False),
        (b"User-agent: Feedrule-Indexer\nAllow: /\n\nUser-agent: *\nDisallow: /\n", True),
        (b"User-agent: GPTBot\nDisallow: /\n\nUser-agent: CCBot\nDisallow: /\n", True),  # AI bots
        (b"User-agent: *\nDisallow: /*.xml$\n", True),
        (b"User-agent: *\nDisallow: /*/feed/$\n", True),
        (b"User-agent: *\nDisallow: /fe\n", False),  # a prefix of the path
        (b"<html><body>Not found</body></html>", True),  # a soft 404: no rules
    ],
)
def test_allows(robots: bytes | None, allowed: bool) -> None:
    assert allows(robots, FEED) is allowed


class Site:
    """robots.txt answers `robots`; the feed is a valid empty RSS."""

    def __init__(self, robots: FetchResult) -> None:
        self.robots = robots
        self.fetched: list[str] = []

    async def fetch(self, raw_url: str, headers: Mapping[str, str] | None = None) -> FetchResult:
        self.fetched.append(raw_url)
        if raw_url.endswith("/robots.txt"):
            return self.robots
        return FetchResult(url=raw_url, http_status=200, body=b"<rss><channel/></rss>")


def robots(status: int, body: bytes | None = None, error: ErrorCode | None = None) -> FetchResult:
    return FetchResult(
        url="https://blog.example/robots.txt", http_status=status, body=body, error=error
    )


async def test_disallowed_feed_is_not_fetched() -> None:
    site = Site(robots(200, b"User-agent: *\nDisallow: /\n"))
    row = await check_one(site, FEED)
    assert row.error == "robots_disallowed"
    assert site.fetched == ["https://blog.example/robots.txt"]


@pytest.mark.parametrize(
    "answer",
    [robots(404, error=ErrorCode.HTTP_4XX), robots(200, b"User-agent: *\nDisallow: /x\n")],
)
async def test_missing_or_permissive_robots_lets_the_feed_be_checked(answer: FetchResult) -> None:
    site = Site(answer)
    row = await check_one(site, FEED)
    assert row.error is None and site.fetched[-1] == FEED


@pytest.mark.parametrize(
    "error",
    [ErrorCode.HTTP_5XX, ErrorCode.TIMEOUT, ErrorCode.RATE_LIMITED, ErrorCode.CONNECT_ERROR],
)
async def test_unreachable_robots_skips_the_feed_this_time(error: ErrorCode) -> None:
    site = Site(robots(503, error=error))
    row = await check_one(site, FEED)
    assert row.error == str(error) and site.fetched == ["https://blog.example/robots.txt"]
