"""The topics of a feed's posts: the labels of the kept sentence clusters their sentences fall in.
Plain text only: no RSS parsing, no language detection, no database.

    model = TopicModel.load()  # the kept clusters (a checkout of the clusters branch), MiniLM
    model.topics(["Async Rust without the pain. Futures are...", ...])  # -> ["rust", ...]

The caller passes the English posts' texts: each one's title, then its description (the checker
passes the feed's recent posts, the text the posts branch publishes, so topics can be checked
against it). Topics are assigned per post, and a feed's topics are its posts' topics put
together, in order, each once: no further rule (at most TOP per post, so 9 for the 3 recent
posts).

A post's text is split into sentences (`sentences`: the title always, then the sentences of at
least `clusters.MIN_WORDS` words). Each sentence is embedded with MiniLM and takes the label of
its nearest kept cluster if its similarity reaches that cluster's match similarity (cluster.yaml,
edited by hand on the `clusters` branch). Filler clusters ("filler-..." labels) take asides and
boilerplate and never become topics. The whole post is embedded too, and a sentence's label
counts only if one of that label's clusters is among the CONTEXT clusters nearest the whole post:
the post's context rules out a word's other senses (Jazzband is not jazz). A post's topics are
those labels, most sentences first, at most TOP. The feed's own title and subtitle are not used,
nor the authors' tags. Agreed 2026-12-15 on 80 random English feeds (237 posts): about 88% of
the topics right, 82% of the posts and every feed with a topic; the former feed rule (a label in
2 of the 3 posts) gave about 90% right but topics to 39% of the feeds.

`TopicModel.assess` also counts a feed's penalties for proposals: its distinct sentences whose
nearest kept cluster is marked `action: {name: penalty}` and within that cluster's match
similarity (no context rule, filler clusters included). Recorded only, to be measured against
reviewed proposals; nothing uses it yet.

The centres only make sense for the MiniLM that built them: changing the model means
clustering again (see the Dockerfile).
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from indexer.text.clusters import MIN_WORDS, SENTENCE_END, Known, embed_all, read_known
from indexer.text.embeddings import Embed, load_embedder, model_paths

KEPT_DIR = Path("kept")  # the clusters branch's data/clusters/, as the check service mounts it
FILLER = "filler-"  # a label starting with this is never a topic
TOP = 3  # topics per post, at most
CONTEXT = 5  # a label counts if one of its clusters is among this many nearest the whole post


def sentences(text: str) -> list[str]:
    """A post's text as sentences: the first (its title) whatever its length, then those of at
    least MIN_WORDS words, whitespace collapsed."""
    parts = [p for p in SENTENCE_END.split(" ".join(text.split())) if p]
    return parts[:1] + [p for p in parts[1:] if len(p.split()) >= MIN_WORDS]


@dataclass(frozen=True, slots=True)
class Assessment:
    """Each post's topics (as `post_topics`), and the feed's penalty sentences."""

    post_topics: list[list[str]]
    penalties: int


def assess(texts: Sequence[str], embed: Embed, kept: Known) -> Assessment:
    """Each post's topics (one text per post) and the feed's penalties. All the sentences and
    posts are embedded in one call."""
    split = [sentences(text) for text in texts]
    whole = [" ".join(text.split()) for text in texts]
    flat = [s for parts in split for s in parts]
    if not flat:
        return Assessment([[] for _ in texts], 0)
    similarity = embed_all(flat + whole, embed) @ kept.centres.T
    sentence_rows, post_rows = similarity[: len(flat)], similarity[len(flat) :]
    out: list[list[str]] = []
    penalized: set[str] = set()
    start = 0
    for parts, post in zip(split, post_rows, strict=True):
        context = {kept.labels[j] for j in np.argsort(-post, kind="stable")[:CONTEXT]}
        counts: Counter[str] = Counter()  # in order of first appearance, for ties
        for sentence, row in zip(parts, sentence_rows[start : start + len(parts)], strict=True):
            j = int(np.argmax(row))
            if row[j] < kept.match[j]:
                continue
            if kept.ids[j] in kept.penalty:
                penalized.add(sentence)
            label = kept.labels[j]
            if not label.startswith(FILLER) and label in context:
                counts[label] += 1
        start += len(parts)
        out.append(sorted(counts, key=lambda label: -counts[label])[:TOP])  # stable for ties
    return Assessment(out, len(penalized))


def post_topics(texts: Sequence[str], embed: Embed, kept: Known) -> list[list[str]]:
    """Each post's topics (one text per post), most sentences first, at most TOP each."""
    return assess(texts, embed, kept).post_topics


def feed_topics(texts: Sequence[str], embed: Embed, kept: Known) -> list[str]:
    """The feed's topics: its posts' topics in order, each once."""
    return list(dict.fromkeys(t for topics in post_topics(texts, embed, kept) for t in topics))


class TopicModel:
    """MiniLM and the kept clusters, loaded once; `topics` is safe to call from several
    threads."""

    def __init__(self, kept: Known, embed: Embed) -> None:
        self.kept = kept
        self.embed = embed

    @classmethod
    def load(
        cls,
        directory: Path = KEPT_DIR,
        model: Path | None = None,
        tokenizer: Path | None = None,
    ) -> "TopicModel":
        """The kept clusters in `directory` (read on the fly: centres, match similarities and
        labels; ClustersError if there are none); MiniLM from `model` and `tokenizer`, else
        $INDEXER_MINILM_MODEL and $INDEXER_MINILM_TOKENIZER, else the image's defaults."""
        kept = read_known(directory)
        model, tokenizer = model_paths(model, tokenizer)
        return cls(kept, load_embedder(model, tokenizer))

    def post_topics(self, texts: Sequence[str]) -> list[list[str]]:
        """Each English post's topics, from its text."""
        return post_topics(texts, self.embed, self.kept)

    def topics(self, texts: Sequence[str]) -> list[str]:
        """The feed's topics from its English posts' texts: each post's, in order, each once."""
        return feed_topics(texts, self.embed, self.kept)

    def assess(self, texts: Sequence[str]) -> tuple[list[str], int]:
        """The feed's topics (as `topics`) and its penalties, from one embedding pass."""
        found = assess(texts, self.embed, self.kept)
        return list(dict.fromkeys(t for ts in found.post_topics for t in ts)), found.penalties


def nearest_labels(texts: Sequence[str], embed: Embed, kept: Known) -> list[tuple[str, str]]:
    """Each distinct sentence of `texts` with the label it gets ("" if none matches): to see why
    a feed has its topics."""
    distinct = list(dict.fromkeys(s for text in texts for s in sentences(text)))
    if not distinct:
        return []
    similarity = embed_all(distinct, embed) @ kept.centres.T
    out = []
    for sentence, row in zip(distinct, similarity, strict=True):
        j = int(np.argmax(row))
        out.append((sentence, kept.labels[j] if row[j] >= kept.match[j] else ""))
    return out
