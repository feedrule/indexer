"""Shared test helpers: a fake DNS and a local feed server.

Nothing here touches the network. The local aiohttp server listens on 127.0.0.1, and the tests
use a policy in which 127.0.0.1 alone stands in for "the public internet"; every other address
is judged by the real policy. Hostnames resolve only through fake_dns.
"""

import functools
import gzip
import socket
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path

import numpy as np
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from feedrule_rss_client import is_public_ip, open_fetcher
from feedrule_rss_client.ippolicy import IPAddress

from indexer.net.fetch import fetch_config
from indexer.text.clusters import CENTRES, HEADER, TABLE

FIXTURES = Path(__file__).parent / "fixtures"
STAND_IN_PUBLIC = "127.0.0.1"


def local_policy(ip: IPAddress | str) -> bool:
    return str(ip) == STAND_IN_PUBLIC or is_public_ip(ip)


async def fake_dns(host: str, port: int) -> Sequence[str]:
    answers = {"feeds.test": ["127.0.0.1"], "private.test": ["10.0.0.5"]}
    if host not in answers:
        raise socket.gaierror(socket.EAI_NONAME, f"fake DNS: unknown host {host}")
    return answers[host]


@functools.cache
def make_gzip_bomb() -> bytes:
    """64 MiB of zeros, gzipped to about 64 KiB."""
    return gzip.compress(b"\0" * (64 * 1024 * 1024), compresslevel=9)


def build_app() -> web.Application:
    routes = web.RouteTableDef()
    app = web.Application()
    app["methods"] = []

    @routes.get("/feed.xml")
    async def feed(request: web.Request) -> web.Response:
        request.app["methods"].append(request.method)
        # Deliberately the wrong Content-Type: the parse result decides, not the header.
        return web.Response(body=_feed_bytes("rss2.xml"), content_type="text/html")

    @routes.get("/chain/{n}")
    async def chain(request: web.Request) -> web.Response:
        n = int(request.match_info["n"])
        if n > 0:
            return web.Response(status=302, headers={"Location": f"../chain/{n - 1}"})
        return web.Response(body=_feed_bytes("atom.xml"))

    @routes.get("/gzip-bomb")
    async def gzip_bomb(request: web.Request) -> web.Response:
        return web.Response(body=request.app["bomb"], headers={"Content-Encoding": "gzip"})

    @routes.get("/moved-page")
    async def moved_page(request: web.Request) -> web.Response:
        html = (
            "<!DOCTYPE html><html><head><title>Blog</title>"
            '<link rel="stylesheet" href="/s.css">'
            '<link rel="alternate" type="application/rss+xml" href="/new/feed.xml">'
            "</head><body>moved</body></html>"
        )
        return web.Response(text=html, content_type="text/html")

    @routes.get("/status/{code}")
    async def status(request: web.Request) -> web.Response:
        return web.Response(status=int(request.match_info["code"]))

    @routes.get("/echo")
    async def echo(request: web.Request) -> web.Response:
        lines = [f"{k}: {v}" for k, v in request.headers.items()]
        return web.Response(text="\n".join([f"METHOD: {request.method}", *lines]))

    app["bomb"] = make_gzip_bomb()
    app.add_routes(routes)
    return app


@pytest.fixture
async def server() -> AsyncIterator[TestServer]:
    srv = TestServer(build_app(), host="127.0.0.1", port=0)
    await srv.start_server()
    try:
        yield srv
    finally:
        await srv.close()


@pytest.fixture
def make_fetcher(server: TestServer) -> Callable[..., object]:
    """Returns an async context manager factory: `async with make_fetcher(**cfg) as f:`."""

    def factory(**overrides: object) -> object:
        overrides.setdefault("allowed_ports", {80, 443, server.port})
        config = fetch_config(**overrides)  # type: ignore[arg-type]
        return open_fetcher(config, lookup=fake_dns, policy=local_policy)

    return factory


def url(server: TestServer, path: str, host: str = "feeds.test") -> str:
    return f"http://{host}:{server.port}{path}"


@pytest.fixture(autouse=True)
def _no_real_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if anything tries real name resolution."""
    real = socket.getaddrinfo

    def guarded(host: object, *args: object, **kwargs: object) -> object:
        if host not in (None, "127.0.0.1", "::1", "localhost", "0.0.0.0", b"127.0.0.1"):
            raise AssertionError(f"test attempted real DNS lookup of {host!r}")
        return real(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", guarded)


def _feed_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


__all__ = ["local_policy", "url"]


def write_clusters(directory: Path, clusters: Sequence[tuple[str, str, Sequence[float]]]) -> None:
    """The files of the clusters branch: for each cluster, its id, the rest of its line, and its
    centre."""
    directory.mkdir(parents=True)
    lines = [f"{cluster}\t{rest}" for cluster, rest, _ in clusters]
    (directory / TABLE).write_text("\n".join([HEADER, *lines]) + "\n", encoding="utf-8")
    ids = np.array([cluster for cluster, _, _ in clusters], dtype="S")
    centres = np.array([centre for _, _, centre in clusters], dtype=np.float16)
    np.savez(directory / CENTRES, ids=ids, centres=centres)
