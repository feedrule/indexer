"""The topics of a feed's posts: the labels of the sentence clusters their sentences fall in.
Plain text only: no RSS parsing, no language detection, no database.

    model = TopicModel.load()  # the clusters (a checkout of the clusters branch), MiniLM
    model.topics(["Async Rust without the pain. Futures are...", ...])  # -> ["rust", ...]

The caller passes the English posts' texts: each one's title, then its description (the checker
passes the feed's recent posts, the text the posts branch publishes, so topics can be checked
against it). Topics are assigned per post, and a feed's topics are its posts' topics put
together, in order, each once: no further rule (at most TOP per post, so 9 for the 3 recent
posts).

It takes three steps, each in its own module: `chunking` cuts a post's text into named groups,
`embeddings` turns each piece into a vector, and `voting` picks the topics from the vectors and the
clusters. This module is our recipe: which chunks, and the role of each (ROLES).

Every sentence votes for the label of its nearest cluster if its similarity reaches that
cluster's match similarity (cluster.yaml, edited by hand on the `clusters` branch). Filler clusters
("filler-..." labels) take asides and boilerplate and never become topics. The whole post is
embedded too, and a sentence's label counts only if one of that label's clusters is among the
CONTEXT clusters nearest the whole post. A post's topics are those labels, most sentences first, at
most TOP. The feed's own title and subtitle are not used, nor the authors' tags. Agreed 2026-12-15
on 80 random English feeds (237 posts): about 88% of the topics right, 82% of the posts and every
feed with a topic; the former feed rule (a label in 2 of the 3 posts) gave about 90% right but
topics to 39% of the feeds.

The centres only make sense for the MiniLM that built them: changing the model means
clustering again (see the Dockerfile).
"""

from collections.abc import Sequence
from pathlib import Path

from indexer.text.chunking import chunk_post, sentences
from indexer.text.clusters import Clusters, read_clusters
from indexer.text.embeddings import Embed, embed_all, embed_groups, load_embedder, model_paths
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


def post_topics(texts: Sequence[str], embed: Embed, clusters: Clusters) -> list[list[str]]:
    """Each post's topics (one text per post), most sentences first, at most TOP each."""
    posts = embed_groups([chunk_post(text) for text in texts], embed)
    return [vote(groups, clusters, ROLES, TOP) for groups in posts]


def feed_topics(texts: Sequence[str], embed: Embed, clusters: Clusters) -> list[str]:
    """The feed's topics: its posts' topics in order, each once."""
    return list(dict.fromkeys(t for topics in post_topics(texts, embed, clusters) for t in topics))


class TopicModel:
    """MiniLM and the clusters, loaded once; `topics` is safe to call from several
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

    def post_topics(self, texts: Sequence[str]) -> list[list[str]]:
        """Each English post's topics, from its text."""
        return post_topics(texts, self.embed, self.clusters)

    def topics(self, texts: Sequence[str]) -> list[str]:
        """The feed's topics from its English posts' texts: each post's, in order, each once."""
        return feed_topics(texts, self.embed, self.clusters)


def nearest_labels(texts: Sequence[str], embed: Embed, clusters: Clusters) -> list[tuple[str, str]]:
    """Each distinct sentence of `texts` with the label it gets ("" if none matches): to see why
    a feed has its topics."""
    distinct = list(dict.fromkeys(s for text in texts for s in sentences(text)))
    if not distinct:
        return []
    labels = matched_labels(embed_all(distinct, embed), clusters)
    return [(text, label or "") for text, label in zip(distinct, labels, strict=True)]
