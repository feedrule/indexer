# Topic clusters

The clusters that give feeds their topics in [Feedrule Indexer](https://github.com/feedrule/indexer).
Each cluster is a group of sentences with a similar meaning. They are in two files, in
`data/clusters/`:

- `clusters.tsv`: a line per cluster, with its `id`, its `label` (the topic) and its `threshold`. A
  sentence gets the label of its nearest cluster if its cosine similarity to the centre is at least
  that.
- `centres.npz` (NumPy): the `ids`, and the `centres`, each a unit vector of 384 float16 numbers.

The two are matched by id. To change a label or a threshold, edit its line; to remove a cluster,
delete its line. The order of the lines doesn't matter.

Labels starting with `filler-` are never shown as topics. Several clusters can share a label.

The centres only work with the model that made them: all-MiniLM-L6-v2, the quantized ONNX file with
SHA-256 `afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1` in
[Xenova/all-MiniLM-L6-v2](https://huggingface.co/Xenova/all-MiniLM-L6-v2).

They change without notice: topics are renamed, added and removed. If you use them, keep your own
copy.

## License

[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): credit "Feedrule" with a link to
https://github.com/feedrule/indexer.
