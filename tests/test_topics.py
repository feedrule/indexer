"""Post and feed topics from the clusters (indexer.text.topics), with a fake embedder and
synthetic cluster folders: no MiniLM, no network."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
import yaml

from indexer.text.chunking import Post
from indexer.text.clusters import Clusters, ClustersError, read_clusters
from indexer.text.embedding import Vectors
from indexer.text.topics import (
    CONTEXT,
    TOP,
    TopicModel,
    feed_topics,
)

AXES = ("rust", "python", "food", "music", "cars", "film", "art", "thanks")


def fake_embed(texts: Sequence[str]) -> Vectors:
    """Each text points along the axes of the words it contains; a text with none points along
    a ninth axis no cluster is near."""
    rows = []
    for text in texts:
        words = text.lower().replace(".", " ").split()
        v = np.array([1.0 if axis in words else 0.0 for axis in AXES] + [0.0], dtype=np.float32)
        if not v.any():
            v[-1] = 1.0
        rows.append(v / np.linalg.norm(v))
    return np.array(rows, dtype=np.float32)


def make_clusters(*clusters: tuple[str, str, float]) -> Clusters:
    """Clusters (axis, label, match): each centre is its axis."""
    centres = fake_embed([axis for axis, _, _ in clusters])
    return Clusters(
        [f"20261214-174050-{i:04d}" for i in range(1, len(clusters) + 1)],
        centres,
        np.array([m for _, _, m in clusters], dtype=np.float32),
        [label for _, label, _ in clusters],
    )


def posts(texts: Sequence[str]) -> list[Post]:
    """Each text as a post: its title up to the first ". ", then its description."""
    return [Post(title, rest) for title, _, rest in (text.partition(". ") for text in texts)]


def model(clusters: Clusters) -> TopicModel:
    return TopicModel(clusters, fake_embed)


CLUSTERS = make_clusters(
    ("rust", "rust", 0.5),
    ("python", "python", 0.5),
    ("food", "cooking", 0.5),
    ("music", "music", 0.5),
    ("cars", "cars", 0.5),
    ("film", "movies", 0.5),
    ("art", "art", 0.5),
    ("thanks", "filler-thanks", 0.5),
)


def test_each_post_gets_its_labels_most_sentences_first() -> None:
    texts = ["Rust tips. Rust is fast here. Python is slow here.", "Food post. Food again here."]
    assert model(CLUSTERS).post_topics(posts(texts)) == [["rust", "python"], ["cooking"]]


def test_one_sentence_is_enough() -> None:
    assert model(CLUSTERS).post_topics(posts(["Rust post."])) == [["rust"]]


def test_the_feed_puts_its_posts_topics_together_each_once() -> None:
    texts = ["Rust tips. Python is slow here.", "Food post.", "Rust news. Music for us here."]
    assert feed_topics(model(CLUSTERS).post_topics(posts(texts))) == [
        "rust",
        "python",
        "cooking",
        "music",
    ]


def test_ties_keep_the_order_of_first_appearance() -> None:
    assert model(CLUSTERS).post_topics(posts(["Python one. Rust one here."])) == [
        ["python", "rust"]
    ]


def test_a_label_counts_only_if_the_whole_post_is_near_it() -> None:
    # 5 "rust-food" clusters point at the whole post (rust and food), nearer it than "rust" is
    mixed = fake_embed(["rust food"])[0]
    clusters = Clusters(
        [f"20261214-174050-{i:04d}" for i in range(1, 7)],
        np.vstack([fake_embed(["rust"])[0]] + [mixed] * CONTEXT),
        np.full(6, 0.5, dtype=np.float32),
        ["rust"] + ["rust-food"] * CONTEXT,
    )
    text = "Rust here. Food is good. Food is great."
    # "Rust here." is nearest "rust" (1.0), but "rust" is not among the post's CONTEXT nearest
    assert model(clusters).post_topics(posts([text])) == [["rust-food"]]
    assert model(make_clusters(("rust", "rust", 0.5))).post_topics(posts([text])) == [["rust"]]


def test_a_repeated_sentence_counts_in_each_post() -> None:
    texts = ["Food post here.", "Rust post. Food post here."]
    assert model(CLUSTERS).post_topics(posts(texts)) == [["cooking"], ["rust", "cooking"]]


def test_fillers_are_never_topics() -> None:
    texts = ["Thanks all. Thanks for reading this.", "Thanks again. Many thanks to you."]
    assert feed_topics(model(CLUSTERS).post_topics(posts(texts))) == []


def test_a_sentence_below_its_cluster_match_gets_no_label() -> None:
    strict = make_clusters(("rust", "rust", 0.9), ("python", "python", 0.5))
    # 1.0 from rust's centre
    assert model(strict).post_topics(posts(["Rust only."])) == [["rust"]]
    # 0.71 from both, rust's first: only the nearest counts, and it is < 0.9
    assert model(strict).post_topics(posts(["Rust and python."])) == [[]]


def test_at_most_top_topics_per_post() -> None:
    text = ". ".join(f"{axis} is here" for axis in AXES[:7])
    assert len(model(CLUSTERS).post_topics(posts([text]))[0]) == TOP == 3


def test_no_text_no_topics() -> None:
    assert feed_topics(model(CLUSTERS).post_topics(posts([]))) == []
    assert model(CLUSTERS).post_topics(posts(["", "  "])) == [[], []]


def test_sentence_labels_show_what_votes() -> None:
    post = Post("Rust post", "Nothing known here. Rust again today.")
    assert model(CLUSTERS).sentence_labels(post) == [
        ("Rust post.", "rust"),
        ("Nothing known here.", ""),
        ("Rust again today.", "rust"),
    ]
    assert model(CLUSTERS).sentence_labels(Post()) == []


def write_clusters(directory: Path, clusters: Sequence[tuple[str, str, float]]) -> None:
    for i, (axis, label, match) in enumerate(clusters, 1):
        folder = directory / f"20261214-174050-{i:04d}-{label}"
        folder.mkdir(parents=True)
        np.save(folder / "centre.npy", fake_embed([axis])[0].astype(np.float16))
        cluster = {"id": folder.name[:20], "label": label, "match": {"similarity": match}}
        (folder / "cluster.yaml").write_text(yaml.safe_dump(cluster), encoding="utf-8")


def test_the_model_reads_the_clusters_on_the_fly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters(tmp_path / "clusters", [("rust", "rust", 0.5), ("thanks", "filler-thanks", 0.5)])
    found = read_clusters(tmp_path / "clusters")
    assert found.labels == ["rust", "filler-thanks"]
    monkeypatch.setattr("indexer.text.topics.load_embedder", lambda model, tokenizer: fake_embed)
    loaded = TopicModel.load(tmp_path / "clusters", tmp_path / "m", tmp_path / "t")
    texts = ["Rust one. Thanks for reading.", "Rust two here."]
    assert loaded.post_topics(posts(texts)) == [["rust"], ["rust"]]
    with pytest.raises(ClustersError):
        TopicModel.load(tmp_path / "missing", tmp_path / "m", tmp_path / "t")
