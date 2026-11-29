"""indexer stats: write the statistics page (output/docs/stats/) and output/stats.json into the
output `indexer export` just wrote, from the database (aggregates only), the export's files and
the posts branch's."""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from indexer.cli.common import add_database_url, database
from indexer.publish.export import DATA_URL, MARKER, SITE_URL
from indexer.publish.stats import compute, write_stats

NAME = "stats"
HELP = "write the statistics page (output/docs/stats/) and output/stats.json, after export"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("output"),
        help="the output `indexer export` wrote (default output)",
    )
    parser.add_argument(
        "--posts-dir",
        type=Path,
        help="a checkout of the posts branch, only read (default: none, no weekday counts)",
    )
    parser.add_argument(
        "--success-days",
        type=int,
        default=180,
        help="a working feed had a successful check within this many days (default 180)",
    )
    parser.add_argument("--site-url", default=SITE_URL, help=f"as for export (default {SITE_URL})")
    parser.add_argument("--data-url", default=DATA_URL, help=f"as for export (default {DATA_URL})")
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    out: Path = args.output_dir
    if not (out / MARKER).is_file() or not (out / "topic" / "topics.txt").is_file():
        print(f"error: {out} is not an export's output: run indexer export first", file=sys.stderr)
        return 1
    if args.posts_dir is not None and not args.posts_dir.is_dir():
        print(f"error: {args.posts_dir} is not a directory", file=sys.stderr)
        return 1
    if args.success_days < 1:
        print("error: --success-days must be positive", file=sys.stderr)
        return 2
    async with database(args) as db:
        aggregates = await db.stats(args.success_days)
    generated = datetime.now(UTC)
    stats = compute(aggregates, out, args.posts_dir, generated, args.success_days)
    write_stats(out, stats, site_url=args.site_url, data_url=args.data_url)
    print(
        f"stats: {stats['listed']} listed feeds, {stats['checks']['working']} working feeds;"
        f" wrote {out}/docs/stats/index.html and {out}/stats.json"
    )
    return 0
