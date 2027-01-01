# Topic clusters

The clusters that give feeds their topics in [Feedrule Indexer](https://github.com/feedrule/indexer).
Each folder in `data/clusters/` is one cluster of sentences with a similar meaning:

- `centre.npy`: its centre, a unit vector of 384 float16 numbers.
- `cluster.yaml`: its `label` (the topic) and `match.similarity`. A sentence gets the label of its
  nearest cluster if its cosine similarity to the centre is at least that.

Labels starting with `filler-` are never shown as topics. Several clusters can share a label.

The centres only work with the model that made them: all-MiniLM-L6-v2, the quantized ONNX file with
SHA-256 `afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1` in
[Xenova/all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2).
