# Checking

Checking is how the index knows which feeds are alive. The `check` workflow runs every few hours.
Each run picks the inputs that have waited longest since their last check (never-checked ones
first), fetches them, and records the result in `health_checks`. A parsed feed also updates its
row in `feeds`, including its languages and topics (see [Data model](07-data-model.md)).

Every check is recorded, success or failure, and moves the URL to the back of the queue. So runs
work through all inputs before revisiting any, and a feed that keeps failing still gets tried on
schedule. A URL checked very recently is never picked again right away.

## What a check does

1. Fetch the site's robots.txt, every time (no cache), and read it as Google does: the group for
   `Feedrule-Indexer`, else `*`, the longest matching rule winning (protego). A missing one (4xx)
   or one that can't be read has no rules. If it disallows the feed, the check stops there with
   `robots_disallowed`, and publish unlists the feed while that is its latest check. If it is
   unreachable (5xx, 429, a timeout or a network error), the check stops with that error and the
   feed waits for its next check. Rules for other bots (GPTBot, CCBot…) don't apply to us.
2. Fetch the feed with the guarded fetcher, which only connects to public addresses and enforces
   strict limits (see [Security model](08-security.md)).
3. Parse it as RSS or Atom, and read the title, the site, the newest item's date and a few recent
   posts.
4. Work out the languages and, for English feeds, the topics.
5. Write the recent posts of an active feed to its file, which the workflow pushes to the `posts`
   branch when the run ends, even if it failed.
6. Store one row in `health_checks`, with an error identifier if anything failed.

A failure never stops the run, and each result is written as soon as it is ready, so an
interrupted run keeps what it did.

## Conditional requests

Like a feed reader, the checker sends back the `ETag` and `Last-Modified` from the feed's last
successful check. An unchanged feed answers `304 Not Modified` with no body, which costs both sides
almost nothing. A 304 counts as a success and carries over what the previous check found. The feed's posts file stays as it is.

Every so often a feed is fetched in full anyway, so changes to the parser or the models still reach
every feed, even on servers whose validators never change.

## Running it locally

```sh
uv run indexer run FILE                # every URL in a text file, one per line
uv run indexer run --from-inputs -v    # the most outdated inputs, printing each failure
mkdir -p posts && uv run indexer run FILE --posts-dir posts    # keep the recent posts too
```

`data/urls.txt` is a small sample of feeds for quick runs. Run `indexer run --help` for the options.
