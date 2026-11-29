# Output files

The data files of the `output` branch, for apps and scripts (examples at the end). `<h>` is the SHA-256 (hex) of the feed
URL in UTF-8; `<h:2>` is its first 2 characters.

- `topic/topics.txt`: the published topic names, one per line, most feeds first.
- `topic/<slug>/links.txt`: the topic's feed URLs, one per line, most recently active first (at
  most 50,000).
- `topic/<slug>/feeds.opml`: OPML 2.0, the 500 most recently active feeds of the topic.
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
- `topics`: topic names, most relevant first, at most 5 (may be empty). Only those in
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
  `description` (the start of the post) and `date` (`YYYY-MM-DD`, UTC). Any of them may be `null`.

Titles, subtitles and posts come from the feeds: treat them as untrusted plain text, never as
HTML.

## Search index

It maps each word to the feeds that contain it, as the `<h>` of their URLs (the same `<h>` as their
preview and posts file). Served by GitHub Pages at `https://feedrule.github.io/indexer/search/`. It
covers the feeds with a posts file. To look up a word: find its shard in `shards.json`, read its two
id lists in that shard, then each id's `<h>` in `ids/`.

- `shards.json`: the first word of each words shard, in sorted order (by UTF-16 code unit).
- `words/<n>.json`: `{word: [about, mentions]}`, the ids of the feeds about the word (in their
  title, subtitle, URL host or topics), then of those that only mention it (in a post). Each list
  is ascending and delta-encoded: the first id, then each id minus the previous one.
- `ids/<n>.json`: the `<h>` of ids n×1000 to n×1000+999. Ids are given most recently active first.

Words are the runs of letters, digits and spacing or enclosing marks after NFKC, lower-casing, NFKD
and removing the nonspacing marks (accents), at most 40 characters.

## Examples

A step-by-step tutorial with these examples is on the website:
[feedrule.github.io/indexer/api/](https://feedrule.github.io/indexer/api/). They are in Python,
with only the standard library, and each one builds on the ones before it. The outputs are
illustrative (the feeds are made up).

Setup:

```python
import bisect
import hashlib
import json
import unicodedata
from itertools import accumulate
from urllib.request import urlopen

OUTPUT = "https://raw.githubusercontent.com/feedrule/indexer/output/"
SEARCH = "https://feedrule.github.io/indexer/search/"


def download(url):
    with urlopen(url) as response:
        return response.read().decode("utf-8")


def download_json(url):
    return json.loads(download(url))
```

Example 1, a feed by its URL:

```python
def sha_of(feed_url):
    """Every feed is stored under the SHA-256 of its URL."""
    return hashlib.sha256(feed_url.encode("utf-8")).hexdigest()


def show_feed(sha):
    """Print a feed's title and URL, then its recent posts."""
    # The preview is at previews/<first 2 characters of the SHA>/<SHA>.json.
    preview = download_json(f"{OUTPUT}previews/{sha[:2]}/{sha}.json")
    print(preview["title"], preview["url"])
    # Up to 3 recent posts, newest first, if the feed has a posts file.
    if preview["posts_url"]:
        for post in download_json(preview["posts_url"])["posts"]:
            print("  -", post["date"] or "(no date)", post["title"])


show_feed(sha_of("https://blog.example.com/feed.xml"))
```
```
Ada's Workshop https://blog.example.com/feed.xml
  - 2026-11-24 A tiny RSS reader in 100 lines
  - 2026-11-10 Why I still write HTML by hand
  - 2026-10-28 A week without notifications
```

Example 2, the feeds of a topic:

```python
def topic_feeds(slug):
    """A topic's feed URLs, most recently active first."""
    return download(f"{OUTPUT}topic/{slug}/links.txt").split()


for feed_url in topic_feeds("kotlin")[:3]:
    show_feed(sha_of(feed_url))
```
```
Null Safety Weekly https://nullsafe.example.net/feed
  - 2026-11-27 Five ways to avoid !! in your codebase
  - 2026-11-20 Sealed classes for state machines
  - 2026-11-13 What's new in the Kotlin compiler
Coroutine Corner https://coroutines.example.org/rss
  - 2026-11-25 Structured concurrency, explained with coffee
  - 2026-11-02 Flows are just sequences that wait
  - 2026-10-19 Cancelling a coroutine politely
Compose Notes https://compose.example.com/atom.xml
  - 2026-11-22 Recomposition, one frame at a time
  - 2026-10-30 Previews that actually help
  - 2026-10-01 Theming without tears
```

Example 3, a one-word search:

```python
def utf16(text):
    """The index sorts words as JavaScript does (by UTF-16 code unit)."""
    return text.encode("utf-16-be")


def search_word(word):
    """The ids of the feeds about the word, and of those that only mention it in a post."""
    # shards.json lists the first word of each shard: the word is in the last shard
    # that starts at or before it.
    first_words = download_json(SEARCH + "shards.json")
    shard = bisect.bisect_right(first_words, utf16(word), key=utf16) - 1
    about, mentions = download_json(f"{SEARCH}words/{shard}.json").get(word, [[], []])
    # Each id is stored as the gap from the previous one: a running sum gives them back.
    return list(accumulate(about)), list(accumulate(mentions))


def sha_of_id(feed_id):
    """ids/<n>.json lists the SHAs of the ids n*1000 to n*1000+999."""
    return download_json(f"{SEARCH}ids/{feed_id // 1000}.json")[feed_id % 1000]


about, mentions = search_word("kotlin")
for feed_id in about[:3]:  # the most recently active first
    show_feed(sha_of_id(feed_id))
```
```
Null Safety Weekly https://nullsafe.example.net/feed
  - 2026-11-27 Five ways to avoid !! in your codebase
  - 2026-11-20 Sealed classes for state machines
  - 2026-11-13 What's new in the Kotlin compiler
Coroutine Corner https://coroutines.example.org/rss
  - 2026-11-25 Structured concurrency, explained with coffee
  - 2026-11-02 Flows are just sequences that wait
  - 2026-10-19 Cancelling a coroutine politely
Kotlin Daily https://daily.example.dev/kotlin.xml
  - 2026-11-21 Extension functions you will use every day
  - 2026-11-14 Data classes beyond equals()
  - (no date) Getting started with Kotlin scripting
```

Example 4, a search of several words:

```python
def words(text):
    """Split text into words as the index does: lower-case, accents removed."""
    text = unicodedata.normalize("NFKD", unicodedata.normalize("NFKC", text).lower())
    chars = []
    for c in text:
        category = unicodedata.category(c)
        if category != "Mn":  # Mn: the accents
            letter = category[0] in "LN" or category in ("Mc", "Me")
            chars.append(c if letter else " ")
    return [w for w in "".join(chars).split() if len(w) <= 40]


def search(query):
    """The ids of the feeds that contain every word, those about more of the words first."""
    found = None
    about_count = {}
    for word in set(words(query)):
        about, mentions = search_word(word)
        for feed_id in about:
            about_count[feed_id] = about_count.get(feed_id, 0) + 1
        ids = set(about) | set(mentions)
        found = ids if found is None else found & ids
    return sorted(found or (), key=lambda feed_id: (-about_count.get(feed_id, 0), feed_id))


for feed_id in search("Kotlin coroutines")[:3]:
    show_feed(sha_of_id(feed_id))
```
```
Coroutine Corner https://coroutines.example.org/rss
  - 2026-11-25 Structured concurrency, explained with coffee
  - 2026-11-02 Flows are just sequences that wait
  - 2026-10-19 Cancelling a coroutine politely
Android After Hours https://android.example.com/feed/
  - 2026-11-26 Moving our app from callbacks to coroutines
  - 2026-11-12 Background work that survives rotation
  - 2026-10-29 A faster cold start
Backend Brew https://brew.example.io/rss.xml
  - 2026-11-18 Ktor and coroutines under load
  - 2026-11-04 Connection pools, revisited
  - 2026-10-21 Timeouts are a feature
```
