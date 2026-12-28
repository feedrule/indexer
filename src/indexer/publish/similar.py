"""The topics similar to each topic, linked on its page and on the topic map.

    similar_topics(["hiking", "trails", ...], posts, known)  # -> {"hiking": ["trails", ...], ...}

First by meaning: the similarity between the topics' kept clusters (the mean of a topic's centres
when it has several). MiniLM knows few technical names and takes some for others spelled alike
(postgresql, pgp), at low similarities: MIN_SIMILARITY leaves those out. Places left go to the
topics that most often share posts with it, relative to how common both are. Computed at each
export; only topic names are published.
"""

import math
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from itertools import combinations
from typing import Any

import numpy as np
import numpy.typing as npt

from indexer.text.clusters import Known
from indexer.text.topics import FILLER

SHOWN = 6  # similar topics per topic, at most
MIN_SIMILARITY = 0.6  # between two topics' clusters
MIN_SHARED_POSTS = 4  # fewer are often a coincidence


def similar_topics(
    names: Sequence[str], posts: Iterable[Mapping[str, Any]], known: Known | None = None
) -> dict[str, list[str]]:
    """Each of `names` (the published topics) with its similar ones, also from `names`, closest
    first: at most SHOWN, by meaning (none without `known`), then by shared posts."""
    meaning = _by_meaning(names, known) if known is not None else {}
    shared = _by_shared_posts(names, posts)
    return {
        name: list(dict.fromkeys([*meaning.get(name, ()), *shared.get(name, ())]))[:SHOWN]
        for name in names
    }


def topic_centres(known: Known) -> tuple[list[str], npt.NDArray[np.float32]]:
    """The kept topics, sorted, and the unit centre of each: the mean of its clusters'."""
    rows: defaultdict[str, list[int]] = defaultdict(list)
    for i, label in enumerate(known.labels):
        if not label.startswith(FILLER):
            rows[label].append(i)
    names = sorted(rows)
    if not names:
        return [], np.empty((0, known.centres.shape[1]), dtype=np.float32)
    centres = np.stack([known.centres[rows[name]].mean(axis=0) for name in names])
    return names, centres / np.linalg.norm(centres, axis=1, keepdims=True)


def _by_meaning(names: Sequence[str], known: Known) -> dict[str, list[str]]:
    kept, centres = topic_centres(known)
    published = set(names)
    chosen = [i for i, name in enumerate(kept) if name in published]
    if not chosen:
        return {}
    found = [kept[i] for i in chosen]
    similarity = centres[chosen] @ centres[chosen].T
    np.fill_diagonal(similarity, -1)
    return {
        name: [
            found[j] for j in np.argsort(-row, kind="stable")[:SHOWN] if row[j] >= MIN_SIMILARITY
        ]
        for name, row in zip(found, similarity, strict=True)
    }


def _by_shared_posts(
    names: Sequence[str], posts: Iterable[Mapping[str, Any]]
) -> dict[str, list[str]]:
    published = set(names)
    count: Counter[str] = Counter()
    pairs: Counter[tuple[str, str]] = Counter()
    links: set[str] = set()
    for post in posts:
        topics, link = post.get("topics"), post.get("link")
        if not isinstance(topics, list):
            continue
        if isinstance(link, str):
            if link in links:  # the same post in two feeds (a blog listed under two addresses)
                continue
            links.add(link)
        mine = sorted({t for t in topics if isinstance(t, str)} & published)
        count.update(mine)
        pairs.update(combinations(mine, 2))
    scored: defaultdict[str, list[tuple[float, str]]] = defaultdict(list)
    for (a, b), n in pairs.items():
        if n >= MIN_SHARED_POSTS:
            score = -n / math.sqrt(count[a] * count[b])
            scored[a].append((score, b))
            scored[b].append((score, a))
    return {name: [other for _, other in sorted(found)] for name, found in scored.items()}
