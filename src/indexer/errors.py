"""Fixed error identifiers stored in health_checks.error: the ones below, and those of a failed
fetch or a body that is not a feed (feedrule_rss_client.ErrorCode)."""

from enum import StrEnum


class ErrorCode(StrEnum):
    # The site's robots.txt disallows fetching the feed: not fetched, and not listed while it is
    # the latest check's outcome.
    ROBOTS_DISALLOWED = "robots_disallowed"
    INTERNAL_ERROR = "internal_error"  # a bug in indexer; the run continues
