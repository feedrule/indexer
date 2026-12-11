"""indexer train: train the proposal filter on the reviewed proposal files (all but those
data/proposals/training.toml excludes)."""

import argparse
import sys
from pathlib import Path

from indexer.proposals.training import (
    TRAINING_CONFIG,
    TrainingError,
    show_training_log,
    store_model,
    train_model,
)

NAME = "train"
HELP = (
    "train the proposal filter on the reviewed proposal files --training lists and print its"
    " size and threshold; with --save DIR, store it there for `indexer proposals`, which never"
    " trains (train.yml stores it in data/models/ on the binaries branch)"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--training",
        type=Path,
        default=TRAINING_CONFIG,
        help=f"the list of reviewed proposal files (default {TRAINING_CONFIG})",
    )
    parser.add_argument(
        "--save", type=Path, metavar="DIR", help="store the model in DIR (e.g. data/models)"
    )


async def run(args: argparse.Namespace) -> int:
    show_training_log()
    try:
        model = train_model(args.training)
    except (OSError, ValueError, TrainingError) as exc:
        print(f"error: cannot train the proposal filter: {exc}", file=sys.stderr)
        return 1
    print(f"proposal filter: {len(model.vocab)} terms, threshold {model.threshold:.3f}")
    if args.save is not None:
        try:
            store_model(model, args.training, args.save)
        except (OSError, TrainingError) as exc:
            print(f"error: cannot store the proposal filter: {exc}", file=sys.stderr)
            return 1
    return 0
