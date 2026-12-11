# Other pipelines

Cleanup, sentence clusters, undo and drop-tables.

## Cleanup

`indexer cleanup` keeps only each URL's most recent successful check (however old) and the failed
checks of the last 8 months (`--months`); it deletes the rest, and runs older than that with no
checks left. It then clears `recent_posts` on checks older than 3 days (`--posts-days`): they are
most of a check's size. `feeds` (each feed's latest metadata) and `inputs` are kept. It refuses
fewer than 7 months.

It then prints the database's size and what takes it (each table, indexes included, and the recent
posts). Over `--report-over-mb` (300) it prints a `::warning::`, and with `--report FILE` writes
that report to FILE: cleanup.yml then opens an issue titled "Database over 300 MB" with it, tagging
the maintainer, unless an issue with that title is already open. The issue is opened by a step on
the runner; the cleanup container never holds the GitHub token. Deleted space is reused by
Postgres rather than returned at once, so the size may only drop after autovacuum.

## Sentence clusters

`indexer clusters` groups the sentences of recent posts into 500 clusters, unsupervised: the post
titles and descriptions of the posts branch's files (written by `indexer export`) and of the
rejected proposals on the `proposals` branch (not those rejected as `unsafe`
or with an excluded keyword, so none of that reaches the examples). Each distinct sentence of at
least 3 words is embedded once with MiniLM; seeded spherical k-means makes the same sentences give
the same clusters. It writes `data/clusters/`:

| file | contents |
| --- | --- |
| `posts.npy` | the 500 centres, one unit-length row each, float16 (like an embedding set) |
| `posts.json` | how they were built (model hashes, counts, the posts commit) and per cluster its sentences, feeds, rejected feeds and top words |
| `posts.md` | per cluster: counts, top words and the sentences closest to its centre (untrusted text, in code spans) |

These files are not committed to develop (`.gitignore`): `clusters.yml` (Mondays, or by hand)
checks out the posts branch into `published/` and the proposals branch into `proposals/`, runs the `clusters` service (no
network, no database, no token) and pushes the files to the `binaries` branch. That branch mirrors
the repository's paths and has no history: each run keeps its other files (such as `train.yml`'s
`data/models/`), replaces `data/clusters/`, and force-pushes one new commit. To use them in a checkout of develop:

```sh
git fetch origin binaries && git checkout origin/binaries -- data/clusters
```

Clusters are counted in feeds as well as sentences: a cluster whose sentences come from one or two
feeds says little about other feeds. Planned: marking unwanted clusters in develop (e.g.
`data/clusters/unwanted.txt`) so spam assessment knows what to ignore.

## Undo: deleting listed URLs

`indexer undo data/undo.txt` deletes each URL in the file (one per line, `#` comments) from
`inputs`, `health_checks` and `feeds`, in one transaction. A URL matches as written and in the
canonical form the loader stores (e.g. `HTTPS://Example.com:443/feed` matches
`https://example.com/feed`). It prints how many rows it deleted from each table per URL, and
the URLs it found in no table. `undo.yml` runs it against Supabase on a push to `develop` that
changes `data/undo.txt` (or by hand) and copies the report to the job summary. Re-running is
harmless: deleted URLs are then reported as not found. A URL still listed in a source (a list in
`sources.toml`, an accepted proposal on the `proposals` branch, `submissions.txt`) comes back with the next input load, so
remove it there as well.

## Starting over: drop-tables

`indexer drop-tables --yes` drops this project's tables (`inputs`, `feeds`, `health_checks`,
`runs`) and Liquibase's `databasechangelog` and `databasechangeloglock`, with all their data. It
drops only those names, in the connection's schema, so other tables in the database are left
alone; without `--yes` it refuses. The next migration (every workflow runs one first) recreates
the schema empty, and the input job reloads the URLs from `data/sources.toml`. The check history,
and any inputs that exist only in the database, are lost for good.

`drop-tables.yml` runs it against Supabase. It never runs on a schedule: start it from the
Actions tab and type `delete all tables` as the confirmation; anything else skips the job. It
waits for any running job that writes to the database (same concurrency group).
