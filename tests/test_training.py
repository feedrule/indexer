"""The proposal filter: examples from reviewed proposal files, the model trained on them, its
scores and cut-off."""

import logging
import re
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from indexer.check.feed import RecentPost
from indexer.proposals import training
from indexer.proposals.files import render_entries
from indexer.proposals.run import Proposal
from indexer.proposals.training import (
    TrainingError,
    model_path,
    parse_proposals,
    read_examples,
    reviewed_text,
    store_model,
    stored_model,
    tokens,
    train_model,
    training_files,
)

WAT = "https://data.commoncrawl.org/crawl-data/CC-MAIN-2021-49/segments/1/wat/x.warc.wat.gz"
GOOD = Proposal(
    "https://good.example/feed/",
    WAT,
    "Miss Frugal Mommy",
    "en",
    datetime(2026, 11, 12, tzinfo=UTC),
    subtitle="Saving money with kids",
    recent_posts=(RecentPost("https://good.example/p/", "Ten ways to save", "We spend..."),),
    categories=(("budgeting", 12),),
    posts_read=30,
)
BAD = replace(GOOD, url="https://bad.example/feed", title="Casino Deals", recent_posts=())


def decide(text: str, url: str, accept: bool = False, reason: str | None = None) -> str:
    """The proposal file with the feed at `url` reviewed: accepted, or rejected with a reason."""
    review = f"accept: {'true' if accept else 'false'}\n" + (
        f"reason: {reason}\n" if reason else ""
    )
    return text.replace(f"url: {url}\naccept: false\n", f"url: {url}\n{review}")


def reviewed(*proposals: Proposal, accept: str = GOOD.url) -> str:
    text = render_entries(proposals, "CC-MAIN-2021-49", date(2026, 11, 21))
    return decide(text, accept, accept=True)


def test_parse_proposals_gives_label_and_reviewed_text() -> None:
    good, bad = parse_proposals(reviewed(GOOD, BAD))
    assert (good.url, good.accepted) == ("https://good.example/feed/", True)
    assert (bad.url, bad.accepted) == ("https://bad.example/feed", False)
    assert good.text == (
        "Miss Frugal Mommy about: Saving money with kids categories: budgeting 12"
        " Ten ways to save We spend..."
    )  # no languages, date, WAT file or post link
    assert bad.text == "Casino Deals about: Saving money with kids categories: budgeting 12"


def test_a_rejection_reason_is_read_and_not_part_of_the_text() -> None:
    text = decide(reviewed(GOOD, BAD), BAD.url, reason="unsafe")
    good, bad = parse_proposals(text)
    assert (good.reason, bad.reason) == (None, "unsafe")
    assert bad.text == parse_proposals(reviewed(GOOD, BAD))[1].text


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (f"url: {BAD.url}\naccept: false\n", f"url: {BAD.url}\naccept: false\nreason: boring\n"),
        (f"url: {GOOD.url}\naccept: true\n", f"url: {GOOD.url}\naccept: true\nreason: seo\n"),
        (f"url: {BAD.url}\naccept: false\n", f"url: {BAD.url}\naccept: maybe\n"),
        ("learn: true\n", "learn: maybe\n"),
        (f"url: {BAD.url}\n", "url: [unclosed\n"),
        (f"url: {BAD.url}\n", ""),
    ],
    ids=[
        "unknown reason",
        "reason on accepted",
        "accept not a boolean",
        "learn not a boolean",
        "malformed",
        "no url",
    ],
)
def test_a_malformed_review_fails(old: str, new: str) -> None:
    text = reviewed(GOOD, BAD)
    assert old in text
    with pytest.raises(TrainingError):
        parse_proposals(text.replace(old, new))


def test_a_score_is_not_part_of_the_text() -> None:
    (scored,) = parse_proposals(reviewed(replace(GOOD, score=0.031)))
    assert "\nscore: 0.031\n" in reviewed(replace(GOOD, score=0.031))
    assert scored.text == parse_proposals(reviewed(GOOD))[0].text


def test_reviewed_text_joins_a_description_s_lines() -> None:
    feed = {
        "title": "A",
        "categories": {},
        "recent_posts": [{"link": "https://a.example/p", "description": ["one two", "three"]}],
    }
    assert reviewed_text(feed) == "A categories: none one two three"


def test_tokens_are_words_and_word_pairs() -> None:
    assert tokens("Press Release: 10 Best!") == [
        "press",
        "release",
        "10",
        "best",
        "press_release",
        "release_10",
        "10_best",
    ]


def labelled_file(n: int) -> str:
    """n frugal blogs (kept) and n casino pages (rejected as unsafe), each a little different."""
    good = [
        replace(GOOD, url=f"https://good{i}.example/feed", title=f"Frugal mom diary {i}")
        for i in range(n)
    ]
    bad = [
        replace(
            BAD,
            url=f"https://bad{i}.example/feed",
            title=f"Casino bonus slots {i}",
            subtitle="Best casino bonus codes",
        )
        for i in range(n)
    ]
    text = render_entries([*good, *bad], "CC-MAIN-2021-49", date(2026, 11, 21))
    for s in good:
        text = decide(text, s.url, accept=True)
    for s in bad:
        text = decide(text, s.url, reason="unsafe")
    return text


def test_train_and_score(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(labelled_file(10))
    config = tmp_path / "training.toml"
    config.write_text("")
    model = train_model(config)
    good, bad = model.scores(["Frugal mom diary: saving money with kids", "Casino bonus slots"])
    assert good > 0.5 > bad and good > model.threshold
    assert model.scores([]) == []
    again = train_model(config)  # deterministic: every run gets the same model
    assert again.threshold == model.threshold and (again.weights == model.weights).all()
    assert not [p for p in tmp_path.iterdir() if p.name not in ("a.yaml", "training.toml")]


def test_the_cut_drops_rejects_and_keeps_accepted_feeds(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(labelled_file(10))
    (tmp_path / "training.toml").write_text("")
    model = train_model(tmp_path / "training.toml")
    examples = parse_proposals(labelled_file(10))
    scores = model.scores([p.text for p in examples])
    dropped = [p for p, s in zip(examples, scores, strict=True) if s < model.threshold]
    assert dropped and not any(p.accepted for p in dropped)


def test_learn_false_keeps_a_feed_out_of_the_training(tmp_path: Path) -> None:
    text = reviewed(GOOD, BAD)
    good, bad = parse_proposals(text)
    assert good.learn and bad.learn  # written as learn: true
    assert parse_proposals(text.replace("learn: true\n", ""))[0].learn  # older files: no key
    skipped = text.replace(
        f"url: {BAD.url}\naccept: false\nlearn: true\n",
        f"url: {BAD.url}\naccept: false\nlearn: false\n",
    )
    (tmp_path / "a.yaml").write_text(skipped)
    (tmp_path / "training.toml").write_text("")
    assert [p.url for p in read_examples(tmp_path / "training.toml")] == [GOOD.url]
    with pytest.raises(TrainingError, match="both"):  # the only reject was skipped
        train_model(tmp_path / "training.toml")


def test_both_labels_are_needed(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(reviewed(GOOD))  # one feed, accepted
    (tmp_path / "training.toml").write_text("")
    with pytest.raises(TrainingError, match="both"):
        train_model(tmp_path / "training.toml")


def test_every_proposal_file_is_trained_on_except_the_excluded(tmp_path: Path) -> None:
    config = tmp_path / "training.toml"
    for name in ("202611/21-161034.yaml", "202611/21-120339.yaml", "202612/01-212938.yaml"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text("")
    config.write_text('exclude = ["202611/21-120339.yaml"]\n')
    assert [f.relative_to(tmp_path).as_posix() for f in training_files(config)] == [
        "202611/21-161034.yaml",
        "202612/01-212938.yaml",
    ]


@pytest.mark.parametrize(
    ("toml", "error"),
    [
        ('exclude = "a.yaml"\n', "list of paths"),
        ('exclude = ["typo.yaml"]\n', "not found: typo.yaml"),
        ('files = ["a.yaml"]\n', "unknown keys files"),
    ],
)
def test_a_bad_config_is_refused(tmp_path: Path, toml: str, error: str) -> None:
    (tmp_path / "a.yaml").write_text("")
    (tmp_path / "training.toml").write_text(toml)
    with pytest.raises(TrainingError, match=error):
        training_files(tmp_path / "training.toml")


def test_rejection_reasons_do_not_change_the_model(tmp_path: Path) -> None:  # two classes
    text = labelled_file(10)
    assert "\nreason: unsafe\n" in text
    models = []
    for name, body in (("with", text), ("without", re.sub(r"reason: \S+\n", "", text))):
        (tmp_path / name).mkdir()
        (tmp_path / name / "a.yaml").write_text(body)
        (tmp_path / name / "training.toml").write_text("")
        models.append(train_model(tmp_path / name / "training.toml"))
    assert models[0].weights.shape[1] == 2
    assert (models[0].weights == models[1].weights).all()
    assert models[0].threshold == models[1].threshold


def test_a_stored_model_is_loaded_never_trained(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "a.yaml").write_text(labelled_file(5))
    config, models = tmp_path / "training.toml", tmp_path / "models"
    config.write_text("")
    assert stored_model(config, models) is None  # nothing stored: no score, no training
    first = train_model(config)
    path = store_model(first, config, models)
    assert [p.name for p in models.iterdir()] == [path.name] == [model_path(config, models).name]

    def no_training(config: Path) -> None:
        raise AssertionError("trained instead of loading")

    monkeypatch.setattr(training, "train_model", no_training)
    loaded = stored_model(config, models)
    assert loaded is not None and loaded.vocab == first.vocab
    assert (loaded.weights == first.weights).all() and loaded.threshold == first.threshold
    assert (loaded.accepted, loaded.rejected, loaded.trained_at) == (5, 5, first.trained_at)

    # A changed review: the old model is still used, with a warning.
    (tmp_path / "a.yaml").write_text(labelled_file(5).replace("reason: unsafe\n", "", 1))
    caplog.clear()
    assert stored_model(config, models) is not None
    assert "out of date" in caplog.text and "run the train workflow" in caplog.text


def test_storing_again_replaces_the_old_model(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(labelled_file(5))
    config, models = tmp_path / "training.toml", tmp_path / "models"
    config.write_text("")
    old = store_model(train_model(config), config, models)
    (tmp_path / "a.yaml").write_text(labelled_file(6))
    new = store_model(train_model(config), config, models)
    assert old != new and [p.name for p in models.iterdir()] == [new.name]


def test_an_unreadable_model_is_not_used(tmp_path: Path) -> None:
    (tmp_path / "proposals-0123456789abcdef.npz").write_text("not a model")
    assert stored_model(tmp_path / "training.toml", tmp_path) is None


def test_training_logs_its_start_end_duration_and_examples(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "a.yaml").write_text(labelled_file(10))
    config, models = tmp_path / "training.toml", tmp_path / "models"
    config.write_text("")
    caplog.set_level(logging.INFO, logger="indexer.proposals.training")
    store_model(train_model(config), config, models)
    started, *_, ended, stored = caplog.messages
    assert re.fullmatch(
        r"proposal filter: training started at \S+ \S+Z on 10 accepted and 10 rejected feeds"
        r" from 1 file",
        started,
    )
    assert re.fullmatch(
        r"proposal filter: training ended at \S+ \S+Z, took \d+\.\d s,"
        r" on 10 accepted and 10 rejected feeds: \d+ terms",
        ended,
    )
    path = model_path(config, models)
    assert re.fullmatch(rf"proposal filter: stored in {re.escape(str(path))} \(\d+ KB\)", stored)
    caplog.clear()
    stored_model(config, models)
    (loaded,) = caplog.messages
    assert re.fullmatch(
        rf"proposal filter: loaded {re.escape(str(path))} \(trained at \S+ \S+Z on 10 accepted"
        r" and 10 rejected feeds; \d+ terms, \d+ KB\)",
        loaded,
    )


def test_the_training_log_shows_without_verbose() -> None:
    logger = logging.getLogger("indexer.proposals.training")
    level = logger.level
    try:
        training.show_training_log()
        assert logger.isEnabledFor(logging.INFO)
    finally:
        logger.setLevel(level)
