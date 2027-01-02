"""The topics of a feed's posts, by the library feedrule-topic (github.com/feedrule/topics) with its
functions for RSS: `feedrule_rss_chunking` and `feedrule_rss_voting`. Here are only where the
clusters and MiniLM are, and the rule that puts a feed's posts together.

    model = load_topic_model()
    posts = model.topics([{"title": "Async Rust", "description": "Futures are..."}, ...])
    feed_topics(posts)  # [["rust"], ...] -> ["rust", ...]

The caller passes English posts, as plain text (the checker: the feed's recent posts). The feed's
own title and subtitle are not used, nor the authors' tags.

Agreed 2026-12-15 on 80 random English feeds (237 posts): about 88% of the topics right, 82% of the
posts and every feed with a topic; the former feed rule (a label in 2 of the 3 posts) gave about 90%
right but topics to 39% of the feeds.

The centres only make sense for the MiniLM that built them: changing the model means
clustering again (see the Dockerfile).
"""

import os
from collections.abc import Iterable, Mapping
from pathlib import Path

from feedrule_topic import TopicModel, feedrule_rss_chunking, feedrule_rss_voting

# The clusters branch's data/clusters/, as the check service mounts it.
CLUSTERS_DIR = Path("clusters")

# A post's "title" and "description".
type Post = Mapping[str, str]


def load_topic_model() -> TopicModel[Post]:
    """ClustersError if the clusters can't be read. The Docker image has MiniLM's files."""
    return TopicModel.load(
        clusters=CLUSTERS_DIR,
        model=os.environ.get("INDEXER_MINILM_MODEL") or "/opt/minilm.onnx",
        tokenizer=os.environ.get("INDEXER_MINILM_TOKENIZER") or "/opt/minilm-tokenizer.json",
        chunking=feedrule_rss_chunking,
        voting=feedrule_rss_voting,
    )


def feed_topics(posts: Iterable[Iterable[str]]) -> list[str]:
    """A feed's topics, from each of its posts' topics: in order, each once."""
    return list(dict.fromkeys(topic for topics in posts for topic in topics))
