# Output files

The data files of the `output` branch, for apps and scripts. A tutorial with examples is on the
[API page](https://feedrule.github.io/indexer/api/). `<h>` is the SHA-256 (hex) of the feed
URL in UTF-8; `<h:2>` is its first 2 characters.

- `topic/topics.txt`: the published topic names, one per line, most feeds first.
- `topic/<slug>/links.txt`: the topic's feed URLs, one per line (at most 50,000). First come the
  feeds whose recent posts are most, and most recently, about the topic: each such post counts 1
  if from today, halving every 30 days of age. Ties, and feeds with no such post, go newest post
  first.
- `topic/<slug>/feeds.opml`: OPML 2.0, the first 500 feeds of `links.txt`.
- `all/links.txt` and `all/feeds.opml`: the same for every listed feed, with a topic or not.
- `previews/<h:2>/<h>.json`: one JSON file per listed feed (see below).
- `stats.json`: the numbers of the statistics page.
- `docs/search/`: a full-text search index, from each word to the `<h>` of the feeds containing it (experimental: its format may change, see below).

Topic names are lower-case `a-z`, `0-9`, `-`, `_`, `+` and `#` (`rust`, `web-development`,
`c++`). A topic's `<slug>` is its name with `+` spelled `plus` and `#` spelled `sharp`
(`c++` -> `cplusplus`, `c#` -> `csharp`).

## Previews

- `url`: the feed URL.
- `title`, `subtitle`: the feed's title and description.
- `site`: the feed's website (`http(s)` only).
- `bytes`: the feed's size at the last successful check.
- `last`: the date of the newest post, `YYYY-MM-DD`.
- `languages`: the languages detected in its posts, as ISO 639 codes (may be empty).
- `topics`: topic names, those of its newest post first, at most 9 (may be empty). Only those in
  `topic/topics.txt` have a folder.
- `source`: the list the feed was found in: `name` (e.g. `kagisearch/smallweb`, or `null`) and
  `license` (e.g. `MIT`).
- `posts_url`: the feed's posts file (see below).

Every field except `url`, `languages` and `topics` may be `null`.

## Posts

The `posts` branch (`https://raw.githubusercontent.com/feedrule/indexer/posts/`) has one JSON file
per feed at `data/posts/<h:2>/<h>.json`, holding the latest posts seen:

- `url`: the feed URL.
- `posts`: up to 3 of its most recent posts, newest first, each with `link`, `title`,
  `description` (the start of the post, at most 250 characters and at most a third of the post's
  text in the feed, ending in "…" when cut) and `date` (`YYYY-MM-DD`, UTC). Any of them may be
  `null`.
  - `topics`: the post's own topic names, at most 3, the main one first. Empty if it has none or is
    not in English. Missing from files written before December 2026 and not updated since: the
    post's topics are unknown.
  - `description_html`: the start of the post as sanitized HTML: paragraphs, headings, lists,
    quotes, code, tables, links (`href`), bold, italic and underline; no images, no other
    element or attribute, and http(s) URLs only. Cut after about as much text
    as `description`, with "…". Missing when the post has none, its HTML would be too long, or
    the file was written before December 2026 and not updated since.

Fields not described here are internal: they may change or disappear without notice.

Titles, subtitles and posts come from the feeds: treat them as untrusted plain text, never as
HTML. `description_html` is the exception: it is sanitized, but sanitize it again with your own
allowlist before displaying it.

The feeds' text (titles, subtitles, post titles and excerpts) belongs to its authors. It is here
as a preview that links back to each post, and this project's license does not cover it: to
republish it, you need its author's permission. The feed URLs come from the lists named in each
preview's `source`, under those lists' licenses.

## Search index

It maps each word to the feeds that contain it, as the `<h>` of their URLs (the same `<h>` as their
preview and posts file). Served by GitHub Pages at `https://feedrule.github.io/indexer/search/`. It
covers the feeds with a posts file. To look up a word: find its shard in `shards.json`, read its id
lists in that shard, then each id's `<h>` in `ids/`.

- `shards.json`: the first word of each words shard, in sorted order (by UTF-16 code unit).
- `words/<n>.json`: `{word: [list, ...]}`, the ids of the feeds with the word in up to 5 lists, by
  the feed's points for the word: 1, 2-3, 4-7, 8-15, then 16 or more (lists left empty at the end
  are left out). A feed gets 5 points if the word is in its title, its URL host or its topics (each
  once), 3 if in its subtitle, 3 for each post title with it and 1 for each time a post's
  description has it. Each list is ascending and delta-encoded: the first id, then each id minus
  the previous one.
- `ids/<n>.json`: the `<h>` of ids n×1000 to n×1000+999. Ids are given most recently active first.
- `size.json`: `{"feeds": n}`, the number of feeds the index covers. The site's search box ranks
  the feeds by the sum of their query words' IDF, `log(1 + n / feeds with the word)`, each times
  0.2, 0.4, 0.6, 0.8 or 1 for the feed's list for the word (1 point to 16 or more); then by id.

Words are the runs of letters, digits and spacing or enclosing marks after NFKC, lower-casing, NFKD
and removing the nonspacing marks (accents) and apostrophes (`'` and `’`: "don't" is `dont`), each
with the `+` and `#` right after it unless a letter follows them (`c++`, `c#`, `notepad++`; "a+b"
is `a` and `b`; "#rust" is `rust`), at most 40 characters.
