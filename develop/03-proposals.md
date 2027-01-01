# Proposals: feeds that survived from an old crawl

Proposals are how the index finds feeds that nobody listed. `indexer proposals` reads part of
an old [Common Crawl](https://commoncrawl.org), collects the feeds that pages advertised back
then, and checks which are still alive today. The survivors are **proposed**, not
added: someone reviews them first.

Why an old crawl? A feed that existed years ago and still posts today has shown it lasts, which a
fresh crawl can't tell you.

## How a run works

1. Download one or more random WAT files (about 300 MB each) from a crawl a few years old. WAT files list the `<link>`
   elements of every crawled page, so they contain the feeds each page advertises.
2. Keep only links that look like a site's main feed: no comment, category or tag feeds, no
   forums or wikis. These rules look at the URL only (`proposals/feed_links.py`).
3. Skip feeds we already know: those in the inputs table or in any proposal file, accepted or
   rejected, under any URL of the same feed (see Duplicates in [Inputs](02-inputs.md)).
4. Check the rest, one feed per site, and keep those that pass the content filters
   (`proposals/filters.py`): alive, posting recently, in English, served over https, with enough
   real text to judge, not a podcast (Podcast Index covers those), and no signs of spam or a
   business site.
5. Write the proposal and push it to its own branch.

## Where proposals live

Proposals hold post text from feeds that were never published, so they live in the private
repository `feedrule/proposals` (the `proposals` remote; the workflows use the `PROPOSALS_KEY`
deploy key). All reviewed proposals are on its `proposals` branch, in `data/proposals/<yyyymm>/`.

Each run pushes a new orphan branch, `proposals-<yyyymmdd-HHMMSS>`, holding only its own files:

- `<dd-HHMMSS>.yaml`: the proposed feeds, one YAML document each, with their recent posts;
- `<dd-HHMMSS>.opml`: the same feeds, to import into a feed reader while you review;
- `<dd-HHMMSS>.summary.md`: what the run did, and how to merge.

There are no pull requests: GitHub keeps a pull request's commits forever, even after its branch is
deleted, so the repository could never shrink.

## Reviewing a proposal

Each feed in the file starts with `accept: false`. Set `accept: true` on the ones to keep. You may
add `reason: <reason>` to a rejected feed, and `learn: false` to a feed the score shouldn't learn
from (one you're unsure about). What makes a good feed is written in
`prompts/review-proposals.md`.

You can review:

- **in GitHub's editor**, on the proposal's branch;
- **on the site**, at `review/?p=<yyyymmdd-HHMMSS>`: the page reads the private repository with
  a GitHub token you type in it (a fine-grained token that can only read its contents). Once it works,
  the browser keeps it for later visits until you click "Forget token". It goes only to GitHub's
  API, and the page can't connect anywhere else. Your progress stays in the browser. With a token that can also
  write, "Push" puts your decisions on the proposal's branch, and GitHub refuses the commit if the
  file changed since you loaded it; otherwise download or copy the file and upload it or paste it
  on the branch;
- **with a model**: `indexer review FILE` asks Haiku about each feed, and `indexer review-cycle FILE`
  then has Opus double-check where it matters most (Haiku's accepts, and the rejects the score
  liked best). When Opus's full read scores a feed 3 (unsure), the proposal score decides it:
  accepted from 0.5, rejected below, and `learn: false` either way. Inside Claude Code, the `review-proposal` skill runs the same cycle with one
  subagent per feed: the command splits the proposal into one file per feed, each reviewer reads
  only its own file, and the command checks the answers and commits them.

Then merge the branch into `proposals` and delete it, or just delete it to drop the whole
batch (in a clone of feedrule/proposals, where it is `origin`):

```sh
git fetch origin && git switch proposals && git pull --ff-only
git merge --allow-unrelated-histories -m "Feeds from Common Crawl, 20261119-041105" \
  origin/proposals-20261119-041105
git push origin proposals && git push origin --delete proposals-20261119-041105
```

The next input run loads the accepted feeds, and from then on they're checked like any other feed.
Those that are listed are published in `feedrule-indexer.txt` on the `output` branch: the
public list of this source, since the proposals themselves are private.
Rejected feeds stay in their file, so they're never proposed again.

## Model review

The model gets one feed per call, and sees only what a person would judge by: the title, the site,
and the recent posts. It never sees the feed's score, so its verdict can be compared with the
score. It runs with no tools, and its answer can only change `accept`, `reason` and `learn`. If any
answer can't be read, the file is left untouched.

## The score

Each proposed feed has a `score` from a small text classifier trained on past reviews, and the file
lists the best first. A feed below the minimum score (0.3 by default; 0 drops none) is dropped like
one failing a rule, so the run keeps checking until enough feeds pass (200 by default). Dropped feeds are never seen by a reviewer, so nobody can tell how many
good ones were lost, and a later run may propose them again. Retrain it by hand (`train.yml`) after
merging reviews; see "Proposal filter" in [Data model](07-data-model.md).

## Running it locally

```sh
git remote add proposals git@github.com:feedrule/proposals.git && git fetch proposals
git worktree add proposals proposals/proposals && git worktree add --detach kept origin/clusters
mkdir -p output && HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm proposals \
  proposals --report output/proposals.md
```

Run `indexer proposals --help` for the options.
