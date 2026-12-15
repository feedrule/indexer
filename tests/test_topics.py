"""Feed topics from the kept clusters (indexer.text.topics), with a fake embedder and synthetic
cluster folders: no MiniLM, no network."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
import yaml

from indexer.text.clusters import ClustersError, Known, read_known
from indexer.text.embeddings import Vectors
from indexer.text.topics import TOP, TopicModel, feed_topics, nearest_labels, sentences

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


def kept(*clusters: tuple[str, str, float]) -> Known:
    """Clusters (axis, label, match): each centre is its axis."""
    centres = fake_embed([axis for axis, _, _ in clusters])
    return Known(
        [f"20261214-174050-{i:04d}" for i in range(1, len(clusters) + 1)],
        centres,
        np.array([m for _, _, m in clusters], dtype=np.float32),
        [label for _, label, _ in clusters],
    )


KEPT = kept(
    ("rust", "rust", 0.5),
    ("python", "python", 0.5),
    ("food", "cooking", 0.5),
    ("music", "music", 0.5),
    ("cars", "cars", 0.5),
    ("film", "movies", 0.5),
    ("art", "art", 0.5),
    ("thanks", "filler-thanks", 0.5),
)


def test_sentences_keep_the_title_and_the_longer_sentences() -> None:
    assert sentences("Rust!. Async Rust is fun. Yes it is. Ok.  Three  words  here.") == [
        "Rust!.",
        "Async Rust is fun.",
        "Yes it is.",
        "Three words here.",
    ]
    assert sentences("  ") == []


def test_the_labels_of_at_least_two_sentences_most_first() -> None:
    texts = [
        "Rust tips. Rust is fast here. Python is slow here.",
        "Rust news. Python again for us. Food at the end.",
    ]
    assert feed_topics(texts, fake_embed, KEPT) == ["rust", "python"]  # food: one sentence


def test_ties_keep_the_order_of_first_appearance() -> None:
    texts = ["Python one. Rust one here.", "Rust two. Python two here."]
    assert feed_topics(texts, fake_embed, KEPT) == ["python", "rust"]


def test_a_label_from_one_post_only_is_not_a_topic() -> None:
    texts = ["Rust one. Rust two here. Rust three here.", "Python post. Python again here."]
    assert feed_topics(texts, fake_embed, KEPT) == []  # each subject is one post's
    texts.append("Rust post. Food at the end.")
    assert feed_topics(texts, fake_embed, KEPT) == ["rust"]


def test_a_repeated_sentence_counts_once() -> None:
    texts = ["Food post. By the food team.", "Rust post. By the food team."]
    assert feed_topics(texts, fake_embed, KEPT) == ["cooking"]  # 2 distinct, not 3
    texts = ["A post. By the food team.", "Another post. By the food team."]
    assert feed_topics(texts, fake_embed, KEPT) == []  # the same sentence twice is one


def test_fillers_are_never_topics() -> None:
    texts = ["Thanks all. Thanks for reading this.", "Thanks again. Many thanks to you."]
    assert feed_topics(texts, fake_embed, KEPT) == []


def test_a_sentence_below_its_cluster_match_gets_no_label() -> None:
    strict = kept(("rust", "rust", 0.9), ("python", "python", 0.5))
    texts = ["Rust only.", "Rust only again."]  # 1.0 from rust's centre
    assert feed_topics(texts, fake_embed, strict) == ["rust"]
    texts = ["Rust and python.", "Rust and python too."]  # 0.71 from both, rust's first
    assert feed_topics(texts, fake_embed, strict) == []  # only the nearest counts: rust, < 0.9


def test_at_most_top_topics() -> None:
    texts = [t for axis in AXES[:7] for t in (f"{axis} one.", f"{axis} two here.")]
    assert len(feed_topics(texts, fake_embed, KEPT)) == TOP == 3


def test_no_text_no_topics() -> None:
    assert feed_topics([], fake_embed, KEPT) == []
    assert feed_topics(["", "  "], fake_embed, KEPT) == []


def test_nearest_labels_show_each_sentence() -> None:
    assert nearest_labels(["Rust post. Nothing known here.", "Rust post."], fake_embed, KEPT) == [
        ("Rust post.", "rust"),
        ("Nothing known here.", ""),
    ]


def write_clusters(directory: Path, clusters: Sequence[tuple[str, str, float]]) -> None:
    for i, (axis, label, match) in enumerate(clusters, 1):
        folder = directory / f"20261214-174050-{i:04d}-{label}"
        folder.mkdir(parents=True)
        np.save(folder / "centre.npy", fake_embed([axis])[0].astype(np.float16))
        cluster = {"id": folder.name[:20], "label": label, "match": {"similarity": match}}
        (folder / "cluster.yaml").write_text(yaml.safe_dump(cluster), encoding="utf-8")


def test_the_model_reads_the_kept_clusters_on_the_fly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_clusters(tmp_path / "kept", [("rust", "rust", 0.5), ("thanks", "filler-thanks", 0.5)])
    found = read_known(tmp_path / "kept")
    assert found.labels == ["rust", "filler-thanks"]
    monkeypatch.setattr("indexer.text.topics.load_embedder", lambda model, tokenizer: fake_embed)
    model = TopicModel.load(tmp_path / "kept", tmp_path / "m", tmp_path / "t")
    assert model.topics(["Rust one. Thanks for reading.", "Rust two here."]) == ["rust"]
    with pytest.raises(ClustersError):
        TopicModel.load(tmp_path / "missing", tmp_path / "m", tmp_path / "t")
