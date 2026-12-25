# Inputs

The `inputs` table holds every feed URL to check, one row per URL. It only grows (except through
`undo` and `drop-tables`), so a broken or truncated upstream list adds nothing harmful and removes
nothing.

- `url`: the feed URL, in the form the checker validates (primary key)
- `source`: where it was found: the list's URL, or the Common Crawl file
- `source_license`: that list's license (an SPDX id)
- `first_seen_at`: when the URL was first loaded
- `last_checked_at`: when it was last checked; `null` means never

## Curated lists: data/sources.toml

`data/sources.toml` names the lists, each with its license and the URL(s) of its list file(s):

```toml
[[source]]
name = "kagi-smallweb"
license = "MIT"
format = "lines"                    # or "opml", or "proposals" (the proposal YAML files)
homepage = "https://github.com/kagisearch/smallweb"
urls = ["https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt"]
```

The URLs point at a branch, not a commit, so each load reads the lists as they are today and
new feeds arrive without anyone editing the config. A source can also use `files`, paths in this
repository relative to `data/sources.toml`, read from disk. Files are downloaded with the
guarded fetcher; OPML is parsed with defusedxml, falling back to reading the `xmlUrl` attributes
when a hand-edited file is not well-formed (common). URLs are validated with the checker's
scheme, credential and port rules.

- **Licenses.** A URL found in several lists is credited to the most permissive one, by the
  `[licenses] ranking` (on a tie, the source listed first). Re-loading only moves a URL to a
  strictly more permissive source. Only openly licensed lists are used.
- **Duplicates.** A new URL is skipped if we already have its feed under another URL. Two URLs
  count as the same feed when `feed_key` (`net/urls.py`) is equal: it ignores http/https, `www.`,
  trailing slashes, session ids, and the feed's name or format at the end of the URL (`/feed/`,
  `/rss.xml`, `/atom`, `?feed=rss2`). The path before that counts, so `/blog/feed` and `/feed`
  stay two feeds. The URL we have stays, and takes the skipped one's source if that is strictly
  more permissive; between two new URLs, https wins, then the first listed. A URL that was
  checked and never worked does not keep out another one. The key is only compared, never
  stored: each load reads all the inputs and computes it, so its rules can change without a
  migration. It never looks at posts: the same blog on two domains is not caught, and nothing
  already in the table is removed.
- **Exclusions.** Feeds on the registrable domains in `data/excluded-domains.txt` (and their
  subdomains) are never loaded, proposed or checked, not even from a URL file like
  `data/recheck.txt`.
- **Failures.** A source that fails (file gone, malformed) is skipped and reported, and the
  others still load. In GitHub Actions a skipped source is a warning annotation on the run; the
  command fails only if no source could be read.

The sources and their licenses are listed on the [site's home page](https://feedrule.github.io/indexer/#sources) (`site.SOURCES`).

## Submissions

`data/submissions.txt` is an ordinary source (`files = ["submissions.txt"]`), listed last in
`data/sources.toml` so a feed that is also in another list keeps that list as its source.
`uv run pytest` checks that every line of it is a valid, unique URL.
