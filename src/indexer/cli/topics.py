"""indexer topics: the topics of some posts' text (no feed, no database), to try the topic model
on the kept clusters."""

import argparse

from indexer.cli.common import topic_model
from indexer.text.topics import nearest_labels

NAME = "topics"
HELP = (
    "print the topics of some posts (each TEXT is one post: its title, then the start of its"
    " description), one per line, most sentences first; nothing is fetched or stored"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("text", nargs="+", metavar="TEXT", help="a post's text, in English")
    parser.add_argument(
        "--sentences",
        action="store_true",
        help="also print each sentence with the label it gets (- if none), before the topics",
    )


async def run(args: argparse.Namespace) -> int:
    if (model := topic_model()) is None:
        return 2
    if args.sentences:
        for sentence, label in nearest_labels(args.text, model.embed, model.kept):
            print(f"{label or '-'}\t{sentence}")
        print()
    for topic in model.topics(args.text):
        print(topic)
    return 0
