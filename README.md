# Feedrule Indexer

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

- **Browse by topic.** Each topic has a page with up to 200 feeds, most recently active first.
- **Search.** The search box on the home page finds topics, and feeds by any word in their title,
  description or recent posts. A search is a link you can share:
  [`?q=spring boot`](https://feedrule.github.io/indexer/?q=spring%20boot).
- **Preview a feed.** Each feed's preview shows its topics, languages and latest posts, so you can
  judge it before subscribing.
- **Subscribe to a whole topic.** Click **.OPML** on a topic's page and import the file in your
  feed reader (Feedly, Inoreader, NetNewsWire, FreshRSS, Miniflux, Thunderbird and most others
  have **Import OPML**). It holds the topic's 500 most recently active feeds, so for a big topic
  you may prefer to pick feeds from its page.
- **Get a feed by email.** The icon at the top right of each feed opens
  [feedrule.com](https://feedrule.com/) with that feed filled in. Feedrule also combines feeds and
  filters them.

## Which feeds are listed

A feed is listed when:

- it was fetched and read successfully at least once in the last 6 months, and
- its newest post is less than a year old.

English feeds get up to 5 of about 6,000 topics, chosen from the text of their posts. Feeds in
other languages get no topic yet, but you can still find them with the search box.

Titles and descriptions come from the feeds themselves and are not edited. Being listed means a
feed is alive, not that anyone vouches for its content.

## Where the feeds come from

The sources and their licenses are listed on the
[site's home page](https://feedrule.github.io/indexer/#sources). They are read as they are today,
so feeds added upstream show up here on their own. YouTube and Reddit feeds are left out: they are
platform feeds, not independent sites.

### Feeds from Common Crawl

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

## Add a feed

Open a pull request that adds the feed's URL to [`data/submissions.txt`](data/submissions.txt),
one URL per line. Once it is merged, the feed is checked in one of the next runs (feeds never
checked go first) and listed under its topics if it passes the rules above.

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
[DEVELOP.md](DEVELOP.md).

## License and credits

The code is MIT, see [LICENSE](LICENSE). Each feed URL comes from one of the sources listed on the
[site's home page](https://feedrule.github.io/indexer/#sources), under that source's license.

Topics are chosen with the MiniLM sentence model (all-MiniLM-L6-v2, Apache-2.0). Languages are
detected with fastText's language identification model (lid.176, by Facebook AI Research,
CC BY-SA 3.0).
