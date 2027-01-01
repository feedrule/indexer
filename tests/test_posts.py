"""The feeds' posts files (the posts branch): what the check writes and the export reads."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow
from indexer.cli.run import has_posts_to_keep
from indexer.posts import posts_path, read_posts, render_posts, write_posts

URL = "https://f1.example/feed"
POST = RecentPost("https://f1.example/a", "A", None)


def rendered(*posts: RecentPost) -> list[dict[str, object]]:
    found: list[dict[str, object]] = json.loads(render_posts(URL, posts))["posts"]
    return found


def test_a_file_per_feed_cleaned(tmp_path: Path) -> None:
    post = RecentPost("javascript:alert(1)", " New\n <b>post</b>", "One  two", "2026-11-14")
    write_posts(tmp_path, URL, [post])
    digest = hashlib.sha256(URL.encode()).hexdigest()
    assert posts_path(URL) == f"data/posts/{digest[:2]}/{digest}.json"
    (path,) = (p for p in tmp_path.rglob("*") if p.is_file())
    assert path == tmp_path / posts_path(URL)
    assert json.loads(path.read_text(encoding="utf-8")) == {
        "url": URL,
        "posts": [
            {
                "link": None,
                "title": "New <b>post</b>",
                "description": "One two",
                "date": "2026-11-14",
                "_words": "one two",
                "_counts": {"0": 1},
            }
        ],
    }


def test_the_same_posts_give_the_same_bytes_and_new_ones_replace_them(tmp_path: Path) -> None:
    path = tmp_path / posts_path(URL)
    write_posts(tmp_path, URL, [POST])
    before = path.read_bytes()
    write_posts(tmp_path, URL, [POST])
    assert path.read_bytes() == before  # no change for git
    write_posts(tmp_path, URL, [POST._replace(title="B")])
    assert [p["title"] for p in read_posts(tmp_path, [URL])[URL]] == ["B"]


def test_each_post_has_its_topics() -> None:
    topics = (("rust", "c++", "../evil"), (), None)
    first, second, third = rendered(*(POST._replace(topics=t) for t in topics))
    assert first["topics"] == ["rust", "c++"]  # names that make a safe directory only
    assert second["topics"] == [] and "topics" not in third  # not assigned: unknown


def test_dates_lengths_and_html_only_when_there() -> None:
    bad, full = rendered(
        POST._replace(date="<b>"),
        POST._replace(date="2026-11-14", length=1234, description_html="<p>x</p>"),
    )
    assert bad["date"] is None and "_length" not in bad and "description_html" not in bad
    assert (full["_length"], full["description_html"]) == (1234, "<p>x</p>")


def test_unreadable_files_are_left_out(tmp_path: Path) -> None:
    urls = [f"https://f{n}.example/feed" for n in range(4)]
    write_posts(tmp_path, urls[0], [POST])
    for url, text in zip(urls[1:3], ("{", '{"posts": 1}'), strict=True):
        (tmp_path / posts_path(url)).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / posts_path(url)).write_text(text)
    assert list(read_posts(tmp_path, urls)) == [urls[0]]


def test_only_active_feeds_that_were_read_get_a_file() -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC)

    def row(age: int | None, posts: tuple[RecentPost, ...] = (POST,)) -> CheckRow:
        newest = None if age is None else now - timedelta(days=age)
        return CheckRow(url=URL, checked_at=now, last_item_date=newest, recent_posts=posts)

    assert has_posts_to_keep(row(0)) and has_posts_to_keep(row(365))
    assert not has_posts_to_keep(row(400)) and not has_posts_to_keep(row(None))  # never listed
    assert not has_posts_to_keep(row(0, ()))  # failed, not modified or empty: its file stays
