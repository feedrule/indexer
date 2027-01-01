# Feeds found in Common Crawl

Besides the curated lists, the directory has feeds we found ourselves, in
[Common Crawl](https://commoncrawl.org), a public archive of the web.

We look in crawls from about five years ago. A feed that was there then and still publishes today
has already survived the test of time.

A feed gets in through these steps:

1. Web pages announce their feeds in their headers. We collect those addresses from a random part
   of an old crawl.
2. We drop the ones we already have, the ones whose address doesn't look like a site's main feed,
   and the [excluded domains](../data/excluded-domains.txt).
3. We fetch the rest and keep the feeds that are alive, active and in English, and that pass some
   content checks against spam and adult sites.
4. What's left is reviewed, with the help of language models. Only accepted feeds are added.

The accepted feeds are in [`data/commoncrawl.txt`](../data/commoncrawl.txt), which is loaded like
any other list (see [Inputs](02-inputs.md)). From then on they are checked like every other feed,
and one that stops publishing is no longer listed. The ones listed today are in
[`feedrule-indexer.txt`](https://github.com/feedrule/indexer/blob/output/feedrule-indexer.txt).
