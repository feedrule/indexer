# Overview

How indexer works, how to run it, and how it is deployed. What the lists are, which feeds get
listed and where they come from are in the [README](../README.md); these files don't repeat them.

1. [Overview](01-overview.md): commands and quick start
2. [Inputs](02-inputs.md): curated lists and submissions
3. [Proposals](03-proposals.md): feeds that survived from an old crawl
4. [Checking](04-checking.md)
5. [Publishing](05-publishing.md): the data files, the site, search and statistics
6. [Other pipelines](06-other-pipelines.md): cleanup, sentence clusters, undo, drop-tables
7. [Deployment](07-deployment.md): GitHub Actions and Supabase
8. [Data model](08-data-model.md)
9. [Security model](09-security.md)
10. [Development](10-development.md): code layout, tests, the schema

## Commands

| stage | command | compose service | workflow |
| --- | --- | --- | --- |
| load feed URLs from the sources | `indexer load-inputs data/sources.toml` | `input` | `input.yml` |
| propose old Common Crawl feeds still active | `indexer proposals` | `proposals` | `proposals.yml` |
| check the most outdated inputs | `indexer run --from-inputs` | `check` | `check.yml` |
| write the published lists | `indexer export` | `export` | `publish.yml` |
| write the statistics page | `indexer stats` | `stats` | `publish.yml` |
| build the search index | `indexer search-index` | `search-index` | `publish.yml` |
| delete old checks | `indexer cleanup` | `cleanup` | `cleanup.yml` |
| delete the URLs in `data/undo.txt` | `indexer undo data/undo.txt` | `undo` | `undo.yml` |
| rebuild the topic matrix | `indexer embeddings` | `embeddings` | `embeddings.yml` |
| cluster the sentences of recent posts | `indexer clusters --posts DIR` | `clusters` | `clusters.yml` |
| **delete every table and all data** | `indexer drop-tables --yes` | `drop-tables` | `drop-tables.yml` (manual) |

All state is in Postgres: locally the compose `postgres` service, in deployment Supabase. The
schema is managed by Liquibase (`src/indexer/db/liquibase/changelog`).

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/) (it installs Python 3.13) and Docker with
Compose v2.

```sh
cp .env.example .env                     # then set POSTGRES_PASSWORD in it (git-ignored)
export PGPASSWORD="$(sed -n 's/^POSTGRES_PASSWORD=//p' .env)"   # for uv run
docker compose up -d postgres            # Postgres on 127.0.0.1:5432 (user and db: indexer)
docker compose run --rm liquibase        # apply the schema
uv sync

uv run indexer run data/urls.txt -v    # check 100 sample feeds; -v lists each failure and why
uv run indexer load-inputs data/sources.toml
uv run indexer run --from-inputs --batch 50
uv run indexer export                  # writes ./output
```

Every command also runs in a container (`docker compose run --rm <service> [args]`), which is
how the workflows run them; rebuild after code changes with `docker compose build`. The
containers run as a non-root user with a read-only filesystem, no Linux capabilities and
`no-new-privileges`, and the address rules apply inside them too: `http://postgres/` resolves to
the database container's private address and is refused like any other non-public host.

Look at the results of the latest run:

```sh
docker compose exec postgres psql -U indexer -c \
  "select coalesce(error, 'ok') as outcome, count(*) from health_checks
   where run_id = (select max(id) from runs) group by 1 order by 2 desc"
```

Stop with `docker compose down` (add `-v` to delete the data volume). Point any command at
another database with `DATABASE_URL` or `--database-url`, a URL or a libpq keyword string
(`host=... dbname=...`); the password may come from `PGPASSWORD`.
