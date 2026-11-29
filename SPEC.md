# Output files

| Path | Contents |
| --- | --- |
| `topic/topics.txt` | Published topic names, one per line, most feeds first. |
| `topic/<slug>/links.txt` | Feed URLs, one per line, newest post first (at most 50,000). |
| `topic/<slug>/feeds.opml` | OPML 2.0, the 500 most recently active feeds, by URL. |
| `all/links.txt` | Every listed feed, with a topic or not, newest post first. |
| `all/feeds.opml` | OPML 2.0 of every listed feed, sorted by URL. |
| `stats.json` | The statistics page's numbers, as JSON (field names as on the page; counts of feeds or checks). |
| `previews/<h:2>/<h>.json` | One JSON file per listed feed (see below). |
| `docs/index.html` | Website (GitHub Pages serves `docs/`): the 50 largest topics, a search box over all published topics and the feeds in `docs/search/` (with text: the matching feeds, those about more of the query's words first, then those matching more words exactly (not only by prefix), then the most recently active; 5 at first then 5 more per "Show more" click, from their previews, each with an excerpt of its first matching post from its posts file and the matching words highlighted, then the matching topics), and the sources, each with its license and how many of its feeds are listed. |
| `docs/topic/<slug>/index.html` | Page of the first 200 of those feeds (20 shown at first, then 20 more per "Show more" click; a source selector, "All sources" by default, shows only the feeds of one source of the page, with each source's count): title (links to the website), the domain under it, the feed's subtitle (up to 200 characters), "Website", "Feed" (links to the feed), and "Preview" on one line, feedrule.com's icon at the top right ("Email digest by Feedrule": its form, prefilled with the feed), the feed's other topics (most relevant first), last post date. |
| `docs/preview/index.html` | The feed preview page, `preview/?sha=<h>` (nothing else is accepted): a script fetches that feed's preview and posts file and shows its title, subtitle, links, languages, where it was imported from (linked to the index's sources table), topics and recent posts (each description cut at 300 characters). Marked `noindex`, not in the sitemap. |
| `docs/review/index.html` | The proposal review page, `review/?p=<yyyymmdd-HHMMSS>`: a script lists the open `proposals-*` branches (GitHub API), loads that proposal's file from its branch (or, merged, from `proposals`), shows one feed at a time to accept, reject or mark unsure, and downloads (or copies to the clipboard) the file with those decisions (only `accept`, `learn` and `reason` lines change). Nothing is stored. Marked `noindex`, not in the sitemap. |
| `docs/stats/index.html` | The statistics page (written after the rest, by `indexer stats`): how active the listed feeds are, the feed URLs added per month (from the first month with any), and for the working feeds (a successful check in the last 180 days) HTTP caching, feed size and item count percentiles, redirects (feeds not from Common Crawl), why checks fail, generators (at least 20 feeds) and feeds by the domain of their URL (at least 20 feeds and 0.5% of them). |
| `docs/search/` | The search index (proof of concept, written after the rest by `indexer search-index`; only the feeds with a posts file): `words/<n>.json` maps each word to the ids of the feeds containing it, in two lists (`{word: [[gap, ...], [gap, ...]]}`): the feeds *about* the word (it is in the preview's title, subtitle, URL host or topics), then those that only *mention* it (in a post); each list ascending and delta-encoded: the first id, then each id minus the previous one, shard n holding a range of words in sorted order; `shards.json` lists the first word of each shard; `ids/<n>.json` lists the SHA-256 of the feed URLs of ids n×1000 to n×1000+999. Ids are given most recently active first. Words are runs of letters, digits and spacing or enclosing marks after NFKC, lower-casing, NFKD and removing the nonspacing marks (accents), at most 40 characters, from the preview's title, subtitle, topics and URL host and the posts' titles and descriptions. |
| `docs/js-yaml.min.js` | js-yaml 4.1.0 (MIT), which the review page parses proposal files with. |
| `docs/style.css`, `docs/feedrule.svg` | The site's stylesheet and feedrule.com's icon. |
| `docs/sitemap.xml` | The index and every topic page with at least 3 feeds (smaller ones are marked `noindex`). |
| `docs/.nojekyll` | Tells GitHub Pages to serve the files as they are. |

`<h>` is the SHA-256 (hex) of the feed URL in UTF-8; `<h:2>` is its first 2 characters.

Topic names are lower-case `a-z`, `0-9`, `-`, `_`, `+` and `#` (`rust`, `web-development`,
`c++`). A topic's `<slug>` is its name with `+` spelled `plus` and `#` spelled `sharp`
(`c++` -> `cplusplus`, `c#` -> `csharp`).

Preview fields: `url` (the feed URL), `title`, `subtitle` (the feed's description), `site` (the feed's website, `http(s)` only), `bytes` (feed size at the last successful check),
`last` (date of the newest post, `YYYY-MM-DD`), `languages` (the languages detected on its posts,
as ISO 639 codes, sorted; empty if none), `topics` (topic names, most relevant first, at most 5;
empty if none stands out; only those in `topic/topics.txt` have a folder), `source` (the list the
feed was found in, as the site's sources table shows it: `name`, e.g. `kagisearch/smallweb`,
and `license`, e.g. `MIT`, `CC0-1.0`, `Common Crawl terms`; `name` may be `null`, then
`license` is an SPDX id), `posts_url` (the feed's posts file on the `posts` branch, see below;
`null` if it has none). `title`, `subtitle`, `site`, `bytes`, `last`, `source` and `posts_url` may be
`null`.

## Posts

The feeds' recent posts are on the `posts` branch (served at
`https://raw.githubusercontent.com/feedrule/indexer/posts/`), one JSON file per feed at
`data/posts/<h:2>/<h>.json` (the same `<h>` as its preview). A file is kept after the feed's posts are
cleared from the database, so it holds the latest posts seen. Fields: `url` (the feed URL),
`posts` (up to 3 of the feed's most recent posts,
newest first, each `link`, `title`, `description` (the start of the post) and `date` (the post's
newest date, `YYYY-MM-DD`, UTC); any of them may be `null`, and only `http(s)` links are given).

Titles, subtitles and posts come from the feeds: treat them as untrusted plain text, never as
HTML.
