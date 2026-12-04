# Feeds from Common Crawl

This branch holds the accepted proposed feeds to the [Feedrule Indexer](https://github.com/feedrule/indexer)
from Common Crawl, and the review decision on each one.

[Common Crawl](https://commoncrawl.org) provides free dumps of billions of web pages. You're
probably thinking that most feeds in a dump are garbage. You're correct. Only about 1% of the
advertised feeds make their way to our directory. Here's how we filter them.

1. We pick a crawl from about five years ago and extract the links advertised as RSS/Atom. A feed
   that still passes the checks five years later is evidence of a site that lasts.
1. We check the feed link format to filter out comment threads, automated change notifications, and
   other links incorrectly advertised as feeds.
1. We fetch the feed contents and exclude those that are dead, inactive, malformed, lacking enough
   text to be judged, or containing unwanted patterns.

Feeds that pass the above checks are proposed on a temporary branch. Each feed gets a score from a
model (TF-IDF and logistic regression): how likely it is to be accepted, based on past reviews.

All proposed feeds are initially marked as rejected. A human or an LLM then reviews the file and
marks feeds that match the project intent as accepted. We then double-check every accepted feed, and
the rejected feeds the model scored highest.

After merging the proposals, the accepted feeds go through the same flow as the other sources
(input, check and publish), and the feed gets indexed on the website.

The merged proposal contributes back to the same scoring model to improve scoring for future
proposals.

## What's here

- `data/proposals/<yyyymm>/<dd-HHMMSS>.yaml`: one merged proposal, each feed with its `score` and
  `accept` decision.
- The `.opml` next to it holds the same feeds, to try them in a feed reader, and the
  `.summary.md` (newer proposals) describes the run.
- `data/proposals/training.toml`: which reviewed proposals the scoring model learns from.

## How to review

Each run opens a `proposals-<yyyymmdd-HHMMSS>` branch. Its `.summary.md` links the review page on
the site and gives the commands to merge it here. The details are in DEVELOP.md,
[Proposals](https://github.com/feedrule/indexer/blob/develop/DEVELOP.md#proposals-feeds-that-survived-from-an-old-crawl).
