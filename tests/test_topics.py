"""Post and feed topics from the kept clusters (indexer.text.topics), with a fake embedder and
synthetic cluster folders: no MiniLM, no network."""

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
import yaml

from indexer.text.clusters import ClustersError, Known, read_known
from indexer.text.embeddings import Vectors
from indexer.text.topics import (
    CONTEXT,
    TOP,
    TopicModel,
    assess,
    feed_topics,
    nearest_labels,
    post_topics,
    sentences,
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


def test_each_post_gets_its_labels_most_sentences_first() -> None:
    texts = ["Rust tips. Rust is fast here. Python is slow here.", "Food post. Food again here."]
    assert post_topics(texts, fake_embed, KEPT) == [["rust", "python"], ["cooking"]]


def test_one_sentence_is_enough() -> None:
    assert post_topics(["Rust post."], fake_embed, KEPT) == [["rust"]]


def test_the_feed_puts_its_posts_topics_together_each_once() -> None:
    texts = ["Rust tips. Python is slow here.", "Food post.", "Rust news. Music for us here."]
    assert feed_topics(texts, fake_embed, KEPT) == ["rust", "python", "cooking", "music"]


def test_ties_keep_the_order_of_first_appearance() -> None:
    assert post_topics(["Python one. Rust one here."], fake_embed, KEPT) == [["python", "rust"]]


def test_a_label_counts_only_if_the_whole_post_is_near_it() -> None:
    # 5 "rust-food" clusters point at the whole post (rust and food), nearer it than "rust" is
    mixed = fake_embed(["rust food"])[0]
    clusters = Known(
        [f"20261214-174050-{i:04d}" for i in range(1, 7)],
        np.vstack([fake_embed(["rust"])[0]] + [mixed] * CONTEXT),
        np.full(6, 0.5, dtype=np.float32),
        ["rust"] + ["rust-food"] * CONTEXT,
    )
    text = "Rust here. Food is good. Food is great."
    # "Rust here." is nearest "rust" (1.0), but "rust" is not among the post's CONTEXT nearest
    assert post_topics([text], fake_embed, clusters) == [["rust-food"]]
    assert post_topics([text], fake_embed, kept(("rust", "rust", 0.5))) == [["rust"]]


def test_a_repeated_sentence_counts_in_each_post() -> None:
    texts = ["Food post here.", "Rust post. Food post here."]
    assert post_topics(texts, fake_embed, KEPT) == [["cooking"], ["rust", "cooking"]]


def test_fillers_are_never_topics() -> None:
    texts = ["Thanks all. Thanks for reading this.", "Thanks again. Many thanks to you."]
    assert feed_topics(texts, fake_embed, KEPT) == []


def test_a_sentence_below_its_cluster_match_gets_no_label() -> None:
    strict = kept(("rust", "rust", 0.9), ("python", "python", 0.5))
    assert feed_topics(["Rust only."], fake_embed, strict) == ["rust"]  # 1.0 from rust's centre
    # 0.71 from both, rust's first: only the nearest counts, and it is < 0.9
    assert feed_topics(["Rust and python."], fake_embed, strict) == []


def test_at_most_top_topics_per_post() -> None:
    text = ". ".join(f"{axis} is here" for axis in AXES[:7])
    assert len(post_topics([text], fake_embed, KEPT)[0]) == TOP == 3


def test_no_text_no_topics() -> None:
    assert feed_topics([], fake_embed, KEPT) == []
    assert post_topics(["", "  "], fake_embed, KEPT) == [[], []]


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
    texts = ["Rust one. Thanks for reading.", "Rust two here."]
    assert model.topics(texts) == ["rust"] and model.post_topics(texts) == [["rust"], ["rust"]]
    with pytest.raises(ClustersError):
        TopicModel.load(tmp_path / "missing", tmp_path / "m", tmp_path / "t")


def test_penalties_count_distinct_sentences_in_marked_clusters() -> None:
    marked = kept(("rust", "rust", 0.5), ("food", "cooking", 0.5), ("thanks", "filler-thanks", 0.9))
    marked.penalty = frozenset({marked.ids[1], marked.ids[2]})  # cooking and filler-thanks
    texts = ["Food post here. Thanks to you all.", "Food post here. Rust and food.", "Rust only."]
    found = assess(texts, fake_embed, marked)
    # "Food post here." twice counts once; "Thanks to you all." (a filler) counts; "Rust and food."
    # is nearest rust (first of the ties), not a marked cluster
    assert found.penalties == 2
    assert found.post_topics == post_topics(texts, fake_embed, marked)  # topics unchanged
    strict = kept(("food", "cooking", 0.99))
    strict.penalty = frozenset(strict.ids)
    assert assess(["Food and rust."], fake_embed, strict).penalties == 0  # below its match
    assert assess([], fake_embed, marked).penalties == 0


def test_read_known_reads_the_penalty_action(tmp_path: Path) -> None:
    write_clusters(tmp_path / "kept", [("rust", "rust", 0.5), ("food", "selling", 0.5)])
    (selling,) = (tmp_path / "kept").glob("*-selling/cluster.yaml")
    cluster = yaml.safe_load(selling.read_text())
    selling.write_text(yaml.safe_dump({**cluster, "action": {"name": "penalty"}}))
    found = read_known(tmp_path / "kept")
    assert found.penalty == {found.ids[1]}
