"""Temporary (.github/workflows/patch-topics.yml): give the posts already on the posts branch their
topics, once. Delete both when it has run.

    patch_topics.py compute POSTS KEPT OUT       # the models; reads the posts files, writes OUT
    patch_topics.py apply OUT POSTS PREVIEWS     # no model; edits the posts files in place

`compute` assigns topics as the check does (one call per feed, its English posts only). `apply`
runs on the latest posts files: a post that has topics, or whose text is no longer the one read,
is left alone, and a post only gets topics its feed already has (its preview's). If that leaves
none of a post's topics, the feed's are older than today's clusters and rules: the post stays
without the field (unknown) until the feed is next read in full. Feed text is untrusted: it is
only read, compared and written back.
"""

import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MIN_SAME = 0.25  # fewer feeds than this with exactly their posts' topics: a fault, stop


def key(post: dict[str, Any]) -> list[str | None]:
    return [post.get("link"), post.get("title"), post.get("description")]


def posts_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("[0-9a-f][0-9a-f]/*.json"))


def compute(posts: Path, kept: Path, out: Path) -> None:
    from indexer.check.feed import RecentPost
    from indexer.check.runner import _english_posts
    from indexer.text.language import LanguageModel
    from indexer.text.topics import TopicModel

    languages, model = LanguageModel.load(), TopicModel.load(kept)

    def one(path: Path) -> tuple[str, list[Any]] | None:
        stored = json.loads(path.read_text(encoding="utf-8"))["posts"]
        if all("topics" in p for p in stored):
            return None
        recent = [
            RecentPost(p.get("link") or "", p.get("title"), p.get("description")) for p in stored
        ]
        english = _english_posts(languages, recent)
        found = model.post_topics(list(english.values())) if english else []
        topics = dict(zip(english, found, strict=True))
        return f"{path.parent.name}/{path.name}", [
            [key(p), topics.get(i, [])] for i, p in enumerate(stored)
        ]

    files = posts_files(posts)
    result: dict[str, list[Any]] = {}
    with ThreadPoolExecutor(4) as pool:
        for n, item in enumerate(pool.map(one, files), 1):
            if item is not None:
                result[item[0]] = item[1]
            if n % 2000 == 0:
                print(f"{n}/{len(files)} files", flush=True)
    out.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    print(f"topics worked out for the posts of {len(result)} of {len(files)} files")


def apply(computed: Path, posts: Path, previews: Path) -> int:
    count: Counter[str] = Counter()
    changed: dict[Path, str] = {}
    for name, entries in json.loads(computed.read_text(encoding="utf-8")).items():
        path, preview = posts / name, previews / name
        if not path.is_file() or not preview.is_file():
            count["files skipped: gone, or the feed is no longer listed"] += 1
            continue
        doc = json.loads(path.read_text(encoding="utf-8"))
        listed = json.loads(preview.read_text(encoding="utf-8"))
        if doc["url"] != listed["url"]:
            print(f"error: {name}: the preview is another feed's", file=sys.stderr)
            return 1
        feed = set(listed["topics"])
        found = {json.dumps(k): topics for k, topics in entries}
        patched = 0
        for post in doc["posts"]:
            if "topics" in post:
                count["posts skipped: have topics already"] += 1
                continue
            topics = found.get(json.dumps(key(post)))
            if topics is None:
                count["posts skipped: the text changed"] += 1
                continue
            allowed = [t for t in topics if t in feed]
            count["topics worked out"] += len(topics)
            count["topics dropped: not among the feed's"] += len(topics) - len(allowed)
            if topics and not allowed:
                count["posts left unknown: no topic among the feed's"] += 1
                continue
            post["topics"] = allowed
            patched += 1
            count["posts patched with topics" if allowed else "posts patched, none"] += 1
        worked_out = {t for topics in found.values() for t in topics}
        if feed or worked_out:
            count["feeds with topics"] += 1
            count["feeds with exactly their posts' topics"] += feed == worked_out
        if patched:
            changed[path] = json.dumps(doc, ensure_ascii=False, indent=2) + "\n"
            count["files patched"] += 1
            shown = {t for post in doc["posts"] for t in post.get("topics", ())}
            count["feeds with a topic none of their posts show"] += bool(feed - shown)
    for what, n in sorted(count.items()):
        print(f"{what}: {n}")
    if count["feeds with exactly their posts' topics"] < MIN_SAME * count["feeds with topics"]:
        print("error: too few feeds have their posts' topics; nothing written", file=sys.stderr)
        return 1
    for path, text in changed.items():
        path.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    command, *paths = sys.argv[1:]
    first, second, third = map(Path, paths)
    if command == "compute":
        compute(first, second, third)
    elif command == "apply":
        sys.exit(apply(first, second, third))
    else:
        sys.exit(f"unknown command {command}")
