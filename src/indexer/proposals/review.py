"""Applying a model's review (prompts/review-proposals.md) to a proposal file.

The model reads the file with no tools and answers one line per feed:

    <url> | who: ... | for: ... | accept -
    <url> | who: ... | for: ... | reject <reason>
    <url> | what is missing | unsure -

The URL comes first, so the line is tied to its feed before anything is said about it, and the
verdict last, so the model writes who the feed is for before it decides (verdict first, it
decided, then explained: a note "for: its school community" ended in accept; with several feeds
in a call, a note and a verdict could also land on the wrong URL). The note in between
(optional) is kept in the answer for the person who checks the review, never written to the
file.

`apply_decisions` sets only the `accept`, `learn` and `reason` keys of each feed: accept gives
`accept: true` and `learn: true`, reject `accept: false`, `learn: true` and the reason, unsure
`accept: false` and `learn: false` (no reason; a feed nobody could judge doesn't teach the
proposal filter). Every other line of the file stays as it was, byte for byte.

The answer is untrusted (feed text may have steered the model), so it is all or nothing: an
unknown word or reason, a URL not in the file or given twice, or a feed left without a line
fails with ReviewError and the file is not written. The edit itself is checked too: each edited
feed is read back and must equal the original apart from those three keys.

`review_file` asks the model itself, so a large file needs no splitting by hand: the file is cut
into batches of BATCH_SIZE feeds, each feed rewritten for the model (`for_reviewer`: only the
fields that are evidence, a post's description as one line; no score, so the model's verdict is
its own and can be compared with the score; no bookkeeping), each batch goes to the
reviewer command (REVIEWER: Claude Code with Haiku, no tools, no MCP servers, no saved session)
on stdin after the prompt, from an empty temporary directory (so no project instructions are
loaded), with PARALLEL batches at a time. A batch's answer must decide exactly that batch's URLs;
if not, the batch is asked again (RETRIES times), then the review fails and nothing is written.
"""

import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import yaml

from indexer.proposals.training import REJECT_REASONS
from indexer.sources import SourceError, proposal_documents

Verdict = Literal["accept", "reject", "unsure"]
VERDICTS: tuple[Verdict, ...] = ("accept", "reject", "unsure")

REVIEW_PROMPT = Path("prompts/review-proposals.md")
REVIEWER = (
    "claude",
    "--model",
    "haiku",
    "--tools",
    "",
    "--strict-mcp-config",
    "--no-session-persistence",
    "-p",
)
BATCH_SIZE = 5  # feeds per call: few, so a feed's about line isn't lost among others' posts
PARALLEL = 4  # batches reviewed at once
RETRIES = 1  # more calls for a batch whose answer doesn't decide exactly its feeds
TIMEOUT = 600  # seconds per call

# Runs the reviewer command (argv) with the text on stdin and returns its stdout.
Run = Callable[[Sequence[str], str], str]

_DOCUMENT_START = re.compile(r"^---[ \t]*$", re.MULTILINE)
_REVIEW_KEY = re.compile(r"^(accept|learn|reason):")  # a top-level key: column 0
_KEYS = ("accept", "learn", "reason")


class ReviewError(Exception):
    pass


@dataclass(frozen=True, slots=True)
class Decision:
    verdict: Verdict
    reason: str | None  # for a reject only
    note: str = ""  # the model's note (between the URL and the verdict), for people; not written


def parse_decisions(text: str) -> dict[str, Decision]:
    """The model's answer, by URL. Blank lines and code fences (```) are ignored; anything else
    must be `<url> [| <note> |] <accept|reject|unsure> <reason or ->`: the URL is the first
    word, the verdict and reason the last two, the note what lies between. ReviewError
    otherwise."""
    decisions: dict[str, Decision] = {}
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.strip().startswith("```"):
            continue
        fields = line.split()
        if len(fields) < 3:
            raise ReviewError(f"line {number}: expected '<url> | <note> | <verdict> <reason or ->'")
        url, word, reason = fields[0], fields[-2], fields[-1]
        note = " ".join(fields[1:-2]).strip("| ")
        verdict = next((v for v in VERDICTS if v == word), None)
        if verdict is None:
            raise ReviewError(f"line {number}: unknown verdict {word!r}")
        if word == "reject" and reason not in REJECT_REASONS:
            raise ReviewError(f"line {number}: unknown reason {reason!r}")
        if word != "reject" and reason != "-":
            raise ReviewError(f"line {number}: only a reject takes a reason")
        if url in decisions:
            raise ReviewError(f"line {number}: {url} decided twice")
        decisions[url] = Decision(verdict, reason if verdict == "reject" else None, note)
    return decisions


def apply_decisions(text: str, decisions: Mapping[str, Decision]) -> str:
    """The proposal file's text with every feed's review keys set from its decision."""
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
            raise ReviewError(f"no decision for {url}")
        edited = _edit(original, decisions[url])
        expected = {k: v for k, v in feed.items() if k not in _KEYS} | _keys(decisions[url])
        if _feed(edited) != expected:
            raise ReviewError(f"{url}: the edit would change more than accept, learn and reason")
        pieces.append(edited)
    if unknown := sorted(set(decisions) - seen):
        raise ReviewError(f"not in the file: {', '.join(unknown)}")
    return "".join(pieces)


def apply_file(path: Path, answer: str) -> dict[Verdict, int]:
    """Apply the model's answer to the proposal file at `path` (atomically: a failure leaves it
    as it was) and count the verdicts."""
    decisions = parse_decisions(answer)
    edited = apply_decisions(path.read_text("utf-8"), decisions)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(edited, "utf-8")
    os.replace(tmp, path)
    counts = dict.fromkeys(VERDICTS, 0)
    for d in decisions.values():
        counts[d.verdict] += 1
    return counts


def _keys(decision: Decision) -> dict[str, Any]:
    keys: dict[str, Any] = {"accept": decision.verdict == "accept"}
    keys["learn"] = decision.verdict != "unsure"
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
# score, found_in, language, posts_read, future_dated) is bookkeeping or the model's own guess.
REVIEWER_FIELDS = (
    "url",
    "title",
    "site",
    "about",
    "generator",
    "og_type",
    "last_post",
    "categories",
    "authors",
)
REVIEWER_POST_FIELDS = ("link", "date", "title", "links", "sponsored", "description")


def for_reviewer(feed: Mapping[str, Any]) -> str:
    """A feed as the model reads it: one YAML document of the REVIEWER_FIELDS it has, each post
    with its REVIEWER_POST_FIELDS and its description joined into one line. Written by
    yaml.safe_dump, so feed text is quoted as in the file."""
    shown: dict[str, Any] = {k: feed[k] for k in REVIEWER_FIELDS if feed.get(k) is not None}
    posts = []
    for post in feed.get("recent_posts") or []:
        kept = {k: post[k] for k in REVIEWER_POST_FIELDS if post.get(k) is not None}
        if isinstance(kept.get("description"), list):
            kept["description"] = " ".join(str(line) for line in kept["description"])
        posts.append(kept)
    if posts:
        shown["recent_posts"] = posts
    return "---\n" + yaml.safe_dump(
        shown, default_flow_style=False, sort_keys=False, allow_unicode=True, width=1_000_000
    )


def batches(text: str, size: int = BATCH_SIZE) -> list[tuple[str, list[str]]]:
    """The proposal file's feeds in batches of at most `size`, each feed as `for_reviewer`
    writes it, and the URLs of each batch's feeds."""
    if size < 1:
        raise ReviewError("a batch needs at least one feed")
    starts = [m.start() for m in _DOCUMENT_START.finditer(text)]
    if not starts:
        raise ReviewError("no feed in the file")
    feeds = [_feed(text[a:b]) for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]
    return [
        ("".join(for_reviewer(f) for f in chunk), [f["url"] for f in chunk])
        for chunk in (feeds[i : i + size] for i in range(0, len(feeds), size))
    ]


def review_file(
    text: str,
    prompt: str,
    reviewer: Sequence[str] = REVIEWER,
    size: int = BATCH_SIZE,
    parallel: int = PARALLEL,
    retries: int = RETRIES,
    run: Run | None = None,
) -> str:
    """The model's answer for the whole file, batch by batch, in file order."""
    call = run or _run
    parts = batches(text, size)

    def one(index: int) -> str:
        batch, urls = parts[index]
        problem = ""
        for attempt in range(retries + 1):
            try:
                answer = call(reviewer, prompt.rstrip("\n") + "\n\n" + batch)
                decided = parse_decisions(answer)
                if set(decided) != set(urls):
                    missing, extra = set(urls) - set(decided), set(decided) - set(urls)
                    raise ReviewError(f"{len(missing)} feeds not decided, {len(extra)} unknown")
            except ReviewError as exc:
                problem = str(exc)
                print(
                    f"batch {index + 1}/{len(parts)}, try {attempt + 1}: {problem}", file=sys.stderr
                )
                continue
            print(f"batch {index + 1}/{len(parts)}: {len(urls)} feeds reviewed", file=sys.stderr)
            return "".join(_line(decided[url], url) + "\n" for url in urls)
        raise ReviewError(f"batch {index + 1}/{len(parts)}: {problem}")

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        return "".join(pool.map(one, range(len(parts))))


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
