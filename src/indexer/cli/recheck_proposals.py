"""indexer recheck-proposals: one-time; mark the proposal feeds first seen more than --hours ago
never checked, so the next check runs recheck them first (with their recent posts). Deletes
nothing."""

import argparse
import sys

from indexer.cli.common import add_database_url, database

NAME = "recheck-proposals"
HELP = "one-time: mark the proposal feeds never checked, so they are rechecked first"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--hours", type=int, default=24, help="only feeds first seen more than this ago (24)"
    )
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    if args.hours < 0:
        print("error: --hours must be 0 or more", file=sys.stderr)
        return 2
    async with database(args) as db:
        feeds = await db.recheck_proposals(args.hours)
    print(
        f"{feeds:,} proposal feeds first seen more than {args.hours} h ago marked never checked:"
        " the next check runs pick them first"
    )
    return 0
