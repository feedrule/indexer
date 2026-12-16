"""indexer proposals: propose feeds from a ~5-year-old Common Crawl crawl still active today."""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow, english_post_texts, run_checks
from indexer.cli.common import (
    add_database_url,
    body_fetch,
    database,
    language_model,
    sources_config,
    topic_model,
)
from indexer.net.fetch import FetchConfig, open_fetcher
from indexer.proposals import files
from indexer.proposals import run as proposals_run
from indexer.proposals.scoring import scorer, sort_by_score
from indexer.proposals.training import (
    TRAINING_CONFIG,
    ProposalModel,
    show_training_log,
    stored_model,
)
from indexer.proposals.wat import CommonCrawlError

NAME = "proposals"
HELP = (
    "propose feeds from a ~5-year-old crawl still active today (English, https)"
    " by appending them to --file for review"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("data/sources.toml"),
        help="for [exclude] domains and the [licenses] ranking (default data/sources.toml)",
    )
    parser.add_argument(
        "--years-ago", type=int, default=5, help="age of the crawl to sample (default 5)"
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=Path("data/proposals"),
        help="write proposals to a new <yyyymm>/<dd-HHMMSS>.yaml here (UTC), and the same feeds"
        " as OPML in a .opml file beside it; URLs already in"
        " its files or in inputs are skipped (default data/proposals: the"
        " proposals branch's)",
    )
    parser.add_argument(
        "--training",
        type=Path,
        default=TRAINING_CONFIG,
        help="the reviewed proposal files the stored model (data/models/, from `indexer train"
        " --save`) should have been trained on: a warning if it is out of date; it scores each"
        f" proposal and lists them best first (default {TRAINING_CONFIG})",
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="also write the run's summary as Markdown (for the summary file)",
    )
    parser.add_argument(
        "--slice-mb",
        type=int,
        default=25,
        help="download the first N MB of one random WAT file (default 25)",
    )
    parser.add_argument(
        "--active-days",
        type=int,
        default=243,
        help="keep feeds with an item in the last N days (default 243, about 8 months)",
    )
    parser.add_argument(
        "--max-feeds",
        type=int,
        default=20,
        help="stop checking once this many new feeds pass (default 20)",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        help="drop the feeds the stored model scores below this, 0 to 1, like a rule: the run"
        " goes on until --max-feeds pass it (default: drop none); the dropped feeds are not"
        " written, so a later run may propose them again",
    )
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    if min(args.slice_mb, args.years_ago, args.active_days, args.max_feeds) < 1:
        print(
            "error: --slice-mb, --years-ago, --active-days and --max-feeds must be positive",
            file=sys.stderr,
        )
        return 2
    if args.min_score is not None and not 0.0 <= args.min_score <= 1.0:
        print("error: --min-score must be between 0 and 1", file=sys.stderr)
        return 2
    if (config := sources_config(args.config)) is None:
        return 2
    if (languages := language_model()) is None or (topics := topic_model()) is None:
        return 2
    started = datetime.now(UTC)
    slice_bytes = args.slice_mb * 1024 * 1024
    download = FetchConfig(deadline=900, max_body_bytes=slice_bytes + 1024 * 1024)
    in_file = files.known_urls(args.dir)
    # The model the train workflow stored (never trained here: it is slow); none, no score.
    # Loaded before the checks only when it drops feeds; else only once some pass.
    model: ProposalModel | None = None
    if args.min_score is not None:
        show_training_log()
        if (model := stored_model(args.training)) is None:
            print("warning: --min-score ignored: no proposal filter stored", file=sys.stderr)
    try:
        async with (
            database(args) as db,
            body_fetch(download, CommonCrawlError) as fetch_once,
            open_fetcher(FetchConfig()) as checker,
        ):

            async def fetch_slice(url: str) -> bytes:
                return await fetch_once(url, {"Range": f"bytes=0-{slice_bytes - 1}"})

            async def check(urls: Sequence[str]) -> list[CheckRow]:
                return await run_checks(urls, checker, languages=languages)

            async def known(urls: Sequence[str]) -> set[str]:
                return {u for u in urls if u in in_file} | await db.known_inputs(list(urls))

            proposals_run.log.setLevel(logging.INFO)  # show the run's progress
            result = await proposals_run.propose(
                fetch_once,
                fetch_slice,
                check,
                years_ago=args.years_ago,
                active_days=args.active_days,
                max_feeds=args.max_feeds,
                known=known,
                exclude=config.exclude_domains,
                keywords=config.commoncrawl_exclude_keywords,
                score=scorer(model, started.date()) if model is not None else None,
                min_score=args.min_score,
            )
    except CommonCrawlError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    def assess(posts: Sequence[RecentPost]) -> tuple[list[str], int]:
        english = english_post_texts(languages, posts)
        return topics.assess(english) if english else ([], 0)

    new = proposals_run.with_topics(result.rows, assess)
    steps = files.funnel(result, args.slice_mb, args.active_days)
    rejected = files.rejections(result)
    if new:
        if args.min_score is None:
            show_training_log()
            model = stored_model(args.training)
        if model is None:
            print("warning: proposals not sorted: no proposal filter stored", file=sys.stderr)
        else:
            new = sort_by_score(new, model, result.crawl, started.date())
    # Of every feed URL the slice advertised (the "feed URLs" step above), however far the run
    # got: what a slice yields, phone links, known URLs and early stops included.
    acceptance = files.acceptance(len(new), result.candidates)
    steps.append(f"{len(new)} proposed: {acceptance} of the advertised feed URLs")

    rules = ", ".join(f"{n} {label}" for n, label in rejected) or "none rejected"
    path = args.dir / files.file_name(started)
    print(f"{result.crawl}: {'; '.join(steps)} (rules: {rules}): {len(new)} proposed in {path}")
    for proposal in new:
        print(files.log_line(proposal))
    print(f"Acceptance: {acceptance} of the advertised feed URLs proposed")
    if new:
        files.write_files(path, new, result.crawl, started)
        if args.report:
            report = files.render_report(len(new), result.crawl, steps, rejected)
            args.report.write_text(report, encoding="utf-8")
    return 0
