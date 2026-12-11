# Checking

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
