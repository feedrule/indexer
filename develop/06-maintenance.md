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

`clusters.yml` groups the sentences of recent posts into clusters, for future spam detection.
Nothing uses the output yet. It is pushed to the `binaries` branch. To look at it:

```sh
git fetch origin binaries && git checkout origin/binaries -- data/clusters
```
