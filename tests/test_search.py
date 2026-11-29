import json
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
    assert search.search(out, "rust") == ["b" * 64, "a" * 64]  # newest first
    assert search.search(out, "RUST ownership") == ["a" * 64]
    assert search.search(out, "cafe") == ["b" * 64]
    assert search.search(out, "example") == ["b" * 64, "a" * 64]  # URL host
    assert search.search(out, "missing") == []
    assert search.search(out, "aaa") == []  # before the first word


def test_ids_are_delta_encoded(tmp_path: Path) -> None:
    _fixtures(tmp_path)
    out = tmp_path / "index"
    search.build(search.read_feeds(tmp_path / "previews", tmp_path / "posts"), out)
    assert json.loads((out / "words" / "0.json").read_text())["example"] == [0, 1]  # ids 0, 1
    assert search._deltas([3, 7, 8, 120004]) == [3, 4, 1, 119996]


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
