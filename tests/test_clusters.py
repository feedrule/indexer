"""Reading the clusters (indexer.text.clusters), and the sentence rule they were made
with: no MiniLM, no network."""

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from conftest import FIXTURES, write_clusters

from indexer.text.chunking import sentences
from indexer.text.clusters import CENTRES, HEADER, TABLE, ClustersError, read_clusters
from indexer.text.embedding import embed_all


def test_read_clusters(tmp_path: Path) -> None:
    lines = [("b-2", "c++\t0.5", [0, 2]), ("a-1", "rust\t0.25", [0.6, 0.8])]  # in any order
    write_clusters(tmp_path / "c", lines)
    clusters = read_clusters(tmp_path / "c")
    assert clusters.ids == ["a-1", "b-2"]
    assert clusters.labels == ["rust", "c++"] and list(clusters.thresholds) == [0.25, 0.5]
    assert np.allclose(clusters.centres, [[0.6, 0.8], [0, 1]], atol=1e-3)
    assert np.allclose(np.linalg.norm(clusters.centres, axis=1), 1, atol=1e-5)


def test_a_cluster_is_removed_with_its_line(tmp_path: Path) -> None:
    write_clusters(tmp_path / "c", [("a", "rust\t0.5", [1, 0]), ("b", "food\t0.5", [0, 1])])
    table = tmp_path / "c" / TABLE
    table.write_text(table.read_text().replace("a\trust\t0.5\n", ""))
    clusters = read_clusters(tmp_path / "c")
    assert clusters.labels == ["food"] and clusters.centres.tolist() == [[0, 1]]
    table.write_text(f"{HEADER}\nnew\tfood\t0.5\n")
    with pytest.raises(ClustersError, match="no centre for new"):
        read_clusters(tmp_path / "c")


@pytest.mark.parametrize(
    "line", ["a", "a\trust", "a\t\t0.5", "a\trust\tx", "a\trust\t0", "a\trust\t5", "b\tfood\t0.5"]
)
def test_read_clusters_refuses_a_bad_line(tmp_path: Path, line: str) -> None:
    write_clusters(tmp_path / "c", [("b", "food\t0.5", [1, 0])])
    with (tmp_path / "c" / TABLE).open("a") as table:
        table.write(line + "\n")
    with pytest.raises(ClustersError, match="line 3"):
        read_clusters(tmp_path / "c")


def test_read_clusters_refuses_missing_or_broken_files(tmp_path: Path) -> None:
    with pytest.raises(ClustersError, match=TABLE):
        read_clusters(tmp_path)
    write_clusters(tmp_path / "c", [])
    with pytest.raises(ClustersError, match="no clusters"):
        read_clusters(tmp_path / "c")
    (tmp_path / "c" / CENTRES).write_bytes(b"not an archive")
    with pytest.raises(ClustersError):
        read_clusters(tmp_path / "c")
    (tmp_path / "c" / TABLE).write_text("label\tid\n")
    with pytest.raises(ClustersError, match="first line"):
        read_clusters(tmp_path / "c")


def test_sentences_are_split_as_the_clusters_were_made() -> None:
    for text, expected in json.loads((FIXTURES / "sentences.json").read_text("utf-8")):
        assert sentences(text) == expected, text


def test_embed_all_keeps_the_texts_order() -> None:
    def embed(texts: Sequence[str]) -> np.ndarray:
        return np.array([[len(t), 1] for t in texts], dtype=np.float32)

    texts = ["a much longer text about cakes", "cats", "short cars"]
    assert np.array_equal(embed_all(texts, embed), embed(texts))
