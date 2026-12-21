"""robots.txt: may the check fetch a feed? Its site's robots.txt is fetched before each feed,
every time (no cache), and read the way Google reads it: the group naming our token, else `*`,
the longest matching rule winning (protego), at most MAX_BYTES read. A missing robots.txt (4xx)
or any other unusable answer means no rules; a server or network error (UNREACHABLE) means the
feed is not fetched this time, and tried again at its next check."""

from urllib.parse import urlsplit, urlunsplit

from protego import Protego

from indexer.errors import ErrorCode

TOKEN = "Feedrule-Indexer"  # the start of net.fetch.USER_AGENT
MAX_BYTES = 500 * 1024  # what RFC 9309 asks a crawler to read at least
# Google stops fetching from a site whose robots.txt answers these, until it can read it again.
UNREACHABLE = frozenset(
    {
        ErrorCode.DNS_NXDOMAIN,
        ErrorCode.DNS_TEMPORARY,
        ErrorCode.DNS_ERROR,
        ErrorCode.CONNECT_ERROR,
        ErrorCode.TLS_ERROR,
        ErrorCode.TIMEOUT,
        ErrorCode.RATE_LIMITED,
        ErrorCode.HTTP_5XX,
    }
)


def robots_url(url: str) -> str:
    """The robots.txt of `url`'s site (scheme, host and port)."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))


def allows(robots: bytes | None, url: str) -> bool:
    """Whether the robots.txt `robots` (None: there is none) lets us fetch `url`."""
    if not robots:
        return True
    try:
        rules = Protego.parse(robots[:MAX_BYTES].decode("utf-8", "replace"))
        return bool(rules.can_fetch(url, TOKEN))
    except Exception:  # noqa: BLE001 - a robots.txt protego cannot read has no rules
        return True
