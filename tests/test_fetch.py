"""The guarded fetcher as the indexer sets it up; its own tests are in feedrule-rss-client."""

import re

from aiohttp.test_utils import TestServer
from conftest import url
from feedrule_rss_client import ErrorCode

from indexer.net.fetch import TOKEN, USER_AGENT


async def test_we_fetch_under_our_own_name(make_fetcher, server: TestServer) -> None:
    async with make_fetcher() as fetcher:
        result = await fetcher.fetch(url(server, "/echo"))
    assert result.body is not None and f"User-Agent: {USER_AGENT}\n" in result.body.decode()
    agent = re.escape(TOKEN) + r"/[\d.]+ \(\+https://github\.com/feedrule/indexer\)"
    assert re.fullmatch(agent, USER_AGENT)


async def test_a_private_address_is_refused(make_fetcher, server: TestServer) -> None:
    async with make_fetcher() as fetcher:
        result = await fetcher.fetch(url(server, "/feed.xml", host="private.test"))
    assert result.error is ErrorCode.BLOCKED_IP
