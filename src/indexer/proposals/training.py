"""A score for proposals, learned from past reviews: the reviewed proposal files (every one on
the proposals branch, except those data/proposals/training.toml excludes) are read as labelled
examples, a small model is trained on them by
`indexer train --save data/models` (the train workflow, by hand only: it is slow; `store_model`,
kept on the binaries branch), and `indexer proposals` loads it (`stored_model`, never training)
and writes the new proposals best first by its score. It drops none by default (since
2026-11-28: a dropped feed was never seen, so wrong drops could not be measured);
`--min-score` drops those below a score, by hand.

A proposal file (proposals/files.py) holds one YAML document per feed: what the reviewer
saw, and `accept: true` if they accepted it; a rejected feed may say why: `reason: <reason>`
(one of REJECT_REASONS; a note for people, checked but not used by the model). `learn: false`
keeps a feed out of the training (a review that shouldn't teach the model, whatever its label);
`learn: true`, written by default, or no `learn` at all (older files) keeps it in. Each feed
becomes a `Reviewed`: the URL, the label, the reason, whether to learn from it and the text the
reviewer read (title,
about, categories, the recent posts' titles and descriptions; not the bookkeeping: language,
dates, the WAT file, post links, a score), all in memory.

The model is the classic cheap text classifier: TF-IDF over words and word pairs, then a
logistic regression over CLASSES (accepted or rejected), trained in numpy. A proposal's score is
its probability of "accepted". The threshold is the CUT quantile of the examples' cross-validated
scores (about CUT of proposals like the examples score below it): `indexer train` prints it, as
a reference; nothing is dropped by it any more. Measured on 300 fresh
proposals (trained on 500): AUC 0.81; dropping the lowest 30% removed about half of the rejects
and 12% of the accepted feeds. One class per reason scored the same within noise (2026-11-22,
0.816 vs 0.812) but needs a reason on every reject; two classes learn from plain reviews. Training
is deterministic, so every run on the same files gets the same model.

The stored model's file name is a hash of the config, every training file and this module, and
the file keeps when it was trained and on how many accepted and rejected feeds. `indexer
proposals` uses the stored model even when the reviews or the code changed since (the name no
longer matches): an older model still sorts, and it warns to run the train workflow.

Training logs (INFO, shown by `indexer proposals` and `indexer train` without -v) when it starts
and ends, how long it took, how many accepted and rejected examples it learned from and the
model's size (terms); storing logs the file's size, and loading what the model was trained on.
"""

import hashlib
import logging
import re
import time
import tomllib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
from scipy import sparse

from indexer.sources import SourceError, proposal_documents

TRAINING_CONFIG = Path("data/proposals/training.toml")  # on the proposals branch
MODEL_DIR = Path("data/models")  # the stored model (git-ignored here, on the binaries branch)
CUT = 0.30  # the threshold's quantile: about this share of proposals score below it
# Why a feed was rejected, as a reviewer may note it (`reason:`, optional; not used by the model,
# which only learns accepted or rejected).
REJECT_REASONS = (
    "commercial",  # a business's own marketing, shop or service blog
    "seo",  # generic SEO, affiliate or guest-post content
    "press",  # press releases, PR wires, promotion
    "republished",  # syndicated or aggregated content, radio content farms
    "machine",  # automated listings: packages, jobs, products, fonts, maps
    "forum",
    "notices",  # an organisation's, club's, council's or school's notices
    "unsafe",  # scams, spam, conspiracy, gambling, adult content
    "other",
)


CLASSES = ("accepted", "rejected")
MIN_DF = 2  # a term must occur in this many examples to be used
L2 = 1e-3  # weight penalty
STEPS = 400  # Adam steps (full batch)
FOLDS = 5  # cross-validation folds for the threshold

Matrix = npt.NDArray[np.float32]
Features = sparse.csr_array  # TF-IDF rows: nearly every cell is 0, so only the others are stored


log = logging.getLogger(__name__)


class TrainingError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Reviewed:
    url: str
    accepted: bool
    text: str  # what the reviewer saw, as one line of plain text
    reason: str | None = None  # why it was rejected (REJECT_REASONS), if the reviewer said
    learn: bool = True  # False: not a training example (`learn: false`)


def training_files(config: Path = TRAINING_CONFIG) -> list[Path]:
    """Every proposal file (*.yaml) under the config's folder, oldest first, except those its
    `exclude` names (paths relative to it). A proposal file reaches the proposals branch only
    once it is reviewed, so each new one is learned from without being listed."""
    data = tomllib.loads(config.read_text(encoding="utf-8"))
    if unknown := sorted(set(data) - {"exclude"}):
        raise TrainingError(f"{config}: unknown keys {', '.join(unknown)} (only exclude)")
    exclude = data.get("exclude", [])
    if not isinstance(exclude, list) or not all(isinstance(f, str) and f for f in exclude):
        raise TrainingError(f"{config}: exclude must be a list of paths")
    found = sorted(config.parent.rglob("*.yaml"))
    if missing := sorted(set(exclude) - {f.relative_to(config.parent).as_posix() for f in found}):
        raise TrainingError(f"{config}: excluded files not found: {', '.join(missing)}")
    return [f for f in found if f.relative_to(config.parent).as_posix() not in exclude]


def parse_proposals(text: str) -> list[Reviewed]:
    """Every feed in a proposal file's text, in order: its URL, whether it was accepted, the
    text the reviewer saw, the reason it was rejected, if given, and whether to learn from it
    (`learn`, true when absent). TrainingError on a malformed file, an `accept` or `learn` that
    isn't true or false, an unknown reason or a reason on an accepted feed."""
    try:
        feeds = proposal_documents(text.encode("utf-8"))
    except SourceError as exc:
        raise TrainingError(str(exc)) from exc
    proposals = []
    for feed in feeds:
        url, accepted, reason = feed["url"], feed.get("accept"), feed.get("reason")
        if not isinstance(accepted, bool):
            raise TrainingError(f"{url}: accept must be true or false")
        learn = feed.get("learn", True)
        if not isinstance(learn, bool):
            raise TrainingError(f"{url}: learn must be true or false")
        if reason is not None:
            if accepted:
                raise TrainingError(f"{url}: accepted, but has a rejection reason")
            if reason not in REJECT_REASONS:
                raise TrainingError(f"{url}: unknown rejection reason {reason!r}")
        proposals.append(Reviewed(url, accepted, reviewed_text(feed), reason, learn))
    return proposals


def reviewed_text(feed: dict[str, Any]) -> str:
    """What the reviewer read about a feed, as one line: title, about, categories, and each
    recent post's title and description."""
    parts = [str(feed.get("title") or ""), f"about: {feed['about']}" if feed.get("about") else ""]
    if "categories" in feed:
        names = ", ".join(f"{k} {n}" for k, n in (feed["categories"] or {}).items())
        parts.append(f"categories: {names or 'none'}")
    for post in feed.get("recent_posts") or []:
        parts += [str(post.get("title") or ""), " ".join(post.get("description") or [])]
    return " ".join(" ".join(parts).split())


def read_examples(config: Path = TRAINING_CONFIG) -> list[Reviewed]:
    """Every proposal in the training files to learn from (not `learn: false`), in the files'
    order."""
    return [
        p
        for path in training_files(config)
        for p in parse_proposals(path.read_text("utf-8"))
        if p.learn
    ]


def tokens(text: str) -> list[str]:
    """Lower-case ASCII words and pairs of neighbouring words ("press_release")."""
    # The model can't read sentences; it only sees which "terms" a text contains. Single words
    # lose their context ("press" alone is ambiguous), so we also add each pair of neighbouring
    # words: "press_release" is a much stronger hint of a PR feed than "press" or "release".
    words = re.findall(r"[a-z0-9]+", text.lower())
    return words + [f"{a}_{b}" for a, b in pairwise(words)]


@dataclass(frozen=True, slots=True)
class ProposalModel:
    vocab: dict[str, int]
    idf: Matrix
    weights: Matrix  # (terms + 1) x len(CLASSES); the last row is the bias
    threshold: (
        float  # about CUT of proposals score below it (printed by indexer train, not applied)
    )
    accepted: int = 0  # the examples it learned from
    rejected: int = 0
    trained_at: str = ""  # UTC, when training ended

    def scores(self, texts: Sequence[str]) -> list[float]:
        """Each text's probability of "accepted"."""
        if not texts:
            return []
        # Using a trained model ("inference") is cheap: turn each text into the same kind of
        # number row as during training, multiply by the learned weights to get one raw score
        # per class, and let softmax turn those raw scores into probabilities that add up to 1.
        # Column 0 is "accepted" (see CLASSES).
        x = _features([tokens(t) for t in texts], self.vocab, self.idf)
        return [float(p) for p in _softmax(_with_bias(x) @ self.weights)[:, 0]]


def train_model(config: Path = TRAINING_CONFIG) -> ProposalModel:
    """The model trained on every example of the files `config` lists, in memory; TrainingError
    unless both accepted and rejected examples occur."""
    examples = read_examples(config)
    accepted = sum(p.accepted for p in examples)
    counts = f"{accepted} accepted and {len(examples) - accepted} rejected feeds"
    files = len(training_files(config))
    log.info(
        "proposal filter: training started at %s on %s from %d file%s",
        _now(),
        counts,
        files,
        "" if files == 1 else "s",
    )
    started = time.monotonic()
    # Step 1, the answers: y holds what reviewers decided, one number per example (0 accepted,
    # 1 rejected). The whole job of training is to find weights that reproduce these answers.
    y = np.array([_label(p) for p in examples], dtype=np.int64)
    if not (y == 0).any() or (y == 0).all():
        raise TrainingError("training needs both accepted and rejected examples")
    # Step 2, the vocabulary: every term seen in at least MIN_DF examples gets a column number.
    # A term seen only once can't teach anything general (it would just memorise that one feed).
    # idf ("inverse document frequency") is a weight per term: rare terms get a high weight and
    # terms in nearly every example ("the", "posts") a low one, because they tell feeds apart
    # less well.
    docs = [tokens(p.text) for p in examples]
    df = Counter(term for doc in docs for term in set(doc))
    vocab = {t: i for i, t in enumerate(sorted(t for t, n in df.items() if n >= MIN_DF))}
    idf = np.array([np.log((1 + len(docs)) / (1 + df[t])) + 1 for t in vocab], dtype=np.float32)
    x = _features(docs, vocab, idf)
    # Step 3, the threshold: the score about CUT of new proposals fall below. We need to know what
    # scores new proposals get. Scoring the training examples would lie: the model has seen
    # them and scores them too confidently. So we use cross-validation: split the examples into
    # FOLDS groups, train on all groups but one, score the left-out group, and repeat for each
    # group. Every example then has an honest score from a model that never saw it, and the
    # CUT quantile of those scores is the threshold.
    held_out = np.zeros(len(examples), dtype=np.float32)
    folds = np.arange(len(examples)) % FOLDS
    for k in range(FOLDS):
        log.info("proposal filter: fit %d of %d", k + 1, FOLDS + 1)
        seen = folds != k
        w = _fit(x[seen], y[seen], len(CLASSES))
        held_out[~seen] = _softmax(_with_bias(x[~seen]) @ w)[:, 0]
    # Step 4, the real model: trained on every example, since more examples make better weights.
    log.info("proposal filter: fit %d of %d", FOLDS + 1, FOLDS + 1)
    model = ProposalModel(
        vocab,
        idf,
        _fit(x, y, len(CLASSES)),
        float(np.quantile(held_out, CUT)),
        accepted,
        len(examples) - accepted,
        _now(),
    )
    log.info(
        "proposal filter: training ended at %s, took %.1f s, on %s: %d terms",
        model.trained_at,
        time.monotonic() - started,
        counts,
        len(vocab),
    )
    return model


def show_training_log() -> None:
    """Let this module's INFO lines (training started, ended, loaded) through without -v."""
    log.setLevel(logging.INFO)


def _kb(path: Path) -> str:
    return f"{path.stat().st_size / 1000:,.0f} KB"


def _now() -> str:
    return f"{datetime.now(UTC):%Y-%m-%d %H:%M:%SZ}"


def model_path(config: Path = TRAINING_CONFIG, directory: Path = MODEL_DIR) -> Path:
    """Where the model trained on `config` is stored: proposals-<hash>.npz, the hash covering the
    config, each listed file (path and content) and this module's code."""
    digest = hashlib.sha256(Path(__file__).read_bytes())
    for path in [config, *training_files(config)]:
        digest.update(path.as_posix().encode() + b"\0" + path.read_bytes() + b"\0")
    return directory / f"proposals-{digest.hexdigest()[:16]}.npz"


def store_model(
    model: ProposalModel, config: Path = TRAINING_CONFIG, directory: Path = MODEL_DIR
) -> Path:
    """Write the model trained on `config` to its `model_path` (older proposals-*.npz files
    removed) and return the path."""
    path = model_path(config, directory)
    directory.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".partial.npz")
    np.savez_compressed(
        partial,
        terms=np.array(list(model.vocab)),
        idf=model.idf,
        weights=model.weights,
        threshold=np.float64(model.threshold),
        accepted=np.int64(model.accepted),
        rejected=np.int64(model.rejected),
        trained_at=np.array(model.trained_at),
    )
    partial.replace(path)
    log.info("proposal filter: stored in %s (%s)", path, _kb(path))
    for old in directory.glob("proposals-*.npz"):
        if old != path:
            old.unlink()
    return path


def stored_model(
    config: Path = TRAINING_CONFIG, directory: Path = MODEL_DIR
) -> ProposalModel | None:
    """The model stored in `directory` by `store_model` (the train workflow), never trained here:
    None, logged, if there is none or it can't be read. One trained on other files or code than
    `config` and this module now is still returned, with a warning that it is out of date."""
    found = sorted(directory.glob("proposals-*.npz")) if directory.is_dir() else []
    found = [f for f in found if not f.name.endswith(".partial.npz")]
    if len(found) != 1:
        log.warning(
            "proposal filter: %s stored model in %s",
            "no" if not found else "more than one",
            directory,
        )
        return None
    (path,) = found
    try:
        with np.load(path, allow_pickle=False) as data:
            model = ProposalModel(
                {str(t): i for i, t in enumerate(data["terms"])},
                np.asarray(data["idf"], dtype=np.float32),
                np.asarray(data["weights"], dtype=np.float32),
                float(data["threshold"]),
                int(data["accepted"]) if "accepted" in data else 0,
                int(data["rejected"]) if "rejected" in data else 0,
                str(data["trained_at"]) if "trained_at" in data else "",
            )
    except (OSError, ValueError, KeyError) as exc:
        log.warning("proposal filter: cannot read %s: %s", path, exc)
        return None
    log.info(
        "proposal filter: loaded %s (trained at %s on %d accepted and %d rejected feeds;"
        " %d terms, %s)",
        path,
        model.trained_at or "?",
        model.accepted,
        model.rejected,
        len(model.vocab),
        _kb(path),
    )
    try:
        current = model_path(config, directory).name
    except (OSError, TrainingError) as exc:
        current = f"unknown ({exc})"
    if path.name != current:
        log.warning(
            "proposal filter: out of date, the reviews or the code changed since it was trained"
            " (now %s): run the train workflow",
            current,
        )
    return model


def _label(p: Reviewed) -> int:
    return 0 if p.accepted else 1


def _features(docs: Sequence[list[str]], vocab: dict[str, int], idf: Matrix) -> Features:
    """TF-IDF rows: (1 + log count) * idf per known term, scaled to unit length."""
    # Models work on numbers, not text, so each text becomes one row of a matrix with a column
    # per vocabulary term. A cell says how much that term matters in that text: how often it
    # occurs (log-damped, so a word repeated 10 times doesn't count 10 times as much) times the
    # term's idf weight. Each row is then scaled to length 1, so long texts and short texts are
    # compared on what they say, not on how much they say. Unknown terms are simply ignored.
    # A text uses a few hundred of the terms, so the matrix is stored sparse: only the cells
    # that aren't 0 (well under 1%), which saves both the memory and the multiplications by 0.
    rows: list[int] = []
    cols: list[int] = []
    values: list[float] = []
    for row, doc in enumerate(docs):
        cells = [
            (c, 1 + np.log(n)) for t, n in Counter(doc).items() if (c := vocab.get(t)) is not None
        ]
        weighted = [(c, float(v * idf[c])) for c, v in cells]
        norm = max(float(np.sqrt(sum(v * v for _, v in weighted))), 1e-12)
        rows += [row] * len(weighted)
        cols += [c for c, _ in weighted]
        values += [v / norm for _, v in weighted]
    data = np.array(values, dtype=np.float32)
    return sparse.csr_array((data, (rows, cols)), shape=(len(docs), len(vocab)))


def _with_bias(x: Features) -> Features:
    # A constant column of ones. Its weight is the "bias": the score a text gets before any of
    # its terms count, which lets the model learn that, say, most proposals are rejected.
    ones = sparse.csr_array(np.ones((x.shape[0], 1), dtype=np.float32))
    return sparse.csr_array(sparse.hstack([x, ones], format="csr"), dtype=np.float32)


def _softmax(z: Matrix) -> Matrix:
    # Turns each row of raw scores into probabilities: exponentiate (all positive) and divide
    # by the row's sum (they add up to 1). Subtracting the row's maximum first changes nothing
    # in the result but keeps exp() from overflowing.
    z = z - z.max(axis=1, keepdims=True)
    e = np.exp(z)
    return np.asarray(e / e.sum(axis=1, keepdims=True), dtype=np.float32)


def _fit(x: Features, y: npt.NDArray[np.int64], classes: int) -> Matrix:
    """Multinomial logistic regression (weights + bias row): softmax cross-entropy with an L2
    penalty, full-batch Adam from zeros, so the same examples always give the same weights."""
    # The model is just a weight matrix w: one row per term, one column per class. A text's
    # raw score for a class is the sum of the weights of the terms it contains (a matrix
    # product). Training starts with every weight at 0 and nudges them, STEPS times, in the
    # direction that makes the reviewers' answers more likely:
    #   - g, the gradient, says for each weight which way (and how strongly) to move it. For
    #     this model it has a simple form: the features (transposed) times the error, where
    #     the error is predicted probabilities minus answers, averaged over the examples.
    #   - L2 * w is the penalty: it pulls every weight back towards 0, so the model can't put a
    #     huge weight on one term that happened to appear in a few rejected feeds (overfitting).
    #   - Adam is a popular way to choose the step size per weight: m is a running average of
    #     the gradient (momentum), v of its square (how noisy it is), and 0.05 is the learning
    #     rate. Dividing by (1 - 0.9**t) etc. corrects both averages for starting at zero.
    # Nothing here is random, so the same examples always produce the same weights.
    xb = _with_bias(x)
    w = np.zeros((xb.shape[1], classes), dtype=np.float32)
    target = np.eye(classes, dtype=np.float32)[y]
    m, v = np.zeros_like(w), np.zeros_like(w)
    for t in range(1, STEPS + 1):
        g = xb.T @ (_softmax(xb @ w) - target) / xb.shape[0] + L2 * w
        m = np.asarray(0.9 * m + 0.1 * g, dtype=np.float32)
        v = np.asarray(0.999 * v + 0.001 * g * g, dtype=np.float32)
        w -= 0.05 * (m / (1 - 0.9**t)) / (np.sqrt(v / (1 - 0.999**t)) + 1e-8)
    return w
