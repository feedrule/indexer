# Overview

The indexer keeps a directory of RSS and Atom feeds up to date by itself. It collects feed URLs,
checks them regularly, and publishes the ones that are alive, sorted by topic. What gets listed and
why is in the [README](../README.md). These files explain how it works.

## How it fits together

Four pipelines run on a schedule in GitHub Actions:

1. **Input** collects candidate feed URLs from curated lists, user submissions and accepted
   proposals. See [Inputs](02-inputs.md).
2. **Proposals** finds new candidates in an old Common Crawl and puts them up for review. See
   [Proposals](03-proposals.md).
3. **Check** fetches the candidates that have waited longest and records whether each is alive,
   what it's about and what language it's in. See [Checking](04-checking.md).
4. **Publish** turns the live feeds into a static website, data files and a search index. See
   [Publishing](05-publishing.md).

There is no server. The state is a Postgres database (Supabase) and a few git branches. A handful of
smaller pipelines clean up, undo mistakes and run experiments: see
[Other pipelines](06-other-pipelines.md).

The rest of the documentation:

- [Data model](07-data-model.md): the tables, how languages and topics are found, the proposal
  filter
- [Security model](08-security.md): how untrusted URLs and feeds are handled
- [Development](09-development.md): code layout, tests and the schema

## Quick start

You need [uv](https://docs.astral.sh/uv/) and Docker with Compose.

```sh
cp .env.example .env                     # then choose a POSTGRES_PASSWORD in it
export PGPASSWORD="$(sed -n 's/^POSTGRES_PASSWORD=//p' .env)"
docker compose up -d postgres            # a local database
docker compose run --rm liquibase        # create the tables
uv sync

uv run indexer run data/urls.txt -v      # check a few sample feeds
uv run indexer load-inputs data/sources.toml
uv run indexer run --from-inputs
uv run indexer export                    # write the site and data files to ./output
```

Every command also runs in a container, `docker compose run --rm <service> [args]`, which is how
the workflows run them. Run `docker compose build` after changing the code. `docker compose down`
stops everything (add `-v` to delete the data).

## Commands

| what | command | compose service | workflow |
| --- | --- | --- | --- |
| load feed URLs from the sources | `indexer load-inputs data/sources.toml` | `input` | `input.yml` |
| propose feeds from an old crawl | `indexer proposals` | `proposals` | `proposals.yml` |
| review a proposal with a model | `indexer review FILE` | | |
| train the proposal filter | `indexer train` | `train` | `train.yml` |
| check the most outdated inputs | `indexer run --from-inputs` | `check` | `check.yml` |
| write the site and data files | `indexer export` | `export` | `publish.yml` |
| build the search index | `indexer search-index` | `search-index` | `publish.yml` |
| write the statistics page | `indexer stats` | `stats` | `publish.yml` |
| delete old checks | `indexer cleanup` | `cleanup` | `cleanup.yml` |
| delete the URLs in `data/undo.txt` | `indexer undo data/undo.txt` | `undo` | `undo.yml` |
| rebuild the topic vectors | `indexer embeddings` | `embeddings` | `embeddings.yml` |
| cluster recent posts (experimental) | `indexer clusters --posts DIR` | `clusters` | `clusters.yml` |
| **delete every table and all data** | `indexer drop-tables --yes` | `drop-tables` | `drop-tables.yml` |

Each command has `--help`. Each workflow's schedule is in its `on:` block.

## Deployment

The workflows build the images, update the schema, and run the same compose services as above.
Instead of the local database they use Supabase, through these repository secrets:

- `SUPABASE_DB_HOST`: the **session pooler** host (`aws-0-<region>.pooler.supabase.com`), not
  the direct database host. GitHub's runners have no IPv6, and the direct host is IPv6-only.
- `SUPABASE_DB_PORT`: `5432` (session mode, not the 6543 transaction pooler)
- `SUPABASE_DB_NAME`: `postgres`
- `SUPABASE_DB_USER`: `postgres.<project-ref>`
- `SUPABASE_DB_PASSWORD`: the database password

To run a service from your machine against Supabase, set `DATABASE_URL`, `PGPASSWORD` and
`LIQUIBASE_COMMAND_URL`, `LIQUIBASE_COMMAND_USERNAME`, `LIQUIBASE_COMMAND_PASSWORD` in
`supabase.env` (git-ignored), as `check.yml` does, and run
`docker compose --env-file supabase.env run --rm --no-deps <service>`.
