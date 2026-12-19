"""The review cycle of a proposal file (`indexer review-cycle`), in its branch's checkout:

1. Haiku reviews every feed (`review.review_file`); the file is committed and pushed.
2. Opus reviews every feed Haiku accepted twice, with the same prompt: a semi review (each post's
   description cut to its first SEMI_CHARS characters) and a full review. Both accept: accepted;
   both reject: rejected; they disagree: unsure (`learn: false`).
3. Opus reviews the REJECT_SHARE of the other feeds with the highest `score` (the proposal
   filter's), in full; its verdict replaces Haiku's.
   In 2 and 3, a full review that scores 3 (unsure) leaves the verdict to the proposal's `score`
   (`by_score`): accepted from TIE_SCORE, rejected below or without one, and `learn: false`
   either way, so the filter never learns from its own tie-breaks.
4. The file is committed and pushed. Merging into `proposals` stays by hand.

Every answer is appended to a trace file as soon as it is given (TRACE_DIR, one file per pass,
`<yyyymm>-<dd-HHMMSS>.<pass>.txt`, in the answer's format, problems and usage as `# ` lines), so
a failure loses nothing already answered; there is no resume: an answer in a trace can be
applied by hand with `indexer review FILE ANSWER`. A pass that fails stops the cycle before its
commit; what was committed before stays pushed.

The same cycle can run with the reviews done elsewhere (the review-proposal skill: Claude Code
subagents): `prepare` writes each feed of a step (first: every feed; second: the semi, full and
rejects passes) as its own file, the feed as `for_reviewer` writes it with a random `review_id`
first, and an index of ids to URLs; `apply` reads one answer line per file,
`id: <review_id> | reason: … | score: N`, and commits as above. The id comes from the file the
reviewer read, so an answer finds its feed however the lines were gathered; every id must be
answered exactly once, and the proposal file must be as it was when prepared, or nothing is
written. The prepared files go once applied.
"""

import hashlib
import json
import math
import re
import secrets
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self

from indexer.proposals.review import (
    PARALLEL,
    RETRIES,
    VERDICTS,
    Decision,
    ReviewError,
    Run,
    Verdict,
    apply_file,
    parse_decisions,
    parse_reply,
    proposal_feeds,
    review_file,
    reviewer_feeds,
    reviewer_with,
    write_decisions,
)

FIRST_MODEL = "haiku"
SECOND_MODEL = "opus"
SEMI_CHARS = 100  # the start of each post's description the semi review reads
REJECT_SHARE = 0.2  # the share of rejects, highest score first, the second model reads in full
TIE_SCORE = 0.5  # a full review's 3 accepts from this proposal score (the filter's probability)
TRACE_DIR = Path("review-traces")

Step = Literal["first", "second"]
STEPS: tuple[Step, ...] = ("first", "second")
PASSES: dict[Step, tuple[str, ...]] = {"first": ("first",), "second": ("semi", "full", "rejects")}
_ANSWER = re.compile(r"id:\s*(?P<id>[0-9a-f]{8})\s*\|\s*(?P<reply>.*)")


class CycleError(Exception):
    pass


class Trace:
    """A trace file: lines appended and flushed one by one, from any thread."""

    def __init__(self, path: Path, header: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._file = path.open("a", encoding="utf-8")
        self._lock = threading.Lock()
        self.write(f"# {datetime.now(UTC):%Y-%m-%dT%H:%M:%SZ} {header}")

    def write(self, line: str) -> None:
        with self._lock:
            self._file.write(line.rstrip("\n") + "\n")
            self._file.flush()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None
    ) -> None:
        if exc is not None:
            self.write(f"# failed: {exc}")
        self._file.close()


@dataclass(frozen=True, slots=True)
class Git:
    """The git checkout holding the proposal file, on a branch with an upstream."""

    root: Path

    @classmethod
    def of(cls, path: Path) -> "Git":
        root = _git(path.parent, "rev-parse", "--show-toplevel")
        return cls(Path(root))

    def check(self, path: Path) -> str:
        """The branch and its upstream; CycleError unless the file is committed as it is."""
        branch = _git(self.root, "symbolic-ref", "--short", "HEAD")
        upstream = _git(self.root, "rev-parse", "--abbrev-ref", "@{upstream}")
        if _git(self.root, "status", "--porcelain", "--", str(path.resolve())):
            raise CycleError(f"{path} has changes not committed")
        return f"{branch} -> {upstream}"

    def commit_and_push(self, path: Path, message: str, trailers: Sequence[str]) -> bool:
        """Commit the file and push; False, and nothing done, if the file is unchanged."""
        if not _git(self.root, "status", "--porcelain", "--", str(path.resolve())):
            return False
        args = ["commit", "--quiet", "-m", message]
        for trailer in trailers:
            args += ["--trailer", trailer]
        _git(self.root, *args, "--", str(path.resolve()))
        _git(self.root, "push", "--quiet")
        return True


def _git(where: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(where), *args], capture_output=True, text=True, check=False
    )
    if done.returncode != 0:
        raise CycleError(f"git {' '.join(args[:2])}: {done.stderr.strip()[:300]}")
    return done.stdout.strip()


def label(path: Path) -> str:
    """`08-125343` for data/proposals/202612/08-125343.yaml, as the branch's commits say."""
    return path.stem


def top_rejects(feeds: Sequence[Mapping[str, Any]], share: float) -> list[str]:
    """The URLs of the `share` (rounded up) of the feeds not accepted with the highest score."""
    rejects = [f for f in feeds if not f.get("accept")]
    rejects.sort(key=lambda f: -float(f.get("score") or 0.0))
    return [f["url"] for f in rejects[: math.ceil(share * len(rejects))]]


def combine(semi: Decision, full: Decision) -> Decision:
    """The verdict of two reviews of a feed: theirs if they agree, unsure otherwise."""
    verdict: Verdict = semi.verdict if semi.verdict == full.verdict else "unsure"
    return Decision(verdict, None, f"semi {semi.note} / full {full.note}")


_SCORE_NOTE = re.compile(r"score (\d):")


def unsure_score(full: Decision) -> bool:
    """Whether the full review scored the feed 3, unsure (its note starts `score 3: …`)."""
    found = _SCORE_NOTE.match(full.note)
    return found is not None and found[1] == "3"


def by_score(decision: Decision, score: object) -> Decision:
    """An unsure full review decided by the proposal's score: accepted from TIE_SCORE, rejected
    below it or without one; learn: false either way. A disagreement (unsure) stays as it is."""
    if decision.verdict == "unsure":
        return decision
    value = float(score) if isinstance(score, int | float) and not isinstance(score, bool) else None
    verdict: Verdict = "accept" if value is not None and value >= TIE_SCORE else "reject"
    shown = "none" if value is None else f"{value:.3f}"
    note = f"{decision.note} / proposal score {shown}: {verdict}, not learned"
    return Decision(verdict, None, note, learn=False)


def answer_text(decisions: Mapping[str, Decision]) -> str:
    return "".join(
        f"{url} | {d.note} | {d.verdict} {d.reason or '-'}\n" for url, d in decisions.items()
    )


@dataclass(frozen=True, slots=True)
class Cycle:
    prompt: str
    trace_dir: Path = TRACE_DIR
    first_model: str = FIRST_MODEL
    second_model: str = SECOND_MODEL
    reject_share: float = REJECT_SHARE
    parallel: int = PARALLEL
    retries: int = RETRIES
    trailers: tuple[str, ...] = ()
    run: Run | None = None  # the reviewer call, for tests
    log: Callable[[str], None] = lambda text: print(text, file=sys.stderr)

    def review(
        self,
        path: Path,
        trace: str,
        model: str,
        urls: Sequence[str] | None = None,
        truncate: int | None = None,
    ) -> dict[str, Decision]:
        name = f"{path.parent.name}-{path.stem}.{trace}.txt"
        count = "every feed" if urls is None else f"{len(urls)} feeds"
        self.log(f"{trace}: {model} reviews {count}, trace in {self.trace_dir / name}")
        if urls is not None and not urls:
            return {}
        with Trace(self.trace_dir / name, f"{trace}: {model}, {count}") as out:
            answer = review_file(
                path.read_text("utf-8"),
                self.prompt,
                reviewer_with(model),
                self.parallel,
                self.retries,
                self.run,
                truncate=truncate,
                urls=urls,
                record=out.write,
            )
        return parse_decisions(answer)

    def __call__(self, path: Path) -> None:
        git = Git.of(path)
        self.log(f"{path}: on {git.check(path)}")
        # 1. The first model, every feed.
        self.commit_first(git, path, self.review(path, "first", self.first_model))
        # 2. and 3. The second model: the accepted feeds twice, the top rejects in full.
        accepted, rejects = self.second_urls(path)
        semi = self.review(path, "semi", self.second_model, accepted, SEMI_CHARS)
        full = self.review(path, "full", self.second_model, accepted)
        second = self.review(path, "rejects", self.second_model, rejects)
        self.commit_second(git, path, semi, full, second)

    def second_urls(self, path: Path) -> tuple[list[str], list[str]]:
        """The feeds the second model reads: the accepted ones, and the top rejects by score."""
        feeds = proposal_feeds(path.read_text("utf-8"))
        return [f["url"] for f in feeds if f.get("accept")], top_rejects(feeds, self.reject_share)

    def commit_first(self, git: Git, path: Path, first: Mapping[str, Decision]) -> None:
        counts = apply_file(path, answer_text(first))
        git.commit_and_push(
            path,
            f"Proposals {label(path)}: {self.first_model.capitalize()} review, "
            + ", ".join(f"{counts[v]} {_past(v)}" for v in VERDICTS),
            self.trailers,
        )
        self.log(f"committed and pushed: {counts}")

    def commit_second(
        self,
        git: Git,
        path: Path,
        semi: Mapping[str, Decision],
        full: Mapping[str, Decision],
        second: Mapping[str, Decision],
    ) -> None:
        accepted, rejects = list(full), list(second)
        decisions = {url: combine(semi[url], full[url]) for url in accepted} | dict(second)
        unsure = {u for u in accepted if unsure_score(full[u])}
        unsure |= {u for u in rejects if unsure_score(second[u])}
        scores = {f["url"]: f.get("score") for f in proposal_feeds(path.read_text("utf-8"))}
        for url in unsure:
            decisions[url] = by_score(decisions[url], scores.get(url))
        final = answer_text(decisions)
        (self.trace_dir / f"{path.parent.name}-{path.stem}.final.txt").write_text(final, "utf-8")
        write_decisions(path, decisions, partial=True)
        kept = [decisions[u].verdict for u in accepted]
        flipped = sum(decisions[u].verdict == "accept" for u in rejects)
        tied = [decisions[u].verdict for u in unsure if not decisions[u].learn]
        model = self.second_model.capitalize()
        message = (
            f"Proposals {label(path)}: {model} review of the {len(accepted)} accepted feeds"
            f" ({kept.count('accept')} kept, {kept.count('reject')} rejected,"
            f" {kept.count('unsure')} unsure) and of the top {len(rejects)} rejects by score"
            f" ({flipped} accepted); {len(tied)} scored 3, decided by the proposal score"
            f" ({tied.count('accept')} accepted, {tied.count('reject')} rejected, not learned)"
        )
        if git.commit_and_push(path, message, self.trailers):
            self.log(f"committed and pushed: {message}")
        else:
            self.log(f"unchanged, nothing to commit: {message}")

    def prepared(self, path: Path) -> Path:
        """Where a proposal file's prepared passes go, one folder per pass."""
        return self.trace_dir / f"{path.parent.name}-{path.stem}"

    def prepare(self, path: Path, step: Step) -> list[Path]:
        """Write one file per feed for each pass of the step, and its index; the files, in order."""
        git = Git.of(path)
        self.log(f"{path}: on {git.check(path)}")
        text = path.read_text("utf-8")
        if step == "first":
            passes: dict[str, tuple[list[str] | None, int | None]] = {"first": (None, None)}
        else:
            accepted, rejects = self.second_urls(path)
            passes = {"semi": (accepted, SEMI_CHARS), "full": (accepted, None)}
            passes["rejects"] = (rejects, None)
        shutil.rmtree(self.prepared(path), ignore_errors=True)
        written: list[Path] = []
        for name, (urls, truncate) in passes.items():
            folder = self.prepared(path) / name
            folder.mkdir(parents=True)
            index: dict[str, str] = {}
            for number, (shown, url) in enumerate(reviewer_feeds(text, truncate, urls), 1):
                review_id = secrets.token_hex(4)
                index[review_id] = url
                feed = folder / f"{number:03}.yaml"
                feed.write_text(f"---\nreview_id: {review_id}\n{shown.removeprefix('---\n')}")
                written.append(feed)
            (folder / "index.json").write_text(
                json.dumps({"file": _digest(text), "ids": index}, indent=1), "utf-8"
            )
            self.log(f"{name}: {len(index)} feeds in {folder}")
        return written

    def apply(self, path: Path, step: Step, answers: str) -> None:
        """Commit the step's answers (one `id: … | reason: … | score: N` line per prepared file),
        all or nothing, then remove the prepared files."""
        git = Git.of(path)
        self.log(f"{path}: on {git.check(path)}")
        indexes: dict[str, dict[str, str]] = {}
        for name in PASSES[step]:
            try:
                data = json.loads((self.prepared(path) / name / "index.json").read_text("utf-8"))
            except FileNotFoundError:
                raise CycleError(f"{name} was not prepared: run --prepare {step}") from None
            if data["file"] != _digest(path.read_text("utf-8")):
                raise CycleError(f"{path} changed since it was prepared: prepare {step} again")
            indexes[name] = data["ids"]
        where = {i: name for name, ids in indexes.items() for i in ids}
        found: dict[str, dict[str, Decision]] = {name: {} for name in indexes}
        for number, line in enumerate(answers.splitlines(), 1):
            if not line.strip() or line.strip().startswith("```"):
                continue
            match = _ANSWER.fullmatch(line.strip().strip("`"))
            if match is None:
                raise CycleError(f"answer line {number}: expected 'id: … | reason: … | score: N'")
            review_id = match["id"]
            if review_id not in where:
                raise CycleError(f"answer line {number}: unknown id {review_id}")
            name = where[review_id]
            url = indexes[name][review_id]
            if url in found[name]:
                raise CycleError(f"answer line {number}: id {review_id} answered twice")
            try:
                found[name][url] = parse_reply(match["reply"])
            except ReviewError as exc:
                raise CycleError(f"answer line {number} (id {review_id}): {exc}") from exc
        if missing := sorted(i for i, name in where.items() if indexes[name][i] not in found[name]):
            raise CycleError(f"no answer for {len(missing)} ids: {', '.join(missing[:10])}")
        for name, decisions in found.items():
            ordered = {url: decisions[url] for url in indexes[name].values()}
            trace = self.trace_dir / f"{path.parent.name}-{path.stem}.{name}.txt"
            trace.write_text(answer_text(ordered), "utf-8")
            found[name] = ordered
        if step == "first":
            self.commit_first(git, path, found["first"])
        else:
            self.commit_second(git, path, found["semi"], found["full"], found["rejects"])
        shutil.rmtree(self.prepared(path))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _past(verdict: Verdict) -> str:
    return {"accept": "accepted", "reject": "rejected", "unsure": "unsure"}[verdict]
