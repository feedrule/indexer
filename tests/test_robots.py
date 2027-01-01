from collections.abc import Mapping

import pytest
from feedrule_rss_client import ErrorCode, FetchResult

from indexer.check.runner import check_one

FEED = "https://blog.example/feed/"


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


@pytest.mark.parametrize(("group", "allowed"), [("Allow", True), ("Disallow", False)])
async def test_our_own_group_wins_over_the_others(group: str, allowed: bool) -> None:
    other = "Disallow" if allowed else "Allow"
    text = f"User-agent: Feedrule-Indexer\n{group}: /\n\nUser-agent: *\n{other}: /\n"
    site = Site(robots(200, text.encode()))
    await check_one(site, FEED)
    assert (site.fetched[-1] == FEED) is allowed
