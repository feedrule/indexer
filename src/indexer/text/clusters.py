"""Unsupervised clusters of the sentences of recent posts (titles and descriptions), from two
sources:

- the posts files (the posts branch's data/posts/<h:2>/<h>.json, written by `indexer export`),
  those with posts: the feeds listed now or before;
- the rejected feeds of the reviewed proposals (data/survivors/**/*.yaml,
  `accept: false`), except those rejected as unsafe or with an excluded keyword
  (`[commoncrawl] exclude_keywords`) in their text, so none of that reaches the examples.

A seeded sample of the distinct sentences (SAMPLE) is embedded with MiniLM. The number of
clusters is not chosen: it comes out of the data, by splitting in two (seeded, so the same
sentences give the same clusters):

1. The vectors are centred (the mean vector removed, then unit length again): MiniLM's vectors
   share a common direction that makes every pair look alike.
2. Starting from one cluster of all sentences, the cluster that most needs it (its size times its
   spread) is split in two by spherical k-means, on a sample when it is large. The split is kept
   only if both halves are large enough, the sentences projected on the line between the two
   centres form two humps (Hartigan's dip test, `dip.py`), and the halves' top words differ.
   A cluster is not split when it is small, tight, or mostly from one feed (boilerplate).
3. Splitting stops when no cluster passes, or at a limit (leaves, depth, or a deadline: then the
   output is coarser but complete, and says why it stopped).
4. One pass of k-means over all the leaves moves the sentences that the early, greedy splits put
   on the wrong side.

The tree is only a way to find the leaves: its upper splits mean nothing and are not kept.
Written to data/clusters/ (the binaries branch holds them, see clusters.yml):

    posts.npy   N x 384 cluster centres (not centred), unit length, float16 (as an embedding
                set's matrix)
    posts.json  how they were built, and per cluster: sentences, feeds, rejected feeds, top words,
                and why it was not split further
    posts.md    per cluster: counts, top words and example sentences, for reading

Feeds are counted per cluster, not just sentences: a cluster whose sentences come from one or
two feeds says little about other feeds. Everything here is untrusted text: posts.md shows it in
code spans, one line each (no links, mentions or markup).
"""

import heapq
import json
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import numpy.typing as npt

from indexer.sources import SourceError, proposal_documents
from indexer.text import dip
from indexer.text.embeddings import BATCH, MODEL_NAME, Embed, sha256

CLUSTERS_DIR = Path("data/clusters")
NAME = "posts"  # posts.npy, posts.json, posts.md
SEED = 0
MIN_WORDS = 3  # shorter sentences ("Here they are.") carry no topic
EXAMPLES = 6
TOP_WORDS = 10
# When to split. To be tuned on the output (posts.json records them and why each leaf stopped).
MIN_SIZE = 30  # no cluster smaller than this; a cluster under twice this is not split
TIGHT = 0.7  # mean similarity to the centre (centred vectors) at which a cluster is not split
MAX_FEED_SHARE = 0.5  # a cluster with more of its sentences from one feed is not split
MAX_P = 0.01  # a split is kept when the dip test's p-value is below this
MAX_SHARED_WORDS = 0.5  # a split is kept when the halves share less of their top words
# Limits, so the run ends in time and the same sentences give the same clusters: the counts stop
# a normal run, the deadline only a run that would otherwise be killed.
MAX_LEAVES = 2000
MAX_DEPTH = 25
DEADLINE_MINUTES = 40  # clusters.yml's job stops at 60
SAMPLE = 100_000  # sentences embedded and clustered (seeded sample): a few minutes of MiniLM
FIT_SAMPLE = 20_000  # sentences a split is fitted on; the rest of the cluster is assigned
DIP_SAMPLE = 4096  # projected sentences the dip test reads
SPLIT_ITERATIONS = 20
REFINE_ITERATIONS = 5
_STOP_WORDS = (  # left out of a cluster's top words
    "a an the and or but of to in on for with at by from as is are was were be been it its this"
    " that these those i you he she we they my your our their me him her us them not no so if"
    " then than there here what which who whom how when where why all any can will would just"
    " about into out up down over more most some such only also very do does did have has had"
    " get got one two new don didn doesn isn wasn"
)
_STOP = frozenset(_STOP_WORDS.split())
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_WORD = re.compile(r"[a-z][a-z'+#-]{2,}")

Matrix = npt.NDArray[np.float32]
Labels = npt.NDArray[np.intp]  # a centre per row
Indices = npt.NDArray[np.intp]  # row numbers


class ClustersError(Exception):
    pass


@dataclass
class Sentences:
    """Distinct sentences, and the feeds each appears in (feed URL -> rejected or not)."""

    feeds: dict[str, set[str]] = field(default_factory=dict)  # sentence -> feed URLs
    rejected: set[str] = field(default_factory=set)  # feed URLs from rejected proposals
    listed: set[str] = field(default_factory=set)  # feed URLs from the posts files
    files: int = 0  # posts files read
    files_with_posts: int = 0

    def add(self, feed: str, texts: Iterable[str | None]) -> None:
        for text in texts:
            for sentence in split(text):
                self.feeds.setdefault(sentence, set()).add(feed)


def split(text: str | None) -> list[str]:
    """Sentences of at least MIN_WORDS words, whitespace collapsed."""
    text = " ".join((text or "").split())
    return [s for s in _SENTENCE_END.split(text) if len(s.split()) >= MIN_WORDS]


def read_posts(directory: Path, into: Sentences) -> None:
    """The post titles and descriptions of every posts file (`export.render_posts`) with posts,
    in directory/<2 hex>/ (the posts branch's data/posts/)."""
    for path in sorted(directory.glob("[0-9a-f][0-9a-f]/*.json")):
        into.files += 1
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            url, posts = doc["url"], doc.get("posts") or []
        except (ValueError, KeyError, TypeError) as exc:
            raise ClustersError(f"{path}: not a posts file: {exc}") from exc
        if not posts:
            continue
        into.files_with_posts += 1
        into.listed.add(url)
        for post in posts:
            into.add(url, (post.get("title"), post.get("description")))


def read_rejects(directory: Path, keywords: frozenset[str], into: Sentences) -> None:
    """The recent posts of every rejected proposal in directory/**/*.yaml, except those rejected
    as unsafe or with an excluded keyword (a whole word) in their title or posts."""
    for path in sorted(directory.rglob("*.yaml")):
        try:
            feeds = proposal_documents(path.read_bytes())
        except SourceError as exc:
            raise ClustersError(f"{path}: {exc}") from exc
        for feed in feeds:
            if feed.get("accept") is not False or feed.get("reason") == "unsafe":
                continue
            texts = [feed.get("title")]
            for post in feed.get("recent_posts") or []:
                description = post.get("description") or []
                if isinstance(description, list):  # the proposal file wraps it in lines
                    description = " ".join(map(str, description))
                texts += [post.get("title"), description]
            words = set(_WORD.findall(" ".join(str(t or "") for t in texts).lower()))
            if words & keywords:
                continue
            into.rejected.add(feed["url"])
            into.add(feed["url"], texts[1:])  # the posts, not the feed's title


def embed_all(texts: Sequence[str], embed: Embed) -> Matrix:
    """The texts' vectors, in their order. They are embedded shortest first, so a batch pads
    its texts to about their own length (the vectors are the same, sooner)."""
    order = sorted(range(len(texts)), key=lambda i: (len(texts[i]), i))
    by_length = [texts[i] for i in order]
    vectors = np.vstack([embed(by_length[i : i + BATCH]) for i in range(0, len(texts), BATCH)])
    out = np.empty_like(vectors)
    out[order] = vectors
    return out


def kmeans(x: Matrix, k: int, seed: int = SEED, iterations: int = SPLIT_ITERATIONS) -> Matrix:
    """Spherical k-means of unit rows: k unit centres. Starts with k-means++ (seeded); the
    nearest centre is the one with the largest dot product."""
    rng = np.random.default_rng(seed)
    centres = np.empty((k, x.shape[1]), dtype=np.float32)
    centres[0] = x[rng.integers(len(x))]
    distance = 1 - x @ centres[0]
    for j in range(1, k):
        weights = np.maximum(distance, 0) ** 2
        total = weights.sum()
        pick = rng.choice(len(x), p=weights / total) if total > 0 else rng.integers(len(x))
        centres[j] = x[pick]
        distance = np.minimum(distance, 1 - x @ centres[j])
    return refine(x, centres, iterations)


def refine(x: Matrix, centres: Matrix, iterations: int) -> Matrix:
    """At most `iterations` rounds of spherical k-means from these centres, fewer once no row
    changes centre. A centre that loses every row stays where it was."""
    centres = centres.astype(np.float32, copy=True)
    previous: Labels | None = None
    for _ in range(iterations):
        nearest = assign(x, centres)
        if previous is not None and np.array_equal(nearest, previous):
            break
        previous = nearest
        sums = np.zeros_like(centres)
        np.add.at(sums, nearest, x)
        norms = np.linalg.norm(sums, axis=1)
        filled = norms > 0
        centres[filled] = sums[filled] / norms[filled, None]
    return centres


def assign(x: Matrix, centres: Matrix) -> Labels:
    """Each row's nearest centre, in chunks so a large x doesn't need an n x k matrix at once."""
    out = np.empty(len(x), dtype=np.intp)
    for i in range(0, len(x), 20_000):
        out[i : i + 20_000] = (x[i : i + 20_000] @ centres.T).argmax(1)
    return out


def centred(x: Matrix) -> Matrix:
    """The rows minus their mean, unit length again (a row equal to the mean stays zero)."""
    out = x - x.mean(0)
    norms = np.linalg.norm(out, axis=1)
    norms[norms == 0] = 1
    result: Matrix = (out / norms[:, None]).astype(np.float32)
    return result


@dataclass
class Tree:
    """The leaves of the splitting (rows of x), each with why it was not split further."""

    leaves: list[Indices]
    why: list[str]
    stopped: str | None  # "max_leaves", "deadline", or None when no cluster passed
    tried: int  # clusters considered for a split
    kept: int  # splits kept


def grow(
    x: Matrix,
    words: Sequence[frozenset[str]],
    feeds: Sequence[set[str]],
    *,
    min_size: int = MIN_SIZE,
    max_leaves: int = MAX_LEAVES,
    deadline: float | None = None,
    progress: Callable[[str], None] | None = None,
) -> Tree:
    """Split the unit rows of x in two, again and again, the most spread cluster first, until no
    cluster passes `bisect`, or a limit: max_leaves clusters, or the time.monotonic() deadline.
    A limit leaves the remaining clusters as they are ("limit")."""
    found: list[tuple[int, Indices, str]] = []  # (serial, rows, why)
    queue: list[tuple[float, int, int, float, Indices]] = []  # (-spread, serial, depth, cohesion)
    serial = 0

    def push(rows: Indices, depth: int) -> None:
        nonlocal serial
        cohesion = float((x[rows] @ _unit(x[rows].sum(0))).mean())
        heapq.heappush(queue, (-len(rows) * (1 - cohesion), serial, depth, cohesion, rows))
        serial += 1

    push(np.arange(len(x)), 0)
    tried = kept = 0
    stopped: str | None = None
    while queue:
        if len(found) + len(queue) >= max_leaves:
            stopped = "max_leaves"
            break
        if deadline is not None and time.monotonic() > deadline:
            stopped = "deadline"
            break
        _, node, depth, cohesion, rows = heapq.heappop(queue)
        tried += 1
        why, halves = bisect(x, rows, depth, cohesion, words, feeds, min_size, SEED + node)
        if halves is None:
            found.append((node, rows, why))
        else:
            kept += 1
            for half in halves:
                push(half, depth + 1)
        if progress and tried % 100 == 0:
            progress(f"{tried} clusters considered, {kept} split, {len(found) + len(queue)} now")
    found += [(node, rows, "limit") for _, node, _, _, rows in queue]
    found.sort(key=lambda f: f[0])
    return Tree([f[1] for f in found], [f[2] for f in found], stopped, tried, kept)


def bisect(
    x: Matrix,
    rows: Indices,
    depth: int,
    cohesion: float,
    words: Sequence[frozenset[str]],
    feeds: Sequence[set[str]],
    min_size: int,
    seed: int,
) -> tuple[str, tuple[Indices, Indices] | None]:
    """The two halves of a cluster, or why it is not split: small, depth, tight, one_feed,
    uneven (a half under min_size), one_hump (the dip test), same_words."""
    if len(rows) < 2 * min_size:
        return "small", None
    if depth >= MAX_DEPTH:
        return "depth", None
    if cohesion >= TIGHT:
        return "tight", None
    rng = np.random.default_rng(seed)
    fit = _sample(rows, FIT_SAMPLE, rng)
    if _feed_share(fit, feeds) > MAX_FEED_SHARE:
        return "one_feed", None
    centres = kmeans(x[fit], 2, seed)
    side = assign(x[rows], centres)
    halves = (rows[side == 0], rows[side == 1])
    if min(len(h) for h in halves) < min_size:
        return "uneven", None
    projected = x[_sample(rows, DIP_SAMPLE, rng)] @ (centres[0] - centres[1])
    if dip.p_value(projected) >= MAX_P:
        return "one_hump", None
    fit_side = assign(x[fit], centres)
    tops = _tops((fit[fit_side == 0], fit[fit_side == 1]), words)
    shared = len(set(tops[0]) & set(tops[1]))  # no words at all: nothing tells them apart
    if not all(tops) or shared >= MAX_SHARED_WORDS * min(len(t) for t in tops):
        return "same_words", None
    return "", halves


def words_of(text: str) -> frozenset[str]:
    return frozenset(w for w in _WORD.findall(text.lower()) if w not in _STOP)


def _tops(
    halves: tuple[Indices, Indices], words: Sequence[frozenset[str]]
) -> tuple[list[str], list[str]]:
    """The TOP_WORDS words most typical of each half within their parent cluster: how many of
    the half's rows use the word, times log(parent rows / parent rows using it). A word that more
    than half of each half uses names the parent, not a half: it is left out."""
    counts = [Counter(w for i in h for w in words[i]) for h in halves]
    parent = counts[0] + counts[1]
    size = len(halves[0]) + len(halves[1])
    common = {
        w for w in parent if all(c[w] * 2 > len(h) for c, h in zip(counts, halves, strict=True))
    }

    def top(c: Counter[str]) -> list[str]:
        ranked = sorted(
            (kv for kv in c.items() if kv[0] not in common),
            key=lambda kv: (-kv[1] * math.log(size / parent[kv[0]]), kv[0]),
        )
        return [w for w, _ in ranked[:TOP_WORDS]]

    return top(counts[0]), top(counts[1])


def _feed_share(rows: Indices, feeds: Sequence[set[str]]) -> float:
    """The largest share of these rows that come from one feed."""
    counts = Counter(f for i in rows for f in feeds[i])
    return max(counts.values(), default=0) / max(len(rows), 1)


def _sample(rows: Indices, limit: int, rng: np.random.Generator) -> Indices:
    return rows if len(rows) <= limit else np.sort(rng.choice(rows, limit, replace=False))


def _unit(v: npt.NDArray[np.float32]) -> npt.NDArray[np.float32]:
    norm = np.linalg.norm(v)
    return v / norm if norm > 0 else v


def top_words(texts: Sequence[str], labels: Labels, k: int) -> list[list[str]]:
    """The words most typical of each cluster: how many of its sentences use the word, times
    log(k / clusters using it)."""
    counts: list[Counter[str]] = [Counter() for _ in range(k)]
    for text, label in zip(texts, labels, strict=True):
        counts[label].update(words_of(text))
    spread = Counter(w for c in counts for w in c)
    return [
        [
            w
            for w, _ in sorted(
                c.items(), key=lambda kv: (-kv[1] * np.log(k / spread[kv[0]]), kv[0])
            )
        ][:TOP_WORDS]
        for c in counts
    ]


def build(
    sentences: Sentences,
    embed: Embed,
    model: Path,
    tokenizer: Path,
    directory: Path = CLUSTERS_DIR,
    posts_commit: str | None = None,
    *,
    min_size: int = MIN_SIZE,
    max_leaves: int = MAX_LEAVES,
    deadline_minutes: float = DEADLINE_MINUTES,
    sample: int = SAMPLE,
    progress: Callable[[str], None] | None = None,
) -> int:
    """Embed a seeded sample of `sample` sentences, cluster them and write posts.npy,
    posts.json and posts.md to `directory`. Returns the number of clusters. The deadline counts
    from the start, embedding included."""
    deadline = time.monotonic() + deadline_minutes * 60
    every = sorted(sentences.feeds)
    picked = np.random.default_rng(SEED).permutation(len(every))[:sample]
    texts = [every[i] for i in sorted(picked)]
    if len(texts) < 2 * min_size:
        raise ClustersError(f"{len(texts)} sentences: too few to cluster (at least {2 * min_size})")
    if progress:
        progress(f"embedding {len(texts)} of {len(every)} sentences")
    x = embed_all(texts, embed)
    xc = centred(x)
    if progress:
        progress("embedded; splitting")
    tree = grow(
        xc,
        [words_of(t) for t in texts],
        [sentences.feeds[t] for t in texts],
        min_size=min_size,
        max_leaves=max_leaves,
        deadline=deadline,
        progress=progress,
    )
    leaf_centres = np.stack([_unit(xc[rows].sum(0)) for rows in tree.leaves])
    labels = assign(xc, refine(xc, leaf_centres, REFINE_ITERATIONS))
    kept = np.unique(labels)  # a leaf the refinement emptied is dropped
    labels = np.searchsorted(kept, labels)
    why = [tree.why[j] for j in kept]
    k = len(kept)
    sums = np.zeros((k, x.shape[1]), dtype=np.float32)
    np.add.at(sums, labels, xc)
    inner = sums / np.linalg.norm(sums, axis=1)[:, None]  # centred, for the examples
    np.add.at(raw := np.zeros_like(sums), labels, x)
    centres = raw / np.linalg.norm(raw, axis=1)[:, None]  # in MiniLM's own space, for others
    similarity = (xc * inner[labels]).sum(1)
    words = top_words(texts, labels, k)
    clusters = []
    for j in range(k):
        members = np.flatnonzero(labels == j)
        feeds = set().union(*(sentences.feeds[texts[i]] for i in members))
        best = members[np.argsort(-similarity[members], kind="stable")][:EXAMPLES]
        clusters.append(
            {
                "sentences": len(members),
                "feeds": len(feeds),
                "rejected_feeds": len(feeds & sentences.rejected),
                "top_words": words[j],
                "not_split": why[j],
                "examples": [texts[i] for i in best],
            }
        )
    directory.mkdir(parents=True, exist_ok=True)
    np.save(directory / f"{NAME}.npy", centres.astype(np.float16))
    meta = {
        "rows": k,
        "dim": int(centres.shape[1]),
        "dtype": "float16",
        "model": MODEL_NAME,
        "model_sha256": sha256(model),
        "tokenizer_sha256": sha256(tokenizer),
        "seed": SEED,
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "posts_commit": posts_commit,
        "sentences": len(texts),
        "sentences_in_all": len(every),
        "files": sentences.files,
        "files_with_posts": sentences.files_with_posts,
        "listed_feeds": len(sentences.listed),
        "rejected_feeds": len(sentences.rejected),
        "method": "split in two (spherical k-means, dip test), then k-means over the leaves",
        "settings": {
            "min_size": min_size,
            "tight": TIGHT,
            "max_feed_share": MAX_FEED_SHARE,
            "max_p": MAX_P,
            "max_shared_words": MAX_SHARED_WORDS,
            "max_leaves": max_leaves,
            "max_depth": MAX_DEPTH,
            "deadline_minutes": deadline_minutes,
            "sample": sample,
            "fit_sample": FIT_SAMPLE,
            "dip_sample": DIP_SAMPLE,
            "refine_iterations": REFINE_ITERATIONS,
        },
        "stopped": tree.stopped,
        "considered": tree.tried,
        "splits": tree.kept,
        "not_split": dict(sorted(Counter(why).items())),
        "clusters": [{key: c[key] for key in c if key != "examples"} for c in clusters],
    }
    (directory / f"{NAME}.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    (directory / f"{NAME}.md").write_text(render(meta, clusters), encoding="utf-8")
    return k


_STOPPED = {
    "max_leaves": "stopped at the most clusters allowed",
    "deadline": "stopped at the deadline",
}


def render(meta: dict[str, object], clusters: list[dict[str, object]]) -> str:
    not_split = meta["not_split"]
    assert isinstance(not_split, dict)
    lines = [
        f"# {meta['rows']} clusters of {meta['sentences']} sentences",
        "",
        f"From the recent posts of {meta['listed_feeds']} listed feeds (posts files with posts:"
        f" {meta['files_with_posts']} of {meta['files']}) and {meta['rejected_feeds']}"
        f" rejected proposals. Built {meta['built_at']}. Largest first; examples are the"
        " sentences closest to the centre. Untrusted text.",
        "",
        f"{meta['splits']} splits kept of {meta['considered']} clusters considered;"
        f" {_STOPPED.get(str(meta['stopped']), 'stopped when no cluster passed')}."
        f" Not split further: {', '.join(f'{v} {k}' for k, v in not_split.items())}.",
        "",
    ]
    order = sorted(range(len(clusters)), key=lambda j: (-int(str(clusters[j]["sentences"])), j))
    for j in order:
        c = clusters[j]
        words = c["top_words"]
        examples = c["examples"]
        assert isinstance(words, list) and isinstance(examples, list)
        lines += [
            f"## Cluster {j}",
            "",
            f"{c['sentences']} sentences, {c['feeds']} feeds, {c['rejected_feeds']} of them"
            f" rejected. Not split: {c['not_split']}."
            f" Top words: {', '.join(_code(w) for w in words)}",
            "",
            *(f"- {_code(e)}" for e in examples),
            "",
        ]
    return "\n".join(lines)


def _code(text: str) -> str:
    """Untrusted text as one inline code span: printable, one line, no backticks."""
    one_line = " ".join(text.split())  # newlines and tabs become spaces first
    clean = "".join(c for c in one_line if c.isprintable()).replace("`", "'")
    return f"`{clean[:200]}`"
