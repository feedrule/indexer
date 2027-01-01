# Publishing

Publishing turns the database into what visitors see: data files, a static website and a search
index. It runs in `publish.yml`, once a day and when the site's code changes. It only reads the database and
the feeds' posts, and writes to the `output` branch. There is no server.

## What gets published

A feed is listed when it has a recent successful check and a recent post (the exact rules are in
the [README](../README.md#which-feeds-are-listed)); not while its latest check found it
disallowed by robots.txt. Everything below is built from the listed
feeds only.

- **Data files** (`indexer export`): per topic, an OPML file and a plain list of feed URLs; the
  same for all feeds together; and one small JSON *preview* per feed, for the site's scripts.
  `SPEC.md` describes them for developers and is copied into the output.
- **The website** (`docs/`): the home page (largest topics, a search box, the sources), one page
  per topic, a preview page for any feed, a newsletter page (who runs a feed's email digest,
  before feedrule.com's form), a review page (for the reviewers of new feeds: it needs a token), the statistics page, the API tutorial and
  the topic map.
- **The search index** (`indexer search-index`, `docs/search/`): a static index, sharded into small
  JSON files, so the home page can search feeds without a backend.
- **Statistics** (`indexer stats`): a snapshot of the database and of the published files, as a page
  and as `stats.json`.

## Two branches

- **`output`** holds the data files and the site. GitHub Pages serves its `docs/` folder. Each run
  replaces it with a single fresh commit, so it never builds up history. The pages link the data
  files on raw.githubusercontent.com, so they don't count toward the Pages size limit.
- **`posts`** holds one file per feed with its recent posts. They are kept only here, never in
  the database: each check pushes the files of the feeds it read, and publishing only reads them.
  The same posts produce the same bytes, so unchanged feeds make no commit. `compact-posts.yml`
  squashes its history daily and deletes the files of feeds that are no longer listed.

## The website

The pages are Jinja templates (`src/indexer/publish/templates/`), prepared by `site.py`. There is
no front-end framework and no build step: just plain HTML, one stylesheet and small inline
scripts for the search box, filters and the preview page.

Everything that comes from a feed is untrusted: it is escaped, only http(s) URLs become links, and
links to feeds and their sites are `nofollow`. The scripts build pages with `textContent`, never
HTML strings. A post's `description_html` (sanitized by nh3 in the check, and again on export) is
the one piece of HTML: the preview and topic pages (`templates/posts.js`) parse it into an inert document and makes only the
allowed elements again, with only links keeping a URL. Images are never shown.

A topic lists first the feeds whose recent posts are most, and most recently, about it: each
such post adds 0.5 ^ (its age in days / 30) to the feed's score (`topic_scores`), read from the
feeds' posts files at publish; ties, and feeds with none, go newest post first. A topic page's
HTML holds its first 20 feeds; past those, "Show more" reads the
topic's `links.txt` once and builds the next rows from the feeds' previews. Each row's "Posts"
shows the feed's posts about the topic, from its posts file, fetched once: when the pointer
rests on it (150 ms) or focus reaches it, or else when it opens. One row is open at a time.

Each topic page links the topics similar to it (`publish/similar.py`): first those whose kept
clusters are closest in meaning, then, for the places left, those that often share posts with it.
They are worked out at each export from the `clusters` branch and the posts files, and only topic
names are published. A topic with nothing close enough shows none.

The topic map (`docs/topics.html`) shows the topics in 3D, similar ones close to each other, on a
plain canvas. The lines join the same similar topics as the topic pages. A topic apart from the
others is not drawn, but the map's search box leads to its page. A selected topic can show two of
its blogs, picked at random from those on its page, which the map fetches. The positions are worked
out at each export (`publish/layout.py`), and there is no layout to store: the kept clusters put the
topics in groups around a sphere, then the lines pull, and all topics push each other away, until
they settle. New posts change a few lines, so the topics move a little from one export to the next,
but the groups stay where they are until the kept clusters change.

Small topic pages are `noindex` and left out of the sitemap, so search engines don't see thin
pages. The sitemap itself lists only the main pages and a hand-picked set of topics
(`src/indexer/publish/picked-topics.txt`). The home page shows the first ones.

## Running it locally

```sh
mkdir -p output posts && HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm export
HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm search-index
HOST_UID=$(id -u) HOST_GID=$(id -g) docker compose run --rm stats
```

The previews, the search and the order of a topic's feeds use the posts in `posts/`: what a local
check wrote (see [Checking](04-checking.md)), or a checkout of the `posts` branch.

Export clears the output folder first, but only if it is empty or one it wrote before, so a wrong
path can't wipe anything else. Open `output/docs/index.html` to see the site.
