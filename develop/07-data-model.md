# Data model

The state lives in:

- **Postgres** (Supabase in production, the compose `postgres` service locally): the feeds we
  know about and the results of checking them.
- **The `output` and `posts` branches**: what is published (see [Publishing](05-publishing.md)).
- **The `binaries` branch**: the trained proposal filter.
- **The `clusters` branch**: the sentence clusters kept by hand, which give feeds their topics.
- **The proposals**: the reviewed candidates, not published (see [Proposals](03-proposals.md)).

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
stored as fixed identifiers, listed in `src/indexer/errors.py`, and
for a failed fetch or a body that is not a feed in
[feedrule-rss-client](https://github.com/feedrule/rss-client/blob/main/src/feedrule_rss_client/errors.py).

## Languages and topics

Both are worked out from the feed's posts, not from what the feed declares, which is often wrong
or missing. The code is in `src/indexer/text/`, which knows nothing about RSS or the database.

- **Language**: fastText guesses the language of each recent post. A language becomes one of the
  feed's labels when enough posts are in it.
- **Topics**: only for feeds with English posts, and only from their recent posts: the same text
  the `posts` branch publishes, so a feed's topics can be checked against it. Each post's title
  and sentences are embedded with MiniLM, and each sentence takes the label of the kept cluster
  it falls in (the `clusters` branch, see [Maintenance](06-maintenance.md)), if it is close
  enough to that cluster's centre. Filler clusters take the asides and boilerplate every blog
  has, and never become topics. Topics are assigned per post: a sentence's label counts only if
  the whole post, embedded as one text, is also near that label, so the post's context rules
  out a word's other senses. A post's topics are its few labels with the most sentences. A
  feed's topics are its posts' topics put together, each once, with no further rule. Each post
  keeps its own in `recent_posts`, and so in its feed's file on the `posts` branch. Nothing
  else is used: not the feed's own title, nor the authors' tags.

To change the topics, edit the clusters: relabel one, raise its match similarity, or add a new
one (see [Maintenance](06-maintenance.md)). Checks read the `clusters` branch as it is, so the next check of each
feed uses the change. The clusters only make sense for the MiniLM that built them: changing the
model means clustering again.

Try the models on any text, without a feed or a database:

```sh
git fetch origin && git worktree add --detach kept origin/clusters  # once, mounted from kept/
docker compose run --rm --no-deps check topics --sentences \
  "Salted Vanilla Fig Jam. A sweet and salty jam..." "How to Can Frozen Fruit. ..."
docker compose run --rm --no-deps check languages "Ein Beitrag auf Deutsch." "A post in English."
```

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
