import numpy as np

from indexer.publish.layout import EDGE, NUDGE, _separate, lay_out
from indexer.publish.similar import similar_topics
from indexer.text.clusters import Clusters

GROUPS = 6
PER_GROUP = 10
DIMENSIONS = 40

Layout = dict[str, tuple[float, float, float]]


def make_clusters(centres: np.ndarray, labels: list[str]) -> Clusters:
    unit = (centres / np.linalg.norm(centres, axis=1, keepdims=True)).astype(np.float32)
    return Clusters(labels, unit, np.ones(len(labels), dtype=np.float32), labels)


def groups() -> tuple[np.ndarray, list[str]]:
    """Topics in groups of close meanings, far from each other."""
    random = np.random.default_rng(0)
    middles = np.repeat(np.eye(GROUPS, DIMENSIONS), PER_GROUP, axis=0)
    centres = middles + random.normal(0, 0.05, middles.shape)
    return centres, [f"g{i // PER_GROUP}-{i}" for i in range(len(centres))]


def similar(centres: np.ndarray, labels: list[str]) -> dict[str, list[str]]:
    """By meaning, and a link from each group to the next, as shared posts give."""
    found = similar_topics(labels, [], make_clusters(centres, labels))
    for first in range(0, len(labels) - PER_GROUP, PER_GROUP):
        found[f"g{first // PER_GROUP}-{first}"].append(labels_of(first + PER_GROUP))
    return found


def labels_of(i: int) -> str:
    return f"g{i // PER_GROUP}-{i}"


def points(layout: Layout, labels: list[str]) -> np.ndarray:
    return np.array([layout[label] for label in labels])


def test_similar_topics_are_close() -> None:
    centres, labels = groups()
    layout = lay_out(
        make_clusters(centres, labels), similar(centres, labels), dict.fromkeys(labels, 5)
    )
    at = points(layout, labels)
    distance = np.linalg.norm(at[:, None] - at, axis=2)
    np.fill_diagonal(distance, np.inf)
    group = np.arange(len(labels)) // PER_GROUP
    nearest = distance.argmin(axis=1)
    assert (group[nearest] == group).mean() > 0.95
    assert distance.min() > 0.01  # no dot covers another
    assert np.isclose(np.percentile(np.linalg.norm(at, axis=1), EDGE), 1, atol=0.01)


def test_the_map_is_steady() -> None:
    centres, labels = groups()
    links, feeds = similar(centres, labels), dict.fromkeys(labels, 5)
    first = lay_out(make_clusters(centres, labels), links, feeds)
    assert lay_out(make_clusters(centres, labels), links, feeds) == first
    # the order of the clusters' folders does not matter, nor does rounding on another machine
    order = np.random.default_rng(1).permutation(len(labels))
    noise = np.random.default_rng(2).normal(0, 1e-7, centres.shape)
    shuffled = make_clusters((centres + noise)[order], [labels[i] for i in order])
    moved = points(lay_out(shuffled, links, feeds), labels) - points(first, labels)
    assert np.abs(moved).max() < 0.05


def test_topics_apart_from_the_others_have_no_place() -> None:
    clusters = make_clusters(np.eye(6, DIMENSIONS), ["a", "b", "c", "x", "y", "filler-z"])
    links = {
        "a": ["b", "filler-z", "not-clustered"],
        "b": ["c"],
        "x": ["y"],
        "not-clustered": ["a"],
    }
    assert set(lay_out(clusters, links, {"a": 3})) == {"a", "b", "c"}
    assert lay_out(clusters, {"a": []}, {}) == {}


def test_topics_at_the_same_point_are_separated() -> None:
    random = np.random.default_rng(0)
    meanings = random.normal(0, 1, (20, 3))
    settled = random.normal(0, 1, (20, 3))
    settled[1] = settled[0]
    room = np.full(20, 0.02)
    room[0] = 0.05  # a big topic
    apart = _separate(settled + NUDGE * meanings, room)
    assert np.linalg.norm(apart[0] - apart[1]) > 0.06
