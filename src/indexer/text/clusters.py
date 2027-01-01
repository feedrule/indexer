"""The kept clusters (the public `clusters` branch), which give posts their topics: sentences of
similar meaning, each cluster a folder data/clusters/<id>-<slug>/ with

    centre.npy    its unit centre, 384 float16
    cluster.yaml  label, and match.similarity: how close to the centre a sentence must be

They are made elsewhere (develop/06-maintenance.md), by the same MiniLM as here, from sentences
split by the same rule (MIN_WORDS, SENTENCE_END: tests/fixtures/sentences.json has the cases
both sides test).
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import numpy.typing as npt
import yaml

from indexer.text.embeddings import BATCH, Embed

MIN_WORDS = 3  # shorter sentences ("Here they are.") carry no topic
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_ID = re.compile(r"\d{8}-\d{6}-\d+")

Matrix = npt.NDArray[np.float32]


class ClustersError(Exception):
    pass


@dataclass
class Known:
    """The kept clusters: ids, unit centres, the similarity from which each matches a sentence,
    and labels (as in cluster.yaml: "rust", "filler-dates")."""

    ids: list[str]
    centres: Matrix
    match: npt.NDArray[np.float32]
    labels: list[str]


def read_known(directory: Path) -> Known:
    """The kept clusters, from directory/<id>-<slug>/centre.npy and the match similarity and label
    of its cluster.yaml (the `clusters` branch's data/clusters/)."""
    ids, rows, match, labels = [], [], [], []
    for path in sorted(directory.glob("*/centre.npy")):
        found = _ID.match(path.parent.name)
        if not found:
            raise ClustersError(f"{path.parent}: not a cluster folder (<id>-<slug>)")
        ids.append(found.group())
        rows.append(np.load(path, allow_pickle=False).astype(np.float32))
        try:
            text = (path.parent / "cluster.yaml").read_text(encoding="utf-8")
            cluster = yaml.load(text, Loader=yaml.CSafeLoader)  # safe_load, much faster
            match.append(float(cluster["match"]["similarity"]))
            labels.append(str(cluster["label"]))
        except (OSError, yaml.YAMLError, KeyError, TypeError, ValueError) as exc:
            raise ClustersError(f"{path.parent}: no match similarity or label: {exc}") from exc
    if not rows:
        raise ClustersError(f"{directory}: no */centre.npy")
    centres = np.vstack(rows)
    return Known(
        ids,
        centres / np.linalg.norm(centres, axis=1, keepdims=True),
        np.array(match, dtype=np.float32),
        labels,
    )


def embed_all(texts: Sequence[str], embed: Embed) -> Matrix:
    """The texts' vectors, in their order. They are embedded shortest first, so a batch pads
    its texts to about their own length (the vectors are the same, sooner)."""
    order = sorted(range(len(texts)), key=lambda i: (len(texts[i]), i))
    by_length = [texts[i] for i in order]
    vectors = np.vstack([embed(by_length[i : i + BATCH]) for i in range(0, len(texts), BATCH)])
    out = np.empty_like(vectors)
    out[order] = vectors
    return out
