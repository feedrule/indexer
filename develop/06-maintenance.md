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

## Clusters

The kept clusters give feeds their topics (see [Data model](07-data-model.md)). They live on the
public `clusters` branch: a folder per cluster, with its centre, its label and how close a sentence
must be to get it. To change a label or that similarity, edit the cluster's `cluster.yaml` there.
The branch is never force-pushed, so the edits keep their history.

New clusters are made in the private repository feedrule/proposals, from a sample of the listed
feeds, because they come with sample sentences. Those worth keeping are copied here by hand, without
the sentences; the steps are in that repository's README.
