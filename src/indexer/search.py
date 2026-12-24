"""A static full-text index of the listed feeds, as sharded JSON (proof of concept).

It answers one question: which feeds (by the SHA-256 of their URL) contain every word of a
query. No positions and no excerpts. A feed gets points for each word (`points`): FEED_POINTS if
the word is in its title, its URL host or its topics (each once), SUBTITLE_POINTS if in its
subtitle, POST_TITLE_POINTS for each post title with the word and 1 for each time a post's
description has it (its `word_counts`, made when the feed was checked from more of the post than
the posts file shows; older posts files have only the description). Each word's feeds are kept
in LEVELS lists by those points: 1, 2-3, 4-7, 8-15 and 16 or more. Results rank by the query
words' IDF (rarer words weigh more: log(1 + feeds / feeds with the word)) times the WEIGHTS of
the feed's list for each word, summed; then newest first.

Input: a checkout of the output branch's `previews/` and of the posts branch's `data/posts/`
(both `<h:2>/<h>.json`). Output, in one directory:

- `words/<n>.json`: `{word: [[gap, ...], ...]}`: the ids of the feeds in each of the word's
  LEVELS lists, weakest first (1 point, 2-3, 4-7, 8-15, 16+; empty lists at the end are left
  out), each list ascending and delta-encoded (the first id, then each id minus the previous one;
  a running sum decodes them). Shard n holds a range of
  words in sorted order (by UTF-16 code unit, as JS compares strings); `shards.json` lists
  the first word of each shard, so a word's shard is found by bisection.
- `ids/<n>.json`: the SHA-256 of ids n*IDS_PER_FILE ... as a list (id = position).
- `size.json`: `{"feeds": n}`, how many feeds the index covers (for the IDF).

Ids are given newest post first (the preview's `last`, then the SHA), so an ascending id list is
already newest first. Words come from the preview's title, subtitle, topics and URL host, and the
posts' titles and word counts. This module imports nothing from indexer.
"""

import bisect
import itertools
import json
import math
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SHARD_BYTES = 50_000  # a words shard is cut once its JSON reaches this size (before compression)
IDS_PER_FILE = 1000
# A feed's points for a word (`points`), and the lists they put it in: the first list holds the
# feeds with 1 point, the next 2-3, then 4-7, 8-15 and 16 or more (each from its LEVELS value).
FEED_POINTS = 5  # the word is in the feed's title, URL host or topics (each counts once)
SUBTITLE_POINTS = 3
POST_TITLE_POINTS = 3  # for each post title with the word; 1 for each time a description has it
LEVELS = (1, 2, 4, 8, 16)
WEIGHTS = (0.2, 0.4, 0.6, 0.8, 1.0)  # of each list, against the word's IDF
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


def word_counts(text: str) -> dict[str, Any]:
    """The words of a post's description and how many times each, as a posts file keeps them:
    `{"_words": "rust borrow futures async", "_counts": {"0": 4, "1": 2, "3": 1}}` (internal
    fields, hence the underscore). _words are sorted by count, most first (ties alphabetically);
    _counts maps the index where a count starts to that count, which holds up to the next index.
    Both empty without words."""
    found = Counter(words(text))
    ordered = sorted(found, key=lambda w: (-found[w], w))
    counts: dict[str, int] = {}
    for i, word in enumerate(ordered):
        if not i or found[word] != found[ordered[i - 1]]:
            counts[str(i)] = found[word]
    return {"_words": " ".join(ordered), "_counts": counts}


def read_word_counts(post: dict[str, Any]) -> Counter[str] | None:
    """The word counts `word_counts` made, from a post of a posts file; None if it has none.
    Untrusted: a malformed count counts once."""
    text, counts = post.get("_words"), post.get("_counts")
    if not isinstance(text, str) or not isinstance(counts, dict):
        return None
    starts = sorted(
        (int(k), v)
        for k, v in counts.items()
        if isinstance(k, str) and k.isdecimal() and isinstance(v, int) and v > 0
    )
    found: Counter[str] = Counter()
    for i, word in enumerate(text.split()):
        n = bisect.bisect_right(starts, i, key=lambda s: s[0]) - 1
        found[word] += starts[n][1] if n >= 0 else 1
    return found


@dataclass(frozen=True)
class Feed:
    sha: str
    last: str  # YYYY-MM-DD, or "" if unknown
    title: str
    subtitle: str
    host: str
    topics: list[str]
    posts: list[tuple[str, Counter[str]]]  # each post's title ("" if none) and word counts


def points(feed: Feed) -> Counter[str]:
    """The feed's points for each of its words (see the module docstring)."""
    found: Counter[str] = Counter()
    fields = [
        (feed.title, FEED_POINTS),
        (feed.host, FEED_POINTS),
        (" ".join(feed.topics), FEED_POINTS),
        (feed.subtitle, SUBTITLE_POINTS),
    ]
    fields += [(title, POST_TITLE_POINTS) for title, _ in feed.posts]
    for text, value in fields:
        for word in set(words(text)):
            found[word] += value
    for _, counts in feed.posts:
        found.update(counts)
    return found


def level(score: int) -> int:
    """The list a feed with `score` points goes in: 0 for 1 point, 1 for 2-3, ... 4 for 16+."""
    return min(score.bit_length(), len(LEVELS)) - 1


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
        feeds.append(
            Feed(
                sha=path.stem,
                last=preview.get("last") or "",
                title=preview.get("title") or "",
                subtitle=preview.get("subtitle") or "",
                host=urlsplit(preview["url"]).hostname or "",
                topics=[t for t in preview.get("topics") or [] if isinstance(t, str)],
                posts=[(_text(i.get("title")), _counts(i)) for i in items],
            )
        )
        if limit is not None and len(feeds) == limit:
            break
    return feeds


def build(feeds: Iterable[Feed], directory: Path) -> tuple[int, int, int]:
    """Write the index of `feeds` into `directory`: (feeds, words, words shards)."""
    ordered = sorted(feeds, key=lambda f: (f.last, f.sha), reverse=True)
    postings: dict[str, list[list[int]]] = {}
    for doc_id, feed in enumerate(ordered):
        for word, score in points(feed).items():
            postings.setdefault(word, [[] for _ in LEVELS])[level(score)].append(doc_id)

    (directory / "words").mkdir(parents=True, exist_ok=True)
    (directory / "ids").mkdir(exist_ok=True)
    firsts: list[str] = []
    encoded = {word: _trimmed([_deltas(ids) for ids in lists]) for word, lists in postings.items()}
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
        lists = _read(directory / "words" / f"{n}.json").get(word, []) if n >= 0 else []
        found = {i: WEIGHTS[k] for k, gaps in enumerate(lists) for i in itertools.accumulate(gaps)}
        rarity = weight(total, len(found))
        for doc_id, tier in found.items():
            score[doc_id] = score.get(doc_id, 0.0) + rarity * tier
        ids = set(found) if ids is None else ids & set(found)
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


def _counts(post: dict[str, Any]) -> Counter[str]:
    """A post's word counts; from its description in posts files written before they had them."""
    found = read_word_counts(post)
    return Counter(words(_text(post.get("description")))) if found is None else found


def _text(value: object) -> str:
    """A post's title or description: a string, or a list of strings (older files)."""
    if isinstance(value, list):
        return " ".join(v for v in value if isinstance(v, str))
    return value if isinstance(value, str) else ""


def _trimmed(lists: list[list[int]]) -> list[list[int]]:
    """Without the empty lists at the end."""
    while lists and not lists[-1]:
        lists = lists[:-1]
    return lists


def _order(word: str) -> bytes:
    """Words sort as JS compares strings (by UTF-16 code unit), so the site's bisection agrees."""
    return word.encode("utf-16-be")


def _dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _write(path: Path, value: object) -> None:
    path.write_text(_dumps(value), encoding="utf-8")


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
