"""Applying a model's review (prompts/review-proposals.md) to a proposal file.

The model reads one feed with no tools, scores it from 1 to 5 and answers one line
(`parse_reply`), its reasoning first, so it decides after saying why:

    reason: a hobbyist's own build logs, written for anyone into the subject | score: 4

A score of ACCEPT_FROM (3) or more is an accept, below it a reject without a reason (the person
who double-checks the review adds one where it helps; asked for one, the model would go back to
fitting feeds to categories, which is where an earlier prompt was lenient). The model gives no
URL: the script knows which feed it asked about, and a URL to copy was copied wrong. The answer
for the file (`--save-answer`, or one given by hand, `parse_decisions`) is one line per feed,
`<url> | <note> | <verdict> <reason or ->`, the note being `score N: <reasoning>`; a line written
by hand may also say `unsure`, or give a reject its reason. The note (optional) is kept in the
answer for the person who checks the review, never written to the file.

`apply_decisions` sets only the `accept`, `learn` and `reason` keys of each feed (with
`partial`, of the feeds decided, the others left as they are): accept gives
`accept: true` and `learn: true`, reject `accept: false`, `learn: true` and the reason if any
(`learn: false` for either when the decision says so), unsure `accept: false` and
`learn: false` (no reason; a feed nobody could judge doesn't teach the proposal filter). Every
other line of the file stays as it was, byte for byte.

The answer is untrusted (feed text may have steered the model), so it is all or nothing: an
unknown word or reason, a URL not in the file or given twice, or a feed left without a line
fails with ReviewError and the file is not written. The edit itself is checked too: each edited
feed is read back and must equal the original apart from those three keys.

`review_file` asks the model itself, one feed per call (several feeds in one call lost a feed's
line now and then, or put a note on a neighbour's URL): each feed is rewritten for the model
(`for_reviewer`: only the fields that are evidence, a post's description as one line; no score,
so the model's verdict is its own and can be compared with the score; no bookkeeping) and goes to
the reviewer command (REVIEWER: Claude Code with Haiku, no tools, no MCP servers, no saved
session) on stdin, from an empty temporary directory (so no project instructions are loaded),
with PARALLEL calls at a time. The prompt is the system prompt (`{prompt}` in the command, a file
holding it): the same in every call, so the model's prompt cache keeps it, and only the feed is
new in each call (about a third of the cost of sending the prompt with each feed). A command
without `{prompt}` gets the prompt on stdin, before the feed. A call's answer must decide exactly
that feed; if not, it is asked again (RETRIES times), then the review fails and nothing is
written.
The reviewer answers in JSON (`--output-format json`): the answer is its `result`, and its token
counts and cost are added up over every call, retries included, and printed at the end, even when
the review fails (it stops at the first feed that fails). A reviewer that prints plain text is
read as the answer, its usage unknown.
`review_file` may ask about some feeds only (`urls`), cut each post's description to its first
characters (`truncate`), and hand each feed's line to `record` as soon as it is answered (and a
failed call's problem, and the usage, as `# ` lines), so a failure loses no answer already given.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml

from indexer.proposals.training import REJECT_REASONS
from indexer.sources import SourceError, proposal_documents

Verdict = Literal["accept", "reject", "unsure"]
VERDICTS: tuple[Verdict, ...] = ("accept", "reject", "unsure")

REVIEW_PROMPT = Path("prompts/review-proposals.md")
# In the reviewer command, replaced by the path of a file holding the prompt; a command without it
# gets the prompt on stdin, before the feed.
PROMPT_PLACEHOLDER = "{prompt}"
REVIEWER = (
    "claude",
    "--model",
    "haiku",
    "--tools",
    "",
    "--strict-mcp-config",
    "--no-session-persistence",
    "-p",
    "--output-format",
    "json",
    "--system-prompt-file",
    PROMPT_PLACEHOLDER,
)
MODEL_INDEX = REVIEWER.index("--model") + 1  # where the model's name is in REVIEWER
ACCEPT_FROM = 3  # the lowest score the model gives that accepts a feed
PARALLEL = 4  # feeds reviewed at once
RETRIES = 1  # more calls for a feed whose answer doesn't decide exactly that feed
TIMEOUT = 600  # seconds per call

# Runs the reviewer command (argv) with the text on stdin and returns its stdout.
Run = Callable[[Sequence[str], str], str]

_DOCUMENT_START = re.compile(r"^---[ \t]*$", re.MULTILINE)
_REVIEW_KEY = re.compile(r"^(accept|learn|reason):")  # a top-level key: column 0
_KEYS = ("accept", "learn", "reason")
_REPLY = re.compile(r"reason:\s*(?P<reasoning>.*?)\s*\|\s*score:\s*(?P<score>[1-5])", re.I)


class ReviewError(Exception):
    pass


@dataclass(slots=True)
class Usage:
    """What the reviewer's calls cost, added up: tokens by kind and US dollars."""

    calls: int = 0
    unknown: int = 0  # calls that reported no usage (plain-text answers, failed calls)
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    cost_usd: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False, compare=False)

    def add(self, reported: Mapping[str, Any] | None) -> None:
        with self._lock:
            self.calls += 1
            if reported is None:
                self.unknown += 1
                return
            tokens = reported.get("usage")
            tokens = tokens if isinstance(tokens, dict) else {}
            self.input += _count(tokens.get("input_tokens"))
            self.cache_write += _count(tokens.get("cache_creation_input_tokens"))
            self.cache_read += _count(tokens.get("cache_read_input_tokens"))
            self.output += _count(tokens.get("output_tokens"))
            cost = reported.get("total_cost_usd")
            if isinstance(cost, int | float) and not isinstance(cost, bool) and cost >= 0:
                self.cost_usd += cost

    def __str__(self) -> str:
        text = (
            f"usage: {self.calls} calls, {self.input:,} input tokens"
            f" (+{self.cache_write:,} cache write, {self.cache_read:,} cache read),"
            f" {self.output:,} output tokens, ${self.cost_usd:.4f}"
        )
        return text + (f"; {self.unknown} calls reported no usage" if self.unknown else "")


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def reply(stdout: str) -> tuple[str, dict[str, Any] | None]:
    """The answer in the reviewer's output, and what it reported about the call: a Claude Code
    JSON result (`--output-format json`) gives its `result` and itself; any other output is the
    answer as it is, with nothing reported. ReviewError for a JSON result that is an error."""
    try:
        data = json.loads(stdout)
    except ValueError:
        return stdout, None
    if not isinstance(data, dict) or data.get("type") != "result":
        return stdout, None
    if data.get("is_error") or not isinstance(data.get("result"), str):
        raise ReviewError(f"the reviewer reported an error: {str(data.get('subtype'))[:100]}")
    return data["result"], data


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    reason: str | None  # for a reject only, and optional
    note: str = ""  # the model's note (between the URL and the verdict), for people; not written
    learn: bool = True  # False: `learn: false` whatever the verdict (unsure is never learned)


def parse_decisions(text: str) -> dict[str, Decision]:
    """An answer for a file, by URL. Blank lines and code fences (```) are ignored; anything else
    must be `<url> [| <note> |] <accept|reject|unsure> <reason or ->`: the URL is the first
    word, the verdict and reason the last two (a reason for a reject only, and optional), the
    note what lies between. ReviewError otherwise."""
    decisions: dict[str, Decision] = {}
    for number, line in _lines(text):
        fields = line.split()
        if len(fields) < 3:
            raise ReviewError(f"line {number}: expected '<url> | <note> | <verdict> <reason or ->'")
        url = fields[0]
        if url in decisions:
            raise ReviewError(f"line {number}: {url} decided twice")
        decisions[url] = _decision(fields[1:], number)
    return decisions


def parse_reply(text: str) -> Decision:
    """The model's answer for one feed: `reason: <reasoning> | score: <1-5>`, maybe in backticks,
    blank lines and code fences ignored, its lines read as one (the reasoning may wrap). A score
    of ACCEPT_FROM or more accepts, a lower one rejects. ReviewError otherwise."""
    lines = _lines(text)
    if not lines:
        raise ReviewError("an empty answer")
    words = " ".join(line.strip().strip("`") for _, line in lines).split()
    match = _REPLY.fullmatch(" ".join(words))
    if match is None:
        raise ReviewError("expected 'reason: … | score: N', N from 1 to 5")
    score = int(match["score"])
    verdict: Verdict = "accept" if score >= ACCEPT_FROM else "reject"
    return Decision(verdict, None, f"score {score}: {match['reasoning']}")


def _lines(text: str) -> list[tuple[int, str]]:
    return [
        (number, line)
        for number, line in enumerate(text.splitlines(), 1)
        if line.strip() and not line.strip().startswith("```")
    ]


def _decision(fields: list[str], number: int) -> Decision:
    """A decision from a line's words, its URL left out: the note, then the verdict and reason."""
    if len(fields) < 2:
        raise ReviewError(f"line {number}: expected '<note> | <verdict> <reason or ->'")
    word, reason = fields[-2], fields[-1]
    note = " ".join(fields[:-2]).strip("| ")
    verdict = next((v for v in VERDICTS if v == word), None)
    if verdict is None:
        raise ReviewError(f"line {number}: unknown verdict {word!r}")
    if word == "reject" and reason != "-" and reason not in REJECT_REASONS:
        raise ReviewError(f"line {number}: unknown reason {reason!r}")
    if word != "reject" and reason != "-":
        raise ReviewError(f"line {number}: only a reject takes a reason")
    return Decision(verdict, None if reason == "-" else reason, note)


def reviewer_with(model: str) -> list[str]:
    """REVIEWER asking another model (a Claude Code model name or alias, like opus)."""
    return [*REVIEWER[:MODEL_INDEX], model, *REVIEWER[MODEL_INDEX + 1 :]]


def apply_decisions(text: str, decisions: Mapping[str, Decision], partial: bool = False) -> str:
    """The proposal file's text with every feed's review keys set from its decision (with
    `partial`, a feed without a decision stays as it is)."""
    starts = [m.start() for m in _DOCUMENT_START.finditer(text)]
    if not starts:
        raise ReviewError("no feed in the file")
    pieces = [text[: starts[0]]]
    seen: set[str] = set()
    for start, end in zip(starts, [*starts[1:], len(text)], strict=True):
        original = text[start:end]
        feed = _feed(original)
        url = feed["url"]
        if url in seen:
            raise ReviewError(f"{url} is in the file twice")
        seen.add(url)
        if url not in decisions:
            if not partial:
                raise ReviewError(f"no decision for {url}")
            pieces.append(original)
            continue
        edited = _edit(original, decisions[url])
        expected = {k: v for k, v in feed.items() if k not in _KEYS} | _keys(decisions[url])
        if _feed(edited) != expected:
            raise ReviewError(f"{url}: the edit would change more than accept, learn and reason")
        pieces.append(edited)
    if unknown := sorted(set(decisions) - seen):
        raise ReviewError(f"not in the file: {', '.join(unknown)}")
    return "".join(pieces)


def apply_file(path: Path, answer: str, partial: bool = False) -> dict[Verdict, int]:
    """Apply the model's answer to the proposal file at `path` (atomically: a failure leaves it
    as it was) and count the verdicts. With `partial`, the answer may decide some feeds only."""
    return write_decisions(path, parse_decisions(answer), partial)


def write_decisions(
    path: Path, decisions: Mapping[str, Decision], partial: bool = False
) -> dict[Verdict, int]:
    """Apply decisions to the proposal file at `path`, as `apply_file` does, and count them."""
    edited = apply_decisions(path.read_text("utf-8"), decisions, partial)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(edited, "utf-8")
    os.replace(tmp, path)
    counts = dict.fromkeys(VERDICTS, 0)
    for d in decisions.values():
        counts[d.verdict] += 1
    return counts


def _keys(decision: Decision) -> dict[str, Any]:
    keys: dict[str, Any] = {"accept": decision.verdict == "accept"}
    keys["learn"] = decision.learn and decision.verdict != "unsure"
    if decision.reason is not None:
        keys["reason"] = decision.reason
    return keys


def _edit(document: str, decision: Decision) -> str:
    """The document with its review keys removed and the decision's written after its url."""
    lines = [line for line in document.splitlines(keepends=True) if not _REVIEW_KEY.match(line)]
    url_line = next((i for i, line in enumerate(lines) if line.startswith("url:")), None)
    if url_line is None:
        raise ReviewError("a feed without a url line")
    review = "".join(
        yaml.safe_dump({k: v}, default_flow_style=False) for k, v in _keys(decision).items()
    )
    if not lines[url_line].endswith("\n"):
        lines[url_line] += "\n"
    lines.insert(url_line + 1, review)
    return "".join(lines)


def _feed(document: str) -> dict[str, Any]:
    try:
        feeds = proposal_documents(document.encode("utf-8"))
    except SourceError as exc:
        raise ReviewError(str(exc)) from exc
    if len(feeds) != 1:
        raise ReviewError("expected one feed per document")
    return feeds[0]


# What the model is shown of a feed and of each post, in this order; the rest (accept, learn,
# score, found_in, language, posts_read, future_dated) is bookkeeping or the model's own guess,
# and `wat` (what the crawled pages said) is for people: measured against their decisions, it
# stays out of the model's so it doesn't steer them.
REVIEWER_FIELDS = (
    "url",
    "title",
    "site",
    "about",
    "last_post",
    "categories",
    "authors",
)
REVIEWER_POST_FIELDS = ("link", "date", "title", "links", "sponsored", "description")


def for_reviewer(feed: Mapping[str, Any], truncate: int | None = None) -> str:
    """A feed as the model reads it: one YAML document of the REVIEWER_FIELDS it has, each post
    with its REVIEWER_POST_FIELDS and its description joined into one line (with `truncate`, its
    first `truncate` characters, and … if it was longer). Written by yaml.safe_dump, so feed text
    is quoted as in the file."""
    shown: dict[str, Any] = {k: feed[k] for k in REVIEWER_FIELDS if feed.get(k) is not None}
    posts = []
    for post in feed.get("recent_posts") or []:
        kept = {k: post[k] for k in REVIEWER_POST_FIELDS if post.get(k) is not None}
        if isinstance(kept.get("description"), list):
            kept["description"] = " ".join(str(line) for line in kept["description"])
        if truncate is not None and isinstance(kept.get("description"), str):
            text = kept["description"]
            kept["description"] = text[:truncate] + ("…" if len(text) > truncate else "")
        posts.append(kept)
    if posts:
        shown["recent_posts"] = posts
    return "---\n" + yaml.safe_dump(
        shown, default_flow_style=False, sort_keys=False, allow_unicode=True, width=1_000_000
    )


def proposal_feeds(text: str) -> list[dict[str, Any]]:
    """The proposal file's feeds, in file order."""
    starts = [m.start() for m in _DOCUMENT_START.finditer(text)]
    if not starts:
        raise ReviewError("no feed in the file")
    return [_feed(text[a:b]) for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]


def reviewer_feeds(
    text: str, truncate: int | None = None, urls: Collection[str] | None = None
) -> list[tuple[str, str]]:
    """The proposal file's feeds (those in `urls` only, if given), each as `for_reviewer` writes
    it, with its URL."""
    feeds = proposal_feeds(text)
    if urls is not None:
        if unknown := sorted(set(urls) - {f["url"] for f in feeds}):
            raise ReviewError(f"not in the file: {', '.join(unknown)}")
        feeds = [f for f in feeds if f["url"] in urls]
    return [(for_reviewer(f, truncate), f["url"]) for f in feeds]


def review_file(
    text: str,
    prompt: str,
    reviewer: Sequence[str] = REVIEWER,
    parallel: int = PARALLEL,
    retries: int = RETRIES,
    run: Run | None = None,
    *,
    truncate: int | None = None,
    urls: Collection[str] | None = None,
    record: Callable[[str], None] | None = None,
) -> str:
    """The model's answer for the whole file (or the feeds in `urls`), one call per feed, in file
    order. `record`, if given, gets each line as soon as it is answered, in any order."""
    call = run or _run
    usage = Usage()
    note = record or (lambda line: None)
    feeds = reviewer_feeds(text, truncate, urls)
    prompt_dir = tempfile.TemporaryDirectory(prefix="indexer-prompt-")
    prompt_file = Path(prompt_dir.name) / "prompt.md"
    prompt_file.write_text(prompt, "utf-8")
    if PROMPT_PLACEHOLDER in reviewer:
        argv = [str(prompt_file) if a == PROMPT_PLACEHOLDER else a for a in reviewer]
        before = ""
    else:
        argv, before = list(reviewer), prompt.rstrip("\n") + "\n\n"

    def one(index: int) -> str:
        shown, url = feeds[index]
        problem = ""
        for attempt in range(retries + 1):
            try:
                try:
                    answer, reported = reply(call(argv, before + shown))
                except ReviewError:
                    usage.add(None)
                    raise
                usage.add(reported)
                decision = parse_reply(answer)
            except ReviewError as exc:
                problem = str(exc)
                print(
                    f"feed {index + 1}/{len(feeds)}, try {attempt + 1}: {problem}", file=sys.stderr
                )
                note(f"# {url}, try {attempt + 1}: {problem}")
                continue
            print(f"feed {index + 1}/{len(feeds)}: reviewed", file=sys.stderr)
            line = _line(decision, url)
            note(line)
            return line + "\n"
        raise ReviewError(f"feed {index + 1}/{len(feeds)}: {problem}")

    pool = ThreadPoolExecutor(max_workers=max(1, parallel))
    try:
        futures = [pool.submit(one, index) for index in range(len(feeds))]
        return "".join(future.result() for future in futures)
    finally:
        # A failed feed fails the review: the feeds not started yet are not asked.
        pool.shutdown(wait=True, cancel_futures=True)
        prompt_dir.cleanup()
        print(usage, file=sys.stderr)
        note(f"# {usage}")


def _line(decision: Decision, url: str) -> str:
    note = f" | {decision.note}" if decision.note else ""
    return f"{url}{note} | {decision.verdict} {decision.reason or '-'}"


def _run(argv: Sequence[str], text: str) -> str:
    """The reviewer's stdout, run from an empty directory. ReviewError if it fails."""
    with tempfile.TemporaryDirectory(prefix="indexer-review-") as empty:
        try:
            done = subprocess.run(
                list(argv),
                input=text,
                capture_output=True,
                text=True,
                cwd=empty,
                timeout=TIMEOUT,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ReviewError(f"cannot run {argv[0]}: {exc}") from exc
    if done.returncode != 0:
        raise ReviewError(f"{argv[0]} exited {done.returncode}: {done.stderr.strip()[:300]}")
    return done.stdout
