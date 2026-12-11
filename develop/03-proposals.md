# Proposals: feeds that survived from an old crawl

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
