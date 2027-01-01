"""What a check keeps of a feed: feedrule-rss-client reads it (`feedrule_rss_client.parse_feed`),
this decides which of it counts and how much is kept: every text is capped, dates in the future are
ignored, and of the items only the most recent posts are shown, and the text of the first ones is
read (for language detection; not stored)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple

import feedrule_rss_client
from feedrule_rss_client import Item, clean_url

from indexer.check.post_html import description_html
from indexer.check.post_links import post_links
from indexer.search import word_counts

MAX_TEXT_LEN = 200
MAX_SUBTITLE_LEN = 500
MAX_TEXT_ITEMS = 30  # items whose text is kept for language detection (first in the feed)
MAX_ITEM_TEXT_LEN = 300  # title and the start of the description, per item
MAX_ITEM_TAGS = 50  # categories kept per item (topics ignore an item with more than a few)
MAX_TAG_LEN = 100
MAX_RECENT_POSTS = 3  # the most recent items, for reviewing proposals (not stored)
MAX_POST_LINK_LEN = 600
MAX_POST_DESCRIPTION_LEN = 1000  # read per post, for the topics and the search words
# Stored and published per post: a preview, not a copy. At most a third of the post's text in the
# feed (`excerpt_len`), so a short post is never shown whole.
MAX_EXCERPT = 250
MAX_INT32 = 2**31 - 1  # the ttl column

# An item dated further ahead than this (time zones, clocks) has a made-up date: a "pinned" post
# dated 2099 or 9999, a theme's default, a typo. Such dates are ignored: the feed's last item date
# and each post's date come from the real ones, so a pinned post can neither keep a dead feed
# listed nor put it first. The feed is only flagged (FeedInfo.future_dated), never penalised.
FUTURE_MARGIN = timedelta(days=1)


class RecentPost(NamedTuple):
    """One of a feed's most recent items, shown to reviewers of proposals. Untrusted text: the
    link is as written in the feed (not resolved or validated) and never fetched."""

    link: str
    title: str | None
    description: str | None
    date: str | None = None  # the item's newest date (published or updated), YYYY-MM-DD in UTC
    # Not stored (STORED_POST_FIELDS): the other sites its HTML links to (registrable domains,
    # with counts, most linked first) and whether it has affiliate or sponsored links
    # (`post_links`). Untrusted, never fetched.
    links: tuple[tuple[str, int], ...] = ()
    sponsored: bool = False
    # Its topics (`indexer.text.topics`), set by the check: empty if it has none or is not
    # English, None if topics were not assigned. Stored, unless None.
    topics: tuple[str, ...] | None = None
    # The start of the description as sanitized HTML (`post_html`). Stored, unless None.
    description_html: str | None = None
    # The characters of the description's text in the feed (before any cut), for `excerpt_len`
    # and the statistics page. Stored as `_length` (internal), unless None; None for a post
    # stored before it was kept.
    length: int | None = None
    # The description's `search.word_counts` ({"_words", "_counts"}), as stored: None until
    # `stored_post` makes them from the description (read in full, before it is cut).
    words: Mapping[str, Any] | None = None


# The RecentPost fields stored in health_checks.recent_posts (and so in the posts branch), with
# `topics` when they were assigned.
STORED_POST_FIELDS = ("link", "title", "description", "date")


def excerpt_len(length: int | None) -> int:
    """How many characters of a post's text are published: MAX_EXCERPT, or a third of its text
    in the feed (`length`) if that is shorter."""
    return MAX_EXCERPT if length is None else min(MAX_EXCERPT, length // 3)


def excerpt(text: str, limit: int) -> str:
    """`text`, or its start cut at a whole word and ended with "…": at most `limit` characters
    in all, so a text cut once is never cut again."""
    if len(text) <= limit:
        return text
    if limit < 2:
        return ""
    head = text[: limit - 1]
    if not text[limit - 1].isspace() and " " in head:  # mid-word: drop the word
        head = head.rsplit(" ", 1)[0]
    return head.rstrip() + "…"


def stored_post(post: RecentPost) -> dict[str, Any]:
    """A recent post as health_checks.recent_posts stores it: its description cut to
    `excerpt_len`, and the word counts of all of it that was read (the search index's words)."""
    stored: dict[str, Any] = {k: getattr(post, k) for k in STORED_POST_FIELDS}
    if post.description:
        stored["description"] = excerpt(post.description, excerpt_len(post.length)) or None
    stored.update(post.words if post.words is not None else word_counts(post.description or ""))
    if post.length is not None:
        stored["_length"] = post.length
    if post.topics is not None:
        stored["topics"] = list(post.topics)
    if post.description_html is not None:
        stored["description_html"] = post.description_html
    return stored


def read_stored_post(stored: Mapping[str, Any]) -> RecentPost:
    """The recent post `stored_post` stored; its topics are None if it was stored without, and
    its words too (they are made again from its description)."""
    topics, length = stored.get("topics"), stored.get("_length")
    words = (
        {"_words": stored["_words"], "_counts": stored.get("_counts", {})}
        if "_words" in stored
        else None
    )
    return RecentPost(
        link=stored["link"],
        title=stored.get("title"),
        description=stored.get("description"),
        date=stored.get("date"),
        topics=None if topics is None else tuple(topics),
        description_html=stored.get("description_html"),
        length=length if type(length) is int and length >= 0 else None,
        words=words,
    )


@dataclass(frozen=True, slots=True)
class FeedInfo:
    kind: str  # rss, rdf, atom, atom03
    item_count: int
    last_item_date: datetime | None  # the newest item date not in the future (FUTURE_MARGIN)
    ttl: int | None
    generator: str | None = None
    site_url: str | None = None  # the website the feed belongs to
    self_url: str | None = None  # where the feed says it lives (atom:link rel=self)
    new_feed_url: str | None = None  # <itunes:new-feed-url>: the feed has moved
    # Descriptive fields, named after their Atom counterparts.
    title: str | None = None
    subtitle: str | None = None  # Atom <subtitle>, RSS <description>
    # The MAX_RECENT_POSTS most recent items with a link, newest first, distinct by link.
    recent_posts: tuple[RecentPost, ...] = ()
    media_type: str | None = None  # text, podcast or video; None for an empty feed
    icon: str | None = None
    logo: str | None = None  # Atom <logo>, RSS <image><url>, <itunes:image>
    rights: str | None = None  # Atom <rights>, RSS <copyright>, dc:rights
    license: str | None = None  # link rel=license, creativeCommons:license
    # Plain text (title and the start of the description) of the first MAX_TEXT_ITEMS items, for
    # language detection: untrusted, never stored.
    item_texts: tuple[str, ...] = ()
    # The categories of each of item_texts' items, as written (split on commas, trimmed, capped):
    # untrusted, never stored; only used as evidence for topics.
    item_tags: tuple[tuple[str, ...], ...] = ()
    # The author of each of item_texts' items (`_item_author`: a name, never an email address),
    # or None: untrusted, never stored; shown to reviewers of proposals.
    item_authors: tuple[str | None, ...] = ()
    # Some item is dated more than FUTURE_MARGIN ahead (that date is ignored): shown to reviewers
    # of proposals, never stored.
    future_dated: bool = False
    # The oldest item date not in the future, like last_item_date: stored, used by nothing yet.
    oldest_item_date: datetime | None = None


def parse_feed(
    body: bytes, base_url: str | None = None, *, now: datetime | None = None
) -> FeedInfo:
    """Raises feedrule_rss_client.FeedError unless body is a feed. base_url resolves relative
    links. Item dates later than `now` (default: the current time) plus FUTURE_MARGIN are
    ignored."""
    feed = feedrule_rss_client.parse_feed(body, base_url)
    latest = (now or datetime.now(UTC)) + FUTURE_MARGIN
    dates = [d for item in feed.items for d in item.dates]
    past = [d for d in dates if d <= latest]
    texts = [(text, item) for item in feed.items[:MAX_TEXT_ITEMS] if (text := _item_text(item))]
    return FeedInfo(
        kind=feed.kind,
        item_count=len(feed.items),
        last_item_date=max(past, default=None),
        oldest_item_date=min(past, default=None),
        future_dated=len(past) < len(dates),
        ttl=feed.ttl if feed.ttl is not None and feed.ttl <= MAX_INT32 else None,
        generator=_cap(feed.generator),
        site_url=feed.site_url,
        self_url=feed.self_url,
        new_feed_url=feed.new_feed_url,
        title=_cap(feed.title),
        subtitle=_cap(feed.subtitle, MAX_SUBTITLE_LEN),
        recent_posts=_recent_posts(feed.items, latest),
        media_type=_media_type(feed.items),
        icon=feed.icon,
        logo=feed.logo,
        rights=_cap(feed.rights),
        license=feed.license,
        item_texts=tuple(text for text, _item in texts),
        item_tags=tuple(_item_tags(item) for _text, item in texts),
        item_authors=tuple(_cap(item.author, MAX_TAG_LEN) for _text, item in texts),
    )


def _cap(text: str | None, limit: int = MAX_TEXT_LEN) -> str | None:
    return text[:limit] if text else None


def _media_type(items: Sequence[Item]) -> str | None:
    if not items:
        return None
    kinds = [item.media for item in items]
    if 2 * kinds.count("video") >= len(items):
        return "video"
    if 2 * kinds.count("audio") >= len(items):
        return "podcast"
    return "text"


def _recent_posts(items: Sequence[Item], latest: datetime) -> tuple[RecentPost, ...]:
    """The MAX_RECENT_POSTS most recent items with a link (undated items after dated ones, in
    feed order), distinct by link. Dates after `latest` are ignored: an item with only such dates
    is undated."""
    dated: list[tuple[float, int, str, Item, datetime | None]] = []
    for position, item in enumerate(items):
        if link := (item.link or "")[:MAX_POST_LINK_LEN]:
            when = max((d for d in item.dates if d <= latest), default=None)
            dated.append((-when.timestamp() if when else float("inf"), position, link, item, when))
    posts: dict[str, RecentPost] = {}
    for _newest, _position, link, item, when in sorted(dated, key=lambda d: (d[0], d[1])):
        if link not in posts:
            posts[link] = _recent_post(item, link, when)
        if len(posts) == MAX_RECENT_POSTS:
            break
    return tuple(posts.values())


def _recent_post(item: Item, link: str, when: datetime | None) -> RecentPost:
    """`when`: its newest date, kept as a day in UTC."""
    content, base = item.content, clean_url(link)
    length = len(content.text) if content else None
    links = post_links([c.html for c in item.contents], base)
    return RecentPost(
        link,
        _cap(item.title),
        content.text[:MAX_POST_DESCRIPTION_LEN] if content else None,
        when.astimezone(UTC).date().isoformat() if when else None,
        links.sites,
        links.sponsored,
        description_html=(
            description_html(content.html, base, excerpt_len(length)) if content else None
        ),
        length=length,
    )


def _item_tags(item: Item) -> tuple[str, ...]:
    """Its categories, each capped at MAX_TAG_LEN; at most MAX_ITEM_TAGS, in order, distinct."""
    return tuple(dict.fromkeys(c[:MAX_TAG_LEN] for c in item.categories))[:MAX_ITEM_TAGS]


def _item_text(item: Item) -> str:
    """Its title and the start of its first description with any text, MAX_ITEM_TEXT_LEN
    characters at most."""
    head = (item.title or "")[:MAX_ITEM_TEXT_LEN]
    body = next((c.text[:MAX_ITEM_TEXT_LEN] for c in item.contents if c.text), "")
    return (f"{head}. {body}" if head and body else head or body)[:MAX_ITEM_TEXT_LEN]
