"""Reading the clusters (indexer.text.clusters), and the sentence rule they were made
with: no MiniLM, no network."""

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from conftest import FIXTURES

from indexer.text.chunking import MIN_WORDS, sentences
from indexer.text.clusters import ClustersError, read_clusters
from indexer.text.embeddings import embed_all


def write(directory: Path, name: str, centre: list[float], yaml: str) -> None:
    folder = directory / name
    folder.mkdir(parents=True)
    np.save(folder / "centre.npy", np.array(centre, dtype=np.float16))
    (folder / "cluster.yaml").write_text(yaml, encoding="utf-8")


def test_read_clusters(tmp_path: Path) -> None:
    text = "label: {}\nmatch:\n  similarity: {}\n"
    write(tmp_path, "20261214-174050-0002-old-name", [0, 2], text.format("c++", 0.5))
    write(tmp_path, "20261214-174050-0001-rust", [0.6, 0.8], text.format("rust", 0.25))
    clusters = read_clusters(tmp_path)
    assert clusters.ids == ["20261214-174050-0001", "20261214-174050-0002"]
    assert clusters.labels == ["rust", "c++"] and list(clusters.thresholds) == [0.25, 0.5]
    assert np.allclose(np.linalg.norm(clusters.centres, axis=1), 1, atol=1e-5)


@pytest.mark.parametrize(
    ("name", "text", "error"),
    [
        ("stray", "label: a\nmatch: {similarity: 1}\n", "not a cluster folder"),
        ("20261214-174050-0001-a", "label: a\n", "no match similarity or label"),
        ("20261214-174050-0001-a", "match: {similarity: 1}\n", "no match similarity or label"),
    ],
)
def test_read_clusters_refuses_a_bad_folder(
    tmp_path: Path, name: str, text: str, error: str
) -> None:
    write(tmp_path, name, [1, 0], text)
    with pytest.raises(ClustersError, match=error):
        read_clusters(tmp_path)


def test_read_clusters_refuses_an_empty_directory(tmp_path: Path) -> None:
    with pytest.raises(ClustersError, match="no "):
        read_clusters(tmp_path)


def test_sentences_are_split_as_the_clusters_were_made() -> None:
    for text, expected in json.loads((FIXTURES / "sentences.json").read_text("utf-8")):
        found = [s for s in sentences(text) if len(s.split()) >= MIN_WORDS]
        assert found == expected, text


def test_embed_all_keeps_the_texts_order() -> None:
    def embed(texts: Sequence[str]) -> np.ndarray:
        return np.array([[len(t), 1] for t in texts], dtype=np.float32)

    texts = ["a much longer text about cakes", "cats", "short cars"]
    assert np.array_equal(embed_all(texts, embed), embed(texts))
