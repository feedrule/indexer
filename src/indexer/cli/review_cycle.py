"""indexer review-cycle: Haiku reviews a proposal file, then Opus double-checks it, each pass
committed and pushed on the file's branch (proposals/cycle.py)."""

import argparse
import sys
from pathlib import Path

from indexer.proposals.cycle import (
    FIRST_MODEL,
    REJECT_SHARE,
    SECOND_MODEL,
    STEPS,
    TRACE_DIR,
    Cycle,
    CycleError,
)
from indexer.proposals.review import PARALLEL, RETRIES, REVIEW_PROMPT, ReviewError

NAME = "review-cycle"
HELP = (
    "review a proposal FILE (in a checkout of its branch) with Haiku, commit and push; then Opus"
    " reviews the accepted feeds twice (descriptions cut, then whole: unsure if they disagree)"
    " and the top rejects by score, commit and push; every answer traced as it comes. With"
    " --prepare/--apply, the reviews are done elsewhere (the review-proposal skill)"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("file", type=Path, help="the proposal file (data/proposals/.../x.yaml)")
    parser.add_argument(
        "--prompt", type=Path, default=REVIEW_PROMPT, help=f"default {REVIEW_PROMPT}"
    )
    parser.add_argument("--trace-dir", type=Path, default=TRACE_DIR, help=f"default {TRACE_DIR}")
    parser.add_argument("--first-model", default=FIRST_MODEL, help="default %(default)s")
    parser.add_argument("--second-model", default=SECOND_MODEL, help="default %(default)s")
    parser.add_argument(
        "--reject-share",
        type=float,
        default=REJECT_SHARE,
        help="the share of rejects, highest score first, the second model reads (%(default)s)",
    )
    parser.add_argument("--parallel", type=int, default=PARALLEL, help="calls at once")
    parser.add_argument("--retries", type=int, default=RETRIES, help="more calls for a bad answer")
    parser.add_argument(
        "--trailer", action="append", default=[], help="a trailer for both commits (repeatable)"
    )
    step = parser.add_mutually_exclusive_group()
    step.add_argument(
        "--prepare",
        choices=STEPS,
        help="write one file per feed of the step (first: every feed; second: the semi, full and"
        " rejects passes) for reviewers elsewhere, and print their paths",
    )
    step.add_argument(
        "--apply",
        choices=STEPS,
        help="commit the step's answers (--answers: one 'id: … | reason: … | score: N' line per"
        " prepared file), all or nothing",
    )
    parser.add_argument("--answers", type=Path, help="the answers --apply reads")


async def run(args: argparse.Namespace) -> int:
    cycle = Cycle(
        args.prompt.read_text("utf-8"),
        args.trace_dir,
        args.first_model,
        args.second_model,
        args.reject_share,
        args.parallel,
        args.retries,
        tuple(args.trailer),
    )
    if args.apply and args.answers is None:
        print("error: --apply needs --answers", file=sys.stderr)
        return 2
    try:
        if args.prepare:
            for feed in cycle.prepare(args.file, args.prepare):
                print(feed)
        elif args.apply:
            cycle.apply(args.file, args.apply, args.answers.read_text("utf-8"))
        else:
            cycle(args.file)
    except (OSError, ReviewError, CycleError) as exc:
        print(f"error: {exc} (answers so far are in {args.trace_dir}/)", file=sys.stderr)
        return 1
    return 0
