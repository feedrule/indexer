"""Shared handling of candidate feed URLs from lists and crawls, before they become inputs."""

import re
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

from feedrule_rss_client import FetchError, validate_url

from indexer.net.domains import registrable_domain

SESSION_PARAMS = frozenset({"sid", "phpsessid", "jsessionid", "sessionid", "session_id"})
_PATH_SESSION = re.compile(r";jsessionid=[^/?#]*", re.IGNORECASE)
# What feed_key() ignores: a path's last segments when they only say "the feed" or its format
# (feed, rss, atom.xml, index.xml, ...), and the query parameters that pick a format.
_FEED_WORD = r"(?:feeds?|rss2?|atom|rdf)"
_FEED_SEGMENT = re.compile(
    rf"{_FEED_WORD}|(?:index|{_FEED_WORD})\.(?:xml|rss|atom|rdf|json|php)", re.IGNORECASE
)
_FORMAT_PARAM = re.compile(
    r"feed=(?:feed|rss2?|atom|rdf)|format=(?:feed|rss2?|atom|xml)|type=(?:rss|atom|100)"
    r"|alt=(?:rss|atom)",
    re.IGNORECASE,
)


def read_url_file(path: Path) -> list[str]:
    """One URL per line; blank lines and lines starting with # are skipped; duplicates dropped."""
    seen: set[str] = set()
    urls: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        url = line.strip()
        if not url or url.startswith("#") or url in seen:
            continue
        seen.add(url)
        urls.append(url)
    return urls


def valid_urls(urls: Iterable[str]) -> tuple[list[tuple[str, str]], int]:
    """(canonical URL, lower-case host) pairs, in order and de-duplicated, for the URLs that
    pass the same scheme, credential, port and IP-literal rules as a check; plus how many
    did not."""
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    invalid = 0
    for raw in urls:
        try:
            url = validate_url(raw)
        except FetchError:
            invalid += 1
            continue
        canonical = str(url)
        if canonical not in seen:
            seen.add(canonical)
            out.append((canonical, (url.host or "").lower()))
    return out, invalid


def drop_excluded(
    valid: list[tuple[str, str]], exclude: frozenset[str]
) -> tuple[list[tuple[str, str]], int]:
    """Drop URLs whose host's registrable domain is excluded (subdomains included); return
    the rest and how many were dropped."""
    if not exclude:
        return valid, 0
    kept = [(url, host) for url, host in valid if registrable_domain(host) not in exclude]
    return kept, len(valid) - len(kept)


def strip_session(url: str) -> str:
    """The URL without session identifiers (`?sid=`, `PHPSESSID`, `;jsessionid=`, ...), which
    change per visit and would make the same feed look like a new URL. Other parameters keep
    their order and their exact encoding."""
    parts = urlsplit(url)
    path = _PATH_SESSION.sub("", parts.path)
    segments = parts.query.split("&") if parts.query else []
    kept = [p for p in segments if unquote(p.partition("=")[0]).lower() not in SESSION_PARAMS]
    query = "&".join(kept)
    if (path, query) == (parts.path, parts.query):
        return url
    return urlunsplit(parts._replace(path=path, query=query))


def feed_key(url: str) -> str:
    """Equal for two URLs that are very likely the same feed. Only for comparing: never stored,
    fetched or published. Ignores http/https, the port, `www.`, trailing slashes, session
    identifiers, and the feed's name or format at the end of the path or in the query:
    `http://www.x.example/feed/atom/` and `https://x.example/rss.xml` are both `x.example`,
    while `https://x.example/blog/feed` is `x.example/blog`."""
    parts = urlsplit(strip_session(url))
    host = (parts.hostname or "").removeprefix("www.")  # hostname is lower case
    path = [segment for segment in parts.path.split("/") if segment]
    while path and _FEED_SEGMENT.fullmatch(path[-1]):
        path.pop()
    query = "&".join(p for p in parts.query.split("&") if p and not _FORMAT_PARAM.fullmatch(p))
    return "/".join([host, *path]) + (f"?{query}" if query else "")


class KnownFeeds:
    """The feeds we already have: the one answer to "is this feed in the list?" for the input
    and proposals pipelines. A feed is known under its exact URL or another URL with the same
    feed_key()."""

    def __init__(self, urls: Iterable[str] = ()) -> None:
        self._urls: set[str] = set()
        self._by_key: dict[str, str] = {}
        for url in urls:
            self.add(url)

    def add(self, url: str, *, works: bool = True) -> None:
        """`works=False` (checked, never parsed): known under this exact URL only, so a dead
        URL does not keep out another one of the same feed."""
        self._urls.add(url)
        if works:
            self._by_key.setdefault(feed_key(url), url)

    def find(self, url: str) -> str | None:
        """The URL we have this feed under: `url` itself if we have it, else the first added
        with the same key, else None."""
        return url if url in self._urls else self._by_key.get(feed_key(url))
