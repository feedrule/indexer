"""The topics of a feed: the labels of the kept sentence clusters its posts' sentences fall in.
Plain text only: no RSS parsing, no language detection, no database.

    model = TopicModel.load()  # the kept clusters (a checkout of the clusters branch), MiniLM
    model.topics(["Async Rust without the pain. Futures are...", ...])  # -> ["rust"]

The caller passes the English posts' texts: each one's title, then its description (the checker
passes the feed's recent posts, the text the posts branch publishes, so topics can be checked
against it). Each text is split into sentences (`sentences`: the title always, then
the sentences of at least `clusters.MIN_WORDS` words), and each distinct sentence of the feed
counts once, so text repeated on every post (a byline, a sign-off) counts for one sentence. Each
sentence is embedded with MiniLM and takes the label of its nearest kept cluster if its
similarity reaches that cluster's match similarity (cluster.yaml, edited by hand on the
`clusters` branch). Filler clusters ("filler-..." labels) take asides and boilerplate and never
become topics. A feed's topics are the labels of at least MIN_SENTENCES sentences from at least
MIN_POSTS posts (a subject the feed returns to, not one post's), most sentences first, at most
TOP. The feed's own title and subtitle are not used, nor the authors' tags. Agreed 2026-12-15
after the first checked batch: with 2 sentences from any post and up to 5 topics, the last
topics were often one post's subject.

The centres only make sense for the MiniLM that built them: changing the model means
clustering again (see the Dockerfile).
"""

from collections import Counter
from collections.abc import Sequence
from pathlib import Path

import numpy as np

from indexer.text.clusters import MIN_WORDS, SENTENCE_END, Known, embed_all, read_known
from indexer.text.embeddings import Embed, load_embedder, model_paths

KEPT_DIR = Path("kept")  # the clusters branch's data/clusters/, as the check service mounts it
FILLER = "filler-"  # a label starting with this is never a topic
TOP = 3  # topics per feed, at most
MIN_SENTENCES = 2  # distinct sentences with the label, at least
MIN_POSTS = 2  # posts those sentences come from, at least


def sentences(text: str) -> list[str]:
    """A post's text as sentences: the first (its title) whatever its length, then those of at
    least MIN_WORDS words, whitespace collapsed."""
    parts = [p for p in SENTENCE_END.split(" ".join(text.split())) if p]
    return parts[:1] + [p for p in parts[1:] if len(p.split()) >= MIN_WORDS]


def feed_topics(texts: Sequence[str], embed: Embed, kept: Known) -> list[str]:
    """The topics of a feed from its posts' texts (one text per post), most sentences first; empty
    if no label reaches MIN_SENTENCES sentences from MIN_POSTS posts."""
    posts: dict[str, set[int]] = {}  # each distinct sentence -> the posts it is in
    for i, text in enumerate(texts):
        for sentence in sentences(text):
            posts.setdefault(sentence, set()).add(i)
    if not posts:
        return []
    distinct = list(posts)
    similarity = embed_all(distinct, embed) @ kept.centres.T
    nearest = similarity.argmax(axis=1)
    counts: Counter[str] = Counter()  # in order of first appearance, for ties
    seen_in: dict[str, set[int]] = {}
    for sentence, row, j in zip(distinct, similarity, nearest, strict=True):
        label = kept.labels[j]
        if row[j] >= kept.match[j] and not label.startswith(FILLER):
            counts[label] += 1
            seen_in.setdefault(label, set()).update(posts[sentence])
    ranked = sorted(counts, key=lambda label: -counts[label])  # stable: ties keep their order
    return [
        label
        for label in ranked
        if counts[label] >= MIN_SENTENCES and len(seen_in[label]) >= MIN_POSTS
    ][:TOP]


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

    def topics(self, texts: Sequence[str]) -> list[str]:
        """The feed's topics from its English posts' texts, most sentences first (at most TOP)."""
        return feed_topics(texts, self.embed, self.kept)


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
