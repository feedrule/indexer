"""A static full-text index of the listed feeds, as sharded JSON (proof of concept).

It answers one question: which feeds (by the SHA-256 of their URL) contain every word of a
query. No positions, no excerpts, no scores. Each word's feeds come in two tiers: the feeds
*about* it (the word is in the feed's title, subtitle, URL host or topics) and the feeds that only
*mention* it (in a post). Results rank by the weight of the query words a feed has, rarer words
weighing more (IDF: log(1 + feeds / feeds with the word)), and a word a feed only mentions
counting MENTION_WEIGHT of one it is about; then newest first.

Input: a checkout of the output branch's `previews/` and of the posts branch's `data/posts/`
(both `<h:2>/<h>.json`). Output, in one directory:

- `words/<n>.json`: `{word: [[gap, ...], [gap, ...]]}`: the ids of the feeds about the word, then
  of those that only mention it, each list ascending and delta-encoded (the first id, then each
  id minus the previous one; a running sum decodes them). Shard n holds a range of
  words in sorted order (by UTF-16 code unit, as JS compares strings); `shards.json` lists
  the first word of each shard, so a word's shard is found by bisection.
- `ids/<n>.json`: the SHA-256 of ids n*IDS_PER_FILE ... as a list (id = position).
- `size.json`: `{"feeds": n}`, how many feeds the index covers (for the IDF).

Ids are given newest post first (the preview's `last`, then the SHA), so an ascending id list is
already newest first. Words come from the preview's title, subtitle, topics and URL host (about),
and the posts' titles and descriptions (mentions). This module imports nothing from indexer.
"""

import bisect
import itertools
import json
import math
import unicodedata
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SHARD_BYTES = 50_000  # a words shard is cut once its JSON reaches this size (before compression)
IDS_PER_FILE = 1000
MENTION_WEIGHT = 0.3  # a word only mentioned in a post, against one the feed is about (1)
MAX_WORD = 40  # longer tokens (hashes, base64...) are not indexed


APOSTROPHES = "'\u2019"  # removed, not split on: "don't" is dont, not don + t
SUFFIXES = "+#"  # kept at the end of a word, not before a letter: c++, c#, f#, notepad++


# The site's search box splits a query the same way, in JS:
#   text.normalize("NFKC").toLowerCase().normalize("NFKD").replace(/[\p{Mn}'\u2019]/gu, "")
#     .match(/[\p{L}\p{N}\p{Mc}\p{Me}]+(?:[+#]+(?![\p{L}\p{Mc}\p{Me}]))?/gu), keeping the words
#     of at most MAX_WORD code points.
def words(text: str) -> list[str]:
    """The index words of some text: NFKC, lower-cased, NFKD without the nonspacing marks
    (accents) and apostrophes, then the runs of letters, digits and spacing or enclosing marks,
    each with the + and # right after it unless a letter follows them (c++, c#; not a+b)."""
    plain = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).lower())
    chars = [c for c in plain if unicodedata.category(c) != "Mn" and c not in APOSTROPHES]
    found: list[str] = []
    i = 0
    while i < len(chars):
        if not _in_word(chars[i]):
            i += 1
            continue
        end = i
        while end < len(chars) and _in_word(chars[end]):
            end += 1
        suffix = end
        while suffix < len(chars) and chars[suffix] in SUFFIXES:
            suffix += 1
        # As the JS regex backtracks: the longest part of the run that no letter follows.
        while suffix > end and suffix < len(chars) and _letter(chars[suffix]):
            suffix -= 1
        found.append("".join(chars[i:suffix]))
        i = suffix
    return [w for w in found if len(w) <= MAX_WORD]


def _in_word(c: str) -> bool:
    """A letter, digit, or spacing or enclosing mark."""
    category = unicodedata.category(c)
    return category[0] in "LN" or category in ("Mc", "Me")


def _letter(c: str) -> bool:
    """A letter, or spacing or enclosing mark: what may not follow a kept + or #."""
    category = unicodedata.category(c)
    return category[0] == "L" or category in ("Mc", "Me")


@dataclass(frozen=True)
class Feed:
    sha: str
    last: str  # YYYY-MM-DD, or "" if unknown
    about: list[str]  # the preview's title, subtitle, URL host and topics
    posts: list[str]  # the posts' titles and descriptions


def read_feeds(previews: Path, posts: Path, limit: int | None = None) -> list[Feed]:
    """The feeds that have a preview and a posts file with at least one post, by SHA."""
    feeds: list[Feed] = []
    for path in sorted(previews.glob("*/*.json")):
        posts_file = posts / path.parent.name / path.name
        if not posts_file.is_file():
            continue
        items = json.loads(posts_file.read_text(encoding="utf-8")).get("posts") or []
        if not items:
            continue
        preview = json.loads(path.read_text(encoding="utf-8"))
        about = [preview.get("title"), preview.get("subtitle"), urlsplit(preview["url"]).hostname]
        about += preview.get("topics") or []
        text = [t for item in items for t in (item.get("title"), item.get("description"))]
        last = preview.get("last") or ""
        feeds.append(Feed(path.stem, last, [t for t in about if t], [t for t in text if t]))
        if limit is not None and len(feeds) == limit:
            break
    return feeds


def build(feeds: Iterable[Feed], directory: Path) -> tuple[int, int, int]:
    """Write the index of `feeds` into `directory`: (feeds, words, words shards)."""
    ordered = sorted(feeds, key=lambda f: (f.last, f.sha), reverse=True)
    postings: dict[str, tuple[list[int], list[int]]] = {}
    for doc_id, feed in enumerate(ordered):
        about = {w for t in feed.about for w in words(t)}
        for word in about:
            postings.setdefault(word, ([], []))[0].append(doc_id)
        for word in {w for t in feed.posts for w in words(t)} - about:
            postings.setdefault(word, ([], []))[1].append(doc_id)

    (directory / "words").mkdir(parents=True, exist_ok=True)
    (directory / "ids").mkdir(exist_ok=True)
    firsts: list[str] = []
    encoded = {word: [_deltas(about), _deltas(more)] for word, (about, more) in postings.items()}
    for n, shard in enumerate(_shards(encoded)):
        firsts.append(next(iter(shard)))
        _write(directory / "words" / f"{n}.json", shard)
    _write(directory / "shards.json", firsts)
    _write(directory / "size.json", {"feeds": len(ordered)})
    for n in range(0, len(ordered), IDS_PER_FILE):
        chunk = [f.sha for f in ordered[n : n + IDS_PER_FILE]]
        _write(directory / "ids" / f"{n // IDS_PER_FILE}.json", chunk)
    return len(ordered), len(postings), len(firsts)


def _shards(postings: dict[str, list[list[int]]]) -> Iterator[dict[str, list[list[int]]]]:
    """The words in sorted order, cut into shards of about SHARD_BYTES of JSON each."""
    shard: dict[str, list[list[int]]] = {}
    size = 0
    for word in sorted(postings, key=_order):
        entry = len(_dumps({word: postings[word]}))
        if shard and size + entry > SHARD_BYTES:
            yield shard
            shard, size = {}, 0
        shard[word] = postings[word]
        size += entry
    if shard:
        yield shard


def search(directory: Path, query: str) -> list[str]:
    """The SHAs of the feeds that contain every word of `query`, by `weight`, then newest first:
    what the frontend does (without its prefix matching), for tests and trying the index."""
    firsts: list[str] = _read(directory / "shards.json")
    total: int = _read(directory / "size.json")["feeds"]
    ids: set[int] | None = None
    score: dict[int, float] = {}  # id -> the weight of the query words the feed has
    for word in set(words(query)):
        n = bisect.bisect_right(firsts, _order(word), key=_order) - 1
        tiers = _read(directory / "words" / f"{n}.json").get(word, [[], []]) if n >= 0 else [[], []]
        strong, weak = (list(itertools.accumulate(gaps)) for gaps in tiers)
        rarity = weight(total, len(strong) + len(weak))
        for doc_id, tier in itertools.chain(
            ((i, 1.0) for i in strong), ((i, MENTION_WEIGHT) for i in weak)
        ):
            score[doc_id] = score.get(doc_id, 0.0) + rarity * tier
        ids = set(strong + weak) if ids is None else ids & set(strong + weak)
    shas: list[str] = []
    for doc_id in sorted(ids or (), key=lambda i: (-score.get(i, 0.0), i)):
        chunk = _read(directory / "ids" / f"{doc_id // IDS_PER_FILE}.json")
        shas.append(chunk[doc_id % IDS_PER_FILE])
    return shas


def weight(feeds: int, with_word: int) -> float:
    """A word's IDF: how rare it is among the index's feeds (never 0, so a word in every feed
    still counts a little)."""
    return math.log1p(feeds / max(with_word, 1))


def _deltas(ids: list[int]) -> list[int]:
    """Ascending ids as the first id, then the gaps between neighbours."""
    return [b - a for a, b in zip([0, *ids], ids, strict=False)]


def _order(word: str) -> bytes:
    """Words sort as JS compares strings (by UTF-16 code unit), so the site's bisection agrees."""
    return word.encode("utf-16-be")


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _write(path: Path, value: object) -> None:
    path.write_text(_dumps(value), encoding="utf-8")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
