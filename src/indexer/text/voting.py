"""Voting: a post's topics, from the vectors of its chunks and the clusters. No text and no
model here: a group of chunks is only a name, and its role says what its vectors are for.

A vector with votes gives them to the label of its nearest cluster, if it is as close to it as that
cluster asks (its match similarity). Fillers get none. If some role has a context, only the labels
of the clusters nearest those groups' vectors can get votes: the context rules out a word's other
senses (Jazzband is not jazz). The labels with the most votes are the topics.
"""

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from indexer.text.clusters import FILLER, Clusters
from indexer.text.embeddings import Vectors


@dataclass(frozen=True)
class Role:
    """What the vectors of a group are for (either, both or neither)."""

    votes: float = 0  # given by each vector to its nearest cluster's label
    context: int = 0  # the labels of this many clusters nearest each vector can be topics


def matched_labels(vectors: Vectors, clusters: Clusters) -> list[str | None]:
    """The label of each vector's nearest cluster, or None if it isn't close enough to it (the
    next nearest is not tried)."""
    if not len(vectors):
        return []
    similarity = vectors @ clusters.centres.T
    nearest = similarity.argmax(axis=1)
    return [
        clusters.labels[j] if row[j] >= clusters.thresholds[j] else None
        for j, row in zip(nearest, similarity, strict=True)
    ]


def context_labels(vectors: Vectors, clusters: Clusters, count: int) -> set[str]:
    """The labels of the `count` clusters nearest each vector, however far."""
    if not len(vectors):
        return set()
    order = np.argsort(-(vectors @ clusters.centres.T), axis=1, kind="stable")
    return {clusters.labels[j] for j in order[:, :count].flat}


def vote(
    groups: Mapping[str, Vectors], clusters: Clusters, roles: Mapping[str, Role], top: int
) -> list[str]:
    """The topics of one post: the labels with the most votes, at most `top`; on a tie, the one
    voted first, in the order of the groups. Every group needs a role (KeyError). With a context
    role but no vector to give one, there are no topics."""
    allowed: set[str] | None = None  # None: no role has a context, so nothing is ruled out
    if any(role.context for role in roles.values()):
        allowed = set()
        for name, vectors in groups.items():
            if count := roles[name].context:
                allowed |= context_labels(vectors, clusters, count)
    votes: dict[str, float] = {}  # in order of first appearance, for ties
    for name, vectors in groups.items():
        if not (each := roles[name].votes):
            continue
        for label in matched_labels(vectors, clusters):
            if label is None or label.startswith(FILLER):
                continue
            if allowed is None or label in allowed:
                votes[label] = votes.get(label, 0) + each
    return sorted(votes, key=lambda label: -votes[label])[:top]  # stable for ties
