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
- `posts.py`: the feeds' posts files (the `posts` branch), which the check writes and publishing reads
- `sources.py`: data/sources.toml and loading the lists into inputs
- `net/`: `fetch.py` (our User-Agent and fetch settings), `urls.py` (URL files, duplicates), `domains.py`. The guarded fetcher and the feed parser are a library, [feedrule-rss-client](https://github.com/feedrule/rss-client): a fix there is a new release, then its new URL in `pyproject.toml` and `uv lock`
- `check/`: `runner.py` (one check per URL), `feed.py` (what is kept of a feed the library read)
- `text/`: models on plain text: `language.py` (fastText), and `topics.py` in three steps: `chunking.py` (a post's text as named groups of pieces), `embedding.py` (each piece as a vector, by the model `minilm.py` loads) and `voting.py` (the topics, from the vectors, the role of each group and the clusters, which `clusters.py` reads)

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
