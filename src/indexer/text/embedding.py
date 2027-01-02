"""Embedding: the chunks of posts (`indexer.text.chunking`) as vectors, in the same groups, with
any model that turns texts into unit vectors (ours: `indexer.text.minilm`)."""

from collections.abc import Callable, Mapping, Sequence

import numpy as np
import numpy.typing as npt

BATCH = 256  # texts embedded at a time

Vectors = npt.NDArray[np.float32]
# Texts -> one unit-length row per text.
Embed = Callable[[Sequence[str]], Vectors]


def embed_all(texts: Sequence[str], embed: Embed) -> Vectors:
    """The texts' vectors, in their order. They are embedded shortest first, so a batch pads
    its texts to about their own length (the vectors are the same, sooner)."""
    order = sorted(range(len(texts)), key=lambda i: (len(texts[i]), i))
    by_length = [texts[i] for i in order]
    vectors = np.vstack([embed(by_length[i : i + BATCH]) for i in range(0, len(texts), BATCH)])
    out = np.empty_like(vectors)
    out[order] = vectors
    return out


def embed_groups(
    posts: Sequence[Mapping[str, Sequence[str]]], embed: Embed
) -> list[dict[str, Vectors]]:
    """Each post's groups of texts (`indexer.text.chunking`) as the same groups of vectors, one
    row per text. All the posts' texts are embedded together."""
    texts = [text for groups in posts for group in groups.values() for text in group]
    vectors = embed_all(texts, embed) if texts else np.empty((0, 0), dtype=np.float32)
    out: list[dict[str, Vectors]] = []
    start = 0
    for groups in posts:
        rows: dict[str, Vectors] = {}
        for name, group in groups.items():
            rows[name] = vectors[start : start + len(group)]
            start += len(group)
        out.append(rows)
    return out
