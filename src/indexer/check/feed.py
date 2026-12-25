"""Decide whether a body is an RSS/Atom feed and extract item count, newest date, ttl, the
generator, the URLs the feed gives for itself (site, self, new-feed-url) and descriptive fields
for labelling (title, subtitle, media type, icon, logo, rights, license), and the text of
the first items (for language detection; not stored).

Parsing uses defusedxml: entity declarations and external references are refused, and DTDs
are never loaded. A bare <!DOCTYPE> (common in RSS 0.91) is tolerated because nothing is
fetched or expanded from it. The Content-Type header is ignored; only the parse result counts.
"""

import dataclasses
import email.utils
import html
import re
import urllib.parse
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple, TypedDict
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from indexer.check.post_html import description_html
from indexer.check.post_links import PostLinks, post_links
from indexer.errors import CheckError, ErrorCode
from indexer.search import word_counts

ATOM = "{http://www.w3.org/2005/Atom}"
ATOM03 = "{http://purl.org/atom/ns#}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
RSS10 = "{http://purl.org/rss/1.0/}"
RSS090 = "{http://my.netscape.com/rdf/simple/0.9/}"
DC = "{http://purl.org/dc/elements/1.1/}"
DCTERMS = "{http://purl.org/dc/terms/}"
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
ADMIN = "{http://webns.net/mvcb/}"
MEDIA = "{http://search.yahoo.com/mrss/}"
YT = "{http://www.youtube.com/xml/schemas/2015}"
CC = "{http://backend.userland.com/creativeCommonsRssModule}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"

MAX_URL_LEN = 2048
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
AUDIO_EXTENSIONS = (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac")
VIDEO_EXTENSIONS = (".mp4", ".m4v", ".webm", ".mov", ".mkv")
_TAG = re.compile(r"<[^>]*>")
_XHTML_ATTRS = ("href", "src", "alt")
# Elements whose content is code, not text: dropped whole (to the end if never closed).
_CODE = re.compile(r"<(script|style|noscript|template)\b.*?(</\1\s*>|$)", re.IGNORECASE | re.DOTALL)

MAX_INT32 = 2**31 - 1


# Where each format keeps an item's date.
_RSS_DATES = ("pubDate", f"{DC}date", f"{ATOM}updated", f"{ATOM}published")
_ATOM_DATES = (f"{ATOM}updated", f"{ATOM}published")
_ATOM03_DATES = (f"{ATOM03}modified", f"{ATOM03}issued", f"{ATOM03}created")
_RDF_DATES = (f"{DC}date", f"{DCTERMS}modified", f"{DCTERMS}issued")
# An item dated further ahead than this (time zones, clocks) has a made-up date: a "pinned" post
# dated 2099 or 9999, a theme's default, a typo. Such dates are ignored: the feed's last item date
# and each post's date come from the real ones, so a pinned post can neither keep a dead feed
# listed nor put it first. The feed is only flagged (FeedInfo.future_dated), never penalised.
FUTURE_MARGIN = timedelta(days=1)


_DECLARED_ENCODING = re.compile(
    rb"""^(?:\xef\xbb\xbf)?\s*<\?xml\s[^>]*?\bencoding\s*=\s*["']([A-Za-z0-9._:-]{1,40})["']"""
)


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


def clean_url(value: str | None, base: str | None = None) -> str | None:
    """An absolute http(s) URL that is safe to store, or None. Nothing here is fetched."""
    if not value or not (value := value.strip()) or len(value) > MAX_URL_LEN:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return None
    try:
        joined = urllib.parse.urljoin(base, value) if base else value
        scheme = urllib.parse.urlsplit(joined).scheme.lower()
    except ValueError:
        return None
    if scheme not in ("http", "https") or len(joined) > MAX_URL_LEN:
        return None
    return joined


def parse_date(text: str | None) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom, Dublin Core). Naive times are taken as UTC."""
    if not text or not (value := text.strip()):
        return None
    parsers = (_iso, _rfc822) if value[:4].isdigit() else (_rfc822, _iso)
    for parser in parsers:
        try:
            dt = parser(value)
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
        if dt is not None:
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return None


def parse_feed(
    body: bytes, base_url: str | None = None, *, now: datetime | None = None
) -> FeedInfo:
    """Raise CheckError unless body is a feed. base_url resolves relative links. Item dates
    later than `now` (default: the current time) plus FUTURE_MARGIN are ignored."""
    if not _looks_like_markup(body):
        raise CheckError(ErrorCode.NOT_A_FEED, "body is not XML")
    try:
        try:
            root = _parse_xml(body)
        except DefusedXmlException:
            raise  # a ValueError too: handled below, never retried
        except (ValueError, LookupError):
            # Expat refuses a declared multi-byte or unknown encoding: re-encode and retry.
            root = _parse_xml(_as_utf8(body))
    except DefusedXmlException as exc:
        raise CheckError(ErrorCode.PARSE_ERROR, f"forbidden XML: {type(exc).__name__}") from exc
    except ParseError as exc:
        if _looks_like_html(body):
            raise CheckError(ErrorCode.NOT_A_FEED, "HTML document") from exc
        raise CheckError(ErrorCode.PARSE_ERROR, str(exc)) from exc

    latest = (now or datetime.now(UTC)) + FUTURE_MARGIN
    info = _parse_root(root, base_url, latest)
    return dataclasses.replace(info, **_describe(root, info.kind, base_url, latest))


class Description(TypedDict):
    title: str | None
    subtitle: str | None
    recent_posts: tuple[RecentPost, ...]
    item_texts: tuple[str, ...]
    item_tags: tuple[tuple[str, ...], ...]
    item_authors: tuple[str | None, ...]
    media_type: str | None
    icon: str | None
    logo: str | None
    rights: str | None
    license: str | None


def _clean_text(value: str | None, limit: int | None = MAX_TEXT_LEN) -> str | None:
    """Printable text on one line, at most `limit` characters (None: all of it)."""
    if not value:
        return None
    text = " ".join("".join(c if c.isprintable() else " " for c in value).split())
    return text[:limit] or None


def _atom_links(parent: Element, ns: str, base: str | None) -> tuple[str | None, str | None]:
    """(site_url, self_url) from <link> children; rel defaults to alternate."""
    site = self_ = None
    for link in parent.findall(f"{ns}link"):
        rel = (link.get("rel") or "alternate").strip().lower()
        href = clean_url(link.get("href"), base)
        if href is None:
            continue
        if rel == "self" and self_ is None:
            self_ = href
        elif rel == "alternate" and site is None:
            site = href
    return site, self_


def _atom_generator(root: Element, ns: str) -> str | None:
    gen = root.find(f"{ns}generator")
    if gen is None:
        return None
    text = (gen.text or "").strip()
    version = (gen.get("version") or "").strip()
    if version and version not in text:
        text = f"{text} {version}"
    return _clean_text(text)


def _rfc822(value: str) -> datetime | None:
    return email.utils.parsedate_to_datetime(value)


def _iso(value: str) -> datetime | None:
    return datetime.fromisoformat(value)


def _item_dates(
    items: Iterable[Element], tags: tuple[str, ...], latest: datetime
) -> tuple[datetime | None, datetime | None, bool]:
    """The newest and the oldest item date up to `latest`, and whether some item is dated
    after it."""
    newest: datetime | None = None
    oldest: datetime | None = None
    future = False
    for item in items:
        for tag in tags:
            dt = parse_date(item.findtext(tag))
            if dt is None:
                continue
            if dt > latest:
                future = True
                continue
            if newest is None or dt > newest:
                newest = dt
            if oldest is None or dt < oldest:
                oldest = dt
    return newest, oldest, future


def _ttl(text: str | None) -> int | None:
    if text is None:
        return None
    try:
        value = int(text.strip())
    except ValueError:
        return None
    return value if 0 <= value <= MAX_INT32 else None


def _looks_like_markup(body: bytes) -> bool:
    head = body.lstrip(b"\xef\xbb\xbf \t\r\n")
    return head.startswith(b"<")


def _looks_like_html(body: bytes) -> bool:
    head = body.lstrip(b"\xef\xbb\xbf \t\r\n")[:1024].lower()
    return head.startswith((b"<!doctype html", b"<html")) or b"<html" in head


def _parse_xml(body: bytes) -> Element:
    return SafeET.fromstring(body, forbid_dtd=False, forbid_entities=True, forbid_external=True)


def _as_utf8(body: bytes) -> bytes:
    """The body re-encoded as UTF-8, for an encoding expat can't read itself (Shift_JIS, EUC-JP,
    GB2312, Big5, EUC-KR, ...: "multi-byte encodings are not supported"). Decoded with Python's
    codecs from just after the declared name, which is ASCII in all of them; the declaration then
    says UTF-8. Undecodable bytes become U+FFFD. The result is parsed with the same protections."""
    match = _DECLARED_ENCODING.match(body[:512])
    if match is None:
        raise CheckError(ErrorCode.PARSE_ERROR, "unsupported encoding")
    name = match.group(1).decode("ascii")
    try:
        rest = body[match.end(1) :].decode(name, errors="replace")
    except LookupError as exc:
        raise CheckError(ErrorCode.PARSE_ERROR, f"unknown encoding {name[:40]}") from exc
    return body[: match.start(1)] + b"UTF-8" + rest.encode("utf-8")


def _parse_root(root: Element, base_url: str | None, latest: datetime) -> FeedInfo:
    tag = root.tag
    if tag == "rss":
        channel = root.find("channel")
        if channel is None:
            raise CheckError(ErrorCode.NOT_A_FEED, "<rss> without <channel>")
        items = channel.findall("item") or root.findall("item")
        date_tags: tuple[str, ...] = _RSS_DATES
        _site, self_url = _atom_links(channel, ATOM, base_url)
        newest, oldest, future = _item_dates(items, date_tags, latest)
        return FeedInfo(
            "rss",
            len(items),
            newest,
            _ttl(channel.findtext("ttl")),
            generator=_clean_text(channel.findtext("generator")),
            site_url=clean_url(channel.findtext("link"), base_url),
            self_url=self_url,
            new_feed_url=clean_url(channel.findtext(f"{ITUNES}new-feed-url"), base_url),
            oldest_item_date=oldest,
            future_dated=future,
        )
    if tag in (f"{ATOM}feed", f"{ATOM03}feed"):
        ns = ATOM if tag == f"{ATOM}feed" else ATOM03
        entries = root.findall(f"{ns}entry")
        date_tags = _ATOM_DATES if ns == ATOM else _ATOM03_DATES
        site, self_url = _atom_links(root, ns, base_url)
        newest, oldest, future = _item_dates(entries, date_tags, latest)
        return FeedInfo(
            "atom" if ns == ATOM else "atom03",
            len(entries),
            newest,
            None,
            generator=_atom_generator(root, ns),
            site_url=site,
            self_url=self_url,
            oldest_item_date=oldest,
            future_dated=future,
        )
    if tag == f"{RDF}RDF":
        ns = RSS10
        channel = root.find(f"{RSS10}channel")
        if channel is None:
            ns, channel = RSS090, root.find(f"{RSS090}channel")
        if channel is None:
            raise CheckError(ErrorCode.NOT_A_FEED, "RDF document without an RSS channel")
        items = root.findall(f"{RSS10}item") + root.findall(f"{RSS090}item")
        date_tags = _RDF_DATES
        agent = channel.find(f"{ADMIN}generatorAgent")
        newest, oldest, future = _item_dates(items, date_tags, latest)
        return FeedInfo(
            "rdf",
            len(items),
            newest,
            None,
            generator=_clean_text(agent.get(f"{RDF}resource")) if agent is not None else None,
            site_url=clean_url(channel.findtext(f"{ns}link"), base_url),
            oldest_item_date=oldest,
            future_dated=future,
        )
    raise CheckError(ErrorCode.NOT_A_FEED, f"root element {tag[:100]}")


def _text_of(
    el: Element | None, *, markup: bool = False, limit: int | None = MAX_TEXT_LEN
) -> str | None:
    """Plain text of an element. markup=True strips tags from escaped HTML (RSS descriptions,
    Atom type="html"), and the contents of script, style, noscript and template elements;
    Atom type="xhtml" content is child elements, so itertext covers it."""
    if el is None:
        return None
    text = "".join(el.itertext())
    if markup or el.get("type") == "html":
        text = html.unescape(_TAG.sub(" ", _CODE.sub(" ", text)))
    return _clean_text(text, limit)


def _first(*values: str | None) -> str | None:
    return next((v for v in values if v), None)


def _item_media(item: Element) -> str | None:
    """'video', 'audio' or None, from enclosures, Media RSS and YouTube elements."""
    found: set[str] = set()
    if item.find(f"{YT}videoId") is not None:
        return "video"
    candidates: list[tuple[str, str]] = []
    for enc in item.findall("enclosure"):
        candidates.append((enc.get("type") or "", enc.get("url") or ""))
    for ns in (ATOM, ATOM03):
        for link in item.findall(f"{ns}link"):
            if (link.get("rel") or "").strip().lower() == "enclosure":
                candidates.append((link.get("type") or "", link.get("href") or ""))
    for media in item.iter(f"{MEDIA}content"):
        medium = (media.get("medium") or "").lower()
        if medium in ("audio", "video"):
            found.add(medium)
        candidates.append((media.get("type") or "", media.get("url") or ""))
    for mime, href in candidates:
        major = mime.split("/")[0].strip().lower()
        try:
            path = urllib.parse.urlsplit(href.strip()).path.lower()
        except ValueError:
            path = ""
        if major == "video" or path.endswith(VIDEO_EXTENSIONS):
            found.add("video")
        elif major == "audio" or path.endswith(AUDIO_EXTENSIONS):
            found.add("audio")
    if "video" in found:
        return "video"
    return "audio" if "audio" in found else None


def _media_type(items: list[Element]) -> str | None:
    if not items:
        return None
    kinds = [_item_media(item) for item in items]
    if 2 * kinds.count("video") >= len(items):
        return "video"
    if 2 * kinds.count("audio") >= len(items):
        return "podcast"
    return "text"


def _rel_link(parent: Element, ns: str, rel: str, base: str | None) -> str | None:
    for link in parent.findall(f"{ns}link"):
        if (link.get("rel") or "").strip().lower() == rel:
            href = clean_url(link.get("href"), base)
            if href:
                return href
    return None


def _recent_posts(
    items: Iterable[Element],
    ns: str,
    *,
    atom: bool,
    date_tags: tuple[str, ...],
    title_tag: str,
    description_tags: tuple[str, ...],
    latest: datetime,
) -> tuple[RecentPost, ...]:
    """The MAX_RECENT_POSTS most recent items with a link (undated items after dated ones, in
    feed order), distinct by link: the link as written (RSS/RDF <link> text, Atom <link
    rel=alternate href>, only printable characters, length capped), the title, the start of the
    longest description (full content over an excerpt), and the item's newest date (a day,
    UTC; None if undated). Dates after `latest` are ignored: an item with only such dates is
    undated."""
    dated: list[tuple[float, int, str, Element, datetime | None]] = []
    for position, item in enumerate(items):
        if atom:
            raw = next(
                (
                    link.get("href")
                    for link in item.findall(f"{ns}link")
                    if (link.get("rel") or "alternate").strip().lower() == "alternate"
                ),
                None,
            )
        else:
            raw = item.findtext(f"{ns}link")
        link = "".join(c for c in (raw or "") if c.isprintable()).strip()[:MAX_POST_LINK_LEN]
        if link:
            dates = [
                d for tag in date_tags if (d := parse_date(item.findtext(tag))) and d <= latest
            ]
            when = max(dates) if dates else None
            dated.append((-when.timestamp() if when else float("inf"), position, link, item, when))
    posts: dict[str, RecentPost] = {}
    for _newest, _position, link, item, when in sorted(dated, key=lambda d: (d[0], d[1])):
        if link in posts:
            continue
        # The longest: RSS <description> and Atom <summary> are often an excerpt of the post
        # that <content:encoded> or <content> has in full (WordPress: ~55 words and "[…]").
        found: list[tuple[str, Element]] = []
        for tag in description_tags:
            el = item.find(tag)
            if text := _text_of(el, markup=True, limit=None):
                found.append((text, el))  # type: ignore[arg-type]  # el is not None: it has text
        full, source = max(found, key=lambda f: len(f[0]), default=(None, None))
        length = len(full) if full else None
        day = when.astimezone(UTC).date().isoformat() if when else None
        links = _item_links(item, description_tags, link)
        posts[link] = RecentPost(
            link,
            _text_of(item.find(title_tag), markup=True),
            full[:MAX_POST_DESCRIPTION_LEN] if full else None,
            day,
            links.sites,
            links.sponsored,
            description_html=(
                None
                if source is None
                else description_html(_markup(source), clean_url(link), excerpt_len(length))
            ),
            length=length,
        )
        if len(posts) == MAX_RECENT_POSTS:
            break
    return tuple(posts.values())


def _markup(el: Element) -> str:
    """An item's description element as HTML: escaped HTML as text, or Atom XHTML content as
    child elements, written back out (only the attributes `post_html` keeps; as text when nested
    too deep to write)."""
    if not len(el):
        return "".join(el.itertext())
    try:
        return _xhtml(el)
    except RecursionError:
        return html.escape(" ".join(el.itertext()), quote=False)


def _xhtml(el: Element) -> str:
    parts = [html.escape(el.text or "", quote=False)]
    for child in el:
        if isinstance(child.tag, str):  # not a comment or processing instruction
            tag = child.tag.rsplit("}", 1)[-1]
            kept = "".join(
                f' {k}="{html.escape(v)}"' for k, v in child.attrib.items() if k in _XHTML_ATTRS
            )
            parts.append(f"<{tag}{kept}>{_xhtml(child)}</{tag}>")
        parts.append(html.escape(child.tail or "", quote=False))
    return "".join(parts)


def _item_links(item: Element, tags: tuple[str, ...], link: str) -> PostLinks:
    """The links of every description element of an item (`post_links`): escaped HTML as text,
    or Atom XHTML content as child elements."""
    fragments: list[str] = []
    anchors: list[tuple[str, str]] = []
    texts: list[str] = []
    for tag in tags:
        el = item.find(tag)
        if el is None:
            continue
        if len(el):  # XHTML: the markup is elements
            for child in el.iter():
                is_anchor = isinstance(child.tag, str) and child.tag.rsplit("}", 1)[-1] == "a"
                if is_anchor and (href := child.get("href")):
                    anchors.append((href, child.get("rel") or ""))
            texts.append(" ".join(el.itertext()))
        elif el.text:
            fragments.append(el.text)
    return post_links(fragments, clean_url(link), anchors, " ".join(texts))


def _item_tags(item: Element) -> tuple[str, ...]:
    """The item's categories (RSS <category>, Atom <category term|label>, dc:subject), each value
    split on commas, trimmed, capped at MAX_TAG_LEN; at most MAX_ITEM_TAGS, in order, distinct."""
    tags: dict[str, None] = {}
    for child in item:
        if child.tag in ("category", f"{DC}subject"):
            value = child.text
        elif child.tag in (f"{ATOM}category", f"{ATOM03}category"):
            value = child.get("term") or child.get("label") or child.text
        else:
            continue
        for part in (value or "").split(","):
            if tag := _clean_text(part):
                tags.setdefault(tag[:MAX_TAG_LEN])
    return tuple(tags)[:MAX_ITEM_TAGS]


_EMAIL = re.compile(r"\S*@\S*")


def _author_name(value: str | None) -> str | None:
    """A name from an author field, email addresses left out: RSS writes "jo@x.org (Jo Bloggs)"
    (Blogger: "noreply@blogger.com (Jo)"); a bare address gives None."""
    if not value:
        return None
    text = _EMAIL.sub(" ", value)
    if (match := re.search(r"\(([^()]*)\)", text)) and match.group(1).strip():
        text = match.group(1)
    return _clean_text(text.strip(" ()<>,;"), MAX_TAG_LEN)


def _item_author(item: Element, inherited: str | None = None) -> str | None:
    """The item's author: dc:creator, RSS <author>, Atom <author><name>, <itunes:author>; an Atom
    entry without one has its feed's (`inherited`)."""
    for path in (
        f"{DC}creator",
        "author",
        f"{ATOM}author/{ATOM}name",
        f"{ATOM03}author/{ATOM03}name",
        f"{ITUNES}author",
    ):
        if name := _author_name(_text_of(item.find(path))):
            return name
    return inherited


class _ItemText(TypedDict):
    item_texts: tuple[str, ...]
    item_tags: tuple[tuple[str, ...], ...]
    item_authors: tuple[str | None, ...]


def _item_texts(
    items: list[Element], title: str, descriptions: tuple[str, ...], author: str | None = None
) -> _ItemText:
    """Title and the start of the first non-empty description of each of the first MAX_TEXT_ITEMS
    items, as plain text (markup stripped), MAX_ITEM_TEXT_LEN characters at most, with each one's
    categories (`_item_tags`) and author (`_item_author`; `author`: the feed's, for Atom)."""
    texts: list[str] = []
    tags: list[tuple[str, ...]] = []
    authors: list[str | None] = []
    for item in items[:MAX_TEXT_ITEMS]:
        head = _text_of(item.find(title), markup=True, limit=MAX_ITEM_TEXT_LEN) or ""
        body = next(
            (
                t
                for tag in descriptions
                if (t := _text_of(item.find(tag), markup=True, limit=MAX_ITEM_TEXT_LEN))
            ),
            "",
        )
        text = f"{head}. {body}" if head and body else head or body
        if text:
            texts.append(text[:MAX_ITEM_TEXT_LEN])
            tags.append(_item_tags(item))
            authors.append(_item_author(item, author))
    return {"item_texts": tuple(texts), "item_tags": tuple(tags), "item_authors": tuple(authors)}


def _describe(root: Element, kind: str, base: str | None, latest: datetime) -> Description:
    """Descriptive fields; every value is cleaned, length-capped text or a cleaned URL."""
    if kind == "rss":
        channel = root.find("channel")
        assert channel is not None
        items = channel.findall("item") or root.findall("item")
        image = channel.find(f"{ITUNES}image")
        return {
            "title": _text_of(channel.find("title"), markup=True),
            "subtitle": _text_of(channel.find("description"), markup=True, limit=MAX_SUBTITLE_LEN),
            "recent_posts": _recent_posts(
                items,
                "",
                atom=False,
                date_tags=_RSS_DATES,
                title_tag="title",
                description_tags=("description", f"{CONTENT}encoded"),
                latest=latest,
            ),
            **_item_texts(items, "title", ("description", f"{CONTENT}encoded")),
            "media_type": _media_type(items),
            "icon": clean_url(channel.findtext(f"{ATOM}icon"), base),
            "logo": _first(
                clean_url(channel.findtext("image/url"), base),
                clean_url(image.get("href"), base) if image is not None else None,
            ),
            "rights": _first(
                _text_of(channel.find("copyright")), _text_of(channel.find(f"{DC}rights"))
            ),
            "license": _first(
                clean_url(channel.findtext(f"{CC}license"), base),
                _rel_link(channel, ATOM, "license", base),
            ),
        }
    if kind in ("atom", "atom03"):
        ns = ATOM if kind == "atom" else ATOM03
        entries = root.findall(f"{ns}entry")
        return {
            "title": _text_of(root.find(f"{ns}title")),
            "subtitle": _text_of(
                root.find(f"{ns}subtitle") if ns == ATOM else root.find(f"{ns}tagline"),
                limit=MAX_SUBTITLE_LEN,
            ),
            "recent_posts": _recent_posts(
                entries,
                ns,
                atom=True,
                date_tags=_ATOM_DATES if ns == ATOM else _ATOM03_DATES,
                title_tag=f"{ns}title",
                description_tags=(f"{ns}summary", f"{ns}content"),
                latest=latest,
            ),
            **_item_texts(
                entries,
                f"{ns}title",
                (f"{ns}summary", f"{ns}content"),
                _author_name(_text_of(root.find(f"{ns}author/{ns}name"))),
            ),
            "media_type": _media_type(entries),
            "icon": clean_url(root.findtext(f"{ns}icon"), base),
            "logo": clean_url(root.findtext(f"{ns}logo"), base),
            "rights": _text_of(
                root.find(f"{ns}rights") if ns == ATOM else root.find(f"{ns}copyright")
            ),
            "license": _rel_link(root, ns, "license", base),
        }
    # rdf
    ns = RSS10 if root.find(f"{RSS10}channel") is not None else RSS090
    channel = root.find(f"{ns}channel")
    assert channel is not None
    items = root.findall(f"{RSS10}item") + root.findall(f"{RSS090}item")
    recent_posts = _recent_posts(
        items,
        ns,
        atom=False,
        date_tags=_RDF_DATES,
        title_tag=f"{ns}title",
        description_tags=(f"{ns}description",),
        latest=latest,
    )
    return {
        "title": _text_of(channel.find(f"{ns}title"), markup=True),
        "subtitle": _text_of(channel.find(f"{ns}description"), markup=True, limit=MAX_SUBTITLE_LEN),
        "recent_posts": recent_posts,
        **_item_texts(items, f"{ns}title", (f"{ns}description",)),
        "media_type": _media_type(items),
        "icon": None,
        "logo": clean_url(root.findtext(f"{ns}image/{ns}url"), base),
        "rights": _text_of(channel.find(f"{DC}rights")),
        "license": clean_url(channel.findtext(f"{CC}license"), base),
    }
