# Proposals: feeds that survived from an old crawl

`indexer proposals` finds new feeds in an old [Common Crawl](https://commoncrawl.org) and
**proposes** them for review instead of adding them. The crawl is about 5 years old on purpose: a
feed that a site advertised then and that still posts today has proven it lasts.

## One run

1. **Read a slice of the crawl.** Pick the crawl that ended closest to `--years-ago` (5) years
   ago, one random WAT file in it, and download only its first `--slice-mb` (25) MB with a range
   request. WAT files record the `<link>` elements of every crawled page; a slice gives about
   3,000 feed URLs (`<link rel="alternate">`). One slice of one file gives as many distinct feeds
   per MB as several smaller slices, so there is no point spreading the sample.
2. **Drop links by their URL** (`proposals/feed_links.py`). A link must look like a site's main
   feed: accepted shapes (`/feed/`, `/rss.xml`, Blogger's `/feeds/posts/default`, ...), no
   category, tag, author or comment feeds, no forums or wikis (their feeds are edits and replies),
   no Freenom TLDs (spam). `http://` links are tried as `https://`, session parameters are
   removed, and WordPress's alternate formats (`/feed/atom/`, ...) count as `/feed/`, so the same
   feed isn't proposed twice in two formats. A feed is skipped when a page advertising it links a
   phone number (`tel:`): that marks a business, clinic or club, and none of the 32 such feeds
   that reached review was accepted.
3. **Skip known feeds**: every URL in the inputs table or in any proposal file on the `proposals`
   branch, accepted or not. So a rejected feed is never proposed again, unless it is deleted from
   its file. Waiting `proposals-*` branches are not read, so two of them can propose the same feed.
4. **Check the rest** with the guarded fetcher, in random order, 200 at a time, until
   `--max-feeds` (20) pass. At most 10 URLs per site, and one feed per site is kept (the shortest
   URL). A *site* is the host without `www.`, not the registrable domain, which would merge every
   user of a shared host like `fc2.com`.
5. **Write the proposal** (below). The checks made here are not stored; accepted feeds get their
   regular checks once loaded.

No retries anywhere: if the WAT download fails (Common Crawl answers busy times with 503), the run
fails and the next weekly run picks another file. There is far more in the crawl than a run reads,
so it costs nothing to lose some.

## Which checked feeds are proposed

The rules are in `proposals/filters.py`. A feed must parse, have posted in the last
`--active-days` (243), be served over https today, have a title, and be in English. Some choices
that the code doesn't explain:

- **English by detection.** Only the language detected on the items counts; the feed's own
  `<language>` is ignored, because WordPress says `en-US` unless the owner changes it.
- **At least 1,000 characters of post text** in the latest 3 descriptions
  (`filters.MIN_POST_TEXT`). Below that, reviewers decided on the name alone and the score's
  AUC fell from 0.79 to about 0.69.
- **Junk rules** drop business names in the title, SEO-plugin footers ("appeared first on"),
  WordPress's sample post, reposts, generated text and the like. They also drop some good feeds,
  which is fine: the crawl has plenty more.
- **`[commoncrawl] exclude_keywords`** (in `data/sources.toml`) applies to Common Crawl only. On the
  curated lists it would mostly flag good blogs ("Budgets Are Sexy").

## Where proposals live

Proposals are kept on an orphan branch, `proposals` (`data/proposals/<yyyymm>/`), so `develop`
doesn't grow with them. Each run pushes a **new orphan branch** `proposals-<yyyymmdd-HHMMSS>`
holding only its own files:

- `<dd-HHMMSS>.yaml`: one YAML document per feed, best `score` first, each with `accept: false`;
- `<dd-HHMMSS>.opml`: the same feeds, to try them in a feed reader while reviewing;
- `<dd-HHMMSS>.summary.md`: counts and the merge commands. It has no feed text, so a feed can't
  add links or mention people there.

**No pull request** is opened: GitHub keeps a pull request's commits forever, even after its branch
is deleted, so the repository could never shrink. Since every branch only adds its own files,
waiting branches never conflict and can be merged in any order.

The workflows mount only the branch's `data/proposals/` into the container, never its `.git`.
Locally, `git worktree add proposals origin/proposals` gives the same layout.

In the YAML file, feed text is flattened to one line and written with `yaml.safe_dump`. Some fields
are for the reviewer only and are never stored: `authors`, each post's `links` (the domains it
links to) and `sponsored`. `wat` (generator, `og:type` and WordPress theme from the crawl) is
shown to people but never to the model, so it can later be measured against the decisions without
having steered them.

## Reviewing

On each feed, set `accept: true` to take it. A rejected feed can carry `reason: <reason>` (the
reasons are in `training.REJECT_REASONS`), and `learn: false` keeps a feed out of the training data
(for an unsure one). The criteria are only in `prompts/review-proposals.md`. There are three ways
to review:

- **By hand**, in GitHub's editor on the branch.
- **On the site**, at `review/?p=<yyyymmdd-HHMMSS>` (the summary links it): one feed at a time,
  lowest score first, skipping feeds already rejected (a model's first pass). It writes nothing
  anywhere: you download or copy the edited file and commit it on the branch. A reload starts over.
- **With a model**: `indexer review FILE` (Haiku), or `indexer review-cycle FILE` (below).

Then squash-merge the branch into `proposals` and delete it, or just delete it to drop the batch:

```sh
git fetch origin && git switch proposals && git pull --ff-only
git merge --squash --allow-unrelated-histories origin/proposals-20261119-041105
git commit -m "Feeds from Common Crawl, 20261119-041105"
git push origin proposals && git push origin --delete proposals-20261119-041105
```

The `proposals` branch has no workflows, so a merge starts nothing: the daily input job loads the
accepted feeds (source `proposals`, license `LicenseRef-CommonCrawl-ToU`, ranked last). Feeds
loaded before the rename keep the source `.../data/survivors`, which the site shows as
`data/proposals/`.

### The model's review

`indexer review` asks one question per feed (is this a voice worth following?), and the model
answers `reason: … | score: N`. A score of 3 or more accepts (`review.ACCEPT_FROM`). The reasoning
comes before the score so the model decides after saying why. Choices that aren't obvious:

- **One feed per call.** With several feeds in one call, a note sometimes landed on a neighbour's
  URL, or a feed got no line.
- **No URL in the answer.** The script knows which feed it asked about. Asked to copy the URL, Haiku
  sometimes copied the `url:` key with it.
- **The model sees evidence only** (`review.for_reviewer`): no `score`, so its verdict is
  independent and can be compared with it; no bookkeeping fields; no `wat`.
- **The prompt is the system prompt** (`--system-prompt-file`). It is the same in every call, so it
  is cached, and a feed costs about a third of what it did with the prompt on stdin.
- **No tools, no MCP servers, no saved session, run from an empty temporary directory**, so no
  project instructions are loaded and feed text can't make it act (security rule 9).
- **All or nothing.** The answer may only change `accept`, `learn` and `reason`. An unknown
  verdict, an unknown URL or a missing feed leaves the file untouched. A feed whose answer can't be
  read is asked once more, then the whole review fails.

`--save-answer PATH` keeps the answer, and `indexer review FILE ANSWER` applies a saved or
hand-corrected one.

`indexer review-cycle FILE` (`proposals/cycle.py`) runs from a checkout of the branch:

1. Haiku reviews every feed. The result is committed and pushed.
2. Opus reviews each feed Haiku accepted twice: once with each post cut to 100 characters, once in
   full. If both accept, the feed is accepted; if both reject, rejected; otherwise it is unsure
   (`learn: false`).
3. Opus reviews the top 20% of the other feeds by `score` (where Haiku and the filter disagree), and
   its verdict replaces Haiku's.
4. The result is committed and pushed. Merging stays by hand.

Every answer is appended to `review-traces/` (git-ignored) as soon as it arrives, so a failure loses
no answer. There is no resume, but a trace can be applied with `indexer review FILE ANSWER`.

## The score

Each proposed feed has a `score` from a TF-IDF and logistic regression model trained on past
decisions (`data/proposals/training.toml` on the `proposals` branch lists the reviewed files). It
only orders the file and drops nothing. Training is a separate manual workflow (`train.yml`); see
"Proposal filter" in [Data model](08-data-model.md).

## Running it

The weekly workflow uses the defaults. Started by hand, it takes `slice-mb`, `years-ago`,
`active-days` and `max-feeds`. Locally:

```sh
mkdir -p output && HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm proposals \
  proposals --slice-mb 5 --report output/proposals.md
```

Expect under 1% of feed URLs to pass: in the first real run, 104 of 11,944 did.

Still open: a guard against domain takeovers, and storing the checks made here.
