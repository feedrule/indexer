import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))

from cut_posts import cut_file

from indexer import search


def test_cuts_old_posts_once_and_keeps_their_words(tmp_path: Path) -> None:
    old = "Rust " + "borrow " * 70 + "end"  # 498 characters: cut to a third
    images = "".join(f'<img src="https://a.example/{n}.png">' for n in range(3))
    new = {"title": "New", "description": "Already cut…", "_words": "x", "_counts": {"0": 1}}
    path = tmp_path / "ab" / "ab.json"
    path.parent.mkdir()
    posts = [{"title": "Old", "description": old, "description_html": f"{images}<p>{old}</p>"}]
    path.write_text(json.dumps({"url": "https://a.example/f", "posts": [*posts, new]}))
    assert cut_file(path)
    cut, kept = json.loads(path.read_text())["posts"]
    assert len(cut["description"]) <= 166 and cut["description"].endswith("borrow…")
    assert "<img" not in cut["description_html"]
    assert search.read_word_counts(cut) == search.read_word_counts(search.word_counts(old))
    assert kept == new  # written since the cap: as it is
    assert not cut_file(path)  # a second run changes nothing
