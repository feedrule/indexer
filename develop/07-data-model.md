# Data model

The state lives in three places:

- **Postgres** (Supabase in production, the compose `postgres` service locally): the feeds we
  know about and the results of checking them.
- **The `output` and `posts` branches**: what is published (see [Publishing](05-publishing.md)).
- **The `proposals`, `binaries` and `clusters` branches**: reviewed proposals, the trained
  proposal filter, and the sentence clusters kept by hand (experimental).

Liquibase owns the schema (`src/indexer/db/liquibase/changelog/`), and `src/indexer/db/models.py`
mirrors it as dataclasses. Look there for the exact columns.

## Tables

- **`inputs`**: every feed URL we know about, where it came from and its license, and when it was
  last checked. It is the list of candidates: being an input doesn't mean being listed. See
  [Inputs](02-inputs.md).
- **`runs`**: one row per check run, with its start and end time.
- **`health_checks`**: one row per URL per run, recording what that check found: the status,
  redirects, timings, the error if any, the newest item's date, and the feed's few most recent
  posts. Rows are kept small because there are many of them. `cleanup` deletes old ones,
  keeping each feed's latest success, and clears the posts after a few days.
- **`feeds`**: one row per feed with its latest metadata (title, subtitle, site, languages,
  topics, ...). A check that parses the feed replaces the row; a failed check leaves it as it was,
  so a feed that is down for a while keeps its title. Descriptive fields use Atom's names.

A feed is listed when its latest successful check is recent and found a recent post. So listing
reads `health_checks` for freshness and `feeds` for what to show.

Everything that comes from a feed is untrusted. Text is stripped of markup and capped, URLs are
kept only if they are absolute http(s), and no URL found in a feed is ever fetched. Errors are
stored as fixed identifiers, listed in `src/indexer/errors.py`.

## Languages and topics

Both are worked out from the feed's posts, not from what the feed declares, which is often wrong
or missing. The code is in `src/indexer/text/`, which knows nothing about RSS or the database.

- **Language**: fastText guesses the language of each recent post. A language becomes one of the
  feed's labels when enough posts are in it.
- **Topics**: only for feeds with English posts. The posts, plus the feed's title and subtitle, are
  embedded with MiniLM and compared with every name in `data/topics/topics.txt`. A feed gets the
  few closest names only if they clearly stand out; a vague feed gets none. Precision comes first:
  no topic is better than a wrong one.
- **Authors' tags** are used as evidence: a tag that names a topic and fits the posts can be
  added. Tags are never stored.
- **Fallback**: a feed still without a topic takes the first tag of its newest tagged English post,
  if that tag names a topic. A wrong topic is then at least one the author chose.

To change the topics, edit `data/topics/topics.txt` (and `synonyms.tsv` for other names of the
same topic). The `embeddings` workflow rebuilds the topic vectors, and checks refuse to run with
stale ones.

Try the models on any text, without a feed or a database:

```sh
docker compose run --rm --no-deps check topics --title "Food in Jars" \
  --subtitle "A blog about canning, pickling, and cooking from scratch" \
  "Salted Vanilla Fig Jam. A sweet and salty jam" "How to Can Frozen Fruit. ..."
docker compose run --rm --no-deps check languages "Ein Beitrag auf Deutsch." "A post in English."
```

## Embedding sets

Precomputed MiniLM vectors live in `data/embeddings/` as pairs of files: `<name>.npy` (the vectors)
and `<name>.json` (what they were built from, with checksums of the model and the source files).
Loading a set fails if anything it was built from has changed, so a stale set is never used
silently. Rebuild sets with `indexer embeddings` (or let `embeddings.yml` do it); never edit them
by hand. Today there is one set, `topics`.

## Proposal filter

The `score` on each proposed feed comes from a small text classifier (TF-IDF and logistic
regression, in numpy) trained on past review decisions.

- **Training data**: every proposal file on the `proposals` branch, since a file only gets there
  once it is reviewed. `data/proposals/training.toml` names the few to leave out. Each feed in
  them is an example, accepted or rejected, unless marked `learn: false`. The model sees the same
  text the reviewer saw.
- **Training** is its own workflow, `train.yml`, started by hand after merging reviews. It stores
  the model on the `binaries` branch, where the proposals workflow picks it up. If reviews were
  merged since, the old model is still used and a warning says to retrain.
- **Measuring**: `scripts/proposal_auc.py FILE` gives the AUC of the scores against the review
  decisions. The scores were written before the review, so it is an honest held-out measure.

The score only orders the proposals, best first. It never drops a feed, because a feed it dropped
would never be reviewed, and its mistakes could never be measured.

Locally: `docker compose run --rm train` (after `mkdir -p data/models`), or fetch a trained model
with `git checkout origin/binaries -- data/models`.
