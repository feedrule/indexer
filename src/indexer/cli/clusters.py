"""indexer clusters: cluster the sentences of recent posts (the posts branch's and the rejected
proposals') into data/clusters/ (posts.json, a folder per cluster, index.md) with MiniLM and
k-means, leaving out those too close to a kept cluster (--known)."""

import argparse
import sys
from pathlib import Path

from indexer.sources import SourceError, load_config
from indexer.text import clusters
from indexer.text.embeddings import load_embedder, model_paths

NAME = "clusters"
HELP = "cluster the sentences of recent posts (posts branch and rejected proposals) with k-means"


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
        "-k", type=int, default=clusters.K, help=f"number of clusters (default {clusters.K})"
    )
    parser.add_argument(
        "--sample",
        type=int,
        default=clusters.SAMPLE,
        help=f"sentences embedded and clustered, picked at random (default {clusters.SAMPLE})",
    )
    parser.add_argument(
        "--directory",
        type=Path,
        default=clusters.CLUSTERS_DIR,
        help=f"where the files are written (default {clusters.CLUSTERS_DIR})",
    )
    parser.add_argument(
        "--known",
        type=Path,
        help="the kept clusters (the clusters branch's data/clusters/): a new cluster too close"
        " to one is left out",
    )
    parser.add_argument(
        "--cutoff",
        type=float,
        default=clusters.CUTOFF,
        help="similarity of a new centre to a kept one from which it is left out"
        f" (default {clusters.CUTOFF})",
    )
    parser.add_argument(
        "--seed", type=int, help="for the sample and k-means (default: the start time's digits)"
    )
    parser.add_argument(
        "--posts-commit", help="the posts branch commit the posts come from (recorded)"
    )


async def run(args: argparse.Namespace) -> int:
    if args.k < 2 or args.sample < 1 or not 0 < args.cutoff <= 1:
        print(
            "error: -k must be at least 2, --sample positive and --cutoff in (0, 1]",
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
        known = clusters.read_known(args.known) if args.known else None
        if known:
            print(f"{len(known[0])} kept clusters in {args.known}", flush=True)
        model, tokenizer = model_paths(None, None)
        count = clusters.build(
            sentences,
            load_embedder(model, tokenizer),
            model,
            tokenizer,
            args.directory,
            args.k,
            args.posts_commit,
            args.sample,
            seed=args.seed,
            known=known,
            cutoff=args.cutoff,
        )
    except (OSError, SourceError, clusters.ClustersError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{count} of {len(sentences.feeds)} sentences clustered, in {args.directory}")
    return 0
