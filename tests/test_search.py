import json
from collections import Counter
from pathlib import Path

import pytest

from indexer import search
from indexer.cli import main


def _feed(root: Path, sha: str, preview: dict[str, object], posts: list[dict[str, str]]) -> None:
    for kind, value in (("previews", preview), ("posts", {"url": preview["url"], "posts": posts})):
        path = root / kind / sha[:2] / f"{sha}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value), encoding="utf-8")


def _fixtures(root: Path) -> None:
    _feed(
        root,
        "a" * 64,
        {"url": "https://rust.example/feed", "title": "Rust Weekly", "last": "2026-01-01"},
        [{"title": "Écrire du Rust", "description": "Ownership explained"}],
    )
    _feed(
        root,
        "b" * 64,
        {"url": "https://b.example/feed", "title": "Café blog", "last": "2026-06-01"},
        [{"title": "Rust and coffee"}],
    )
    _feed(root, "c" * 64, {"url": "https://c.example/feed", "title": "No posts"}, [])


WORDS = Path(__file__).parent / "fixtures" / "search_words.json"


@pytest.mark.parametrize(("text", "expected"), json.loads(WORDS.read_text(encoding="utf-8")))
def test_words(text: str, expected: list[str]) -> None:
    """The fixture is shared with the site's JS tokenizer (index.html), which must agree."""
    assert search.words(text) == expected


def test_build_and_search(tmp_path: Path) -> None:
    _fixtures(tmp_path)
    feeds = search.read_feeds(tmp_path / "previews", tmp_path / "posts")
    assert [f.sha[0] for f in feeds] == ["a", "b"]  # c has no posts
    out = tmp_path / "index"
    assert search.build(feeds, out)[0] == 2
    assert search.search(out, "rust") == ["a" * 64, "b" * 64]  # a is about it, b mentions it
    assert search.search(out, "RUST ownership") == ["a" * 64]
    assert search.search(out, "cafe") == ["b" * 64]
    assert search.search(out, "example") == ["b" * 64, "a" * 64]  # both about it: newest first
    assert search.search(out, "coffee") == ["b" * 64]  # in a post
    assert search.search(out, "missing") == []
    assert search.search(out, "aaa") == []  # before the first word


def test_ids_are_delta_encoded_in_lists_by_points(tmp_path: Path) -> None:
    _fixtures(tmp_path)
    out = tmp_path / "index"
    search.build(search.read_feeds(tmp_path / "previews", tmp_path / "posts"), out)
    shard = json.loads((out / "words" / "0.json").read_text())
    # ids 0 (b, newer) and 1 (a): both have it in their URL host (5 points: the 4-7 list)
    assert shard["example"] == [[], [], [0, 1]]
    # b (id 0): one post title (3: the 2-3 list); a (id 1): title, host and a post title (13)
    assert shard["rust"] == [[], [0], [], [1]]
    assert search._deltas([3, 7, 8, 120004]) == [3, 4, 1, 119996]


def test_points_and_their_lists() -> None:
    feed = search.Feed(
        sha="a" * 64,
        last="",
        title="Rust Rust weekly",  # a word counts once per title
        subtitle="All about Rust",
        host="rust.example",
        topics=["rust", "rust-books"],  # once for all the topics
        posts=[
            ("Rust books", search.read_word_counts(search.word_counts("rust, rust and more rust"))),
            ("Other", Counter(rust=1)),
        ],
    )
    points = search.points(feed)
    # title 5, host 5, topics 5, subtitle 3, a post title 3, then 1 for each time in a description
    assert points["rust"] == 5 + 5 + 5 + 3 + 3 + 3 + 1
    assert points["books"] == 5 + 3 and points["weekly"] == 5 and points["more"] == 1
    assert [search.level(n) for n in (1, 2, 3, 4, 7, 8, 15, 16, 100)] == [0, 1, 1, 2, 2, 3, 3, 4, 4]


def test_old_posts_files_with_description_lists(tmp_path: Path) -> None:
    _feed(
        tmp_path,
        "a" * 64,
        {"url": "https://a.example/f", "title": "A", "last": "2026-01-01"},
        [{"title": "Notes", "description": ["about", "zig"]}],  # type: ignore[list-item]
    )
    (feed,) = search.read_feeds(tmp_path / "previews", tmp_path / "posts")
    assert feed.posts == [("Notes", Counter(about=1, zig=1))]


def test_word_counts_by_count_then_where_each_count_starts() -> None:
    made = search.word_counts("Rust: borrow, rust & futures. Rust borrow async rust")
    assert made == {"_words": "rust borrow async futures", "_counts": {"0": 4, "1": 2, "2": 1}}
    assert search.read_word_counts(made) == Counter(rust=4, borrow=2, futures=1, **{"async": 1})
    assert search.word_counts("... !") == {"_words": "", "_counts": {}}
    # untrusted: a count that is not a positive int, or keys that are not indexes, are ignored
    bad = {"_words": "a b c", "_counts": {"0": 3, "x": 9, "2": "7", "1": -1}}
    assert search.read_word_counts(bad) == Counter(a=3, b=3, c=3)
    assert search.read_word_counts({"_words": "a b", "_counts": {"1": 2}}) == Counter(a=1, b=2)
    assert search.read_word_counts({"description": "a"}) is None


def test_posts_with_word_counts_are_indexed_by_them_not_by_the_description(tmp_path: Path) -> None:
    _feed(
        tmp_path,
        "a" * 64,
        {"url": "https://a.example/f", "title": "A", "last": "2026-01-01"},
        [{"title": "Notes", "description": "Short…", "_words": "zig short", "_counts": {"0": 1}}],
    )
    (feed,) = search.read_feeds(tmp_path / "previews", tmp_path / "posts")
    assert feed.posts == [("Notes", Counter(zig=1, short=1))]


def test_ranks_by_the_query_words_a_feed_is_about(tmp_path: Path) -> None:
    root = tmp_path
    _feed(
        root,
        "a" * 64,
        {"url": "https://a.example/f", "title": "Rust", "last": "2026-01-01"},
        [{"title": "Linux notes"}],
    )
    _feed(
        root,
        "b" * 64,
        {"url": "https://b.example/f", "title": "Rust on Linux", "last": "2025-01-01"},
        [{"title": "Hello"}],
    )
    _feed(
        root,
        "c" * 64,
        {"url": "https://c.example/f", "title": "Diary", "last": "2026-06-01"},
        [{"title": "Rust and Linux"}],
    )
    out = tmp_path / "index"
    search.build(search.read_feeds(root / "previews", root / "posts"), out)
    # b is about both words, a about one, c about none (newest, but last)
    assert search.search(out, "rust linux") == ["b" * 64, "a" * 64, "c" * 64]


def test_rarer_words_weigh_more(tmp_path: Path) -> None:
    """Both feeds are about one query word and mention the other: the one about the rare word
    comes first, though the other is newer."""
    root = tmp_path
    _feed(
        root,
        "a" * 64,
        {"url": "https://a.example/f", "title": "The diary", "last": "2026-06-01"},
        [{"title": "Rust"}],
    )
    _feed(
        root,
        "b" * 64,
        {"url": "https://b.example/f", "title": "Rust", "last": "2025-01-01"},
        [{"title": "The book"}],
    )
    for n in range(8):  # "the" is in every feed, "rust" in two of ten
        sha = f"{n}" * 64
        _feed(root, sha, {"url": f"https://{n}.example/f", "title": "The"}, [{"title": "x"}])
    out = tmp_path / "index"
    search.build(search.read_feeds(root / "previews", root / "posts"), out)
    assert json.loads((out / "size.json").read_text()) == {"feeds": 10}
    assert search.search(out, "the rust") == ["b" * 64, "a" * 64]
    assert search.weight(10, 10) > 0  # a word in every feed still counts a little


def test_shards_split_by_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _fixtures(tmp_path)
    monkeypatch.setattr(search, "SHARD_BYTES", 20)
    out = tmp_path / "index"
    feeds = search.read_feeds(tmp_path / "previews", tmp_path / "posts")
    _, _, shards = search.build(feeds, out)
    assert shards > 1
    for word in ("rust", "weekly", "coffee", "explained"):
        assert search.search(out, word), word


def test_cli(tmp_path: Path) -> None:
    _fixtures(tmp_path)
    out = tmp_path / "index"
    argv = ["search-index", "--previews", str(tmp_path / "previews"), "-o", str(out)]
    assert main([*argv, "--posts", str(tmp_path / "posts"), "--limit", "1"]) == 0
    assert json.loads((out / "ids" / "0.json").read_text()) == ["a" * 64]
