"""The sentence clusters that give posts their topics (the public `clusters` branch): sentences of
similar meaning, each cluster a folder data/clusters/<id>-<slug>/ with

    centre.npy    its unit centre, 384 float16
    cluster.yaml  label, and match.similarity: how close to the centre a sentence must be

They were made with the same MiniLM as here, from sentences split by the same rule
(`indexer.text.chunking`): keep it as tests/fixtures/sentences.json has it.
"""

import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import yaml

FILLER = "filler-"  # a label starting with this takes asides and boilerplate: never a topic
_ID = re.compile(r"\d{8}-\d{6}-\d+")

Matrix = npt.NDArray[np.float32]


class ClustersError(Exception):
    pass


@dataclass
class Clusters:
    """The clusters: ids, unit centres, the similarity from which each matches a sentence,
    and labels (as in cluster.yaml: "rust", "filler-dates")."""

    ids: list[str]
    centres: Matrix
    thresholds: npt.NDArray[np.float32]
    labels: list[str]


def read_clusters(directory: Path) -> Clusters:
    """The clusters, from directory/<id>-<slug>/centre.npy and the match similarity and label
    of its cluster.yaml (the `clusters` branch's data/clusters/)."""
    ids, rows, thresholds, labels = [], [], [], []
    for path in sorted(directory.glob("*/centre.npy")):
        found = _ID.match(path.parent.name)
        if not found:
            raise ClustersError(f"{path.parent}: not a cluster folder (<id>-<slug>)")
        ids.append(found.group())
        rows.append(np.load(path, allow_pickle=False).astype(np.float32))
        try:
            text = (path.parent / "cluster.yaml").read_text(encoding="utf-8")
            cluster = yaml.load(text, Loader=yaml.CSafeLoader)  # safe_load, much faster
            thresholds.append(float(cluster["match"]["similarity"]))
            labels.append(str(cluster["label"]))
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
            raise ClustersError(f"{path.parent}: no match similarity or label: {exc}") from exc
    if not rows:
        raise ClustersError(f"{directory}: no */centre.npy")
    centres = np.vstack(rows)
    return Clusters(
        ids,
        centres / np.linalg.norm(centres, axis=1, keepdims=True),
        np.array(thresholds, dtype=np.float32),
        labels,
    )
