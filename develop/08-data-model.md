# Data model

`runs` has one row per `indexer run` (`id` is the run number, `started_at`, `finished_at`).

`health_checks` has one row per URL per run, with only per-check data (about 330 bytes per row, plus up to ~6 KB of recent posts for 3 days: 3 posts, descriptions up to 1,000 characters):

| column | meaning |
| --- | --- |
| `url` | the URL as given |
| `final_url` | the last URL requested (after redirects) |
| `http_status` | status of the last response |
| `parent_domain` | registrable domain of `url`, from the public suffix list bundled with `publicsuffixlist` |
| `redirected` | at least one redirect was followed |
| `first_redirect_status` | status of the first redirect: 301/308 permanent (update the URL), 302/303/307 temporary |
| `ip_address` | the final hop's server address; for a failed connection, the last address tried |
| `file_size` | bytes of the final body, after decompression (on a 304, like every content column: the previous successful check's) |
| `item_count` | number of `<item>` / `<entry>` elements |
| `last_item_date` | newest published/updated date among the items, ignoring dates more than a day ahead (`feed.FUTURE_MARGIN`: pinned posts dated 2099 or 9999, typos); null if every date is |
| `oldest_item_date` | oldest published/updated date among the items, ignoring future dates like `last_item_date`; `null` on a failure. Stored for later: nothing reads it yet |
| `ttl` | RSS `<ttl>` in minutes, if present and valid |
| `fetch_time_ms` | request start until the body is fully read, redirects included |
| `response_time_ms` | time to the response headers of the final request |
| `error` | `null` on success, otherwise one fixed identifier (below) |
| `etag`, `last_modified` | the validators of the final 200 response, as sent (on a 304, those it sent, or else the ones sent back) |
| `recent_posts` | JSON list of the feed's most recent posts (up to 3, newest first: `link`, `title`, `description`, `date` (YYYY-MM-DD, UTC), untrusted text); `null` on failure, and cleared by `cleanup` after 3 days |

`feeds` has one row per feed URL with its **latest** metadata, updated in place: a check that
parses the feed replaces every column (a field the feed no longer has becomes `null`), a failed
check or a 304 keeps the last known values.

| column | meaning |
| --- | --- |
| `url` | the feed URL (primary key) |
| `updated_at`, `parsed_at` | when a check last changed this row; when one last parsed the feed |
| `feed_kind` | `rss`, `rdf`, `atom` or `atom03` |
| `generator` | the feed's `<generator>` (or RDF `admin:generatorAgent`) |
| `site_url` | the website the feed names (RSS channel `<link>`, Atom alternate link) |
| `self_url` | where the feed says it lives (`atom:link rel="self"`) |
| `new_feed_url` | `<itunes:new-feed-url>`: the feed declares it has moved |
| `title` | feed title (Atom `<title>`, RSS channel `<title>`) |
| `subtitle` | Atom `<subtitle>` or RSS `<description>`, up to 500 characters |
| `language` | languages detected on the items: `de, en` (see below); what the feed declares (`<language>`, `xml:lang`) is not read |
| `topics` | topics from the text of the English items, most similar first: `rust, async` (see below) |
| `media_type` | `video` or `podcast` when at least half the items carry video or audio, otherwise `text`; `null` for an empty feed |
| `icon`, `logo` | Atom `<icon>`; Atom `<logo>`, RSS `<image><url>` or `<itunes:image>` |
| `rights`, `license` | Atom `<rights>`, RSS `<copyright>` or `dc:rights`; a license URL (`link rel="license"`, `creativeCommons:license`) |

The categories feeds publish are not read. `language` comes from `text/language.py` (plain text only, like `text/topics.py`): the text of
each of the first 30 items (title and the start of the description, markup stripped, up to 300
characters; kept in memory, never stored) goes through fastText's language identification model
`lid.176.ftz` (176 languages; the Docker image downloads it at a pinned SHA-256 and sets
`INDEXER_LID_MODEL`; model by Facebook AI Research, CC BY-SA 3.0). Items with under 40 characters
of text are skipped. A language becomes a label, an ISO 639 code, when it is detected on at
least 2 items and 20% of the judged items; labels are sorted and comma separated. Export
lists them in the previews; only English items are used for topics.

`topics` comes from `text/topics.py`, which works on plain text only (no RSS parsing, no language
detection, no database): the checker gives it the text of each item detected as English (its title and
the start of its description, as used for language detection) and the feed's own title and
subtitle (counted like 3 items; boilerplate such as "Just another WordPress site" or "Recent content
on …" removed; used only when the subtitle has at least 3 words of its own, since a bare name such
as "Feep! blog" dilutes the posts) are embedded with MiniLM (`all-MiniLM-L6-v2`, quantized ONNX, Apache-2.0; the image downloads the model and its
tokenizer at a pinned revision and SHA-256 and sets `INDEXER_MINILM_MODEL` and
`INDEXER_MINILM_TOKENIZER`), averaged into one vector and compared with every row of
`data/embeddings/topics.npy`, the precomputed embeddings of the names in `data/topics/topics.txt`
(one row per line, float16; the embedding set `topics`, see "Embedding sets" below). Names are mapped to their canonical form with `data/topics/synonyms.tsv`, at the
check and again by export (so a new synonym shows at the next publish, not only as feeds are re-checked). A feed
gets topics only if its best name beats its 8th best (distinct) name by at least 0.08: a vague
feed scores many unrelated names about equally. It then gets up to 5 names within 0.02 of the
best and at least 0.35, most similar first. Input and thresholds were tuned on 55 random listed
feeds, judged by hand: title + description found about 55% more right topics than titles alone;
wrong topics matter more than missing ones, so the thresholds favour precision: about 77% of the
model's topics were right, on about half of the feeds (a spread of 0.04 gave about 65% on about
80% of the feeds).
A fixed threshold did worse (43% right at 0.35 with titles; at 0.6, 68% right but on 17 of 58
feeds).

Authors' tags help as evidence and are never stored. The parser reads each item's categories
(RSS `<category>`, Atom `<category>`, `dc:subject`) in memory. A topic they name (matched after
dropping case, spaces, punctuation and a hashtag sign, in singular or plural, and through the
synonyms) on at least 2 English items and 20% of them is added after the model's own picks, up to 5
in all, if the model scores it at least 0.35 for the feed's posts. Items with more than 10 tags don't
count (tag stuffing). The floor keeps out tags about the blog itself (`journal`, `personal`,
`essay` score 0.15 to 0.32) and tags unrelated to the posts. On the 56 English feeds of the tuning
sample this added topics to 8 feeds (12 of 15 additions right, the rest close), and gave topics to
2 feeds the model alone left without.

A feed that still has no topic takes its author's first label: the first category of the newest
English item that has categories, if it names a topic (`first_author_topic`); no other category is
tried and the model doesn't vet it. This applies only when `en` is among the feed's detected
languages (`language`): a feed with a few English posts among others gets no fallback. On 1,000 sampled feeds this gave a topic to 59 of the 403
English feeds left without one; about 40-45% of those were right by hand judgment (filing labels
such as `news`, `archive` or `life` make up most of the rest), against about 75% for the model's
picks. It was accepted because a wrong topic is then at least one the author chose.

The feed's title and subtitle fix many feeds whose posts say little ("The Druids Garden. Spiritual
journeys in tending the living earth" gives `gardening, nature-writing, garden`) but pull towards
names about blogging when the subtitle is "Personal blog" or "Journal". Those names (`journal`,
`personal`, `opinion`, `feeds`, `diary`, `hobbies`, `writing-life`, `blogging-about-blogging`, …)
were removed from `topics.txt`, as were names that came out in the top 8 of many unrelated feeds
in a 1,000-feed run (`social-software`, `webtech`, `brainstorming`, `bazaar`, `projects`,
`future`). `indexer run` refuses to start if the topic set is stale; `indexer embeddings topics`
embeds every name in `topics.txt` in file order, with `-` and `_` read as spaces. To add or remove
a topic, edit `topics.txt` and let the workflow (or the command) rebuild the set.

**Embedding sets.** Every precomputed MiniLM embedding lives in `data/embeddings/`, one set per
name: `<name>.npy` (one unit-length row per text, float16) and `<name>.json` (rows, dimension, the
model, and the SHA-256 of the model, the tokenizer and each source file, by its path from the
repository root). Loading a set (`embeddings.read_set`) refuses it if any of those changed or the
row count differs, so a stale set is never used; `embeddings.write_set` builds one. `indexer
embeddings [NAME ...]` (compose service `embeddings`, no database, no network; about 20 s for
`topics`) rebuilds the named sets, or all of them; the sets it knows are in `cli.EMBEDDING_SETS`
(today only `topics`, from `data/topics/topics.txt`). The `embeddings.yml` workflow runs it on
every push to develop that changes a set's source or the `Dockerfile` (which pins the model)
and commits `data/embeddings/` to develop; it can also be started by hand. To add a set: a builder
that calls `write_set` with its texts and source files, an entry in `cli.EMBEDDING_SETS`, and its
sources in the workflow's `paths`. Never edit a set by hand. The quantized model's
output depends slightly on which names share a batch, so a rebuild also moves unchanged names a
little (cosine ~0.99 to their old vector); the same `topics.txt` always gives the same matrix. A feed with no
English item gets no topics.

**Proposal filter.** `data/proposals/training.toml` (on the `proposals` branch) lists reviewed proposal files (paths relative to it).
Every feed in them is a labelled example: `accept: true` or `accept: false`, except a feed
with `learn: false`, which is left out of the training whatever its label (proposal files write
`learn: true`; an older feed without the key counts as true). A
`reason: <reason>` on a rejected feed (one of
`training.REJECT_REASONS`: commercial, seo, press, republished, machine, forum, notices, unsafe,
other) is an optional note for people: it is checked but the model doesn't use it. Its text is what the reviewer saw (title,
about, categories, recent posts' titles and descriptions; not the language, dates, the WAT file,
links or a score), read from those fields. **Training is its own pipeline**, `train.yml`, by
hand only (it is slow): run it after merging reviews. It runs the `train` service (`indexer train
--save data/models`; no network, no database, no token), which trains the classic cheap text
classifier on them and stores it in `data/models/proposals-<hash>.npz`, with when it was trained
and on how many accepted and rejected feeds, and pushes it to the `binaries` branch (like
`clusters`: the branch's other files kept, one force-pushed commit, so the repository doesn't
grow with each retrain; the two workflows share the `binaries` concurrency group so neither
drops the other's files). `proposals.yml` takes `data/models/` from `binaries` and `indexer
proposals` loads the model (`training.stored_model`), never training: with none stored, the
proposals have no score and keep the crawl's order. The hash covers `training.toml`, every listed
file and `proposals/training.py`; when it no longer matches (reviews merged or code changed since
training), the stored model is still used and a warning says to run `train`. Locally:
`docker compose run --rm train` (after `mkdir -p data/models`), or `git fetch origin binaries &&
git checkout origin/binaries -- data/models`. TF-IDF over words and pairs
of neighbouring words, then a logistic regression over accepted and rejected, in numpy. Training
is deterministic: the same files always give the same model. Its threshold is the 30th percentile
(`training.CUT`) of the examples' cross-validated scores. `indexer train` prints its size and
threshold (and stores it only with `--save`). Training logs when it starts and ends (UTC), how long it took, how many accepted and rejected feeds it learned from and the model's size (terms, and the stored file's KB); `indexer proposals` logs what the loaded model was trained on (INFO lines shown without `-v`). `scripts/proposal_auc.py FILE ...` (standalone, PyYAML only)
measures how well it ranked a reviewed file: the AUC of each feed's `score` against its `accept`,
every feed counted (`learn: false` as rejected); the scores were written before the review, so it
is a held-out measure (28-161818: 0.860 over its 41 feeds with 1,000 characters of post text). Until 2026-11-28 proposals below the threshold were dropped
(only counted in the summary); now the score only orders the file, because dropped feeds were
never seen and the model's wrong drops couldn't be measured. Each new proposal's text (taken from its own rendered block) gets its probability of "accepted", and
every proposal is written, best first, with its `score` (`--training`; with a warning and in the
order checked if it can't be
trained, e.g. the config is missing or lists no accepted or no rejected feed). List only files made with the
current proposal rules and format, so all examples look alike. Measured on 2026-11-21 (trained on PRs #18 and #19, 500 feeds; tested on
300 fresh proposals made with today's rules, labelled the same way): AUC 0.82 (MiniLM centroids
0.76, MiniLM vectors, character n-grams and a pretrained text-quality model did no better);
dropping the lowest 30% removed about half the rejects and 10% of the accepted feeds. On
2026-11-22 one class per reason was replaced by two (accepted, rejected): AUC 0.81, the same
within noise, and every plain review becomes training data without labelling reasons. The score
rose by about 0.025 per doubling of the examples, so it improves slowly as reviews are added.

To try the model on any text, without a feed or a database, each TEXT being one post:

```sh
docker compose run --rm --no-deps check topics --title "Food in Jars" \
  --subtitle "A blog about canning, pickling, and cooking from scratch" \
  "Salted Vanilla Fig Jam. A sweet and salty jam" "How to Can Frozen Fruit. ..."
```

`--tags A,B` (repeatable, in the order of the TEXTs) gives each post's own tags.
`indexer languages TEXT...` does the same for languages: each post's detected language, then the
feed's labels.

Text columns have
markup stripped (with the contents of `script`, `style`, `noscript` and `template`, which are
code, not text) and whitespace collapsed, and are capped at 200 characters unless noted. URL
columns come from untrusted content: resolved against `final_url`, kept only if they are absolute
`http(s)` URLs without control characters (up to 2048 characters), and never fetched.

Error identifiers (`src/indexer/errors.py`): `invalid_url`, `blocked_ip`, `dns_nxdomain` (the
name does not exist or has no addresses), `dns_temporary`, `dns_error`, `connect_error`,
`tls_error`, `timeout`, `too_many_redirects`, `bad_redirect`, `rate_limited` (429, or 503 with
`Retry-After`), `http_4xx`, `http_5xx`, `http_other`, `header_too_large`, `protocol_error`,
`too_large`, `unsupported_encoding`, `decode_error`, `not_a_feed`, `parse_error`,
`internal_error`.
