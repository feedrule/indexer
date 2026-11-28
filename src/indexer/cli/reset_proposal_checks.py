"""indexer reset-proposal-checks: one-time; delete every health check of the proposal feeds
first seen more than --hours ago and mark them never checked, so the next check runs recheck
them first (with their recent posts). Needs --yes."""

import argparse
import sys

from indexer.cli.common import add_database_url, database

NAME = "reset-proposal-checks"
HELP = "one-time: delete the proposal feeds' checks and recheck them first; needs --yes"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--hours", type=int, default=24, help="only feeds first seen more than this ago (24)"
    )
    parser.add_argument("--yes", action="store_true", help="confirm: really delete the checks")
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    if not args.yes:
        print("error: this deletes the proposal feeds' health checks; pass --yes", file=sys.stderr)
        return 2
    if args.hours < 0:
        print("error: --hours must be 0 or more", file=sys.stderr)
        return 2
    async with database(args) as db:
        feeds, checks = await db.reset_proposal_checks(args.hours)
    print(
        f"{feeds:,} proposal feeds first seen more than {args.hours} h ago: {checks:,} health"
        " checks deleted; marked never checked (the next check runs pick them first)"
    )
    return 0
