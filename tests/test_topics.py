"""Our part of the topics (indexer.text.topics); the rest is tested in feedrule-topic."""

from pathlib import Path

import pytest
from feedrule_topic import ClustersError

from indexer.text.topics import feed_topics, load_topic_model


def test_the_feed_puts_its_posts_topics_together_each_once() -> None:
    assert feed_topics([["rust", "python"], [], ["cooking", "rust"]]) == [
        "rust",
        "python",
        "cooking",
    ]
    assert feed_topics([]) == []


def test_no_clusters_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ClustersError, match=r"clusters\.tsv"):
        load_topic_model()
