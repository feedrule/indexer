"""The feeds' recent posts, one JSON file per feed (`posts_path`): the `posts` branch. The check
writes the file of each feed it reads (`write_posts`) and its workflow pushes them; the export, the
search index and the statistics read a checkout of the branch. The posts are kept nowhere else.

All of it comes from untrusted feeds: it is cleaned when written, and is still untrusted plain
text, except `description_html` (`check.post_html`)."""

import hashlib
import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from indexer.check.feed import RecentPost, stored_post

SLUG = re.compile(r"[a-z0-9_-]{1,100}")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")  # a post's date


def safe_href(url: str | None) -> str | None:
    """An untrusted URL usable as a link (the template escapes it), or None unless it is
    http(s)."""
    if not url or urlsplit(url.strip()).scheme.lower() not in ("http", "https"):
        return None
    return url.strip()


def url_hash(url: str) -> str:
    """The SHA-256 (hex) of a feed URL in UTF-8: its preview's and posts file's name, and the
    preview page's parameter."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def hashed_path(url: str) -> str:
    """<2 hex>/<sha256 of the URL, hex>.json, a feed's file here and among the previews: fixed
    length whatever the URL (hex of the URL itself can exceed the 255-byte file name limit), split
    in 256 folders. A browser computes it with
    crypto.subtle.digest("SHA-256", new TextEncoder().encode(url))."""
    digest = url_hash(url)
    return f"{digest[:2]}/{digest}.json"


def posts_path(url: str) -> str:
    """data/posts/<2 hex>/<sha256 of the URL, hex>.json: the feed's file on the posts branch
    (the same name as its preview)."""
    return f"data/posts/{hashed_path(url)}"


def safe_topics(names: Iterable[str]) -> list[str]:
    """The topic names that make a safe directory, in order, each once."""
    stripped = dict.fromkeys(name.strip() for name in names)
    return [t for t in stripped if t and SLUG.fullmatch(topic_slug(t))]


def topic_slug(name: str) -> str:
    """A topic's directory and URL name: + and # spelled out (c++ -> cplusplus, c# -> csharp)."""
    return name.replace("+", "plus").replace("#", "sharp")


def render_posts(url: str, posts: Iterable[RecentPost]) -> str:
    """One feed's file on the posts branch:

        {"url": "https://...",
         "posts": [{"link": "https://...", "title": "...", "description": "...",
                    "date": "2026-11-14", "topics": ["rust"],
                    "_words": "rust borrow async", "_counts": {"0": 3, "1": 1}}]}

    posts are the feed's most recent posts, newest first (at most 3): link is http(s) or null,
    title, description (the start of the post, at most MAX_EXCERPT characters) and date (the
    post's newest date, a UTC day) may be null. topics are the post's own, most sentences first,
    empty if it has none or is not English; the key is missing if no topics were assigned.
    _words and _counts (internal: SPEC.md leaves them out) are the words of the post's
    description as the check read it (more than is published) and how many times each
    (`search.word_counts`), for the search index. _length (internal too) is the characters of its
    text in the feed, before any cut, for the statistics page; missing if unknown.
    description_html, when present, is the start of the post as sanitized HTML (`post_html`:
    structure, links, bold, italic and underline, no images). All other text is untrusted plain
    text. The same posts give the same bytes (no check date), so git sees no change."""
    doc = {"url": url, "posts": [_post(stored_post(p)) for p in posts]}
    return json.dumps(doc, ensure_ascii=False, indent=2) + "\n"


def _post(post: dict[str, Any]) -> dict[str, Any]:
    def text(key: str) -> str | None:
        return " ".join((post[key] or "").split()) or None

    day = post["date"] or ""
    out: dict[str, Any] = {
        "link": safe_href(post["link"]),
        "title": text("title"),
        "description": text("description"),
        "date": day if DAY.fullmatch(day) else None,
    }
    if "topics" in post:
        out["topics"] = safe_topics(post["topics"])
    for key in ("_words", "_counts", "_length", "description_html"):
        if key in post:
            out[key] = post[key]
    return out


def write_posts(directory: Path, url: str, posts: Iterable[RecentPost]) -> None:
    """Write the feed's file (`render_posts`) under `directory`, replacing the one there."""
    path = directory / posts_path(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_posts(url, posts), encoding="utf-8")


def read_posts(directory: Path, urls: Iterable[str]) -> dict[str, list[dict[str, Any]]]:
    """The posts in each feed's file in `directory` (a checkout of the posts branch), by feed
    URL; feeds with no readable file are left out."""
    found: dict[str, list[dict[str, Any]]] = {}
    for url in urls:
        try:
            doc = json.loads((directory / posts_path(url)).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and isinstance(doc.get("posts"), list):
            found[url] = [p for p in doc["posts"] if isinstance(p, dict)]
    return found
