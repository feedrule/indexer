"""indexer proposals: propose feeds from a ~5-year-old Common Crawl crawl still active today."""

import argparse
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from feedrule_rss_client import open_fetcher

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow, english_posts, run_checks
from indexer.cli.common import (
    add_database_url,
    body_fetch,
    database,
    language_model,
    sources_config,
    topic_model,
)
from indexer.net.fetch import fetch_config
from indexer.proposals import files
from indexer.proposals import run as proposals_run
from indexer.proposals.scoring import scorer, sort_by_score
from indexer.proposals.training import (
    TRAINING_CONFIG,
    show_training_log,
    stored_model,
)
from indexer.proposals.wat import CommonCrawlError

NAME = "proposals"
_MAX_WAT_BYTES = 1024 * 1024 * 1024  # a WAT file is about 300 MB
HELP = (
    "propose feeds from a ~5-year-old crawl still active today (English, https)"
    " by appending them to --file for review"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("data/sources.toml"),
        help="the [licenses] ranking, excluded-domains.txt beside it (default data/sources.toml)",
    )
    parser.add_argument(
        "--years-ago", type=int, default=5, help="age of the crawl to sample (default 5)"
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=Path("data/proposals"),
        help="write proposals to a new <yyyymm>/<dd-HHMMSS>.yaml here (UTC), and the same feeds"
        " as OPML in a .opml file beside it; feeds already in"
        " its files or in inputs, under any URL, are skipped (default data/proposals: the"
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
        "--wat-files",
        type=int,
        default=1,
        help="download this many random WAT files of the crawl, about 300 MB each (default 1)",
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
        default=200,
        help="stop checking once this many new feeds pass (default 200)",
    )
    parser.add_argument(
        "--min-score",
        type=float,
        default=0.3,
        help="drop the feeds the stored model scores below this, 0 to 1, like a rule: the run"
        " goes on until --max-feeds pass it (default 0.3; 0 drops none); the dropped feeds are"
        " not written, so a later run may propose them again",
    )
    add_database_url(parser)


async def run(args: argparse.Namespace) -> int:
    if min(args.wat_files, args.years_ago, args.active_days, args.max_feeds) < 1:
        print(
            "error: --wat-files, --years-ago, --active-days and --max-feeds must be positive",
            file=sys.stderr,
        )
        return 2
    if not 0.0 <= args.min_score <= 1.0:
        print("error: --min-score must be between 0 and 1", file=sys.stderr)
        return 2
    if (config := sources_config(args.config)) is None:
        return 2
    if (languages := language_model()) is None or (topics := topic_model()) is None:
        return 2
    started = datetime.now(UTC)
    download = fetch_config(deadline=900, max_body_bytes=_MAX_WAT_BYTES)
    in_file = files.known_urls(args.dir)
    # The model the train workflow stored (never trained here: it is slow); none, no score.
    show_training_log()
    if (model := stored_model(args.training)) is None:
        print("warning: --min-score ignored: no proposal filter stored", file=sys.stderr)
    try:
        async with (
            database(args) as db,
            body_fetch(download, CommonCrawlError) as fetch_once,
            open_fetcher(fetch_config()) as checker,
        ):

            async def check(urls: Sequence[str]) -> list[CheckRow]:
                return await run_checks(urls, checker, languages=languages)

            known = await db.known_feeds()
            for url in in_file:
                known.add(url)

            proposals_run.log.setLevel(logging.INFO)  # show the run's progress
            result = await proposals_run.propose(
                fetch_once,
                check,
                years_ago=args.years_ago,
                wat_files=args.wat_files,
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

    def assess(posts: Sequence[RecentPost]) -> tuple[list[list[str]], int]:
        # Each post's topics (none for a post that isn't English) and the feed's penalties.
        english = english_posts(languages, posts)
        found, penalties = topics.assess(list(english.values())) if english else ([], 0)
        by_post = dict(zip(english, found, strict=True))
        return [by_post.get(i, []) for i in range(len(posts))], penalties

    new = proposals_run.with_topics(result.rows, assess)
    steps = files.funnel(result, args.active_days)
    rejected = files.rejections(result)
    if new:
        if model is None:
            print("warning: proposals not sorted: no proposal filter stored", file=sys.stderr)
        else:
            new = sort_by_score(new, model, result.crawl, started.date())
    # Of every feed URL the files advertised (the "feed URLs" step above), however far the run
    # got: what a file yields, phone links, known URLs and early stops included.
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
