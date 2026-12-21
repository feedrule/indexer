# Feedrule: a directory of active RSS feeds

Tens of thousands of RSS and Atom feeds, sorted by topic, that are **still alive**. Every feed is
re-checked about every two weeks, and only feeds that work and have posted in the last year are
listed. Dead feeds drop off on their own; nobody prunes the list by hand.

**[Browse and search the feeds →](https://feedrule.github.io/indexer/)**

A few popular topics: [ai](https://feedrule.github.io/indexer/topic/ai/) ·
[security](https://feedrule.github.io/indexer/topic/security/) ·
[javascript](https://feedrule.github.io/indexer/topic/javascript/) ·
[programming](https://feedrule.github.io/indexer/topic/programming/) ·
[python](https://feedrule.github.io/indexer/topic/python/) ·
[linux](https://feedrule.github.io/indexer/topic/linux/) ·
[books](https://feedrule.github.io/indexer/topic/books/) ·
[writing](https://feedrule.github.io/indexer/topic/writing/) ·
[music](https://feedrule.github.io/indexer/topic/music/) ·
[design](https://feedrule.github.io/indexer/topic/design/) ·
[travel](https://feedrule.github.io/indexer/topic/travel/)

## Find feeds

- **Browse by topic.** Each topic has a page with all its feeds. Those whose recent posts are
  most, and most recently, about the topic come first.
- **Search.** The search box on the home page finds topics, and feeds by any word in their title,
  description or recent posts. A search is a link you can share:
  [`?q=spring boot`](https://feedrule.github.io/indexer/?q=spring%20boot).
- **Preview a feed.** Each feed's preview shows its topics, languages and latest posts, so you can
  judge it before subscribing.
- **Subscribe to a whole topic.** Click **.OPML** on a topic's page and import the file in your
  feed reader (Feedly, Inoreader, NetNewsWire, FreshRSS, Miniflux, Thunderbird and most others
  have **Import OPML**). It holds the first 500 feeds of the topic's page, so for a big topic
  you may prefer to pick feeds from its page.
- **Get a feed by email.** A feed's Newsletter link (an icon in search results) leads to
  [feedrule.com](https://feedrule.com/) with that feed filled in, through a page that says the
  digest comes from Feedrule, not the blog. Feedrule also combines feeds and
  filters them.

## Which feeds are listed

A feed is listed when:

- it was fetched and read successfully at least once in the last 6 months,
- its newest post is less than a year old, and
- its site's robots.txt lets us fetch it.

English feeds get topics from the text of their recent posts: up to 3 per post, so up to 9 per
feed, out of a few thousand. Feeds in other languages get no topic yet, but you can still find
them with the search box.

Titles and descriptions come from the feeds themselves and are not edited. Being listed means a
feed is alive, not that anyone vouches for its content.

## Where the feeds come from

Our feeds come from the curated lists shown on the
[home page](https://feedrule.github.io/indexer/#sources) and from our semi-automated proposal
process. Read more about that process
[here](https://github.com/feedrule/indexer/tree/proposals/data/proposals#readme).

## Add a feed

Open a pull request that adds the feed's URL to [`data/submissions.txt`](data/submissions.txt),
one URL per line. Once it is merged, the feed is checked in one of the next runs (feeds never
checked go first) and listed under its topics if it passes the rules above.

## Report or remove a feed

Something wrong with a feed, or want yours removed? Click **Report** next to the feed's domain
(on its topic pages, in search results or on its preview), then write to
[support@feedrule.com](mailto:support@feedrule.com) or open a GitHub issue. If it's your feed, we'll
remove it.

We also honor robots.txt: our user agent is `Feedrule-Indexer`, and a feed your robots.txt
disallows (for us or for all robots) is unlisted at its next check.

## For developers

Everything the site shows is in plain files you can use from your own code, with no key and no
sign-up:

- [The API page](https://feedrule.github.io/indexer/api/): a short tutorial, from fetching one
  feed to searching (experimental).
- [`SPEC.md`](https://github.com/feedrule/indexer/blob/output/SPEC.md): every data file and field.
- The [`output`](https://github.com/feedrule/indexer/tree/output) branch: topic lists (`links.txt`
  and OPML), a preview per feed, and `all/` with every listed feed. It is replaced on every
  publish and keeps no history: link to the branch, not to a commit.
- The [`posts`](https://github.com/feedrule/indexer/tree/posts) branch: each feed's latest posts.
- The [statistics page](https://feedrule.github.io/indexer/stats/): how active the feeds are and
  how they are served.

## How it works

A Python tool, **indexer**, runs as GitHub Actions workflows: it loads feed URLs from the sources,
checks the feeds a few thousand a day, assigns their languages and topics, and publishes the
lists, the site and the search index to GitHub. The only other piece is a free Supabase Postgres
database. There is no server, and running it costs nothing.

Setup, commands, the workflows, the data model and the security model are in
[develop/](develop/01-overview.md).

## License and credits

The code is MIT, see [LICENSE](LICENSE). Each feed URL comes from one of the sources listed on the
[site's home page](https://feedrule.github.io/indexer/#sources), under that source's license.
The feeds' titles, descriptions and post excerpts belong to their authors: they are previews that
link back to each post, and the MIT license does not cover them.

Topics are chosen with the MiniLM sentence model (all-MiniLM-L6-v2, Apache-2.0). Languages are
detected with fastText's language identification model (lid.176, by Facebook AI Research,
CC BY-SA 3.0).
