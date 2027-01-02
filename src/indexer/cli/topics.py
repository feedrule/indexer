"""indexer topics: the topics of a post's text (no feed, no database), to try the topic model on the
clusters."""

import argparse

from indexer.cli.common import topic_model

NAME = "topics"
HELP = (
    "print the topics of a post, from its title and the start of its description, one per line,"
    " most sentences first; nothing is fetched or stored"
)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("title", metavar="TITLE", help="the post's title, in English")
    parser.add_argument(
        "description", nargs="?", default="", metavar="DESCRIPTION", help="its plain text"
    )
    parser.add_argument(
        "--sentences",
        action="store_true",
        help="also print the title and each sentence with the label it gets (- if none), before"
        " the topics",
    )


async def run(args: argparse.Namespace) -> int:
    if (model := topic_model()) is None:
        return 2
    post = {"title": args.title, "description": args.description}
    if args.sentences:
        explained = model.explain(post)
        for sentence, label in explained["title"] + explained["sentences"]:
            print(f"{label or '-'}\t{sentence}")
        print()
    for topic in model.topics([post])[0]:
        print(topic)
    return 0
