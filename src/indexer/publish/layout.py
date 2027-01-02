"""Where each topic is on the topic map (docs/topics.html): a point in 3D, near similar ones.

    lay_out(clusters, similar, feeds)  # -> {"hiking": (0.31, -0.52, 0.44), ...}

The meanings have 384 dimensions (`indexer.text.clusters`). Three can't keep every distance, so
this keeps what the map shows, the groups of topics and the links between similar ones:

1. The topics are put in groups of close meanings, and the groups all around a sphere.
2. The links pull their two topics together, less so between two groups, and all topics push
   each other away, until they settle (a force-directed layout).
3. Topics whose dots would cover each other are moved apart.

Nothing is random or stored. The groups depend only on the clusters, so new posts, which
change a few links, move the topics but do not rearrange the map.
"""

from collections.abc import Mapping, Sequence

import numpy as np
import numpy.typing as npt
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.sparse import coo_array
from scipy.sparse.csgraph import connected_components

from indexer.publish.similar import topic_centres
from indexer.text.clusters import Clusters

GROUPS = 40
SPREADING_STEPS = 200
GROUP_DISTANCE = 0.75  # from the centre, at the start (the cloud's radius is about 1)
GROUP_SIZE = 0.08

STEPS = 150
FIRST_MOVE = 0.1  # the longest move of a topic in the first step; it shrinks to LAST_MOVE
LAST_MOVE = 0.002
PULL = 3.0
PULL_BETWEEN_GROUPS = 0.25  # of the pull inside a group: keeps the groups apart
PULL_RANGE = 0.05  # closer than about this, a link hardly pulls
SOFTENING = 1.5e-3  # keeps the push finite between two topics at the same point

SEPARATING_STEPS = 40
LONGEST_SEPARATION = 0.03  # in one step
NUDGE = 0.005  # by its meaning: two topics can settle at the same point, with no way apart
ROOM = 0.0225  # around a topic without feeds
ROOM_BY_FEEDS = 0.00136  # more around a big topic: times the square root of its feeds
BLOCK = 64
EDGE = 98  # the percentile of the distances from the centre that becomes 1: a few are farther

Matrix = npt.NDArray[np.floating]
Indexes = npt.NDArray[np.intp]
Point = tuple[float, float, float]


def lay_out(
    clusters: Clusters, similar: Mapping[str, Sequence[str]], feeds: Mapping[str, int]
) -> dict[str, Point]:
    """The x, y and z, within about 1 of the centre, of the topics linked to each other by
    `similar`. Topics apart from the others, alone or in a small set of their own, have none.
    `feeds`: how many each topic has."""
    topics, centres = topic_centres(clusters)
    names, links = _network(topics, similar)
    if not names:
        return {}
    meanings = _main_directions(centres)
    groups = _groups(centres)
    start = _group_places(meanings, groups)[groups] * GROUP_DISTANCE + meanings * GROUP_SIZE

    row = {name: i for i, name in enumerate(topics)}
    rows = np.array([row[name] for name in names])
    room = ROOM + ROOM_BY_FEEDS * np.sqrt([feeds.get(name, 0) for name in names])
    points = _settle(start[rows], links, groups[rows])
    points = _separate(points + NUDGE * meanings[rows], room)
    points -= points.mean(axis=0)
    points /= np.percentile(np.linalg.norm(points, axis=1), EDGE)
    return {
        name: (round(float(x), 3), round(float(y), 3), round(float(z), 3))
        for name, (x, y, z) in zip(names, points, strict=True)
    }


def _network(
    topics: Sequence[str], similar: Mapping[str, Sequence[str]]
) -> tuple[list[str], Indexes]:
    """The largest set of topics joined by links, and its links as pairs of indexes."""
    index = {name: i for i, name in enumerate(topics)}
    pairs = {
        (min(index[name], index[other]), max(index[name], index[other]))
        for name, others in similar.items()
        for other in others
        if name in index and other in index
    }
    if not pairs:
        return [], np.empty((0, 2), dtype=np.intp)
    links = np.array(sorted(pairs), dtype=np.intp)
    size = (len(topics), len(topics))
    graph = coo_array((np.ones(len(links)), (links[:, 0], links[:, 1])), shape=size)
    _, part = connected_components(graph, directed=False)
    inside = part == np.bincount(part).argmax()
    new_index = np.cumsum(inside) - 1
    names = [name for name, is_inside in zip(topics, inside, strict=True) if is_inside]
    return names, new_index[links[inside[links[:, 0]]]]


def _main_directions(vectors: Matrix) -> Matrix:
    """The vectors along the three directions in which they differ most."""
    spread = vectors - vectors.mean(axis=0)
    _, directions = np.linalg.eigh(spread.T @ spread)
    main = directions[:, -3:]
    # a direction and its opposite are as good: always take the same one
    largest = np.abs(main).argmax(axis=0)
    main = main * np.sign(main[largest, range(main.shape[1])])
    points = spread @ main
    scaled: Matrix = (points / points.std()).astype(np.float32)
    return scaled


def _groups(centres: Matrix) -> Indexes:
    """The group of each topic, from 0."""
    groups: Indexes = fcluster(linkage(centres, "ward"), GROUPS, "maxclust").astype(np.intp) - 1
    return groups


def _group_places(meanings: Matrix, groups: Indexes) -> Matrix:
    """A point of the sphere for each group, close groups side by side, all evenly spread."""
    means = [meanings[groups == group].mean(axis=0) for group in range(groups.max() + 1)]
    places = _on_sphere(np.stack(means))
    for _ in range(SPREADING_STEPS):
        apart = places[:, None] - places
        distance = np.linalg.norm(apart, axis=2, keepdims=True) + 1e-3
        push = (apart / distance**3).mean(axis=1)
        places = _on_sphere(places + 0.02 * push)
    return places


def _on_sphere(points: Matrix) -> Matrix:
    placed: Matrix = points / (np.linalg.norm(points, axis=1, keepdims=True) + 1e-9)
    return placed


def _settle(points: Matrix, links: Indexes, groups: Indexes) -> Matrix:
    count = len(points)
    degree = np.bincount(links.ravel(), minlength=count).astype(np.float32) + 1
    weight = np.sqrt(degree / degree.mean())
    same_group = groups[links[:, 0]] == groups[links[:, 1]]
    strength = np.where(same_group, PULL, PULL * PULL_BETWEEN_GROUPS).astype(np.float32)
    for step in range(STEPS):
        force = _push(points, weight) / count
        force += _pull(points, links, strength) / degree[:, None]
        force -= points * weight[:, None]  # towards the centre, or the groups would drift away
        longest = FIRST_MOVE * (1 - step / STEPS) + LAST_MOVE
        length = np.linalg.norm(force, axis=1, keepdims=True) + 1e-9
        points = points + force / length * np.minimum(length * 0.08, longest)
    return points


def _blocks(count: int) -> list[slice]:
    """The topics a few at a time: their distances to all others then fit in the processor's
    cache, which is several times faster."""
    return [slice(first, first + BLOCK) for first in range(0, count, BLOCK)]


def _squared_distances(some: Matrix, points: Matrix) -> Matrix:
    """From each of `some` points to each of `points`."""
    squares = (some * some).sum(axis=1)[:, None] + (points * points).sum(axis=1)
    distances: Matrix = np.maximum(squares - 2 * some @ points.T, 0)
    return distances


def _push(points: Matrix, weight: Matrix) -> Matrix:
    """Every topic away from every other, more when closer and when they have more links."""
    push = np.empty_like(points)
    for block in _blocks(len(points)):
        some = points[block]
        squared = _squared_distances(some, points) + SOFTENING
        strength = weight[block, None] * weight / (squared * np.sqrt(squared))
        push[block] = some * strength.sum(axis=1, keepdims=True) - strength @ points
    return push


def _pull(points: Matrix, links: Indexes, strength: Matrix) -> Matrix:
    """The two ends of each link towards each other."""
    start, end = links.T
    apart = points[end] - points[start]
    length = np.linalg.norm(apart, axis=1, keepdims=True) + 1e-6
    force = apart / length * np.log1p(length / PULL_RANGE) * strength[:, None]
    pull = np.zeros_like(points)
    np.add.at(pull, start, force)
    np.add.at(pull, end, -force)
    return pull


def _separate(points: Matrix, room: Matrix) -> Matrix:
    """Moves apart the topics that are in each other's room, or their dots would overlap."""
    points = points.astype(np.float32)
    room = room.astype(np.float32)
    for _ in range(SEPARATING_STEPS):
        move = np.empty_like(points)
        for block in _blocks(len(points)):
            some = points[block]
            distance = np.sqrt(_squared_distances(some, points) + 1e-8)
            overlap = np.maximum(room[block, None] + room - distance, 0) / distance
            # a topic's overlap with itself moves it nowhere: the two terms cancel out
            move[block] = some * overlap.sum(axis=1, keepdims=True) - overlap @ points
        points = points + np.clip(0.35 * move, -LONGEST_SEPARATION, LONGEST_SEPARATION)
    return points
