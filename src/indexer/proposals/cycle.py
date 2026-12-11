"""The review cycle of a proposal file (`indexer review-cycle`), in its branch's checkout:

1. Haiku reviews every feed (`review.review_file`); the file is committed and pushed.
2. Opus reviews every feed Haiku accepted twice, with the same prompt: a semi review (each post's
   description cut to its first SEMI_CHARS characters) and a full review. Both accept: accepted;
   both reject: rejected; they disagree: unsure (`learn: false`).
3. Opus reviews the REJECT_SHARE of the other feeds with the highest `score` (the proposal
   filter's), in full; its verdict replaces Haiku's.
4. The file is committed and pushed. Merging into `proposals` stays by hand.

Every answer is appended to a trace file as soon as it is given (TRACE_DIR, one file per pass,
`<yyyymm>-<dd-HHMMSS>.<pass>.txt`, in the answer's format, problems and usage as `# ` lines), so
a failure loses nothing already answered; there is no resume: an answer in a trace can be
applied by hand with `indexer review FILE ANSWER`. A pass that fails stops the cycle before its
commit; what was committed before stays pushed.
"""

import math
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Self

from indexer.proposals.review import (
    PARALLEL,
    RETRIES,
    VERDICTS,
    Decision,
    Run,
    Verdict,
    apply_file,
    parse_decisions,
    proposal_feeds,
    review_file,
    reviewer_with,
)

FIRST_MODEL = "haiku"
SECOND_MODEL = "opus"
SEMI_CHARS = 100  # the start of each post's description the semi review reads
REJECT_SHARE = 0.2  # the share of rejects, highest score first, the second model reads in full
TRACE_DIR = Path("review-traces")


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
        first = self.review(path, "first", self.first_model)
        counts = apply_file(path, answer_text(first))
        git.commit_and_push(
            path,
            f"Proposals {label(path)}: {self.first_model.capitalize()} review, "
            + ", ".join(f"{counts[v]} {_past(v)}" for v in VERDICTS),
            self.trailers,
        )
        self.log(f"committed and pushed: {counts}")
        # 2. and 3. The second model: the accepted feeds twice, the top rejects in full.
        feeds = proposal_feeds(path.read_text("utf-8"))
        accepted = [f["url"] for f in feeds if f.get("accept")]
        rejects = top_rejects(feeds, self.reject_share)
        semi = self.review(path, "semi", self.second_model, accepted, SEMI_CHARS)
        full = self.review(path, "full", self.second_model, accepted)
        second = self.review(path, "rejects", self.second_model, rejects)
        decisions = {url: combine(semi[url], full[url]) for url in accepted} | second
        final = answer_text(decisions)
        (self.trace_dir / f"{path.parent.name}-{path.stem}.final.txt").write_text(final, "utf-8")
        apply_file(path, final, partial=True)
        kept = [decisions[u].verdict for u in accepted]
        flipped = sum(second[u].verdict == "accept" for u in rejects)
        model = self.second_model.capitalize()
        message = (
            f"Proposals {label(path)}: {model} review of the {len(accepted)} accepted feeds"
            f" ({kept.count('accept')} kept, {kept.count('reject')} rejected,"
            f" {kept.count('unsure')} unsure) and of the top {len(rejects)} rejects by score"
            f" ({flipped} accepted)"
        )
        if git.commit_and_push(path, message, self.trailers):
            self.log(f"committed and pushed: {message}")
        else:
            self.log(f"unchanged, nothing to commit: {message}")


def _past(verdict: Verdict) -> str:
    return {"accept": "accepted", "reject": "rejected", "unsure": "unsure"}[verdict]
