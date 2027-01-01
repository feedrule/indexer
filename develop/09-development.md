# Development

New to machine learning? ML.md covers the basics you need first.

Source layout (`src/indexer/`):

- `cli/`: the `indexer` commands, one module each (`NAME`, `HELP`, `add_arguments`, `run`), listed in `__init__.py`; `common.py`: what several share
- `db/database.py`: all database reads and writes (SQL through psycopg)
- `db/sql/`: the SQL statements database.py runs, one per file
- `db/models.py`: the tables as dataclasses, checked against the migrated schema by a test
- `db/liquibase/`: the schema: Liquibase's changelog (`changelog/changes/NNN-*.yaml`) and its Dockerfile; not Python, left out of the wheel and the app image
- `errors.py`: the error identifiers of a check (a failed fetch, or a body that is not a feed, has the library's)
- `publish/`: the output: `export.py` (the published lists, data files), `similar.py` and `layout.py` (the similar topics, and their places on the map) and `site.py` (the website in `output/docs/`: prepares the data for the Jinja templates in `templates/`; `style.css`, `feedrule.svg`)
- `sources.py`: data/sources.toml and loading the lists into inputs
- `net/`: `fetch.py` (our User-Agent and fetch settings), `urls.py` (URL files, duplicates), `domains.py`. The guarded fetcher and the feed parser are a library, [feedrule-rss-client](https://github.com/feedrule/rss-client): a fix there is a new release, then its new URL in `pyproject.toml` and `uv lock`
- `check/`: `runner.py` (one check per URL), `feed.py` (what is kept of a feed the library read)
- `proposals/`: `run.py` (the pipeline, steps 1–5), `wat.py` (reading Common Crawl: the `<link>`, `<meta>` and `<script>` elements and the links of each HTML page in a WAT file; imports nothing from indexer), `feed_links.py` (the URL rules before checking: `scan_wat`, `filter_page_links`), `filters.py` (the rules after checking), `files.py` (the data/proposals/ files, their OPML, the run summary for the summary file), `scoring.py` (ordering proposals by the trained model's score), `training.py` (training that model on reviewed proposals), `review.py` (a model's review of a proposal file), `cycle.py` (`review-cycle`: Haiku, then Opus, each pass committed and pushed)
- `text/`: models on plain text: `topics.py`, `language.py` (fastText), `embeddings.py` (MiniLM), `clusters.py` (reading the kept clusters)

```sh
uv run pytest            # no network needed: local test server and fake DNS
uv run ruff format . && uv run ruff check .
uv run mypy --strict src
```

The database tests run when `INDEXER_TEST_DATABASE_URL` is set, e.g.
`INDEXER_TEST_DATABASE_URL=postgresql://indexer@127.0.0.1:5432/indexer`, with the password in
`PGPASSWORD`.

The schema lives in `src/indexer/db/liquibase/changelog/changes/NNN-*.yaml`, each listed in
`src/indexer/db/liquibase/changelog/db.changelog-master.yaml`. Never edit an existing changeset: add a new numbered file,
list it in the master changelog, and run `docker compose run --rm liquibase`. Liquibase 5 ships no
JDBC drivers, so `src/indexer/db/liquibase/liquibase.Dockerfile` adds the PostgreSQL driver at a pinned version,
verified by its SHA-256 checksum. It downloads it from PgJDBC's GitHub release (`REL<version>`), not
Maven Central, which intermittently fails downloads from GitHub's runners; bump the URL with the version.
