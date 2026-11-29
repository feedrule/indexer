"""indexer search-index: build the sharded JSON search index (proof of concept) from a checkout
of the output branch's previews/ and of the posts branch's data/posts/; or query one."""

import argparse
import sys
from pathlib import Path

from indexer import search

NAME = "search-index"
HELP = "build the sharded JSON search index from previews and posts (proof of concept)"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--previews", type=Path, help="the output branch's previews/ directory")
    parser.add_argument("--posts", type=Path, help="the posts branch's data/posts/ directory")
    parser.add_argument(
        "--limit", type=int, default=100, help="index the first N feeds with posts (default 100)"
    )
    parser.add_argument(
        "-o", "--output-dir", type=Path, required=True, help="where the index is (written)"
    )
    parser.add_argument("--query", help="instead of building, print the SHAs matching this query")


async def run(args: argparse.Namespace) -> int:
    if args.query is not None:
        for sha in search.search(args.output_dir, args.query):
            print(sha)
        return 0
    if args.previews is None or args.posts is None:
        print("error: --previews and --posts are required to build", file=sys.stderr)
        return 2
    try:
        feeds = search.read_feeds(args.previews, args.posts, args.limit)
        count, words, shards = search.build(feeds, args.output_dir)
    except (OSError, ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{count} feeds, {words} words in {shards} shards: {args.output_dir}")
    return 0
