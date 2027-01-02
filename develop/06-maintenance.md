# Maintenance

Smaller pipelines that keep the database in shape, fix mistakes, or run experiments.

## Cleanup

`cleanup.yml` runs daily. It deletes old checks, keeping each feed's latest success. When the database grows past its size
limit, it opens a GitHub issue. That issue is the project's only alert, so don't ignore it.

## Removing feeds that shouldn't be there

Add the URLs to `data/undo.txt` and push to `develop`: `undo.yml` deletes them from every table
and reports what it found. A URL that is still in a source (a list in `data/sources.toml`,
`data/submissions.txt` or `data/commoncrawl.txt`) comes back with the next input load, so remove
it there too.

## Starting over

`drop-tables.yml` deletes every table and all data. It only runs by hand: start it from the Actions
tab and type `delete all tables` to confirm. The next workflow run recreates the empty schema, and
the input job reloads the URLs from their sources. The check history, and any inputs that exist
only in the database, are lost for good.

## Clusters

The clusters give feeds their topics (see [Data model](07-data-model.md)). They live on the
public `clusters` branch, in two files: `clusters.tsv`, with each cluster's label and threshold (how
close a sentence must be to get the label), and `centres.npz`, with their centres. To change a label
or a threshold, edit its line in `clusters.tsv`; to remove a cluster, delete its line.
The branch is never force-pushed, so the edits keep their history.

Each centre only makes sense for the MiniLM that made it, and for sentences split the way the
topics split them (`tests/fixtures/sentences.json` has the cases).
