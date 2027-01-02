"""Chunks, their vectors, and the vote (indexer.text.chunking, embeddings, voting) with made-up
vectors: no MiniLM, no network."""

from collections.abc import Sequence

import numpy as np
import pytest

from indexer.text.chunking import chunk_post
from indexer.text.clusters import Clusters
from indexer.text.embeddings import Vectors, embed_groups
from indexer.text.voting import Role, vote

# One cluster per axis.
CLUSTERS = Clusters(
    ["1", "2", "3"],
    np.eye(3, dtype=np.float32),
    np.full(3, 0.9, dtype=np.float32),
    ["rust", "food", "filler-thanks"],
)
RUST, FOOD, THANKS = np.eye(3, dtype=np.float32)
FAR = np.array([0.8, 0.6, 0], dtype=np.float32)  # nearest rust, but under its 0.9
VOTES = {"post": Role(votes=1)}


def rows(*vectors: np.ndarray) -> Vectors:
    return np.array(vectors, dtype=np.float32).reshape(-1, 3)


def test_chunk_post_names_the_title_the_sentences_and_the_opening() -> None:
    assert chunk_post("It's here. Rust 2.0  is out. Yes.") == {
        "title": ["It's here."],
        "post": ["Rust 2.0 is out."],
        "opening": ["It's here. Rust 2.0 is out. Yes."],
    }
    assert chunk_post("  ") == {"title": [], "post": [], "opening": []}


def test_embed_groups_keeps_the_groups_of_each_post() -> None:
    def embed(texts: Sequence[str]) -> Vectors:
        return np.array([[len(t), 1] for t in texts], dtype=np.float32)

    posts = [{"a": ["four", "a"], "b": []}, {"b": ["threes"]}]
    first, second = embed_groups(posts, embed)
    assert first["a"].tolist() == [[4, 1], [1, 1]] and len(first["b"]) == 0
    assert second["b"].tolist() == [[6, 1]]
    assert [len(group) for group in embed_groups([{"a": []}], embed)[0].values()] == [0]


def test_without_a_context_role_every_matching_label_counts() -> None:
    post = {"post": rows(FOOD, RUST, RUST, THANKS, FAR)}
    assert vote(post, CLUSTERS, VOTES, 3) == ["rust", "food"]
    assert vote(post, CLUSTERS, VOTES, 1) == ["rust"]


def test_a_context_rules_labels_out_and_several_add_up() -> None:
    roles = VOTES | {"opening": Role(context=1), "ending": Role(context=1)}
    post = {"post": rows(FOOD, RUST), "opening": rows(RUST)}
    assert vote(post, CLUSTERS, roles, 3) == ["rust"]
    assert vote(post | {"ending": rows(FOOD)}, CLUSTERS, roles, 3) == ["food", "rust"]


def test_a_context_role_without_a_vector_gives_no_topics() -> None:
    roles = VOTES | {"opening": Role(context=1)}
    assert vote({"post": rows(RUST)}, CLUSTERS, roles, 3) == []
    assert vote({"post": rows(RUST), "opening": rows()}, CLUSTERS, roles, 3) == []


def test_votes_have_a_weight() -> None:
    roles = VOTES | {"title": Role(votes=3)}
    assert vote({"post": rows(FOOD, FOOD), "title": rows(RUST)}, CLUSTERS, roles, 3) == [
        "rust",
        "food",
    ]


def test_a_group_without_a_role_is_an_error() -> None:
    with pytest.raises(KeyError):
        vote({"psot": rows(RUST)}, CLUSTERS, VOTES, 3)
