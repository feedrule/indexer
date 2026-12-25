# Maintenance

Smaller pipelines that keep the database in shape, fix mistakes, or run experiments.

## Cleanup

`cleanup.yml` runs daily. It deletes old checks, keeping each feed's latest success, and clears the
stored posts of older checks, which take most of the space. When the database grows past its size
limit, it opens a GitHub issue. That issue is the project's only alert, so don't ignore it.

## Removing feeds that shouldn't be there

Add the URLs to `data/undo.txt` and push to `develop`: `undo.yml` deletes them from every table
and reports what it found. A URL that is still in a source (a list in `data/sources.toml`,
`data/submissions.txt`, or an accepted proposal) comes back with the next input load, so remove
it there too.

## Starting over

`drop-tables.yml` deletes every table and all data. It only runs by hand: start it from the Actions
tab and type `delete all tables` to confirm. The next workflow run recreates the empty schema, and
the input job reloads the URLs from their sources. The check history, and any inputs that exist
only in the database, are lost for good.

## Clusters (experimental)

`clusters.yml` groups the sentences of recent posts into clusters. The clusters kept on the
`clusters` branch give feeds their topics (see [Data model](07-data-model.md)). Each run pushes a new branch named after its start,
`clusters-<yyyymmdd-HHMMSS>`, to the private repository feedrule/proposals (the `proposals`
remote: its samples include rejected proposals' text), which holds `data/clusters/`: one folder per cluster (its
`cluster.yaml` and centre), the run's description, and an index linking to each cluster.
Each run clusters another random sample of sentences, and leaves out the clusters that one
already kept on the `clusters` branch would match, as if their centre were a sentence: a run
on an unchanged corpus proposes next to nothing, so what it does propose is worth a look. A
cluster's nearest can be a kept one, so a near miss can be judged by hand.

The `clusters` branch keeps the clusters chosen by hand, in feedrule/proposals too (its samples
include rejected proposals' text). It is never force-pushed, so hand edits to a cluster (its
label, or the similarity from which a sentence gets it) keep their history. Copy the folders
worth keeping from a run's branch, then delete that branch:

```sh
git fetch proposals clusters-20261214-010643
git switch clusters  # tracking proposals/clusters: git switch --track proposals/clusters
git checkout FETCH_HEAD -- data/clusters/20261214-010643-0001-vibe-coding
git commit -m "Clusters: vibe coding" && git push
git push proposals --delete clusters-20261214-010643
```

A cluster's id is the run's start and a counter, so clusters from different runs never collide,
but the same topic can come from two runs: keep it from one.
