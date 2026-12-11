# Inputs

The `inputs` table holds every feed URL to check, one row per URL. It only grows: nothing ever
deletes from it, so a broken or truncated upstream list adds nothing harmful and removes
nothing.

| column | meaning |
| --- | --- |
| `url` | the feed URL, in the form the checker validates (primary key) |
| `source` | where it was found: the list file's URL, or the Common Crawl file |
| `source_license` | that list's license (an SPDX id) |
| `first_seen_at` | when the URL was first loaded |
| `last_checked_at` | when it was last checked; `null` means never |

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
- **Exclusions.** Feeds on the registrable domains in `[exclude] domains` (and their subdomains)
  are never loaded.
- **Failures.** A source that fails (file gone, malformed) is skipped and reported, and the
  others still load. In GitHub Actions a skipped source is a warning annotation on the run; the
  command fails only if no source could be read.

The sources and their licenses are listed on the [site's home page](https://feedrule.github.io/indexer/#sources) (`site.SOURCES`).

## Submissions

`data/submissions.txt` is an ordinary source (`files = ["submissions.txt"]`), listed last in
`data/sources.toml` so a feed that is also in another list keeps that list as its source.
`uv run pytest` checks that every line of it is a valid, unique URL.
