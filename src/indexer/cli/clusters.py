"""indexer clusters: cluster the sentences of recent posts (the posts branch's and the rejected
proposals') into data/clusters/posts.{npy,json,md} with MiniLM, splitting clusters in two while
the split is real (the number of clusters is not chosen)."""

import argparse
import sys
from pathlib import Path

from indexer.sources import SourceError, load_config
from indexer.text import clusters
from indexer.text.embeddings import load_embedder, model_paths

NAME = "clusters"
HELP = "cluster the sentences of recent posts (posts branch and rejected proposals)"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--posts", type=Path, required=True, help="the posts branch's data/posts/ directory"
    )
    parser.add_argument(
        "--proposals",
        type=Path,
        default=Path("data/proposals"),
        help="the reviewed proposal files (default data/proposals: the proposals branch's)",
    )
    parser.add_argument(
        "--sources",
        type=Path,
        default=Path("data/sources.toml"),
        help="for [commoncrawl] exclude_keywords (default data/sources.toml)",
    )
    parser.add_argument(
        "--min-size",
        type=int,
        default=clusters.MIN_SIZE,
        help=f"fewest sentences in a cluster (default {clusters.MIN_SIZE})",
    )
    parser.add_argument(
        "--max-leaves",
        type=int,
        default=clusters.MAX_LEAVES,
        help=f"most clusters (default {clusters.MAX_LEAVES})",
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=clusters.SAMPLE,
        help=f"sentences embedded and clustered, picked at random (default {clusters.SAMPLE})",
    )
    parser.add_argument(
        "--deadline",
        type=float,
        default=clusters.DEADLINE_MINUTES,
        help="minutes after which splitting stops and the clusters found so far are written"
        f" (default {clusters.DEADLINE_MINUTES})",
    )
    parser.add_argument(
        "--directory",
        type=Path,
        default=clusters.CLUSTERS_DIR,
        help=f"where the files are written (default {clusters.CLUSTERS_DIR})",
    )
    parser.add_argument(
        "--posts-commit", help="the posts branch commit the posts come from (recorded)"
    )


async def run(args: argparse.Namespace) -> int:
    if min(args.min_size, args.max_leaves, args.sample) < 1 or args.deadline <= 0:
        print(
            "error: --min-size, --max-leaves, --sample and --deadline must be positive",
            file=sys.stderr,
        )
        return 2
    try:
        keywords = load_config(args.sources).commoncrawl_exclude_keywords
        sentences = clusters.Sentences()
        clusters.read_posts(args.posts, sentences)
        clusters.read_rejects(args.proposals, keywords, sentences)
        print(
            f"{len(sentences.feeds)} sentences from {len(sentences.listed)} listed feeds"
            f" ({sentences.files_with_posts} of {sentences.files} posts files have posts)"
            f" and {len(sentences.rejected)} rejected proposals",
            flush=True,
        )
        model, tokenizer = model_paths(None, None)
        count = clusters.build(
            sentences,
            load_embedder(model, tokenizer),
            model,
            tokenizer,
            args.directory,
            args.posts_commit,
            min_size=args.min_size,
            max_leaves=args.max_leaves,
            deadline_minutes=args.deadline,
            sample=args.sample,
            progress=lambda line: print(line, flush=True),
        )
    except (OSError, SourceError, clusters.ClustersError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    out = args.directory / clusters.NAME
    print(f"{count} clusters: {out}.npy, .json and .md")
    return 0
