# Development

How indexer works, how to run it, and how it is deployed. What the lists are, which feeds get
listed and where they come from are in the [README](README.md); this file doesn't repeat them.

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

## Inputs

The `inputs` table holds every feed URL to check, one row per URL. It only grows: nothing ever
deletes from it, so a broken or truncated upstream list adds nothing harmful and removes
nothing.

| column | meaning |
| --- | --- |
| `url` | the feed URL, in the form the checker validates (primary key) |
| `source` | where it was found: the list file's URL, or the Common Crawl file |
| `source_license` | that list's license (an SPDX id) |
| `first_seen_at` | when the URL was first loaded |
| `last_checked_at` | when it was last checked; `null` means never |

### Curated lists: data/sources.toml

`data/sources.toml` names the lists, each with its license and the URL(s) of its list file(s):

```toml
[[source]]
name = "kagi-smallweb"
license = "MIT"
format = "lines"                    # or "opml", or "proposals" (the proposal YAML files)
homepage = "https://github.com/kagisearch/smallweb"
urls = ["https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt"]
```

The URLs point at a branch, not a commit, so each load reads the lists as they are today and
new feeds arrive without anyone editing the config. A source can also use `files`, paths in this
repository relative to `data/sources.toml`, read from disk. Files are downloaded with the
guarded fetcher; OPML is parsed with defusedxml, falling back to reading the `xmlUrl` attributes
when a hand-edited file is not well-formed (common). URLs are validated with the checker's
scheme, credential and port rules.

- **Licenses.** A URL found in several lists is credited to the most permissive one, by the
  `[licenses] ranking` (on a tie, the source listed first). Re-loading only moves a URL to a
  strictly more permissive source. Only openly licensed lists are used.
- **Exclusions.** Feeds on the registrable domains in `[exclude] domains` (and their subdomains)
  are never loaded.
- **Failures.** A source that fails (file gone, malformed) is skipped and reported, and the
  others still load. In GitHub Actions a skipped source is a warning annotation on the run; the
  command fails only if no source could be read.

The sources and their licenses are listed on the [site's home page](https://feedrule.github.io/indexer/#sources) (`site.SOURCES`).

### Submissions

`data/submissions.txt` is an ordinary source (`files = ["submissions.txt"]`), listed last in
`data/sources.toml` so a feed that is also in another list keeps that list as its source.
`uv run pytest` checks that every line of it is a valid, unique URL.

### Proposals: feeds that survived from an old crawl

`indexer proposals` looks for feeds that have lasted, and **proposes** them for review rather
than adding them. It picks the crawl that ended closest to `--years-ago` (5) years ago and
downloads the first `--slice-mb` (25) MB of one random WAT file with a range request,
dropping the record cut off at the end. [Common Crawl](https://commoncrawl.org)'s WAT files record
the `<link>` elements of every crawled page; `indexer proposals` reads the feeds each page advertises with
`<link rel="alternate">`, validates them like any input and applies `[exclude] domains`. It never
takes a WordPress category, tag or author feed (`/category/news/feed/`, a subset of the main feed)
or a comment feed (WordPress `/comments/feed/` and `?feed=comments-rss2`, Blogger
`/feeds/comments/` and `/feeds/<post id>/comments/`). Every `http://` link is tried as `https://`.
A link must also **look like a feed URL** (`feed_links.py`): at most 256 characters, at most 7
slashes in the path and 25 characters in a path segment, none of the rejected patterns (a dated
path like `/2021/04/`, `comments`, `alt=rss`, ...), and what follows the host one of the accepted
shapes (`/feed/`,
`/rss.xml`, `/atom.php`, `/<one segment>/feed/`, ...). Forums and wikis are dropped too: "forum" or
"forums" as a host label or path segment (`forums.example.com`, `/forum/`, `-forums/`, but not
`hightechforum.org`), `feed.php` (DokuWiki, phpBB), `app.php/feed` (phpBB), `syndication.php`
(MyBB), `type=rss;action` (SMF), Invision Community's `/rss/public` and `/rss/<n>-…`, BuddyPress's
`/activity/feed` and Digital Commons'
`/recent.rss`; their feeds are mostly edits, replies, sign-ups and papers. These rules are applied
again to the URL a feed is served from after redirects (`unwanted_url`). So are feeds on
the top-level domains Freenom gave away (`.tk`, `.ml`, `.ga`, `.cf`, `.gq`), mostly spam.
WordPress's feed in another format (`/feed/atom/`, `/feed/rss2/`, `/feed/rss/`, `/feed/rdf/`) is
read as its main feed, `/feed/`, so a feed already known or proposed isn't proposed again in
another format. These
rules only look at the URL and live in `feed_links.py`; the rules below need the checked feed and
live in `filters.py`. Feeds outside those
shapes are dropped (FeedBurner among them), except the main feeds of platforms without a feed
word in the path: Blogger `/feeds/posts/default`, WordPress without pretty links `/?feed=rss2`,
Joomla `?format=feed&type=rss`, SPIP `spip.php?page=backend` and `backend.php`, Wix `/blog-feed.xml`, Hugo `/index.xml` (at the root only: deeper, it is a tag,
category or section feed), Bear Blog `/feed/?type=rss`, Pika `/posts_feed`, MkDocs blog
`/feed_rss_created.xml` and `/feed_rss_updated.xml`, Pelican `/feeds/all.atom.xml` and Medium
`/feed/@user`. Google Web
Stories feeds (`/web-stories/`) are dropped, and so is the page's own feed (the page URL followed
by `/feed`, a post's comments) when the page offers another. Session parameters (`sid`,
`PHPSESSID`, `jsessionid`, ...) are removed. A feed is skipped, unchecked, when any page
advertising it links a phone number (a `tel:` link, `feed_links.Advertisers.tel`): that marks a
business, clinic, council or club, and none of the 32 such feeds that reached review by
2026-12-02 was accepted (agreed 2026-12-02; the summary counts them as "with a phone link"). It
checks **every** remaining link, each URL once and at most 10 per site (the shortest
URLs first), today with the guarded fetcher (no retries), and of the feeds
that pass on one site it keeps the one with the shortest URL (ties by name), so one site is proposed
once. A site is the host without `www.` (not the registrable domain, which would merge the users of
shared hosts like `fc2.com` or `free.fr`). A feed is proposed only if:

- it parses, and its newest item is from the last `--active-days` (243, about 8 months) days (a
  date more than a day in the future is ignored by the parser, see `last_item_date`);
- it is **in English**: `en` is the only language detected on its items (see `language`
  below). The feed's own `<language>` is not read: WordPress says `en-US` unless the owner changes it;
- it **has a title** (the feed's description is not required: that rule, removed on 2026-11-21,
  would have dropped 1 in 7 of the listed feeds), and its recent posts' descriptions (the latest 3) have at
  least 1,000 characters in all (`filters.MIN_POST_TEXT`, asked 2026-11-28, checked after the
  junk rules below: under that a feed can't be judged. On the 737 feeds reviewed with full
  descriptions, a quarter were under it, accepted as often as the rest but mostly on their name
  alone, with 3 times as many unsure verdicts under 400 and a model AUC of 0.68-0.70 against 0.79;
  those feeds were removed from the proposal files and undone);
- neither its title nor its description names a business or an organisation ("service(s)",
  "attorney(s)", "agency", "book now", "supplies", "equipment", "shop", "company", "store",
  "consultants", "law firm", "law group", "LLC", "radio station", "station for",
  "congregation", "parish": `filters._BUSINESS_WORDS`), and its description doesn't start
  "Jobs from" (job boards). About 1 in 140 of the listed feeds would be dropped by them, mostly
  consultants' and agencies' good blogs;
- its title contains none of the `[commoncrawl] exclude_keywords` in `data/sources.toml`
  as a whole word, and its subtitle, newest posts (title and start of each) and the titles of
  its 3 most recent posts, and the categories of its posts (once per post), fewer than 3
  (every occurrence counts; accents are ignored, so "casino" matches "Casinò").
  This list is for Common Crawl only: the curated lists and submissions are not filtered by it
  (tried on their 9,048 feeds, it would flag 14: 3 adult, the rest blogs like "Budgets Are Sexy");
- none of its 3 most recent posts links to a wiki edit (`do=diff`, `rev=`, `oldid=`, `doku.php`,
  `index.php?title=`) or has `utm_` tracking parameters in its link, and no post says "appeared
  first on" or "first appeared on" (the footer of SEO plugins, common on promotional sites and
  on sites that copy other feeds), and none is WordPress's untouched sample post ("Welcome to
  WordPress. This is your first post": an abandoned or hijacked install), and no two of them have
  the same title and text (the same post published again), and no two of their descriptions
  start like an SEO meta description ("Discover", "Learn", "Explore", "Understand", "Uncover",
  "Find out": content farms), no two of their descriptions start with their own title
  (generated text), and no post says "article appeared in" (a repost from another outlet).
  These simple rules also drop some good feeds, which is fine:
  there is far more in Common Crawl than one run reads;
- it is **served over https today**: the URL after redirects is `https://` (links are tried as
  `https://`; one that redirects back to plain http is skipped);
- it is not already in a proposal file on the `proposals` branch (accepted or not) or in the
  inputs table.

Feeds already there are skipped before checking (and again after, for the URL a redirect led
to). The rest are checked in random order, 200 at a time, and the run stops once `--max-feeds`
(20) pass, so a run proposes at most 20 and stops checking early.

The proposals live on their own orphan branch, `proposals`, in `data/proposals/`, so develop
doesn't grow with them. The workflows check it out into `./proposals/` and mount only its
`data/proposals/` as the container's `data/proposals/`; locally, `git worktree add proposals
origin/proposals` does the same. The finds go to a new file per run,
`data/proposals/<yyyymm>/<dd-HHMMSS>.yaml` in UTC (for example
`data/proposals/202611/19-041105.yaml`). The file is YAML: a comment
header, then one document per feed, separated by `---`: `url`, `accept: false`, `title`, `site`
(the website the feed names, if http(s)),
`language`, `last_post` (the newest item's date), `future_dated` (`true` if some item is dated
more than a day ahead, a date that is ignored), `about` (the subtitle), `posts_read` and
`categories` (the 8 categories its authors used most on those posts, with counts), `authors`
(who wrote those posts: the 5 names on most of them, with counts; names only, an email address is
dropped; left out when no post names one; never stored), `wat` (what the pages advertising
the feed said in the crawl, `proposals/feed_links.py`: `generator` and `og_type`, their most common
`<meta name="generator">` and `og:type`; `theme`, the WordPress theme most of them load
(`/wp-content/themes/NAME/`, or `themes/pub/NAME/` on WordPress.com); each left out when unknown;
for people only, see review below), `found_in`
(the WAT file) and `recent_posts` (the 3 most recent: `link`, `date` (the item's newest date, a
UTC day), `title`, `links` (the other sites the post's HTML links to: registrable domains with
counts, at most 5, most linked first), `sponsored: true` on a post with affiliate or sponsored
links (`rel="sponsored"`, an affiliate network's domain, an Amazon `tag=` link, or a disclosure
in its text; `check/post_links.py`) and `description`, the
start of the longest description (full content over an excerpt: `content:encoded` or Atom
`content` usually beats `description` or `summary`), as lines of at most 60 characters, for
phones; the same text is stored in `health_checks.recent_posts`). `links` and `sponsored`
are never stored (not in `health_checks.recent_posts`) and no link is fetched. Untrusted text is
flattened to one line and written by `yaml.safe_dump`, which quotes anything YAML would read as
something else; files are read with `yaml.safe_load_all`.
Each workflow run commits
that file to a **new orphan branch** with the same timestamp (for example `proposals-20261119-041105`):
one commit holding only that run's files, no history,
with a **summary file** beside it (`<dd-HHMMSS>.summary.md`, also shown on the run's page) that
links to the file in GitHub's editor, gives the run's summary and the commands to merge; the
feeds themselves are only in the file, so no untrusted text reaches the summary. **No pull
request is opened**: GitHub keeps a pull request's commits for good (`refs/pull/<n>/head`), even
after its branch is deleted, so the repository could never shrink. The run also writes the proposed feeds as OPML
next to the `.yaml` file (same name, `.opml`; not read as a source), and the summary links to
it: download it and import it into a feed reader to try them while reviewing. Set **`accept: true`** on each feed you want (optionally
`reason: <reason>` on a rejected one, and `learn: false` on one the filter shouldn't learn from,
see below; a model can do a first pass, below) and commit on the branch, then squash-merge it
into `proposals` by hand and delete it (or only delete it to drop the whole batch):

```sh
git fetch origin && git switch proposals && git pull --ff-only
git merge --squash --allow-unrelated-histories origin/proposals-20261119-041105 && git commit -m "Feeds from Common Crawl, 20261119-041105"
git push origin proposals && git push origin --delete proposals-20261119-041105
```

**On the site.** `review/?p=<yyyymmdd-HHMMSS>` on the website (the summary links it) lists the open
`proposals-*` branches (GitHub's API, anonymous), loads that proposal's file from its branch over
raw.githubusercontent.com (or, once merged, from `proposals`) and shows one feed at a time, lowest `score` first (a feed without one last; the download keeps the file's order), skipping
the feeds the file already rejects (`accept: false` with a `reason` or `learn: true`, such as a model's first pass;
the download keeps them as they are): Accept
(`a`), Reject (`r`; no reason, and a reject drops any `reason` line), Unsure (`u`), Previous (`←`). "Download the file"
(or "Copy the file", to paste over the file on GitHub's edit page on the branch) gives the same file with `accept`, `learn` and `reason` set as `indexer review` sets them, only
on the feeds decided (the others keep `accept: false`, so they count as rejected); each edited
feed is read back and must differ only in those keys. Paste it on the edit page, or upload it to
the branch (same name, it replaces the file), then merge as above. Nothing is stored in the browser: a reload starts over,
and the page warns before leaving with decisions not downloaded. It parses YAML with js-yaml
4.1.0 (MIT, `src/indexer/publish/js-yaml.min.js`, `dist/` of the npm package, its sha512
integrity checked; replace the file to update it), core schema only, and shows the file's text
with `textContent`, linking only http(s) URLs.

**A first pass by a model.** `prompts/review-proposals.md` asks a model (Haiku is enough) one
question about a feed, with no tools: is it a voice worth following, people writing their own work
for anyone interested in its subject? It answers one line, `reason: … | score: N`, the reasoning
before the 1-5 score so it decides after saying why; 3 or more is an accept, 2 or less a reject
(`review.ACCEPT_FROM`), with no reason: the person double-checking adds one where it helps, and a
list of reasons to pick from pulled an earlier prompt towards fitting feeds to categories. That
earlier prompt (a who/for note, then `accept`, `reject <reason>` or `unsure`) was replaced on
2026-12-02: against the corrected decisions, the score's AUC was 0.951 against 0.945 on
`202612/02-061358` and 0.935 against 0.900 on `202612/01-212938`, which no prompt was tuned on (at
3 and above, 73 of 80 good feeds kept and 13 of 120 rejects let in, against 78 and 21). There is
no URL in the answer: the script knows which feed it asked about and adds it, so the answer for
the file is `<url> | score N: … | <verdict> -` per feed (asked to copy the URL, Haiku now and
then copied the `url:` key with it). The note is kept in the answer for whoever checks it, never
written to the file; a line corrected by hand may give a reject its reason (`reject seo`) or say
`unsure -`. `indexer review FILE`
asks it one feed per call (fixed: with several feeds in a call, a note could land on a
neighbour's URL, and now and then a feed got no line, failing the whole file). Each feed is
rewritten for the model (`review.for_reviewer`): only the fields that are evidence (url, title, site,
about, last_post, categories, authors, and each post's link, date, title, links, sponsored and
description, the description as one line), with `yaml.safe_dump`; no score, so the model's verdict
is independent of it and can be compared with it, no bookkeeping (accept, learn, found_in,
language, posts_read, future_dated), and no `wat` (shown on the review page only: measured
against the decisions, it must not steer them), 4 feeds reviewed at once (`--parallel`), each sent
to `claude --model haiku --tools "" --strict-mcp-config --no-session-persistence -p
--output-format json --system-prompt-file {prompt}` (`--reviewer`: no built-in tools, no MCP
servers, no saved session) from an empty temporary directory, so no project instructions are
loaded. The prompt is the system prompt (`{prompt}`: a file holding it), replacing Claude Code's
own: the same in every call, so it is cached once and read from the cache after, and only the feed
is new in each call; a feed costs about a third of what it did with the prompt sent before it on
stdin (which a command without `{prompt}` still gets). A feed whose answer isn't a reasoning and a score, or whose
call fails, is asked again once (`--retries`), then the review fails and the file is not written.
The reviewer answers with `--output-format json`; the review adds up its token counts and cost over
every call, retries included, and prints them at the end (`usage: …`), even when it fails, which it
does at the first failed feed, the others not asked. A `--reviewer` that prints plain text is read as
the answer, its usage unknown. `--save-answer PATH` keeps the answer; `indexer review FILE ANSWER` (`-` reads stdin) applies one
given instead. The answer is applied: accept sets `accept: true`, reject `accept: false`
with the reason if any, unsure `accept: false` and `learn: false` (not a training example). It changes
only those three keys, checks each edited feed reads back the same apart from them, and is all or
nothing: an unknown verdict or reason, a URL not in the file or given twice, or a feed without a
line leaves the file untouched (`proposals/review.py`). Then read the diff and fix what you
disagree with before merging:

```sh
uv run indexer review proposals/data/proposals/202611/19-041105.yaml   # from the repo root
git -C proposals diff
```

**The review cycle.** `indexer review-cycle FILE` (`proposals/cycle.py`) runs the whole first
pass and its double-check, from a checkout of the proposal's branch with an upstream and the
file committed as it is:

1. Haiku reviews every feed, as above; the file is committed (`Proposals <dd-HHMMSS>: Haiku
   review, …`) and pushed.
2. Opus, with the same prompt, reviews every feed Haiku accepted twice: a semi review, each post's
   description cut to its first 100 characters (`for_reviewer`'s `truncate`, `…` marking a
   cut), and a full review. Both accept: accepted; both reject: rejected; they disagree: unsure
   (`learn: false`).
3. Opus reviews in full the top 20% (`--reject-share`, rounded up) of the other feeds by
   `score`, where Haiku and the proposal filter disagree; its verdict replaces Haiku's.
4. The file is committed (`Proposals <dd-HHMMSS>: Opus review of …`, with the counts) and pushed.
   Merging into `proposals` stays by hand.

Each answer is appended to a trace as soon as it comes, one file per pass in `review-traces/`
(git-ignored, `--trace-dir`): `<yyyymm>-<dd-HHMMSS>.{first,semi,full,rejects}.txt` in the
answer's format, problems, usage and a failure as `# ` lines, and `.final.txt`, the answer of
steps 2 and 3 with both notes. A failure stops the cycle before its commit and loses no answer;
there is no resume, but an answer can be applied by hand (`indexer review FILE ANSWER`, which
needs a line per feed). `--trailer` adds a trailer to both commits.

The branch has no workflows of its own, so a merge starts nothing: the daily input job checks
the branch out too and loads the accepted feeds (source `proposals`, `format = "proposals"`, the
glob `files = ["proposals/*/*.yaml"]`, license `LicenseRef-CommonCrawl-ToU`, ranked last). Feeds loaded before the move keep their old source,
`.../data/survivors`, which the site shows as `data/proposals/`. Every run reads the
`proposals` branch (to skip known URLs) but its branch is an orphan with only the new files, so
a branch never carries an older run's proposals or an old copy of `proposals`.
Each branch adds its own files, so waiting branches never conflict and can be merged in any
order. URLs on another waiting branch are not skipped, so the same feed can be proposed twice. A feed left at `accept: false`
counts as known (`files.known_urls` reads every file in the folder), so it is not proposed
again; one deleted from its file is forgotten.

Started by hand (Actions → proposals → Run workflow), the workflow takes `slice-mb`, `years-ago`
`active-days` and `max-feeds` as inputs; the weekly run uses the defaults (25, 5, 243, 20).

Titles are untrusted: in the file they are flattened to one line, and none reaches the summary
file, so they can't add links or mention people.

```sh
mkdir -p output && HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm proposals \
  proposals --slice-mb 5 --report output/proposals.md
```

In the pilot, a 20 MB slice of the 2021-49 crawl held about 3,200 pages and 2,300 feed URLs from
900 sites. 216 had posted within a year; 56 (38 sites) also had tags and were served over https,
and 14 of those (8 sites) were labelled English. With the default-tag, category-feed, session and
format rules that becomes 10 (6 sites). The first real run (5 slices of 20 MB, CC-MAIN-2021-43)
checked 11,944 feed URLs: 4,685 worked, 612 had a recent tagged item, 209 were labelled English
and 104 were on https (0.87%). A run reads one 25 MB slice: about 3,000 feed URLs to check. One file
gives as many distinct feeds per MB as several smaller slices (about 125 per MB in samples of 5 to
30 MB from one file and of 5 × 20 MB), so there is no reason to spread the sample. The checks made
here are not stored: once merged, the inputs get their regular checks from `check`. If the slice
fails to download (Common Crawl answers busy periods with 503), the run fails without retrying;
the next weekly run picks another file.

Still open: a guard against domain takeovers, and storing the checks made here.

## Checking

```sh
uv run indexer run FILE                     # every URL in a text file
uv run indexer run --from-inputs            # the 500 most outdated inputs
uv run indexer run --from-inputs --batch 50 --check-cooldown-minutes 60 -v
```

A URL file has one URL per line; blank lines and `#` comments are ignored, and duplicates are
checked once. Either way the URLs are checked in random order. `data/urls.txt` is a 100-feed
sample of
[simevidas/web-dev-feeds](https://github.com/simevidas/web-dev-feeds) (MIT) for quick runs.

`--from-inputs` checks the `--batch` most outdated inputs: those never checked first, then the
longest since their last check (ties in random order, so a batch doesn't bunch up on one host).
An input checked less than `--check-cooldown-minutes` ago (1440: a day) is never picked.
Storing a result sets `last_checked_at` whatever the outcome, so repeated runs work through every
URL before revisiting any: at 8 runs a day of 500, a full pass over ~47,000 curated inputs takes
about 12 days, and a new input is checked in the next run.

Each result is written as soon as its check finishes, so an interrupted run keeps what it has
done (its `finished_at` stays empty). `-v` prints each failed URL with the reason; successes only
appear in the summary. Other options: `--concurrency` (20; check.yml passes 50), `--per-host` (2), `--deadline`
(7 s). The `ETag` and `Last-Modified` of each successful response are stored as sent (values
that are not printable ASCII, or longer than 1024 characters, are dropped).

**Conditional requests.** With `--from-inputs`, a feed whose latest successful check stored an
`ETag` or a `Last-Modified` is fetched with them sent back (`If-None-Match`, `If-Modified-Since`),
as feed readers do: an unchanged feed answers `304 Not Modified` with no body, which costs its
server and the checker almost nothing. A 304 is a success (`http_status` 304, no error) that
parses nothing. The latest successful check is the source of truth whatever its status, so a 304
row stands on its own: it carries everything the previous successful check found in the content
(`last_item_date`, `oldest_item_date`, `item_count`, `file_size`, `ttl`, and `recent_posts` as
still stored), while what describes the request (status, final URL, redirects, address, times) is
its own; `feeds` is left as is. Cleanup can then drop the 200 like any older success. A 304 is only
accepted when validators were sent, from the feed's own host: they are dropped on a redirect to
another host (like every extra header), so such a feed is fetched in full. Every feed is parsed
in full at least every `--refresh-days` (30: no validators are sent once `feeds.parsed_at` is
older), so a server whose validators never change, or a change to the parser or the models,
still reaches every feed; `--refresh-days 0` turns conditional requests off. A URL file is always
fetched in full. The run's summary counts `not_modified` apart from `ok`.

Nothing slow runs on the event loop, so a fetch's deadline and response time never include time
spent waiting behind other work: DNS lookups run in their own thread pool (`resolver.DNS_THREADS`,
32), never asyncio's default one, and parsing, fastText (one call at a time) and MiniLM run in
`runner._cpu` (at most 4 threads).

## Published lists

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
`noindex`, not in the sitemap), `review/index.html` (the proposal review page, above; `noindex`,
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

The files are described in `SPEC.md`, the listing rules in the [README](README.md#which-feeds-are-listed). The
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

### Statistics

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

## Deployment: GitHub Actions and Supabase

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

## Data model

`runs` has one row per `indexer run` (`id` is the run number, `started_at`, `finished_at`).

`health_checks` has one row per URL per run, with only per-check data (about 330 bytes per row, plus up to ~6 KB of recent posts for 3 days: 3 posts, descriptions up to 1,000 characters):

| column | meaning |
| --- | --- |
| `url` | the URL as given |
| `final_url` | the last URL requested (after redirects) |
| `http_status` | status of the last response |
| `parent_domain` | registrable domain of `url`, from the public suffix list bundled with `publicsuffixlist` |
| `redirected` | at least one redirect was followed |
| `first_redirect_status` | status of the first redirect: 301/308 permanent (update the URL), 302/303/307 temporary |
| `ip_address` | the final hop's server address; for a failed connection, the last address tried |
| `file_size` | bytes of the final body, after decompression (on a 304, like every content column: the previous successful check's) |
| `item_count` | number of `<item>` / `<entry>` elements |
| `last_item_date` | newest published/updated date among the items, ignoring dates more than a day ahead (`feed.FUTURE_MARGIN`: pinned posts dated 2099 or 9999, typos); null if every date is |
| `oldest_item_date` | oldest published/updated date among the items, ignoring future dates like `last_item_date`; `null` on a failure. Stored for later: nothing reads it yet |
| `ttl` | RSS `<ttl>` in minutes, if present and valid |
| `fetch_time_ms` | request start until the body is fully read, redirects included |
| `response_time_ms` | time to the response headers of the final request |
| `error` | `null` on success, otherwise one fixed identifier (below) |
| `etag`, `last_modified` | the validators of the final 200 response, as sent (on a 304, those it sent, or else the ones sent back) |
| `recent_posts` | JSON list of the feed's most recent posts (up to 3, newest first: `link`, `title`, `description`, `date` (YYYY-MM-DD, UTC), untrusted text); `null` on failure, and cleared by `cleanup` after 3 days |

`feeds` has one row per feed URL with its **latest** metadata, updated in place: a check that
parses the feed replaces every column (a field the feed no longer has becomes `null`), a failed
check or a 304 keeps the last known values.

| column | meaning |
| --- | --- |
| `url` | the feed URL (primary key) |
| `updated_at`, `parsed_at` | when a check last changed this row; when one last parsed the feed |
| `feed_kind` | `rss`, `rdf`, `atom` or `atom03` |
| `generator` | the feed's `<generator>` (or RDF `admin:generatorAgent`) |
| `site_url` | the website the feed names (RSS channel `<link>`, Atom alternate link) |
| `self_url` | where the feed says it lives (`atom:link rel="self"`) |
| `new_feed_url` | `<itunes:new-feed-url>`: the feed declares it has moved |
| `title` | feed title (Atom `<title>`, RSS channel `<title>`) |
| `subtitle` | Atom `<subtitle>` or RSS `<description>`, up to 500 characters |
| `language` | languages detected on the items: `de, en` (see below); what the feed declares (`<language>`, `xml:lang`) is not read |
| `topics` | topics from the text of the English items, most similar first: `rust, async` (see below) |
| `media_type` | `video` or `podcast` when at least half the items carry video or audio, otherwise `text`; `null` for an empty feed |
| `icon`, `logo` | Atom `<icon>`; Atom `<logo>`, RSS `<image><url>` or `<itunes:image>` |
| `rights`, `license` | Atom `<rights>`, RSS `<copyright>` or `dc:rights`; a license URL (`link rel="license"`, `creativeCommons:license`) |

The categories feeds publish are not read. `language` comes from `text/language.py` (plain text only, like `text/topics.py`): the text of
each of the first 30 items (title and the start of the description, markup stripped, up to 300
characters; kept in memory, never stored) goes through fastText's language identification model
`lid.176.ftz` (176 languages; the Docker image downloads it at a pinned SHA-256 and sets
`INDEXER_LID_MODEL`; model by Facebook AI Research, CC BY-SA 3.0). Items with under 40 characters
of text are skipped. A language becomes a label, an ISO 639 code, when it is detected on at
least 2 items and 20% of the judged items; labels are sorted and comma separated. Export
lists them in the previews; only English items are used for topics.

`topics` comes from `text/topics.py`, which works on plain text only (no RSS parsing, no language
detection, no database): the checker gives it the text of each item detected as English (its title and
the start of its description, as used for language detection) and the feed's own title and
subtitle (counted like 3 items; boilerplate such as "Just another WordPress site" or "Recent content
on …" removed; used only when the subtitle has at least 3 words of its own, since a bare name such
as "Feep! blog" dilutes the posts) are embedded with MiniLM (`all-MiniLM-L6-v2`, quantized ONNX, Apache-2.0; the image downloads the model and its
tokenizer at a pinned revision and SHA-256 and sets `INDEXER_MINILM_MODEL` and
`INDEXER_MINILM_TOKENIZER`), averaged into one vector and compared with every row of
`data/embeddings/topics.npy`, the precomputed embeddings of the names in `data/topics/topics.txt`
(one row per line, float16; the embedding set `topics`, see "Embedding sets" below). Names are mapped to their canonical form with `data/topics/synonyms.tsv`, at the
check and again by export (so a new synonym shows at the next publish, not only as feeds are re-checked). A feed
gets topics only if its best name beats its 8th best (distinct) name by at least 0.08: a vague
feed scores many unrelated names about equally. It then gets up to 5 names within 0.02 of the
best and at least 0.35, most similar first. Input and thresholds were tuned on 55 random listed
feeds, judged by hand: title + description found about 55% more right topics than titles alone;
wrong topics matter more than missing ones, so the thresholds favour precision: about 77% of the
model's topics were right, on about half of the feeds (a spread of 0.04 gave about 65% on about
80% of the feeds).
A fixed threshold did worse (43% right at 0.35 with titles; at 0.6, 68% right but on 17 of 58
feeds).

Authors' tags help as evidence and are never stored. The parser reads each item's categories
(RSS `<category>`, Atom `<category>`, `dc:subject`) in memory. A topic they name (matched after
dropping case, spaces, punctuation and a hashtag sign, in singular or plural, and through the
synonyms) on at least 2 English items and 20% of them is added after the model's own picks, up to 5
in all, if the model scores it at least 0.35 for the feed's posts. Items with more than 10 tags don't
count (tag stuffing). The floor keeps out tags about the blog itself (`journal`, `personal`,
`essay` score 0.15 to 0.32) and tags unrelated to the posts. On the 56 English feeds of the tuning
sample this added topics to 8 feeds (12 of 15 additions right, the rest close), and gave topics to
2 feeds the model alone left without.

A feed that still has no topic takes its author's first label: the first category of the newest
English item that has categories, if it names a topic (`first_author_topic`); no other category is
tried and the model doesn't vet it. This applies only when `en` is among the feed's detected
languages (`language`): a feed with a few English posts among others gets no fallback. On 1,000 sampled feeds this gave a topic to 59 of the 403
English feeds left without one; about 40-45% of those were right by hand judgment (filing labels
such as `news`, `archive` or `life` make up most of the rest), against about 75% for the model's
picks. It was accepted because a wrong topic is then at least one the author chose.

The feed's title and subtitle fix many feeds whose posts say little ("The Druids Garden. Spiritual
journeys in tending the living earth" gives `gardening, nature-writing, garden`) but pull towards
names about blogging when the subtitle is "Personal blog" or "Journal". Those names (`journal`,
`personal`, `opinion`, `feeds`, `diary`, `hobbies`, `writing-life`, `blogging-about-blogging`, …)
were removed from `topics.txt`, as were names that came out in the top 8 of many unrelated feeds
in a 1,000-feed run (`social-software`, `webtech`, `brainstorming`, `bazaar`, `projects`,
`future`). `indexer run` refuses to start if the topic set is stale; `indexer embeddings topics`
embeds every name in `topics.txt` in file order, with `-` and `_` read as spaces. To add or remove
a topic, edit `topics.txt` and let the workflow (or the command) rebuild the set.

**Embedding sets.** Every precomputed MiniLM embedding lives in `data/embeddings/`, one set per
name: `<name>.npy` (one unit-length row per text, float16) and `<name>.json` (rows, dimension, the
model, and the SHA-256 of the model, the tokenizer and each source file, by its path from the
repository root). Loading a set (`embeddings.read_set`) refuses it if any of those changed or the
row count differs, so a stale set is never used; `embeddings.write_set` builds one. `indexer
embeddings [NAME ...]` (compose service `embeddings`, no database, no network; about 20 s for
`topics`) rebuilds the named sets, or all of them; the sets it knows are in `cli.EMBEDDING_SETS`
(today only `topics`, from `data/topics/topics.txt`). The `embeddings.yml` workflow runs it on
every push to develop that changes a set's source or the `Dockerfile` (which pins the model)
and commits `data/embeddings/` to develop; it can also be started by hand. To add a set: a builder
that calls `write_set` with its texts and source files, an entry in `cli.EMBEDDING_SETS`, and its
sources in the workflow's `paths`. Never edit a set by hand. The quantized model's
output depends slightly on which names share a batch, so a rebuild also moves unchanged names a
little (cosine ~0.99 to their old vector); the same `topics.txt` always gives the same matrix. A feed with no
English item gets no topics.

**Proposal filter.** `data/proposals/training.toml` (on the `proposals` branch) lists reviewed proposal files (paths relative to it).
Every feed in them is a labelled example: `accept: true` or `accept: false`, except a feed
with `learn: false`, which is left out of the training whatever its label (proposal files write
`learn: true`; an older feed without the key counts as true). A
`reason: <reason>` on a rejected feed (one of
`training.REJECT_REASONS`: commercial, seo, press, republished, machine, forum, notices, unsafe,
other) is an optional note for people: it is checked but the model doesn't use it. Its text is what the reviewer saw (title,
about, categories, recent posts' titles and descriptions; not the language, dates, the WAT file,
links or a score), read from those fields. **Training is its own pipeline**, `train.yml`, by
hand only (it is slow): run it after merging reviews. It runs the `train` service (`indexer train
--save data/models`; no network, no database, no token), which trains the classic cheap text
classifier on them and stores it in `data/models/proposals-<hash>.npz`, with when it was trained
and on how many accepted and rejected feeds, and pushes it to the `binaries` branch (like
`clusters`: the branch's other files kept, one force-pushed commit, so the repository doesn't
grow with each retrain; the two workflows share the `binaries` concurrency group so neither
drops the other's files). `proposals.yml` takes `data/models/` from `binaries` and `indexer
proposals` loads the model (`training.stored_model`), never training: with none stored, the
proposals have no score and keep the crawl's order. The hash covers `training.toml`, every listed
file and `proposals/training.py`; when it no longer matches (reviews merged or code changed since
training), the stored model is still used and a warning says to run `train`. Locally:
`docker compose run --rm train` (after `mkdir -p data/models`), or `git fetch origin binaries &&
git checkout origin/binaries -- data/models`. TF-IDF over words and pairs
of neighbouring words, then a logistic regression over accepted and rejected, in numpy. Training
is deterministic: the same files always give the same model. Its threshold is the 30th percentile
(`training.CUT`) of the examples' cross-validated scores. `indexer train` prints its size and
threshold (and stores it only with `--save`). Training logs when it starts and ends (UTC), how long it took, how many accepted and rejected feeds it learned from and the model's size (terms, and the stored file's KB); `indexer proposals` logs what the loaded model was trained on (INFO lines shown without `-v`). `scripts/proposal_auc.py FILE ...` (standalone, PyYAML only)
measures how well it ranked a reviewed file: the AUC of each feed's `score` against its `accept`,
every feed counted (`learn: false` as rejected); the scores were written before the review, so it
is a held-out measure (28-161818: 0.860 over its 41 feeds with 1,000 characters of post text). Until 2026-11-28 proposals below the threshold were dropped
(only counted in the summary); now the score only orders the file, because dropped feeds were
never seen and the model's wrong drops couldn't be measured. Each new proposal's text (taken from its own rendered block) gets its probability of "accepted", and
every proposal is written, best first, with its `score` (`--training`; with a warning and in the
order checked if it can't be
trained, e.g. the config is missing or lists no accepted or no rejected feed). List only files made with the
current proposal rules and format, so all examples look alike. Measured on 2026-11-21 (trained on PRs #18 and #19, 500 feeds; tested on
300 fresh proposals made with today's rules, labelled the same way): AUC 0.82 (MiniLM centroids
0.76, MiniLM vectors, character n-grams and a pretrained text-quality model did no better);
dropping the lowest 30% removed about half the rejects and 10% of the accepted feeds. On
2026-11-22 one class per reason was replaced by two (accepted, rejected): AUC 0.81, the same
within noise, and every plain review becomes training data without labelling reasons. The score
rose by about 0.025 per doubling of the examples, so it improves slowly as reviews are added.

To try the model on any text, without a feed or a database, each TEXT being one post:

```sh
docker compose run --rm --no-deps check topics --title "Food in Jars" \
  --subtitle "A blog about canning, pickling, and cooking from scratch" \
  "Salted Vanilla Fig Jam. A sweet and salty jam" "How to Can Frozen Fruit. ..."
```

`--tags A,B` (repeatable, in the order of the TEXTs) gives each post's own tags.
`indexer languages TEXT...` does the same for languages: each post's detected language, then the
feed's labels.

Text columns have
markup stripped (with the contents of `script`, `style`, `noscript` and `template`, which are
code, not text) and whitespace collapsed, and are capped at 200 characters unless noted. URL
columns come from untrusted content: resolved against `final_url`, kept only if they are absolute
`http(s)` URLs without control characters (up to 2048 characters), and never fetched.

Error identifiers (`src/indexer/errors.py`): `invalid_url`, `blocked_ip`, `dns_nxdomain` (the
name does not exist or has no addresses), `dns_temporary`, `dns_error`, `connect_error`,
`tls_error`, `timeout`, `too_many_redirects`, `bad_redirect`, `rate_limited` (429, or 503 with
`Retry-After`), `http_4xx`, `http_5xx`, `http_other`, `header_too_large`, `protocol_error`,
`too_large`, `unsupported_encoding`, `decode_error`, `not_a_feed`, `parse_error`,
`internal_error`.

## Security model

Every URL is untrusted. indexer:

- accepts only `http`/`https`, rejects credentials in the URL, and allows ports 80 and 443 only;
- connects only to public IP addresses. Private, loopback, link-local (including
  169.254.169.254), Azure's platform address 168.63.129.16 (reachable from GitHub-hosted
  runners), CGNAT, multicast, reserved, documentation, ULA and similar ranges are blocked,
  including their IPv4-mapped, NAT64 and 6to4 forms (`src/indexer/net/ippolicy.py`);
- is safe against DNS rebinding: the address check runs inside aiohttp's connector, on the exact
  addresses the socket then connects to (`GuardedResolver`, DNS cache off), and again in the
  socket factory right before each socket is created. There is no second lookup;
- follows at most 3 redirects by hand, re-applying every rule to each hop;
- enforces a 7 s deadline per fetch (redirects and body included), a 3 s connect timeout, a
  5 MB body limit counted after decompression (gzip bombs stop at the limit), header size/count
  limits, GET only, no cookies, and ignores proxy environment variables;
- parses XML with defusedxml (no entity expansion, no external references, DTDs never loaded)
  and ignores `Content-Type`;
- runs 20 fetches at once by default (50 in check.yml), at most 2 per host; a failure never stops the run.

Lists and Common Crawl files are downloaded through the same fetcher (with larger size limits).
Text from feeds is escaped wherever it is published. The User-Agent is
`Feedrule-Indexer/<version> (+https://github.com/feedrule/indexer)`: it names the project and links
to it, so a site's operator can see who is polling and how to reach us.

## Development

New to machine learning? ML.md covers the basics you need first.

Source layout (`src/indexer/`):

| path | contents |
| --- | --- |
| `cli/` | the `indexer` commands, one module each (`NAME`, `HELP`, `add_arguments`, `run`), listed in `__init__.py`; `common.py`: what several share |
| `db/database.py` | all database reads and writes (SQL through psycopg) |
| `db/sql/` | the SQL statements database.py runs, one per file |
| `db/models.py` | the tables as dataclasses, checked against the migrated schema by a test |
| `db/liquibase/` | the schema: Liquibase's changelog (`changelog/changes/NNN-*.yaml`) and its Dockerfile; not Python, left out of the wheel and the app image |
| `errors.py` | the error identifiers |
| `publish/` | the output: `export.py` (the published lists, data files) and `site.py` (the website in `output/docs/`: prepares the data for the Jinja templates in `templates/`; `style.css`, `feedrule.svg`) |
| `sources.py` | data/sources.toml and loading the lists into inputs |
| `net/` | fetching untrusted URLs: `fetch.py` (the guarded fetcher), `validate.py` (URL rules, URL files), `resolver.py`, `ippolicy.py`, `urls.py`, `domains.py` |
| `check/` | `runner.py` (one check per URL), `feed.py` (parsing RSS/Atom) |
| `proposals/` | `run.py` (the pipeline, steps 1–5), `wat.py` (reading Common Crawl: the `<link>`, `<meta>` and `<script>` elements and the links of each HTML page in a WAT slice; imports nothing from indexer), `feed_links.py` (the URL rules before checking: `scan_wat`, `filter_page_links`), `filters.py` (the rules after checking), `files.py` (the data/proposals/ files, their OPML, the run summary for the summary file), `scoring.py` (ordering proposals by the trained model's score), `training.py` (training that model on reviewed proposals), `review.py` (a model's review of a proposal file), `cycle.py` (`review-cycle`: Haiku, then Opus, each pass committed and pushed) |
| `text/` | models on plain text: `topics.py`, `language.py` (fastText), `embeddings.py` (MiniLM and the embedding sets in data/embeddings/) |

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
