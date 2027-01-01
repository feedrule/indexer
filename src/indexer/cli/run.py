"""indexer run: check a URL file, or the most outdated inputs, and record one row per URL.

URLs on an excluded domain (excluded-domains.txt, next to --sources) are skipped either way: a
URL file (recheck.txt, urls.txt) is not filtered by the input load, and an input stays in the
table until undo deletes it, so neither may bring back a feed whose domain was excluded."""

import argparse
import logging
import random
import sys
from collections import Counter
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from feedrule_rss_client import open_fetcher

from indexer.check.runner import CheckRow, Previous, run_checks
from indexer.cli.common import (
    add_database_url,
    database,
    language_model,
    sources_config,
    topic_model,
)
from indexer.net.fetch import fetch_config
from indexer.net.urls import drop_excluded, read_url_file
from indexer.posts import write_posts

NAME = "run"
HELP = "check every URL in FILE, or the most outdated inputs"

log = logging.getLogger("indexer")
# A feed is listed if its newest item is less than a year old (indexer export --item-years).
ACTIVE = timedelta(days=366)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "file", type=Path, nargs="?", help="text file, one URL per line, # for comments"
    )
    source.add_argument(
        "--from-inputs",
        action="store_true",
        help="check the --batch most outdated inputs (never checked first)",
    )
    parser.add_argument(
        "--batch", type=int, default=500, help="batch size with --from-inputs (default 500)"
    )
    parser.add_argument(
        "--check-cooldown-minutes",
        type=int,
        default=1440,
        help="with --from-inputs, never pick an input checked less than this many minutes ago"
        " (default 1440: once a day)",
    )
    parser.add_argument(
        "--refresh-days",
        type=int,
        default=30,
        help="with --from-inputs, send a feed's ETag and Last-Modified back (a 304 means unchanged)"
        " unless it was last parsed more than this many days ago; 0 never does (default 30)",
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=Path("data/sources.toml"),
        help="its excluded-domains.txt: URLs to skip (default data/sources.toml)",
    )
    parser.add_argument(
        "--posts-dir",
        type=Path,
        help="write the recent posts of each feed that was read here, one file per feed, laid out"
        " as on the posts branch (default: they are not kept)",
    )
    parser.add_argument("--concurrency", type=int, default=20, help="fetches at once (default 20)")
    parser.add_argument("--per-host", type=int, default=2, help="fetches per host (default 2)")
    parser.add_argument("--deadline", type=float, default=7.0, help="seconds per fetch (default 7)")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="print each failed URL with the reason"
    )
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    cooldown = args.check_cooldown_minutes
    if args.from_inputs and (args.batch < 1 or cooldown < 0 or args.refresh_days < 0):
        print(
            "error: --batch must be positive, --check-cooldown-minutes and --refresh-days"
            " not negative",
            file=sys.stderr,
        )
        return 2
    if (sources := sources_config(args.sources)) is None:
        return 2
    if args.posts_dir is not None and not args.posts_dir.is_dir():
        print(f"error: --posts-dir: {args.posts_dir} is not a directory", file=sys.stderr)
        return 2
    if (languages := language_model()) is None or (model := topic_model()) is None:
        return 2
    config = fetch_config(
        deadline=args.deadline,
        concurrency=args.concurrency,
        per_host=args.per_host,
    )
    failed_writes = 0
    checked = 0
    previous: dict[str, Previous] = {}
    async with database(args) as db:
        if args.from_inputs:
            urls = await db.select_batch(args.batch, cooldown)
            if not urls:
                print(f"nothing to check: every input was checked in the last {cooldown} minutes")
                return 0
            if args.refresh_days > 0:
                previous = await db.previous_checks(urls, args.refresh_days)
        else:
            urls = read_url_file(args.file)
        urls, skipped = skip_excluded(urls, sources.exclude_domains)
        if skipped:
            print(f"skipped {skipped} URLs on excluded domains")
        if not urls:
            print("nothing to check")
            return 0
        # Checks start in this order: shuffled, so a file's or a batch's runs of URLs on one
        # host (which wait on --per-host) are spread across the run.
        random.shuffle(urls)
        run_id = await db.start_run()
        log.info("run %d: checking %d URLs", run_id, len(urls))

        async def record(row: CheckRow) -> None:
            nonlocal failed_writes, checked
            if args.verbose:
                log_failure(row)
            try:
                # First: a feed whose posts could not be written is not recorded as checked.
                if args.posts_dir is not None and has_posts_to_keep(row):
                    write_posts(args.posts_dir, row.url, row.recent_posts)
                await db.insert_check(run_id, row)
            except Exception:
                failed_writes += 1
                log.exception("could not store the result for %s", row.url)
            checked += 1
            if checked % 100 == 0:
                print(f"{checked} feeds checked", flush=True)

        async with open_fetcher(config) as fetcher:
            # Twice the fetches: the next bodies are ready when the CPU pool frees up, and the
            # rest are not fetched yet (so not held in memory).
            rows = await run_checks(
                urls,
                fetcher,
                on_row=record,
                languages=languages,
                topics=model,
                previous=previous,
                in_flight=2 * args.concurrency,
            )
        await db.finish_run(run_id)

    counts = Counter(row.error or ("not_modified" if row.not_modified else "ok") for row in rows)
    print(f"run {run_id}: {len(rows)} URLs")
    for outcome, n in counts.most_common():
        print(f"  {outcome:<22} {n}")
    if failed_writes:
        print(f"  {failed_writes} results could not be stored", file=sys.stderr)
        return 1
    return 0


def skip_excluded(urls: list[str], exclude: frozenset[str]) -> tuple[list[str], int]:
    """The URLs not on an excluded domain (or its subdomains), in order, and how many were
    skipped."""
    kept, skipped = drop_excluded([(u, urlsplit(u).hostname or "") for u in urls], exclude)
    return [u for u, _ in kept], skipped


def has_posts_to_keep(row: CheckRow) -> bool:
    """Whether the check read posts and the feed is active enough to be listed. A feed with no
    posts file to write keeps the one it has."""
    newest = row.last_item_date
    return bool(row.recent_posts) and newest is not None and row.checked_at - newest < ACTIVE


def log_failure(row: CheckRow) -> None:
    """With -v: one line (plus details) per failed URL. Successes only count in the summary."""
    if row.error is None:
        return
    log.info("%-20s %6s ms  %s", row.error, row.fetch_time_ms, row.url)
    if row.detail:
        log.info("%28s%s", "", row.detail)
