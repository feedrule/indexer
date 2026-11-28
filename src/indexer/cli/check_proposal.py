"""indexer check-proposal: the proposal rules on feed URLs given by hand (no Common Crawl, no
database): the URL rules, a check, the feed rules; prints each URL's verdict, then the entries
of those that pass as a proposal file would have them (with their scores). Writes nothing."""

import argparse
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from indexer.check.runner import CheckRow, run_checks
from indexer.cli.common import language_model, scored_proposals, sources_config
from indexer.net.fetch import FetchConfig, open_fetcher
from indexer.proposals import files
from indexer.proposals import run as proposals_run
from indexer.proposals.filters import Rules
from indexer.proposals.training import TRAINING_CONFIG

NAME = "check-proposal"
HELP = "run the proposal rules on feed URLs given by hand and print their entries"
FOUND_IN = "indexer check-proposal"  # the entries' found_in, and their file header's crawl


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("urls", nargs="+", metavar="URL", help="feed URLs to check")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("data/sources.toml"),
        help="for [exclude] domains and the excluded keywords (default data/sources.toml)",
    )
    parser.add_argument(
        "--dir",
        type=Path,
        default=Path("data/proposals"),
        help="say which URLs are already in a proposal file here (default data/proposals)",
    )
    parser.add_argument(
        "--training",
        type=Path,
        default=TRAINING_CONFIG,
        help=f"score the feeds that pass with this model's files (default {TRAINING_CONFIG})",
    )
    parser.add_argument(
        "--active-days",
        type=int,
        default=243,
        help="the newest item must be at most this old (default 243, as proposals)",
    )


async def run(args: argparse.Namespace) -> int:
    if (config := sources_config(args.config)) is None:
        return 2
    if (languages := language_model()) is None:
        return 2
    now = datetime.now(UTC)
    rules = Rules(
        now, args.active_days, config.exclude_domains, config.commoncrawl_exclude_keywords
    )
    async with open_fetcher(FetchConfig()) as checker:

        async def check(urls: Sequence[str]) -> list[CheckRow]:
            return await run_checks(urls, checker, languages=languages)

        verdicts = await proposals_run.check_given(args.urls, check, rules, FOUND_IN)

    known = files.known_urls(args.dir) if args.dir.is_dir() else set()
    passed = []
    for url, verdict in verdicts:
        if verdict is None:
            line = "skipped by the URL rules (not fetched)"
        elif isinstance(verdict, proposals_run.Proposal):
            passed.append(verdict)
            line = "passes" + (f", as {verdict.url}" if verdict.url != url else "")
        else:
            line = f"rejected: {verdict}"
        served = verdict.url if isinstance(verdict, proposals_run.Proposal) else url
        if known & {url, served}:
            line += " (already in a proposal file)"
        print(f"{url}: {line}")
    passed = scored_proposals(passed, args.training, FOUND_IN, now.date())
    if passed:
        print()
        print(files.render_entries(passed, FOUND_IN, now.date()), end="")
    return 0
