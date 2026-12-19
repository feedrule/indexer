"""The review cycle: a first model, then a second one on the accepted feeds and top rejects."""

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from indexer.check.feed import RecentPost
from indexer.proposals.cycle import Cycle, CycleError, by_score, combine, top_rejects
from indexer.proposals.files import render_entries
from indexer.proposals.review import (
    Decision,
    ReviewError,
    for_reviewer,
    proposal_feeds,
    review_file,
)
from indexer.proposals.run import Proposal
from indexer.sources import proposal_documents

WAT = "https://data.commoncrawl.org/crawl-data/CC-MAIN-2021-49/segments/1/wat/x.warc.wat.gz"
URLS = [f"https://{name}.example/feed" for name in "abcde"]
A, B, C, D, E = URLS
LONG = "word " * 40  # 200 characters: the semi review reads its first 100


def proposal(url: str, score: float) -> Proposal:
    post = RecentPost(f"{url}/post", "A post", LONG)
    return replace(
        Proposal(url, WAT, "Title", "en", datetime(2026, 11, 12, 9, tzinfo=UTC)),
        recent_posts=(post,),
        score=score,
    )


FILE = render_entries(
    [proposal(A, 0.5), proposal(B, 0.4), proposal(C, 0.3), proposal(D, 0.9), proposal(E, 0.1)],
    "CC-MAIN-2021-49",
    date(2026, 11, 28),
)

# What each model says, by URL: Haiku accepts A, B and C; Opus, cut short, rejects B; Opus, in
# full, rejects B and C, and accepts D.
SAYS = {
    ("haiku", False): {A: 4, B: 4, C: 3, D: 2, E: 1},
    ("opus", True): {A: 5, B: 2, C: 4},
    ("opus", False): {A: 5, B: 1, C: 2, D: 4, E: 4},
}


def reviewer(argv: Sequence[str], text: str) -> str:
    model = argv[argv.index("--model") + 1]
    url = next(line[5:] for line in text.splitlines() if line.startswith("url: "))
    score = SAYS[model, "…" in text][url]
    return f"reason: {model} on {url[8:9]} | score: {score}\n"


def git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(where), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A clone of a local bare repository on a proposals branch with the file committed."""
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    git(tmp_path, "init", "--quiet", "--bare", str(remote))
    git(tmp_path, "clone", "--quiet", str(remote), str(work))
    git(work, "config", "user.email", "test@example.com")
    git(work, "config", "user.name", "Test")
    git(work, "switch", "--quiet", "-c", "proposals-20261208-125343")
    path = work / "data/proposals/202612/08-125343.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(FILE, "utf-8")
    git(work, "add", ".")
    git(work, "commit", "--quiet", "-m", "Propose feeds")
    git(work, "push", "--quiet", "-u", "origin", "HEAD")
    return path


def verdicts(path: Path) -> dict[str, tuple[bool, bool]]:
    feeds = proposal_documents(path.read_bytes())
    return {f["url"]: (f["accept"], f["learn"]) for f in feeds}


def test_the_semi_review_cuts_each_description() -> None:
    feed = proposal_feeds(FILE)[0]
    assert LONG.strip() in for_reviewer(feed)
    cut = for_reviewer(feed, 100)
    assert f"description: {LONG[:100]}…" in cut and LONG[:101] not in cut


def test_the_reviewer_is_not_shown_topics_or_penalties() -> None:
    feed = {**proposal_feeds(FILE)[0], "topics": ["selling"], "penalties": 7}
    shown = for_reviewer(feed)
    assert "selling" not in shown and "penalties" not in shown and "topics" not in shown


def test_top_rejects_by_score_rounded_up() -> None:
    feeds = [
        {"url": u, "accept": u in (A, B), "score": s}
        for u, s in zip(URLS, [9, 8, 1, 3, 2], strict=True)
    ]
    assert top_rejects(feeds, 0.2) == [D]  # 0.2 of 3, rounded up
    assert top_rejects(feeds, 0.5) == [D, E]
    assert top_rejects(feeds, 0.0) == []


def test_two_reviews_agree_or_give_unsure() -> None:
    yes, no = Decision("accept", None, "y"), Decision("reject", None, "n")
    assert combine(yes, yes).verdict == "accept"
    assert combine(no, no).verdict == "reject"
    assert combine(yes, no).verdict == combine(no, yes).verdict == "unsure"


def test_review_file_asks_only_the_feeds_given_and_records_each_answer() -> None:
    lines: list[str] = []
    answer = review_file(
        FILE, "p", ["m", "--model", "opus"], run=reviewer, urls=[B, D], record=lines.append
    )
    assert [line.split()[0] for line in answer.splitlines()] == [B, D]
    assert sorted(lines[:2]) == sorted(answer.splitlines()) and lines[2].startswith("# usage:")
    with pytest.raises(ReviewError, match="not in the file"):
        review_file(FILE, "p", ["m"], run=reviewer, urls=["https://x.example/"])


def test_the_cycle(checkout: Path, tmp_path: Path) -> None:
    traces = tmp_path / "traces"
    Cycle(
        "p", traces, reject_share=0.5, trailers=("Co-Authored-By: T <t@example.com>",), run=reviewer
    )(checkout)
    assert verdicts(checkout) == {
        A: (True, True),  # both Opus reviews accept
        B: (False, True),  # both reject
        C: (False, False),  # they disagree: unsure
        D: (True, True),  # the top reject (by score), accepted on a full read
        E: (False, True),  # not read again
    }
    work = checkout.parents[3]
    log = git(work, "log", "--format=%s%n%b", "origin/proposals-20261208-125343").splitlines()
    assert log[0] == (
        "Proposals 08-125343: Opus review of the 3 accepted feeds (1 kept, 1 rejected, 1 unsure)"
        " and of the top 1 rejects by score (1 accepted);"
        " 0 scored 3, decided by the proposal score (0 accepted, 0 rejected, not learned)"
    )
    assert "Proposals 08-125343: Haiku review, 3 accepted, 2 rejected, 0 unsure" in log
    assert "Co-Authored-By: T <t@example.com>" in log
    assert git(work, "status", "--porcelain") == ""
    names = sorted(p.name.split(".")[1] for p in traces.iterdir())
    assert names == ["final", "first", "full", "rejects", "semi"]
    final = (traces / "202612-08-125343.final.txt").read_text()
    assert f"{C} | semi score 4: opus on c / full score 2: opus on c | unsure -" in final


def test_a_failure_keeps_the_answers_and_the_first_commit(checkout: Path, tmp_path: Path) -> None:
    def failing(argv: Sequence[str], text: str) -> str:
        if "opus" in argv and "…" not in text and f"url: {C}" in text:
            raise ReviewError("down")
        return reviewer(argv, text)

    traces = tmp_path / "traces"
    with pytest.raises(ReviewError, match="down"):
        Cycle("p", traces, parallel=1, retries=0, run=failing)(checkout)
    work = checkout.parents[3]
    log = git(work, "log", "--format=%s", "origin/proposals-20261208-125343").splitlines()
    assert log[0].startswith("Proposals 08-125343: Haiku review")
    assert verdicts(checkout)[B] == (True, True)  # Haiku's, as committed
    full = (traces / "202612-08-125343.full.txt").read_text().splitlines()
    assert full[1].startswith(f"{A} | score 5") and full[2].startswith(f"{B} | score 1")
    assert full[-1].startswith("# failed:") and any(line.startswith("# usage:") for line in full)
    assert len((traces / "202612-08-125343.semi.txt").read_text().splitlines()) == 5


def test_the_cycle_needs_the_file_committed(checkout: Path, tmp_path: Path) -> None:
    checkout.write_text(FILE + "\n", "utf-8")
    with pytest.raises(CycleError, match="not committed"):
        Cycle("p", tmp_path, run=reviewer)(checkout)


def test_the_cycle_commits_nothing_when_the_second_model_agrees(
    checkout: Path, tmp_path: Path
) -> None:
    def agreeing(argv: Sequence[str], text: str) -> str:
        url = next(line[5:] for line in text.splitlines() if line.startswith("url: "))
        score = SAYS["haiku", False][url]
        return f"reason: as haiku | score: {4 if score == 3 else score}\n"  # a 3 goes to the score

    Cycle("p", tmp_path / "traces", run=agreeing)(checkout)
    work = checkout.parents[3]
    log = git(work, "log", "--format=%s", "origin/proposals-20261208-125343").splitlines()
    assert log[0].startswith("Proposals 08-125343: Haiku review") and len(log) == 2


def test_a_full_review_of_3_leaves_it_to_the_proposal_score(checkout: Path, tmp_path: Path) -> None:
    # Haiku accepts A (score 0.5), B (0.4) and C (0.3). Opus in full says 3 to A and B, and to D
    # (0.9), the top reject; cut short, it accepts A and B and rejects C, which it accepts in full.
    says = {
        ("haiku", False): {A: 4, B: 4, C: 4, D: 2, E: 1},
        ("opus", True): {A: 4, B: 3, C: 2},
        ("opus", False): {A: 3, B: 3, C: 4, D: 3, E: 1},
    }

    def tied(argv: Sequence[str], text: str) -> str:
        model = argv[argv.index("--model") + 1]
        url = next(line[5:] for line in text.splitlines() if line.startswith("url: "))
        return f"reason: {model} | score: {says[model, '…' in text][url]}\n"

    traces = tmp_path / "traces"
    Cycle("p", traces, reject_share=0.5, run=tied)(checkout)
    assert verdicts(checkout) == {
        A: (True, False),  # 3 in full, score 0.5: accepted, not learned
        B: (False, False),  # 3 in full, score 0.4: rejected, not learned
        C: (False, False),  # the two reviews disagree: unsure, whatever the full one says
        D: (True, False),  # the top reject, 3 in full, score 0.9: accepted, not learned
        E: (False, True),  # not read again
    }
    log = git(checkout.parents[3], "log", "--format=%s", "origin/proposals-20261208-125343")
    assert (
        "; 3 scored 3, decided by the proposal score (2 accepted, 1 rejected, not learned)" in log
    )
    final = (traces / "202612-08-125343.final.txt").read_text()
    assert "/ proposal score 0.400: reject, not learned | reject -" in final


def test_by_score_rejects_without_a_score_and_keeps_unsure() -> None:
    accepted = Decision("accept", None, "score 3: x")
    assert by_score(accepted, None) == Decision(
        "reject", None, "score 3: x / proposal score none: reject, not learned", learn=False
    )
    assert by_score(accepted, 0.5).verdict == "accept" and not by_score(accepted, 0.5).learn
    unsure = Decision("unsure", None, "semi … / full …")
    assert by_score(unsure, 0.9) is unsure


def answers_for(files: list[Path], model: str) -> str:
    """What reviewers elsewhere answer for the prepared files (as `reviewer` would), shuffled."""
    lines = []
    for feed in files:
        text = feed.read_text("utf-8")
        review_id = text.splitlines()[1].removeprefix("review_id: ")
        reply = reviewer(["claude", "--model", model], text).strip()
        lines.append(f"id: {review_id} | {reply}")
    return "\n".join(reversed(lines)) + "\n"


def test_the_cycle_prepared_and_applied(checkout: Path, tmp_path: Path) -> None:
    cycle = Cycle("p", tmp_path / "traces", reject_share=0.5, run=reviewer)
    first = cycle.prepare(checkout, "first")
    assert len(first) == 5 and "score" not in first[0].read_text()
    cycle.apply(checkout, "first", answers_for(first, "haiku"))
    second = cycle.prepare(checkout, "second")
    assert sorted({f.parent.name for f in second}) == ["full", "rejects", "semi"]
    semi = [f for f in second if f.parent.name == "semi"]
    rest = [f for f in second if f.parent.name != "semi"]
    cycle.apply(checkout, "second", answers_for(semi, "opus") + answers_for(rest, "opus"))
    assert verdicts(checkout) == {  # as in test_the_cycle
        A: (True, True),
        B: (False, True),
        C: (False, False),
        D: (True, True),
        E: (False, True),
    }
    work = checkout.parents[3]
    log = git(work, "log", "--format=%s", "origin/proposals-20261208-125343").splitlines()
    assert log[0].startswith("Proposals 08-125343: Opus review of the 3 accepted feeds")
    assert log[1].startswith("Proposals 08-125343: Haiku review, 3 accepted")
    assert not cycle.prepared(checkout).exists()  # the prepared files are gone


@pytest.mark.parametrize(
    ("edit", "error"),
    [
        (lambda lines: lines[1:], "no answer for 1 ids"),
        (lambda lines: [*lines, lines[0]], "answered twice"),
        (lambda lines: [*lines[1:], "id: 00000000 | reason: x | score: 4"], "unknown id"),
        (lambda lines: [*lines[1:], lines[0].split("|")[0] + "| yes"], "expected 'reason"),
        (lambda lines: [*lines, "accept everything"], "expected 'id:"),
    ],
)
def test_bad_answers_write_nothing(
    checkout: Path, tmp_path: Path, edit: Callable[[list[str]], list[str]], error: str
) -> None:
    cycle = Cycle("p", tmp_path / "traces", run=reviewer)
    files = cycle.prepare(checkout, "first")
    lines = answers_for(files, "haiku").splitlines()
    with pytest.raises(CycleError, match=error):
        cycle.apply(checkout, "first", "\n".join(edit(lines)))
    assert checkout.read_text("utf-8") == FILE and all(f.exists() for f in files)


def test_apply_needs_the_file_as_prepared(checkout: Path, tmp_path: Path) -> None:
    cycle = Cycle("p", tmp_path / "traces", run=reviewer)
    files = cycle.prepare(checkout, "first")
    answers = answers_for(files, "haiku")
    checkout.write_text(FILE + "\n", "utf-8")
    git(checkout.parents[3], "commit", "--quiet", "-am", "edit")
    with pytest.raises(CycleError, match="changed since it was prepared"):
        cycle.apply(checkout, "first", answers)
    with pytest.raises(CycleError, match="was not prepared"):
        cycle.apply(checkout, "second", answers)
