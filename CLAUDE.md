This file is maintained by the user.
Do not modify it without prior user confirmation.

# Feedrule Indexer

A self-maintaining directory of RSS/Atom feeds: collect feed URLs (curated lists, submissions,
Common Crawl), check them regularly and securely, and publish the active ones by topic.

- README.md: for people looking for feeds (ends with a brief "How it works").
- develop/: the technical documentation (`NN-*.md`, one file per topic), with the details behind
  every rule here. No duplication between README and develop/.
- SPEC.md: the output's files and fields, for developers who want to fetch the data (API-like)
- This file: the rules to respect when changing code. Keep it short. Details go in develop/ and
  history goes in git, not here.

## State

The state is divided into 3 places, a Postgres instance on Supabase, the `output`, `posts`,
`binaries` and `clusters` branches in GitHub, and the proposals, which are not published.
In local tests, use the database service in the compose file.

## Core pipelines

All processing is done by GitHub workflows (scheduled, on push or chained),
which run the corresponding `docker compose` service.
There is no other backend server.

- The `input` pipeline inserts feed URLs into the `inputs` table.
  The sources are defined in `data/sources.toml`, which include
  curated lists maintained by other projects, and two curated
  lists maintained in this project.
  - `data/submissions.txt`: User-submitted feeds.
  - `data/proposals` from the `proposals` branch with `accept: true`.
- The `check` pipeline selects the never-checked and oldest-checked feeds from the `inputs` table,
  runs the health checks on them (live and active), and assigns them languages
  (using fastText) and topics (the labels of the kept clusters their English sentences fall in,
  using MiniLM).
  It inserts the check result in the `health_checks` table for each success and failure.
- The `publish` pipeline publishes the files in the `output` and `posts` directory,
  which contain the GitHub pages site and other data assets. It takes feeds that are live and active only.
  It also builds the search index (`search-index`) from the `output` and `posts` branches.
- The `proposals` pipeline picks a random Common Crawl WAT file from around 5 years ago, reads a
  small part of it, collects URLs advertised as feed in the headers, performs various
  checks on them, and then proposes them in an orphaned branch named `proposals-<timestamp>`,
  intended to be merged into `proposals` after a review by an LLM or a human.
  We pick an old crawl because an old feed passing the check today is evidence that the
  feed survives the test of time.
  The checks filter out based on the feed URL format (it has to look like a feed),
  the feed activity (published recently) and other content quality checks (heuristics + inference).
  The proposal files are `<yyyymm>/<dd-HHMMSS>.{yaml,opml,summary.md}`.
  Each feed in the `.yaml` file has a `score` by the TF-IDF + logistic regression model
  that learns from the old decisions on proposals.
  
## Miscellaneous pipelines

- `drop-tables` deletes all tables in the database after confirmation.
- `cleanup` deletes rows and columns from the database that are no longer needed.
- `undo` un-indexes feeds that should not have been added (a URL still in a source comes back).

The `clusters` branch holds the kept clusters (centre, label and match similarity only), edited by
hand and never force-pushed. The check, proposals and publish pipelines read it.

## Constraints

1. **Scale:** Implementation must account for maintaining 200k active feeds.
1. **GitHub:** Repository size stays under 1 GB, individual file size stays under 50 MB,
   published site stays under 300 MB, even with 200k active feeds.
1. **Frontends:** Files intended to be fetched by frontends must stay below 100 KB, estimated
   compressed size.
1. **Supabase:** Database stays under 500 MB as a hard limit, preferably under 300 MB.
1. **LLMs:** Do not pass large corpus of text from the feed input/output into Opus without asking
   the user and having their confirmation first.
1. **Pull requests:** Pull requests cannot be pruned. The source branch history stays, and no force push can
   eliminate that size. Do not use them for proposals.
   
## Decisions

Don't change, undo or work around any of these without asking the user.

**Working rules**
- Commit each verified step to `develop`. Push only when asked. There is no `main` branch yet.
- Never run training or inference locally on more than 10 items without asking the user first
  (workflows are fine).
- Agree any selection or quality heuristic with the user before implementing it.
- Proposal review criteria (what to accept or reject) live only in
  `prompts/review-proposals.md`, never in this file.

**Inputs**
- `inputs` is append-only (except `undo`, `drop-tables` and changesets the user asks for); a URL
  moves only to a strictly more permissive source.
- No extensive quality filtering when loading inputs. Inputs are candidates.
  We publish based on health checks, not inputs alone.
  Checking and publishing are separate responsibilities.
- `[commoncrawl] exclude_keywords` applies to Common Crawl only.
  A feed is dropped for one such word as a whole word in its title, or for 3 or more
  in its subtitle, posts and categories together.
- Common Crawl inputs: source = the WAT file URL, license `LicenseRef-CommonCrawl-ToU`
  (ranked last). No WAT download retries and no feed check retries.

**Proposals** (details: develop/03-proposals.md)

- Proposals were initially named "survivors".
- When the user asks you to review a proposal, run `uv run indexer review-cycle FILE` in a
  checkout of its branch: Haiku reviews every feed, then Opus double-checks Haiku's accepts and
  the rejects with the highest `score`, each pass committed and pushed to that branch.
  Do not review with models by hand, and do not burn tokens on other models. Feeds can be large.
- When the user asks you to measure the AUC of a reviewed proposal, use `scripts/proposal_auc.py`,
  which just looks at the `score` and `accept` fields.
  Do not re-run the TF-IDF and a numpy logistic regression code unless the user confirms first.
- For unit tests, use a fake reviewer, never Claude.
- The proposal filters and URL rules are listed in develop/03-proposals.md.
- Proposal score: Each feed in the proposal using TF-IDF and a numpy logistic regression,
  which is trained on past decisions on proposals defined in `training.toml`
- The score is not enough to filter out feeds, but it is useful for sorting the feeds within
  a proposal.

**Checking**
- Future item dates (more than `feed.FUTURE_MARGIN`, 1 day, ahead) are ignored, not
  punished. If every date is in the future, the feed has no date.
- Topics:
  - Precision first: thresholds favour right topics over more topics.
  - Topics are assigned per English recent post (the ones the posts branch publishes): a
    non-filler label of the kept clusters that a sentence falls in, kept only if the whole post
    is also near it (among its 5 nearest clusters); at most 3 per post. A feed's topics are its
    posts' topics put together, each once, with no further processing (at most 9). No authors'
    tags, no feed title or subtitle, no fallback.
  - Topic names change only on the `clusters` branch (relabel, merge, keep new clusters).
  - The cluster centres belong to the pinned MiniLM: changing the model means clustering again.

**Publishing**
- A feed is listed with a successful check in the last 180 days and an item in the
  last year.
- Consider using `nofollow` on templates that produce a large number of links.

- Topic pages under 3 feeds: `noindex` and not in the sitemap.
- Data files stay outside `docs/`, linked on raw.githubusercontent.com,
  except the search index (`docs/search/`).
- The `output` branch is force-pushed as one orphan commit.
- feedrule.com's icon goes at the row's top right, never before the title,
  so it doesn't read as the feed's own logo.
  
- Statistics page: a snapshot of what exists (database aggregates and the export). No
  history, and no feed named.

- Posts branch: one file per feed, `{url, posts}`.
  - No check date, so the same posts give the same bytes.
  - Export never deletes a file.
  - The container never sees .git or a token.

- Search (experimental): a static index, no backend.
  - Sharded JSON: word -> feed ids in up to 5 lists by points (1, 2-3, 4-7, 8-15, 16+),
    delta-encoded; ids -> URL SHAs.
  - Only feeds with a posts file are indexed.
  - The site's word splitters must match `search.words` (`tests/fixtures/search_words.json`).
  - Ranking: the sum of the query words' IDF times the weight of the feed's list (0.2-1), then
    exact before prefix, then most recently active.
  - `?q=` on the home page shares a search; `?highlight=` on the preview page marks its words.
- API page (`docs/api/`): a tutorial, linked from SPEC.md; its examples build on each other
  (a test compiles them) and its outputs are made up.

## Stack and conventions

- Layout: develop/09-development.md. `cli/` has one module per command (`NAME`, `HELP`,
  `add_arguments`, `run`), and commands stay thin. `db/` holds all SQL (`sql/`, one statement per
  file). `db/models.py` must match the schema (a test checks it). `proposals/wat.py` and
  `search.py` import nothing from indexer. `text/` has no RSS and no database.
- Python 3.13 with **uv** (commit `uv.lock`), ruff, type hints everywhere, `mypy --strict src`.
- Tests: pytest with a local server, fake DNS and synthetic files. **Tests never touch the
  network.** Database tests run only with `INDEXER_TEST_DATABASE_URL` set.
- Pin exact versions for images and actions (actions by commit SHA). This machine is aarch64, so
  pick images that publish arm64. Liquibase's Dockerfile adds a pinned, checksummed JDBC driver:
  bump the image, driver and checksum together.
- Liquibase owns the schema (`src/indexer/db/liquibase/changelog/changes/NNN-*.yaml`).
  - **Never edit an existing changeset; add a new one.**
  - `001-schema` squashes the former ones (on reset databases). Squash or edit only
    when asked. On a database with data, a squash needs a new id, a MARK_RAN precondition and a
    schema dump diff.
- compose.yaml: the app services share the `x-indexer` anchor (read-only root, no capabilities,
  no-new-privileges). The local password is only in a git-ignored `.env`; settings are overridden by
  env.
- Workflows run `docker compose run --rm --no-deps -T`.
  - Permissions: `contents: read`, except the workflows that push here (publish, train:
    `write`) and cleanup (`issues: write`); `persist-credentials: false`, except where proposals
    pushes its branch (a deploy key).
  - One shared concurrency group (`indexer-db`), except publish and proposals (read-only on the
    database, their own queued groups).
  - Supabase goes through the IPv4 session pooler.
- All DB writes share one connection; `Database` serializes them with a lock.
- `SPEC.md` is copied into the output; keep it in sync with export (a test checks it).
- `error` identifiers live in `src/indexer/errors.py`, and those of a failed fetch or a body that is
  not a feed in the library.
- The guarded fetcher and the feed parser are our library `feedrule-rss-client`
  (github.com/feedrule/rss-client), pinned to a release. The library reports what a feed says; our
  rules on it (caps, future dates, excerpts) stay in `check/feed.py`. Fetch with `net/fetch.py`'s `fetch_config`, which sets our User-Agent.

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
   The one exception: a post's `description_html`, sanitized by nh3 with an allowlist
   (`check/post_html.py`) and cleaned again on export. The preview and topic pages
   (`templates/posts.js`) rebuild it element by element from an inert parse, never insert it as
   HTML, and show only https images.
9. Feed text given to an LLM (proposal review) goes to a model with no tools; its answer is
   untrusted and only edits accept/learn/reason lines, all or nothing.

## Schema (details in develop/07-data-model.md)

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
the scheme, port and credentials checks; XML with entity declarations or external references. They are in `feedrule-rss-client`, with the code they test.
