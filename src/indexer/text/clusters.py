"""Unsupervised clusters of the sentences of recent posts (titles and descriptions), from two
sources:

- the posts files (the posts branch's data/posts/<h:2>/<h>.json, written by `indexer export`),
  those with posts: the feeds listed now or before;
- the rejected feeds of the reviewed proposals (data/survivors/**/*.yaml,
  `accept: false`), except those rejected as unsafe or with an excluded keyword
  (`[commoncrawl] exclude_keywords`) in their text, so none of that reaches the examples.

A seeded sample of the distinct sentences (SAMPLE) is embedded with MiniLM, then spherical
k-means (seeded, so the same sentences and seed give the same clusters) groups them into K
clusters. The seed is the build's start unless given, so each run samples other sentences. With
the kept clusters (the `clusters` branch's, `read_known`), a cluster whose centre a kept one
would match, like a sentence (its match similarity, plus a margin), is not new and is left
out. Written to data/clusters/ (a clusters-<timestamp> branch holds them, see clusters.yml):

    posts.json   how they were built: model hashes, posts commit, sample, seed, K, kept
                 clusters, margin, date
    <id>-<slug>/ one folder per cluster; <id> is the build's UTC start and a counter, largest
                 cluster first (20261214-010643-0001), and <slug> only a hint of the label
      cluster.yaml  id, label (the top word closest to the centre at first; may be edited by
                    hand), match (the similarity from which a sentence gets the label: the
                    members' p10 at first; may be edited by hand), counts, nearest
                    cluster (new or kept), the members' similarity percentiles, and
                    sample sentences between each two neighbouring percentiles
      centre.npy    the unit centre, 384 float16
    index.md     a link to each cluster.yaml and its number of sentences, largest first

Feeds are counted per cluster, not just sentences: a cluster whose sentences come from one or
two feeds says little about other feeds. Everything here is untrusted text: cluster.yaml holds it
in YAML strings (one printable line each, quoted by safe_dump where needed), and index.md shows
folder names only (a-z, 0-9 and dashes).
"""

import json
import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import yaml

from indexer.sources import SourceError, proposal_documents
from indexer.text.embeddings import BATCH, MODEL_NAME, Embed, sha256

CLUSTERS_DIR = Path("data/clusters")
NAME = "posts"  # posts.json
INDEX = "index.md"
K = 500
SEED = 0
ITERATIONS = 40
MIN_WORDS = 3  # shorter sentences ("Here they are.") carry no topic
MIN_SENTENCES_PER_CLUSTER = 10  # refuse to build K clusters from fewer than K x this sentences
SAMPLE = 100_000  # sentences embedded and clustered (seeded sample): a few minutes of MiniLM
PERCENTILES = (5, 10, 25, 50, 75, 90)  # of the members' similarity to the centre
SAMPLES_PER_BAND = 3  # sentences shown between each two neighbouring percentiles
NEAR_DUPLICATE = 0.95  # a sample this close to one already picked is skipped
SLUG_LENGTH = 40  # of the label in a cluster's folder name
LINE_LENGTH = 300  # characters kept of a sample sentence
TOP_WORDS = 10
_STOP_WORDS = (  # left out of a cluster's top words
    "a an the and or but of to in on for with at by from as is are was were be been it its this"
    " that these those i you he she we they my your our their me him her us them not no so if"
    " then than there here what which who whom how when where why all any can will would just"
    " about into out up down over more most some such only also very do does did have has had"
    " get got one two new don didn doesn isn wasn"
)
_STOP = frozenset(_STOP_WORDS.split())
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_ID = re.compile(r"\d{8}-\d{6}-\d+")
_WORD = re.compile(r"[a-z][a-z'+#-]{2,}")

Matrix = npt.NDArray[np.float32]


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
    return [s for s in SENTENCE_END.split(text) if len(s.split()) >= MIN_WORDS]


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


@dataclass
class Known:
    """The kept clusters: ids, unit centres, the similarity from which each matches a sentence,
    labels (as in cluster.yaml: "rust", "filler-dates"), and the ids of those whose cluster.yaml
    says `action: {name: penalty}` (promotional, SEO, press-release and organisation-news text:
    proposals count their sentences)."""

    ids: list[str]
    centres: Matrix
    match: npt.NDArray[np.float32]
    labels: list[str]
    penalty: frozenset[str] = frozenset()


def read_known(directory: Path) -> Known:
    """The kept clusters, from directory/<id>-<slug>/centre.npy and the match similarity and label
    of its cluster.yaml (the `clusters` branch's data/clusters/)."""
    ids, rows, match, labels = [], [], [], []
    penalty: set[str] = set()
    for path in sorted(directory.glob("*/centre.npy")):
        found = _ID.match(path.parent.name)
        if not found:
            raise ClustersError(f"{path.parent}: not a cluster folder (<id>-<slug>)")
        ids.append(found.group())
        rows.append(np.load(path, allow_pickle=False).astype(np.float32))
        try:
            text = (path.parent / "cluster.yaml").read_text(encoding="utf-8")
            cluster = yaml.load(text, Loader=yaml.CSafeLoader)  # safe_load, much faster
            match.append(float(cluster["match"]["similarity"]))
            labels.append(str(cluster["label"]))
            action = cluster.get("action")
            if isinstance(action, dict) and action.get("name") == "penalty":
                penalty.add(found.group())
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
            raise ClustersError(f"{path.parent}: no match similarity or label: {exc}") from exc
    if not rows:
        raise ClustersError(f"{directory}: no */centre.npy")
    centres = np.vstack(rows)
    return Known(
        ids,
        centres / np.linalg.norm(centres, axis=1, keepdims=True),
        np.array(match, dtype=np.float32),
        labels,
        frozenset(penalty),
    )


def embed_all(texts: Sequence[str], embed: Embed) -> Matrix:
    """The texts' vectors, in their order. They are embedded shortest first, so a batch pads
    its texts to about their own length (the vectors are the same, sooner)."""
    order = sorted(range(len(texts)), key=lambda i: (len(texts[i]), i))
    by_length = [texts[i] for i in order]
    vectors = np.vstack([embed(by_length[i : i + BATCH]) for i in range(0, len(texts), BATCH)])
    out = np.empty_like(vectors)
    out[order] = vectors
    return out


def kmeans(x: Matrix, k: int, seed: int = SEED, iterations: int = ITERATIONS) -> Matrix:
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
    for _ in range(iterations):
        nearest = assign(x, centres)
        sums = np.zeros_like(centres)
        np.add.at(sums, nearest, x)
        norms = np.linalg.norm(sums, axis=1)
        filled = norms > 0  # a centre that lost every sentence stays where it was
        centres[filled] = sums[filled] / norms[filled, None]
    return centres


def assign(x: Matrix, centres: Matrix) -> npt.NDArray[np.intp]:
    """Each row's nearest centre, in chunks so a large x doesn't need an n x k matrix at once."""
    out = np.empty(len(x), dtype=np.intp)
    for i in range(0, len(x), 20_000):
        out[i : i + 20_000] = (x[i : i + 20_000] @ centres.T).argmax(1)
    return out


def top_words(texts: Sequence[str], labels: npt.NDArray[np.intp], k: int) -> list[list[str]]:
    """The words most typical of each cluster: how many of its sentences use the word, times
    log(k / clusters using it)."""
    counts: list[Counter[str]] = [Counter() for _ in range(k)]
    for text, label in zip(texts, labels, strict=True):
        counts[label].update({w for w in _WORD.findall(text.lower()) if w not in _STOP})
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
    k: int = K,
    posts_commit: str | None = None,
    sample: int = SAMPLE,
    now: datetime | None = None,
    seed: int | None = None,
    known: Known | None = None,
    margin: float = 0.0,
) -> int:
    """Embed a seeded sample of `sample` sentences, cluster them and write posts.json, one folder
    per new cluster and index.md to `directory`: a cluster whose centre a `known` one would
    match (its similarity at least that cluster's match plus `margin`) is left out. The seed
    is the start time's digits unless given. Returns the number of sentences clustered."""
    started = now or datetime.now(UTC)
    seed = int(started.strftime("%Y%m%d%H%M%S")) if seed is None else seed
    if directory.is_dir() and any(p.is_dir() for p in directory.iterdir()):
        raise ClustersError(f"{directory} already holds clusters: write to an empty directory")
    every = sorted(sentences.feeds)
    picked = np.random.default_rng(seed).permutation(len(every))[:sample]
    texts = [every[i] for i in sorted(picked)]
    if len(texts) < k * MIN_SENTENCES_PER_CLUSTER:
        raise ClustersError(
            f"{len(texts)} sentences: too few for {k} clusters"
            f" (at least {k * MIN_SENTENCES_PER_CLUSTER})"
        )
    print(f"Embedding {len(texts)} sentences", flush=True)
    x = embed_all(texts, embed)
    print(f"Clustering them into {k} clusters", flush=True)
    centres = kmeans(x, k, seed)
    labels = assign(x, centres)
    similarity = (x * centres[labels]).sum(1)
    words = top_words(texts, labels, k)
    vocabulary = sorted({w for ws in words for w in ws})
    word_vectors = dict(zip(vocabulary, embed_all(vocabulary, embed), strict=True))
    known = known or Known(
        [], np.empty((0, centres.shape[1]), np.float32), np.empty(0, np.float32), []
    )
    known_ids, known_centres = known.ids, known.centres
    matched = (centres @ known_centres.T >= known.match + margin).any(1)
    new = [j for j in range(k) if not matched[j]]
    print(f"{len(new)} new clusters, {k - len(new)} matched by a kept one", flush=True)
    sizes = np.bincount(labels, minlength=k)
    order = sorted(new, key=lambda j: (-sizes[j], j))  # the counter: largest first
    stamp = started.strftime("%Y%m%d-%H%M%S")
    width = max(4, len(str(k)))
    ids = {j: f"{stamp}-{n:0{width}d}" for n, j in enumerate(order, 1)}
    others = np.vstack([centres[order], known_centres])  # the nearest: new or kept
    other_ids = [ids[j] for j in order] + known_ids
    between = centres[order] @ others.T
    np.fill_diagonal(between, -np.inf)
    clusters = []
    for n, j in enumerate(order):
        members = np.flatnonzero(labels == j)
        feeds = set().union(*(sentences.feeds[texts[i]] for i in members))
        scored = [(w, float(word_vectors[w] @ centres[j])) for w in words[j]]
        label = max(scored, key=lambda ws: ws[1], default=("", 0.0))[0]
        spread = _percentiles(similarity[members])
        nearest = int(np.argmax(between[n]))
        clusters.append(
            {
                "id": ids[j],
                "label": label,
                "match": {"similarity": spread["p10"]},
                "sentences": len(members),
                "feeds": len(feeds),
                "feeds_per_sentence": round(len(feeds) / max(1, len(members)), 3),
                "rejected_feeds": len(feeds & sentences.rejected),
                "nearest": {
                    "id": other_ids[nearest],
                    "similarity": round(float(between[n, nearest]), 3),
                },
                "similarity": spread,
                "samples": _samples(texts, x, members, similarity[members], spread, j),
            }
        )
    directory.mkdir(parents=True, exist_ok=True)
    for j, c in zip(order, clusters, strict=True):
        folder = directory / folder_name(str(c["id"]), str(c["label"]))
        folder.mkdir()
        (folder / "cluster.yaml").write_text(_dump(c), encoding="utf-8")
        np.save(folder / "centre.npy", centres[j].astype(np.float16))
    meta: dict[str, object] = {
        "clusters": len(order),
        "known": len(known_ids),
        "margin": margin if known_ids else None,
        "dim": int(centres.shape[1]),
        "dtype": "float16",
        "model": MODEL_NAME,
        "model_sha256": sha256(model),
        "tokenizer_sha256": sha256(tokenizer),
        "seed": seed,
        "built_at": started.isoformat(timespec="seconds"),
        "posts_commit": posts_commit,
        "sentences": len(texts),
        "sentences_in_all": len(every),
        "files": sentences.files,
        "files_with_posts": sentences.files_with_posts,
        "listed_feeds": len(sentences.listed),
        "rejected_feeds": len(sentences.rejected),
    }
    (directory / f"{NAME}.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    (directory / INDEX).write_text(render(meta, clusters), encoding="utf-8")
    return len(texts)


def _percentiles(similarity: npt.NDArray[np.float32]) -> dict[str, float]:
    """The members' similarity to the centre: min, the PERCENTILES and max, rounded."""
    values = np.percentile(similarity, [0, *PERCENTILES, 100])
    names = ["min", *(f"p{p}" for p in PERCENTILES), "max"]
    return {name: round(float(v), 3) for name, v in zip(names, values, strict=True)}


def _samples(
    texts: Sequence[str],
    x: Matrix,
    members: npt.NDArray[np.intp],
    similarity: npt.NDArray[np.float32],
    spread: dict[str, float],
    seed: int,
) -> dict[str, list[dict[str, object]]]:
    """Up to SAMPLES_PER_BAND members picked at random (seeded) between each two neighbouring
    percentiles, closest band first. A sentence within NEAR_DUPLICATE of one already picked
    is skipped, so a band shows different sentences."""
    rng = np.random.default_rng([SEED, seed])
    names, edges = list(spread), list(spread.values())
    picked: list[int] = []
    out: dict[str, list[dict[str, object]]] = {}
    for b in range(len(edges) - 2, -1, -1):  # p90-max first, min-p5 last
        low, high = edges[b], edges[b + 1]
        rounded = np.round(similarity, 3)
        inside = (rounded >= low) & ((rounded < high) | (b == len(edges) - 2))
        band: list[tuple[float, str]] = []
        for i in rng.permutation(np.flatnonzero(inside)):
            if len(band) == SAMPLES_PER_BAND:
                break
            row = members[i]
            if picked and float(np.max(x[picked] @ x[row])) > NEAR_DUPLICATE:
                continue
            picked.append(int(row))
            band.append((float(similarity[i]), texts[row]))
        out[f"{names[b]}-{names[b + 1]}"] = [
            {"similarity": round(s, 3), "text": _line(t)} for s, t in sorted(band, reverse=True)
        ]
    return out


def folder_name(cluster_id: str, label: str) -> str:
    """The cluster's folder: its id, then the label as a hint (a-z, 0-9 and dashes only, accents
    dropped, at most SLUG_LENGTH characters), or the id alone when nothing of the label is left.
    The id inside cluster.yaml is what counts; the name may go stale after a relabel."""
    folded = unicodedata.normalize("NFKD", label).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")[:SLUG_LENGTH].rstrip("-")
    return f"{cluster_id}-{slug}" if slug else cluster_id


class _Dumper(yaml.SafeDumper):
    """safe_dump's writer, with nested lists indented under their key and never an alias."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _dump(cluster: dict[str, object]) -> str:
    """cluster.yaml: block style, keys in order, text as is and one line per value. safe_dump
    quotes whatever YAML would otherwise read as something else."""
    return yaml.dump(
        cluster,
        Dumper=_Dumper,
        default_flow_style=False,
        sort_keys=False,
        allow_unicode=True,
        width=1_000_000,
    )


def render(meta: dict[str, object], clusters: list[dict[str, Any]]) -> str:
    """index.md: a link to each cluster's cluster.yaml and its number of sentences, in the order
    given (largest first)."""
    lines = [
        f"# {meta['clusters']} clusters of {meta['sentences']} sentences",
        "",
        f"From the recent posts of {meta['listed_feeds']} listed feeds (posts files with posts:"
        f" {meta['files_with_posts']} of {meta['files']}) and {meta['rejected_feeds']}"
        f" rejected proposals. Built {meta['built_at']}. Largest first.",
        "",
    ]
    for c in clusters:
        folder = folder_name(str(c["id"]), str(c["label"]))
        lines.append(f"- [{folder}]({folder}/cluster.yaml): {c['sentences']} sentences")
    return "\n".join(lines) + "\n"


def _line(text: str) -> str:
    """Untrusted text as one printable line of at most LINE_LENGTH characters."""
    one_line = " ".join(text.split())  # newlines and tabs become spaces first
    return "".join(c for c in one_line if c.isprintable())[:LINE_LENGTH]
