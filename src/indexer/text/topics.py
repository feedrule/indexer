"""The topics of a feed's posts: the labels of the sentence clusters their sentences fall in.
Plain text only: no RSS parsing, no language detection, no database.

    model = TopicModel.load()  # the clusters (a checkout of the clusters branch), MiniLM
    posts = model.post_topics([Post("Async Rust", "Futures are..."), ...])  # -> [["rust"], ...]
    feed_topics(posts)  # -> ["rust", ...]

The caller passes English posts, as plain text (the checker: the feed's recent posts). Three steps,
each in its own module: `chunking` cuts a post into named groups, `embedding` turns each piece into
a vector (with `minilm`), and `voting` picks the topics, by rules it explains. This module is our
recipe: which chunks, and what each group is for (ROLES). A feed's topics are its posts' put
together, with no further rule. The feed's own title and subtitle are not used, nor the authors'
tags.

Agreed 2026-12-15 on 80 random English feeds (237 posts): about 88% of the topics right, 82% of the
posts and every feed with a topic; the former feed rule (a label in 2 of the 3 posts) gave about 90%
right but topics to 39% of the feeds.

The centres only make sense for the MiniLM that built them: changing the model means
clustering again (see the Dockerfile).
"""

from collections.abc import Iterable, Sequence
from pathlib import Path

from indexer.text.chunking import Post, chunk_post
from indexer.text.clusters import Clusters, read_clusters
from indexer.text.embedding import Embed, embed_all, embed_groups
from indexer.text.minilm import load_embedder, model_paths
from indexer.text.voting import Role, matched_labels, vote

# The clusters branch's data/clusters/, as the check service mounts it.
CLUSTERS_DIR = Path("clusters")
TOP = 3  # topics per post, at most
CONTEXT = 5  # a label counts if one of its clusters is among this many nearest the whole post
ROLES = {  # of the groups of `chunk_post`
    "title": Role(votes=1),
    "post": Role(votes=1),
    "opening": Role(context=CONTEXT),
}


def feed_topics(posts: Iterable[Iterable[str]]) -> list[str]:
    """A feed's topics, from each of its posts' topics: in order, each once."""
    return list(dict.fromkeys(topic for topics in posts for topic in topics))


class TopicModel:
    """MiniLM and the clusters, loaded once; `post_topics` is safe to call from several
    threads."""

    def __init__(self, clusters: Clusters, embed: Embed) -> None:
        self.clusters = clusters
        self.embed = embed

    @classmethod
    def load(
        cls,
        directory: Path = CLUSTERS_DIR,
        model: Path | None = None,
        tokenizer: Path | None = None,
    ) -> "TopicModel":
        """The clusters in `directory` (read on the fly: centres, match similarities and
        labels; ClustersError if there are none); MiniLM from `model` and `tokenizer`, else
        $INDEXER_MINILM_MODEL and $INDEXER_MINILM_TOKENIZER, else the image's defaults."""
        clusters = read_clusters(directory)
        model, tokenizer = model_paths(model, tokenizer)
        return cls(clusters, load_embedder(model, tokenizer))

    def post_topics(self, posts: Sequence[Post]) -> list[list[str]]:
        """Each English post's topics, most sentences first, at most TOP."""
        chunks = embed_groups([chunk_post(post) for post in posts], self.embed)
        return [vote(groups, self.clusters, ROLES, TOP) for groups in chunks]

    def sentence_labels(self, post: Post) -> list[tuple[str, str]]:
        """Each text of `post` that votes, with the label it gets ("" if none matches): to see why
        the post has its topics."""
        texts = [t for name, group in chunk_post(post).items() if ROLES[name].votes for t in group]
        if not texts:
            return []
        labels = matched_labels(embed_all(texts, self.embed), self.clusters)
        return [(text, label or "") for text, label in zip(texts, labels, strict=True)]
