"""Cut the posts files written before the excerpt cap (`feed.MAX_EXCERPT`) to it, once, in a
checkout of the posts branch. Export only rewrites the files of feeds checked in the last few
days, and never deletes one, so the others keep their longer descriptions until this runs.

    uv run python scripts/cut_posts.py posts/data/posts

Each post first gets its word counts (`search.word_counts`) from the description it has, so the
search index keeps finding its words; then its description and description_html are cut to
`feed.excerpt_len` of that description. A description that was cut before (at 500 characters)
is shorter than the post was, so a third of it is less than a third of the post: never more.
description_html also loses its images. A post that has word counts is left as it is
(written since the cap, or by an earlier run), so running it again changes nothing. A file it
would leave unchanged is not written, and files are never deleted.
"""

import json
import sys
from pathlib import Path
from typing import Any

from indexer.check import post_html
from indexer.check.feed import MAX_EXCERPT, excerpt, excerpt_len
from indexer.search import word_counts


def cut_post(post: dict[str, Any]) -> dict[str, Any]:
    """The post with its word counts, and its description and description_html cut; as it is
    if it has word counts already (written since the cap, or cut by this script)."""
    if "_words" in post:
        return post
    description = post.get("description")
    if isinstance(description, list):  # the oldest files: a list of lines
        description = " ".join(d for d in description if isinstance(d, str))
    if not isinstance(description, str):  # none: nothing to cut it to
        description, limit = "", MAX_EXCERPT
    else:
        limit = excerpt_len(len(description))
    out = dict(post) | word_counts(description)
    out["description"] = excerpt(description, limit) or None
    if isinstance(rich := post.get("description_html"), str):
        if rich := post_html.description_html(rich, None, limit):
            out["description_html"] = rich
        else:
            del out["description_html"]
    return out


def cut_file(path: Path) -> bool:
    """Cut one posts file in place; whether it changed."""
    before = path.read_text(encoding="utf-8")
    doc = json.loads(before)
    if isinstance(doc.get("posts"), list):
        doc["posts"] = [cut_post(p) if isinstance(p, dict) else p for p in doc["posts"]]
    after = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"  # as export.render_posts
    if after == before:
        return False
    path.write_text(after, encoding="utf-8")
    return True


def main(args: list[str]) -> int:
    if len(args) != 1 or not Path(args[0]).is_dir():
        print(__doc__.strip(), file=sys.stderr)
        return 2
    paths = sorted(Path(args[0]).glob("*/*.json"))
    changed = sum(cut_file(path) for path in paths)
    print(f"{changed} of {len(paths)} posts files cut")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
