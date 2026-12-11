# Published lists

`indexer export` writes the data files: `output/topic/<slug>/` (`feeds.opml`, `links.txt`),
`output/topic/topics.txt` (topic names, most feeds first), `output/all/` (`links.txt`, `feeds.opml`:
every listed feed) and `output/previews/` (one JSON file per listed feed, for a client-side search
page: fetch a topic's `links.txt`, then the previews of the results shown; see
`export.preview_path` and `export.render_preview`). `links.txt` files are most recently active
first. The feeds' recent posts are not in the output: with `--posts-dir` (a checkout of the
`posts` branch) export writes one file per feed there (`export.posts_path`,
`export.render_posts`: the feed URL and the posts; the same posts give the same bytes, so git sees
no change) and never deletes one, so a feed keeps its latest
posts after cleanup clears them from the database. Each preview's `posts_url` links to that file
(`--posts-url`, default `https://raw.githubusercontent.com/feedrule/indexer/posts/`), or is null. It also writes the website, `output/docs/` (`src/indexer/publish/site.py`): `index.html` (the 50 largest
topics, a search box over all of them, and the sources with their license and exact listed counts: export reads
`Database.inputs_by_source`),
`topic/<slug>/index.html` for every topic (the 200 most recently active feeds, each with a
feedrule.com link prefilled with the feed, a Preview link and its other topics),
`preview/index.html` (one page for every feed: `preview/?sha=<SHA-256 of the feed URL>`; its
script accepts only 64 hex characters, fetches the feed's preview from `--data-url` and its posts
file from `--posts-url`, builds the page with `textContent` only and links only http(s) URLs;
`noindex`, not in the sitemap), `review/index.html` (the proposal review page, see [Proposals](03-proposals.md); `noindex`,
not in the sitemap), `js-yaml.min.js`, `style.css` and `feedrule.svg` (package data:
`src/indexer/publish/style.css`, `src/indexer/publish/feedrule.svg`), `googleb49cf20fcade157e.html`
(Google Search Console's ownership proof, copied as is from the package), `sitemap.xml` and `.nojekyll`. Topic pages with fewer than 3 feeds are marked `noindex` and left out of
the sitemap (near-empty pages would count as thin content); they are still linked and searchable. The sitemap has 25 URLs at most:
the index, stats and API pages, and the hand-picked topics in `src/indexer/publish/sitemap-topics.txt`
(22 at most, in that order; one missing or under 3 feeds is skipped). Other topic pages are indexable and
found through links. Pages link
`style.css?v=<hash of its content>`, so browsers load a changed stylesheet at once. GitHub Pages
serves the `output` branch's `/docs` folder; the pages link the data files on
raw.githubusercontent.com, so they don't count toward the Pages size limit. `--site-url` (default
`https://feedrule.github.io/indexer/`) is used for canonical links and the sitemap; `--data-url` for the data links. There is
no Markdown in the output except `SPEC.md`.

The files are described in `SPEC.md`, the listing rules in the [README](../README.md#which-feeds-are-listed). The
limits are options: `--top-topics` (default: all), `--success-days`, `--item-years`. A topic's `<slug>` is its name with `+`
spelled `plus` and `#` spelled `sharp` (`export.topic_slug`). Titles and
URLs come from the feeds: the pages are Jinja templates (`src/indexer/publish/templates/`) with
autoescaping on, the OPML is escaped by hand, and only http(s) URLs become
links (a site URL could be `javascript:`); feed and site links are `rel="nofollow"`. `SPEC.md`,
the hand-written description of the data files (not the site's pages) at the repository root, is copied into the output
(`--spec`; the compose `export` service mounts it read-only). The output directory is cleared on
every run, but only if it is empty or holds the `.indexer-output` marker, so a wrong path cannot
wipe anything else.

**The website.** `site.py` only prepares the data; the Jinja templates (base, index, topic,
preview, review, stats, sitemap) have autoescaping on and `StrictUndefined`. No front-end
framework and no build step: small inline scripts only (the index's search box: a topic filter over an inline
JSON list and, with text, a feed search over `docs/search/` (`indexer search-index`, a proof of
concept; its tokenizer must match `search.words`, see `tests/fixtures/search_words.json`); on topic pages "Show more", 20 rows at first then 20 more per click,
`site.SHOWN_ROWS`, and the source selector, shown when the page's 200 rows come from 2 or more
`site.SOURCES` entries (or Unknown), with counts, `site.page_sources`; it filters the rows, not
the OPML or links.txt). Colours are feedrule.com's (Tailwind zinc and orange), light and dark.
The header links the GitHub repository ("Open source"). A feed row: title
and "Website" go to the feed's `site_url`, else its domain's home page; the subtitle line is at
most 200 characters and left out when it repeats the title (`site.subtitle_line`); the other
topics (`site.other_topics`) link to their page when published. feedrule.com's icon sits at the
row's top right, last in the cell, labelled "Email digest by Feedrule", linking to
`https://feedrule.com/?feed=<feed URL, percent-encoded except : and />` (`site.feedrule_link`; not
nofollow). Untrusted text is escaped and only http(s) URLs become links (`site.safe_href`). The
index doesn't link the `all/` files (too big); its sources table is `site.SOURCES`, updated with
`data/sources.toml`, with exact counts (`site.source_counts`), most listed feeds first, and an Unknown row (last) when some inputs
or feeds match no entry. A preview's `source` is that entry (`site.source_of`), else `{null,
license}`, and null for a feed not in inputs; previews hold no source URL. The preview page cuts
post descriptions at `site.EXCERPT_CHARS` (300), says so when a feed is not listed or has no saved
posts, and links the source name to the index's `#sources` table. The index keeps its search box
in the address (`?q=`, so searches can be shared) and links each result's preview with
`&highlight=<query>`: the preview page marks the query's words as the search matched them (its
word splitter is a copy of the index's).

Posts files are overwritten by each check's posts, not merged across checks.

```sh
mkdir -p output posts && HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm export
```

`publish.yml` force-pushes `output/` as a single fresh commit to the `output` branch, which never
accumulates history. It runs right after each successful check run (`workflow_run`, which uses the
file as it is on the default branch), on a push to develop that changes `src/indexer/publish/`, on
Mondays as a fallback, and when started by hand (Actions → publish → Run workflow). It only reads the database.
Before that it checks out the `posts` branch, moves its `.git` aside so the container only gets
the files, and after the export commits what changed and pushes it normally (never forced), before
the output, so a preview never links a missing file. Runs queue in one concurrency group, so two
pushes never race.

`compact-posts.yml` keeps the `posts` history short: daily, when the branch has more than 10
commits, it force-pushes one commit with the same files (the tip's tree) in their place. Nothing
reads that history (previews, search and clusters use the tip). It is plain git on the runner,
no container: a shallow fetch of the last 11 commits, `git commit-tree` and a
`--force-with-lease` push on the fetched tip, in publish's concurrency group, so a publish's
posts are never overwritten. GitHub frees the old objects later, by its own garbage collection.
Measured on 26 commits (3 days, 35k files): 47.8 MiB packed with history, 44.2 MiB as one
commit, as git stores a rewritten posts file as a small delta.

## Statistics

`indexer stats` runs after `indexer export` and `indexer search-index` (publish.yml, before the pushes) and adds
`output/docs/stats/index.html` and `output/stats.json` to its output (`src/indexer/publish/stats.py`,
`templates/stats.html`). It reads only what exists: aggregates from the database (`Database.stats`:
`sql/stats_checks.sql` over each URL's latest successful check in `--success-days`, `stats_outcomes.sql`
over the last 7 days of checks by outcome (the error, or OK (fetched), or OK (no updates) for a 304), `stats_generators.sql`, `stats_domains.sql`, `stats_inputs.sql`,
`stats_last_checked.sql`: the inputs by the age of their last check; `stats_rate_limited.sql`: the
rate-limited checks of the last 7 days by domain, named for domains rate-limited more than 3 times; and the database's size per table as `cleanup` reports it), the
export's `previews/` and `topic/topics.txt` (the listed feeds, the topics, and the listed feeds in a
published topic), and the search index's `ids/` (the searchable feeds; `–`
when there is no index). Its "Published files" section gives the sizes of the files as written
(before Git compresses them): the output branch, the site (`docs/`, against the 300 MB limit), the
search index, and the posts branch's `data/posts/` (`--posts-dir`, mounted read-only; `–` without it);
then, for the search index's word shards, id lists and `shards.json`: the count, smallest, median,
mean and largest file, and the largest gzipped (against the 100 KB limit on fetched files).
The page opens with a table of contents linking every `h2` (the top-level sections) by its `id` (a test checks none
is missing). Export lists the page in the sitemap and links it from
every page's links (`base.html`: GitHub, Feedrule, Statistics, API, Dataset, written once and shown
in the top bar on wide screens, under a script-free Menu (`<details>`) with what each is on narrow ones).
Every page's footer gives the oldest and newest of the listed feeds' latest
checks, whatever their outcome ("Checked between 02-NOV-2026 and 01-DEC-2026": UTC dates;
`stats.json` keeps them as YYYY-MM-DD; `inputs.last_checked_at`): a feed
that keeps failing is still tried on schedule, so it cannot hold the oldest date back for up to
`success_days`, but its published data is from its last successful check. Export takes them
from the listed feeds, and `indexer stats` from `stats_indexed.sql` (the same rule, so it takes
`--item-years` too) into `stats.json`'s `indexed`. The API page (`docs/api/`, `templates/api.html`) is a tutorial, linked from
`SPEC.md`: its examples build on each other (a test compiles them as one file), and their outputs
are made up, so they never go stale. Generator names (versions stripped, a few spellings grouped) and hosting
domains (`publicsuffixlist`, ICANN section only, so blogspot.com counts its blogs) appear in
Generators and By domain only for groups of at least 20 feeds; Rate limits names any domain
rate-limited more than 3 times in the last 7 days.

```sh
HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm stats   # after export and search-index
```
