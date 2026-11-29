# indexer (Maintained Awesome RSS)

A self-maintaining awesome list of RSS/Atom feeds: collect feed URLs (curated lists, submissions,
Common Crawl), check them regularly and securely, and publish the active ones by topic. Runs locally
against the compose Postgres; deployed as GitHub Actions workflows writing to Supabase.

- README.md: for people looking for feeds (ends with a brief "How it works").
- DEVELOP.md: the technical documentation, with the details behind every rule here. No duplication
  between README and DEVELOP.
- SPEC.md: the output's files and fields.
- This file: the rules to respect when changing code. Keep it short. Details go in DEVELOP.md and
  history goes in git, not here.

## Pipeline

| stage | command | compose service | workflow |
| --- | --- | --- | --- |
| inputs from lists | `indexer load-inputs data/sources.toml` | `input` | `input.yml` (daily; on push changing `data/sources.toml` or `data/*.txt` except `undo.txt`) |
| propose old CC feeds still active | `indexer proposals` | `proposals` | `proposals.yml` (Wednesdays) |
| health checks | `indexer run --from-inputs` (or `run FILE`) | `check` | `check.yml` (every 3 h, 500 URLs) |
| publish | `indexer export` | `export` | `publish.yml` (after each successful check run; on push changing `src/indexer/publish/`; Mondays; manual) |
| statistics page | `indexer stats` | `stats` | `publish.yml` (after export, before the pushes) |
| retention | `indexer cleanup` | `cleanup` | `cleanup.yml` (daily) |
| embedding sets | `indexer embeddings [NAME ...]` | `embeddings` | `embeddings.yml` (on push changing a set's source or `Dockerfile`; manual) |
| sentence clusters | `indexer clusters --posts DIR` | `clusters` | `clusters.yml` (Mondays; manual) |
| delete listed URLs | `indexer undo data/undo.txt` | `undo` | `undo.yml` (on push changing `data/undo.txt`; manual) |
| start over (all data) | `indexer drop-tables --yes` | `drop-tables` | `drop-tables.yml` (manual, typed confirmation) |

## Decisions made by the user (keep them)

**[asked]** means the user asked for it. **[agreed]** means it was proposed to the user and they
agreed. Don't change, undo or work around any of these without asking the user.

**Working rules**
- **[agreed]** Commit each verified step to `develop`. Push only when asked. There is no `main` branch yet.
- **[asked]** Never run MiniLM, Docker builds or test suites on the user's Pi without asking
  (undervoltage shut it down).
- **[agreed]** **Agree any selection or quality heuristic with the user before implementing it.**
- **[asked]** Proposal review criteria (what to accept or reject) live only in
  `prompts/review-proposals.md`, never in this file.

**Inputs**
- **[agreed]** Sources are unpinned and API-free. `data/sources.toml` lists raw URLs on a branch
  (`urls`) and/or repo paths (`files`, globs allowed), each with an SPDX license from `[licenses] ranking`.
  A failing source is skipped with a warning; the command exits 1 only if every source failed.
- **[agreed]** `inputs` is append-only. A URL moves only to a strictly more permissive source,
  which is what makes unpinned sources safe. The only deletions are:
  - data changesets the user asks for
  - `drop-tables` (only the names in `db.OWN_TABLES`)
  - **[asked]** `undo`: deletes the exact URLs in `data/undo.txt`, as written and in canonical form,
    from inputs, health_checks and feeds, in one transaction
- **[agreed]** No quality filtering of inputs: inputs are candidates, and publishing is a separate
  responsibility. Don't bring back an unfiltered crawl import (the former `discover`).
- **[agreed]** `[exclude] domains` is matched by registrable domain, at load and in proposals.
- **[agreed]** `[commoncrawl] exclude_keywords` applies to Common Crawl only: never to curated lists,
  submissions, load or export.
  - **[asked]** A feed is dropped for one such word as a whole word in its title, or for 3 or more
    in its subtitle, posts and categories together.
- **[agreed]** `data/submissions.txt` is the last source.
- **[agreed]** Common Crawl inputs: source = the WAT file URL, license `LicenseRef-CommonCrawl-ToU`
  (ranked last). Nothing is retried: no WAT download retries and no feed check retries.

**Proposals** (details: DEVELOP.md "Proposals")
- **[asked]** One name: `proposals` everywhere. "Survivors" only describes the rule. Old
  `.../data/survivors` sources map to the `data/proposals/` entry (`site.source_of`).
- **[asked]** `indexer proposals` **proposes, never inserts**. Each run writes
  `<yyyymm>/<dd-HHMMSS>.{yaml,opml,summary.md}` (UTC) to a new orphan branch `proposals-<timestamp>`:
  - one commit, never a reused branch
  - **no pull requests**, because a PR keeps its commits on GitHub for good
  - the operator reviews on the branch, squash-merges it into `proposals` by hand, and deletes it
- **[asked]** The orphan branch `proposals` holds `data/proposals/` and `training.toml`, so develop
  doesn't grow:
  - it has no workflows
  - workflows mount only its `data/proposals/` into the container (no .git, no token)
  - commits are made on the runner
  - **[agreed]** The source reads every file and loads only `accept: true`. There is no index or
    accepted list until reading every file gets slow.
- **[asked]** The file is YAML: one document per feed, written with `yaml.safe_dump` and read with
  `yaml.safe_load_all`.
  - Untrusted text is flattened to one line, and none of it reaches the summary file.
  - Fields that are evidence only are never stored: categories, authors (names only, never an
    email address), post links, `sponsored`, `future_dated`.
  - `learn: false` keeps a feed out of training.
  - Feeds left at `accept: false` count as known and are not proposed again.
- **[asked]** Model review (`indexer review`, `prompts/review-proposals.md`): Haiku with **no
  tools**, from an empty temp directory, in batches.
  - Each answer line is `<url> | who: … | for: … | <verdict>`, with the note before the verdict.
  - The answer is untrusted: only accept/learn/reason lines are edited, all or nothing.
  - unsure = `learn: false`.
  - Tests use a fake reviewer, never claude.
- The proposal filters and URL rules (DEVELOP.md lists them all) were each agreed with or asked for
  by the user. Main points:
  - **[agreed]** one random 25 MB WAT slice from the crawl closest to 5 years ago
  - **[asked]** the URL-shape rules
  - **[agreed]** no forums, wikis, comment or category feeds
  - **[asked]** at most 10 URLs per site, shortest first
  - **[agreed]** only English (`en` the only detected language; what the feed declares is not read)
  - **[agreed]** a title and an item in the last 243 days
  - **[asked]** ≥ 1,000 characters of text in the 3 recent posts
  - **[agreed]** the simple spam rules (false positives are fine: Common Crawl is vast)
  - **[agreed]** https today
- **[agreed]** Rejected as too complex: detecting one feed in several formats by its items. Only
  the URL rules handle that.
- **[agreed]** Proposal filter: TF-IDF and a numpy logistic regression on reviewed files
  (`training.toml`). This is the agreed quality heuristic for proposals.
  - **[agreed]** binary labels (`accept`); `reason` is an unused note
  - **[agreed]** the model is cached in git-ignored `data/models/`, never committed
  - **[asked]** it orders the proposals and drops none
- Open: a takeover guard; storing the proposal checks.

**Checking**
- **[agreed]** Future item dates (more than `feed.FUTURE_MARGIN`, 1 day, ahead) are ignored, not
  punished. If every date is in the future, the feed has no date.
- **[agreed]** Batches take the most outdated inputs: never checked first, then the oldest; ties are
  random. The cooldown is 1440 minutes.
- **[asked]** Nothing slow on the event loop: DNS lookups in their own pool, CPU work in `runner._cpu`.
- **[agreed]** Language comes from fastText on each item; what the feed declares is never read.
- **[agreed]** Topics come from MiniLM over the English items plus the title and subtitle, against
  `data/topics/topics.txt`.
  - **[asked]** Precision first: thresholds favour right topics over more topics.
  - **[agreed]** Authors' tags are evidence only, never stored.
  - **[asked]** Fallback: the first label of the newest labelled English item.
  - Names about blogging itself, or names that match everything, stay out of topics.txt.
- **[asked]** Embedding sets share one layout (`data/embeddings/<name>.{npy,json}`) and are never
  edited by hand.

**Publishing**
- **[agreed]** A feed is listed with a successful check in the last 180 days and an item in the
  last year.
  - **[agreed]** Everything published is about topics: no tags; languages only in previews.
  - **[asked]** Every topic with a feed gets a page; there is no cap by default.
  - **[agreed]** At most 200 rows on a topic page.
- **[agreed]** No Markdown in the output except SPEC.md. The website is HTML in `output/docs/`,
  served by GitHub Pages from the `output` branch: pages that rank, links to feedrule.com without
  GitHub's nofollow, and any thin-content risk kept off feedrule.com.
  - **[agreed]** Topic pages under 3 feeds: `noindex` and not in the sitemap.
  - Data files stay outside `docs/`, linked on raw.githubusercontent.com.
  - The `output` branch is force-pushed as one orphan commit.
- **[asked]** Pages may need JavaScript. Still no framework and no build step.
- **[asked]** Preview page: accepts only a 64-hex `sha`; builds the page with textContent only.
  - **[asked]** A preview keeps no source URL.
- **[asked]** Topic page source selector: filters the rows only, never OPML or links.txt.
- **[asked]** feedrule.com's icon goes at the row's top right, never before the title (it read as the
  feed's own logo).
- **[asked]** Review page: Accept / Reject / Unsure; Download or Copy the edited file.
  - **[asked]** Reject has no reason.
  - **[asked]** No localStorage, only a beforeunload warning.
  - YAML is parsed with the vendored js-yaml 4.1.0 (checksum checked).
- **[asked]** Home page sources table: exact tracked and listed counts per source.
- **[asked]** Statistics page: a snapshot of what exists (database aggregates and the export). No
  history, and no feed named; a generator or domain is shown only for groups of ≥ 20 feeds.
  - **[asked]** "By domain": working feeds per registrable domain of their URL.
  - **[asked]** Not shown, by the user's choice: feed kind, posting weekdays, languages, largest
    topics, sources, response times.
- **[asked]** Posts branch: one file per feed, `{url, posts}`.
  - No check date, so the same posts give the same bytes.
  - Never force-pushed; export never deletes a file.
  - The container never sees .git or a token.
- **[agreed]** Sentence clusters go to the `binaries` branch (no history, each workflow replaces
  only its own folder), never to develop.
- **[agreed]** Cleanup keeps:
  - each URL's latest successful check
  - 8 months of failed checks (it refuses fewer than 7)
  - recent posts for 3 days only

  Over 300 MB it opens an issue, created on the runner.

## Stack and conventions

- Layout: DEVELOP.md "Development". `cli/` has one module per command (`NAME`, `HELP`,
  `add_arguments`, `run`), and commands stay thin. `db/` holds all SQL (`sql/`, one statement per
  file). `db/models.py` must match the schema (a test checks it). `proposals/wat.py` imports
  nothing from indexer. `text/` has no RSS and no database.
- Python 3.13 with **uv** (commit `uv.lock`), ruff, type hints everywhere, `mypy --strict src`.
- Tests: pytest with a local server, fake DNS and synthetic files. **Tests never touch the
  network.** Database tests run only with `INDEXER_TEST_DATABASE_URL` set.
- Pin exact versions for images and actions (actions by commit SHA). This machine is aarch64, so
  pick images that publish arm64. Liquibase's Dockerfile adds a pinned, checksummed JDBC driver:
  bump the image, driver and checksum together.
- Liquibase owns the schema (`src/indexer/db/liquibase/changelog/changes/NNN-*.yaml`).
  - **Never edit an existing changeset; add a new one.**
  - `001-schema` squashes the former ones (**[asked]**, on reset databases). Squash or edit only
    when asked. On a database with data, a squash needs a new id, a MARK_RAN precondition and a
    schema dump diff.
- compose.yaml: the app services share the `x-indexer` anchor (read-only root, no capabilities,
  no-new-privileges). The local password is only in a git-ignored `.env`; settings are overridden by
  env.
- Workflows run `docker compose run --rm --no-deps -T`.
  - Permissions: `contents: read`, except publish and proposals (`write`) and cleanup
    (`issues: write`); `persist-credentials: false`.
  - One shared concurrency group, except publish (read-only on the database, its own queued group)
    and embeddings.
  - Supabase goes through the IPv4 session pooler.
- All DB writes share one connection; `Database` serializes them with a lock.
- `SPEC.md` is copied into the output; keep it in sync with export (a test checks it).
- `error` identifiers live in `src/indexer/errors.py`.

## Security rules (all URLs are untrusted)

1. Only `http://` and `https://`. Reject URLs with credentials (`user:pass@`) or a port other than 80 or 443.
2. Connect only to public IPs. Reject the host if **any** address DNS returns is non-public: private, loopback,
   link-local (including 169.254.169.254), Azure's 168.63.129.16, CGNAT 100.64/10, multicast, reserved,
   unspecified, IPv6 ULA and link-local, and IPv4-mapped or NAT64 forms of these. IP literals get the same check.
   **The check must run on the exact address the socket connects to**: a guarded resolver inside the aiohttp
   connector with the DNS cache off, plus a socket-factory check. Never resolve, check, and then let a client
   resolve again (DNS rebinding / TOCTOU). Applies to every redirect hop.
3. At most 3 redirects, followed by hand; rules 1 and 2 on every hop; relative `Location` resolved; https→http
   allowed.
4. Limits: 7 s deadline per fetch (redirects included), 3 s connect timeout, 5 MB body cap **after decompression**
   (gzip bombs fail), header size cap, GET only, no cookies, proxy env vars ignored, honest User-Agent.
5. Parse XML with defusedxml (no DTD loading, no entity expansion). Ignore Content-Type.
6. Concurrency: 20 fetches in total by default, 50 in check.yml (`--concurrency`), at most 2 per host.
7. A failure never stops the run. Every URL gets exactly one row, with an error identifier if it failed.
8. Text from feeds is untrusted wherever it is published: escape it (HTML, Markdown, XML). Only
   http(s) URLs become links. URLs found in content are stored, never fetched.

## Schema (details in DEVELOP.md)

- `inputs`: url PK, source, source_license, first_seen_at, last_checked_at.
- `runs`: id, started_at, finished_at.
- `health_checks`: per-check data only; keep rows small (~330 bytes with indexes); unique
  (url, run_id); `recent_posts` kept for 3 days.
- `feeds`: the latest metadata per URL, replaced on a parsed check and kept on failure. Descriptive
  fields use Atom names.

## Commands

- `docker compose up -d postgres && docker compose run --rm liquibase`
- `uv run pytest`, `uv run ruff format . && uv run ruff check .`, `uv run mypy --strict src`
- `docker compose build` after code changes, before running services.

## Required tests

Each blocked IP range; the DNS rebinding case (public IP first, private IP on the next call, and no connection
is ever made to the private IP); too many redirects; a redirect to a private IP; an oversized body; a gzip bomb;
the scheme, port and credentials checks.
