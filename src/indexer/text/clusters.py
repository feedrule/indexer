"""The sentence clusters that give posts their topics (the public `clusters` branch): sentences of
similar meaning. Its data/clusters/ has

    clusters.tsv  a line per cluster, edited by hand: id, label, and threshold (how close to the
                  centre a sentence must be)
    centres.npz   ids, and centres: each one's unit centre, 384 float16

The two are matched by id, so the lines can be in any order, and a cluster is removed by deleting
its line. They were made with the same MiniLM as here, from sentences split by the same rule
(`indexer.text.chunking`): keep it as tests/fixtures/sentences.json has it.
"""

import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt

FILLER = "filler-"  # a label starting with this takes asides and boilerplate: never a topic
TABLE = "clusters.tsv"
HEADER = "id\tlabel\tthreshold"
CENTRES = "centres.npz"

Matrix = npt.NDArray[np.float32]


class ClustersError(Exception):
    pass


@dataclass
class Clusters:
    """The clusters: ids, unit centres, the similarity from which each matches a sentence,
    and labels ("rust", "filler-dates")."""

    ids: list[str]
    centres: Matrix
    thresholds: npt.NDArray[np.float32]
    labels: list[str]


def _read_line(line: str) -> tuple[str, str, float]:
    cluster, label, threshold = (field.strip() for field in line.split("\t"))
    if not label or not 0 < float(threshold) <= 1:
        raise ValueError("no label, or a threshold that is not between 0 and 1")
    return cluster, label, float(threshold)


def read_clusters(directory: Path) -> Clusters:
    """The clusters in `directory`, by id. ClustersError if a file is missing or malformed, or a
    cluster has no centre."""
    table, packed = directory / TABLE, directory / CENTRES
    rows: dict[str, tuple[str, float]] = {}
    try:
        header, *lines = table.read_text(encoding="utf-8").splitlines()
        if header != HEADER:
            raise ValueError(f"the first line is not {HEADER!r}")
        for number, line in enumerate(lines, 2):
            try:
                cluster, label, threshold = _read_line(line)
                if cluster in rows:
                    raise ValueError("an id already seen")
            except ValueError as exc:
                raise ValueError(f"line {number}: {exc}") from exc
            rows[cluster] = label, threshold
        with np.load(packed, allow_pickle=False) as file:
            stored = dict(zip(file["ids"].astype(str).tolist(), file["centres"], strict=True))
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        raise ClustersError(f"{directory}: {exc}") from exc
    if missing := sorted(rows.keys() - stored.keys()):
        raise ClustersError(f"{packed}: no centre for {missing[0]}")
    if not rows:
        raise ClustersError(f"{table}: no clusters")
    ids = sorted(rows)
    centres = np.stack([stored[i] for i in ids]).astype(np.float32)
    return Clusters(
        ids,
        centres / np.linalg.norm(centres, axis=1, keepdims=True),
        np.array([rows[i][1] for i in ids], dtype=np.float32),
        [rows[i][0] for i in ids],
    )
