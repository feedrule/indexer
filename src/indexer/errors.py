"""Fixed error identifiers stored in health_checks.error: the ones below, and those of a failed
fetch (feedrule_rss_client.ErrorCode)."""

from enum import StrEnum


class ErrorCode(StrEnum):
    NOT_A_FEED = "not_a_feed"  # parsed, but not RSS/Atom (HTML, other XML, JSON...)
    PARSE_ERROR = "parse_error"  # looks like XML but is malformed or uses DTD entities
    # The site's robots.txt disallows fetching the feed: not fetched, and not listed while it is
    # the latest check's outcome.
    ROBOTS_DISALLOWED = "robots_disallowed"
    INTERNAL_ERROR = "internal_error"  # a bug in indexer; the run continues


class CheckError(Exception):
    """A fetched body that is not a feed we can read, as one ErrorCode."""

    def __init__(self, code: ErrorCode, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else str(code))
        self.code = code
        self.detail = detail
