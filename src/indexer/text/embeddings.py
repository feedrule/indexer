"""MiniLM, for the topics (`indexer.text.topics`) and the clusters (`indexer.text.clusters`):
all-MiniLM-L6-v2, quantized ONNX (Apache-2.0). The Docker image ships it and sets
$INDEXER_MINILM_MODEL and $INDEXER_MINILM_TOKENIZER (`model_paths`). The kept clusters' centres
only make sense for this model: changing it means clustering again.
"""

import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt

MODEL_ENV = "INDEXER_MINILM_MODEL"  # the Docker image sets both
TOKENIZER_ENV = "INDEXER_MINILM_TOKENIZER"
DEFAULT_MODEL = Path("/opt/minilm.onnx")
DEFAULT_TOKENIZER = Path("/opt/minilm-tokenizer.json")
MAX_TOKENS = 128  # per text (an item's text is up to 300 characters, about 70 tokens)
BATCH = 256  # texts embedded at a time

Vectors = npt.NDArray[np.float32]
# Texts -> one unit-length row per text.
Embed = Callable[[Sequence[str]], Vectors]


def model_paths(model: Path | None, tokenizer: Path | None) -> tuple[Path, Path]:
    """MiniLM's files: as given, else $INDEXER_MINILM_MODEL and $INDEXER_MINILM_TOKENIZER, else
    the image's defaults."""
    return (
        model or Path(os.environ.get(MODEL_ENV) or DEFAULT_MODEL),
        tokenizer or Path(os.environ.get(TOKENIZER_ENV) or DEFAULT_TOKENIZER),
    )


def load_embedder(model: Path, tokenizer: Path) -> Embed:
    """MiniLM: mean of the token vectors (padding excluded), scaled to unit length."""
    import onnxruntime as ort  # type: ignore[import-untyped]  # ships no type hints
    from tokenizers import Tokenizer

    ort.set_default_logger_severity(3)  # errors only (it warns it can't save telemetry state)
    ort.disable_telemetry_events()
    tok = Tokenizer.from_file(str(tokenizer))
    tok.enable_truncation(MAX_TOKENS)
    tok.enable_padding()
    session = ort.InferenceSession(str(model), providers=["CPUExecutionProvider"])
    inputs = {i.name for i in session.get_inputs()}

    def embed(texts: Sequence[str]) -> Vectors:
        encoded = tok.encode_batch(list(texts))
        ids = np.array([e.ids for e in encoded], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encoded], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in inputs:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = np.asarray(session.run(None, feed)[0], dtype=np.float32)
        pooled = (hidden * mask[..., None]).sum(1) / np.maximum(mask.sum(1, keepdims=True), 1)
        norms = np.linalg.norm(pooled, axis=1, keepdims=True)
        return (pooled / np.maximum(norms, 1e-12)).astype(np.float32)

    return embed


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
