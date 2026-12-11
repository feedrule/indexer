# Deployment: GitHub Actions and Supabase

| workflow | when | what it does |
| --- | --- | --- |
| `input` | daily, and on every merge that changes the lists in `data/` | reads the sources in `data/sources.toml` and adds new feed URLs to the database |
| `check` | every 3 hours | fetches 500 feeds not checked in the last 14 days and records whether they work, their last post, title, languages and topics |
| `publish` | after each successful check run, when the published code changes; Mondays as a fallback | writes the topic folders, the site, its statistics page and the search index, pushes the posts to `posts` and force-pushes the rest to `output` |
| `proposals` | Wednesdays | samples an old Common Crawl crawl, checks the feeds it finds, and proposes the active ones on a branch for review |
| `compact-posts` | daily | when the `posts` branch has more than 10 commits, replaces them with one commit holding the same files |
| `cleanup` | daily | keeps each feed's latest successful check and 8 months of failures; clears stored recent posts after 3 days; opens an issue if the database is over 300 MB |
| `undo` | when `data/undo.txt` changes | deletes the feed URLs listed there from the database and reports which were deleted and which were not found |
| `embeddings` | when the topic list changes | recomputes the MiniLM embedding sets in `data/embeddings/` (today the topic names') and commits them |
| `clusters` | Mondays | clusters the sentences of recent posts and publishes them on the `binaries` branch (experimental, not used yet) |
| `train` | by hand only | trains the proposal filter on the reviewed proposals and pushes it to the `binaries` branch, where `proposals` gets it |
| `drop-tables` | by hand only | deletes every table and all data, after confirmation |

The workflows in `.github/workflows` run everything through docker compose, exactly as
locally: build the images, migrate the schema with the `liquibase` service, then run the stage's
service, all with `docker compose run --no-deps` so the local `postgres` service never starts.
The database settings in `compose.yaml` default to the local database and are overridden from
the environment (`LIQUIBASE_COMMAND_URL`, `LIQUIBASE_COMMAND_USERNAME`,
`LIQUIBASE_COMMAND_PASSWORD`, `DATABASE_URL`, `PGPASSWORD`). The workflows that use the database
share one concurrency group, so they never overlap (publish and proposals, read-only on it, queue in
their own; embeddings has its own, and clusters and train, with no database, share `binaries`,
the branch they both force-push). They use a read-only repository token,
except those that push: `publish.yml` (`output`, `posts`), `proposals.yml`
(`proposals-<timestamp>`), `embeddings.yml` (`data/embeddings/` to develop), `clusters.yml` and `train.yml`
(`binaries`), and `compact-posts.yml` (force-pushes `posts`, in publish's concurrency group). They
pin the checkout action by commit SHA. They need these repository secrets:

| secret | value |
| --- | --- |
| `SUPABASE_DB_HOST` | the **session pooler** host, e.g. `aws-0-<region>.pooler.supabase.com`: GitHub-hosted runners have no IPv6, and Supabase's direct database host is IPv6-only |
| `SUPABASE_DB_PORT` | `5432` (session mode, not the 6543 transaction pooler) |
| `SUPABASE_DB_NAME` | `postgres` |
| `SUPABASE_DB_USER` | `postgres.<project-ref>` |
| `SUPABASE_DB_PASSWORD` | the database password |

To run the same steps from your machine against Supabase, put those values in a git-ignored
`supabase.env` and use `docker compose --env-file supabase.env run --rm --no-deps <service>`.
