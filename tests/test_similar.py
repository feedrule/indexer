import numpy as np

from indexer.publish.similar import MIN_SHARED_POSTS, SHOWN, similar_topics
from indexer.text.clusters import Clusters


def make_clusters(**centres: list[tuple[float, float]]) -> Clusters:
    """Kept clusters: each label's centres, as angles' (x, y)."""
    labels = [label for label, rows in centres.items() for _ in rows]
    x = np.array([row for rows in centres.values() for row in rows], dtype=np.float32)
    x /= np.linalg.norm(x, axis=1, keepdims=True)
    ids = [str(i) for i in range(len(labels))]
    return Clusters(ids, x, np.ones(len(labels), dtype=np.float32), labels)


def posts(n: int, *topics: str, site: str = "a") -> list[dict[str, object]]:
    return [{"link": f"https://{site}.example/{topics}/{i}", "topics": [*topics]} for i in range(n)]


def test_closest_clusters_first_and_only_published_topics() -> None:
    clusters = make_clusters(
        hiking=[(1, 0)], trails=[(1, 0.1)], parks=[(1, 0.5)], pgp=[(0, 1)], unpublished=[(1, 0)]
    )
    found = similar_topics(["hiking", "trails", "parks", "pgp"], [], clusters)
    assert found["hiking"] == ["trails", "parks"]
    assert found["pgp"] == []  # nothing close enough: no weak matches


def test_a_topic_with_several_clusters_is_their_mean() -> None:
    clusters = make_clusters(music=[(1, 0), (0, 1)], songs=[(1, 1)], jazz=[(1, 0)])
    assert similar_topics(["music", "songs", "jazz"], [], clusters)["music"] == ["songs", "jazz"]


def test_shared_posts_fill_the_places_left() -> None:
    clusters = make_clusters(
        postgresql=[(1, 0)], sql=[(1, 0.1)], databases=[(0, 1)], jokes=[(0, 1)]
    )
    shared = [
        *posts(MIN_SHARED_POSTS, "databases", "postgresql"),
        *posts(MIN_SHARED_POSTS, "postgresql", "sql"),  # already there, not twice
        *posts(MIN_SHARED_POSTS - 1, "jokes", "postgresql"),  # too few
    ]
    names = ["postgresql", "sql", "databases", "jokes"]
    assert similar_topics(names, shared, clusters)["postgresql"] == ["sql", "databases"]


def test_common_topics_do_not_win_by_size() -> None:
    shared = [*posts(5, "ai", "tea"), *posts(4, "coffee", "tea"), *posts(500, "ai")]
    assert similar_topics(["ai", "tea", "coffee"], shared)["tea"] == ["coffee", "ai"]


def test_the_same_post_in_two_feeds_counts_once() -> None:
    twice = posts(MIN_SHARED_POSTS - 1, "a", "b") * 2
    assert similar_topics(["a", "b"], twice) == {"a": [], "b": []}


def test_at_most_shown_and_odd_posts_are_skipped() -> None:
    names = [f"t{i}" for i in range(SHOWN + 3)]
    clusters = make_clusters(**{n: [(1, i / 100)] for i, n in enumerate(names)})
    odd: list[dict[str, object]] = [{}, {"topics": None}, {"topics": [1, "t0"], "link": None}]
    assert similar_topics(names, odd, clusters)["t0"] == names[1 : SHOWN + 1]
