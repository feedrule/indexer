"""Sentence clusters (indexer.text.clusters) with a fake embedder: no MiniLM, no network."""

import json
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest

from indexer.cli import parser
from indexer.text import clusters, dip
from indexer.text.clusters import ClustersError, Sentences, build, centred, grow, kmeans, split

TOPICS = ("cats", "cars", "cakes")


@pytest.fixture(autouse=True)
def tighter(monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake topics are points, so two of them together are already as tight as one real
    topic: only the fake ones count as tight here."""
    monkeypatch.setattr(clusters, "TIGHT", 0.9)


def fake_embed(texts: Sequence[str]) -> np.ndarray:
    """One axis per topic word in the text, plus a little per-text noise; unit rows."""
    rows = []
    for text in texts:
        v = np.array([float(t in text) for t in TOPICS] + [0.0] * 5, dtype=np.float32)
        v[3 + len(text) % 5] += 0.1
        rows.append(v / np.linalg.norm(v))
    return np.array(rows, dtype=np.float32)


def posts_file(directory: Path, name: str, url: str, posts: list[dict[str, object]]) -> None:
    path = directory / name[:2] / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"url": url, "posts": posts}), encoding="utf-8")


def test_split_keeps_sentences_of_three_words_or_more() -> None:
    assert split("  I like cats.  Me too!\nCars are fast, really fast? ok") == [
        "I like cats.",
        "Cars are fast, really fast?",
    ]
    assert split(None) == [] and split("") == []


def test_read_posts_takes_post_titles_and_descriptions(tmp_path: Path) -> None:
    posts_file(
        tmp_path,
        "aa01",
        "https://a.example/feed",
        [
            {
                "link": "https://a.example/1",
                "title": "All about cats today",
                "description": "Cats sleep a lot. Short one. They also purr loudly.",
            },
        ],
    )
    posts_file(tmp_path, "bb02", "https://b.example/feed", [])  # no posts
    posts_file(
        tmp_path,
        "cc03",
        "https://c.example/feed",
        [
            {"link": None, "title": None, "description": "Cats sleep a lot."},
        ],
    )
    found = Sentences()
    clusters.read_posts(tmp_path, found)
    assert (found.files, found.files_with_posts) == (3, 2)
    assert found.listed == {"https://a.example/feed", "https://c.example/feed"}
    assert found.feeds == {
        "All about cats today": {"https://a.example/feed"},
        "Cats sleep a lot.": {"https://a.example/feed", "https://c.example/feed"},  # once
        "They also purr loudly.": {"https://a.example/feed"},
    }


def test_read_posts_refuses_a_file_that_is_not_a_posts_file(tmp_path: Path) -> None:
    (tmp_path / "aa").mkdir()
    (tmp_path / "aa" / "aa01.json").write_text("[]", encoding="utf-8")
    with pytest.raises(ClustersError):
        clusters.read_posts(tmp_path, Sentences())


def test_read_rejects_takes_rejected_posts_but_not_unsafe_or_keyword_feeds(tmp_path: Path) -> None:
    month = tmp_path / "202611"
    month.mkdir()
    (month / "21-000000.yaml").write_text(
        """# Proposed 2026-11-21.
---
url: https://kept.example/feed
accept: true
title: Kept blog about things
recent_posts:
  - link: https://kept.example/1
    title: A good post about cars
---
url: https://spam.example/feed
accept: false
reason: seo
title: Best deals on cars online
recent_posts:
  - link: https://spam.example/1
    title: Cheap cars for everyone today
    description:
      - Buy cheap cars here and
      - save money. Visit us now please.
---
url: https://unsafe.example/feed
accept: false
reason: unsafe
recent_posts:
  - link: https://unsafe.example/1
    title: Something not to show here
---
url: https://keyword.example/feed
accept: false
title: Hot casino nights for you
recent_posts:
  - link: https://keyword.example/1
    title: Play tonight and win big
""",
        encoding="utf-8",
    )
    found = Sentences()
    clusters.read_rejects(tmp_path, frozenset({"casino"}), found)
    assert found.rejected == {"https://spam.example/feed"}
    assert sorted(found.feeds) == [  # the posts, the description's lines joined; no feed title
        "Buy cheap cars here and save money.",
        "Cheap cars for everyone today",
        "Visit us now please.",
    ]


def test_build_writes_centres_metadata_and_a_readable_report(tmp_path: Path) -> None:
    found = Sentences()
    for topic, size in zip(TOPICS, (18, 12, 6), strict=True):  # unequal, see topic_rows
        for i in range(size):
            feed = f"https://{topic}.example/feed{i % 3}"
            found.add(feed, [f"Post number {i} about {topic} and more."])
    found.rejected = {"https://cars.example/feed0"}
    found.listed = {f for fs in found.feeds.values() for f in fs} - found.rejected
    found.add(
        "https://cats.example/feed0", ["My `cats` meet @someone at [a](https://x.example) ok"]
    )
    model, tokenizer = tmp_path / "model.onnx", tmp_path / "tokenizer.json"
    model.write_bytes(b"model")
    tokenizer.write_bytes(b"tokenizer")
    out = tmp_path / "clusters"

    count = build(found, fake_embed, model, tokenizer, out, "abc123", min_size=5)

    assert count == 3  # one per topic, found without being told
    centres = np.load(out / "posts.npy")
    assert centres.shape == (3, 8) and centres.dtype == np.float16
    assert np.allclose(np.linalg.norm(centres.astype(np.float32), axis=1), 1, atol=1e-2)
    meta = json.loads((out / "posts.json").read_text(encoding="utf-8"))
    assert (meta["rows"], meta["dim"], meta["sentences"], meta["posts_commit"]) == (
        3,
        8,
        37,
        "abc123",
    )
    assert (meta["stopped"], meta["splits"], meta["settings"]["min_size"]) == (None, 2, 5)
    assert meta["sentences_in_all"] == 37
    assert sum(meta["not_split"].values()) == 3
    assert all(c["not_split"] in meta["not_split"] for c in meta["clusters"])
    assert (meta["listed_feeds"], meta["rejected_feeds"]) == (8, 1)
    stats = sorted((c["sentences"], c["feeds"], c["rejected_feeds"]) for c in meta["clusters"])
    assert stats == [(6, 3, 0), (12, 3, 1), (19, 3, 0)]  # one topic each; cars has the reject
    assert all(c["top_words"] for c in meta["clusters"])
    report = (out / "posts.md").read_text(encoding="utf-8")
    assert report.startswith("# 3 clusters of 37 sentences\n")
    examples = [line for line in report.splitlines() if line.startswith("- ")]
    assert len(examples) == 3 * clusters.EXAMPLES
    assert all(line.startswith("- `") and line.endswith("`") for line in examples)
    # the same input gives the same clusters
    build(found, fake_embed, model, tokenizer, tmp_path / "again", min_size=5)
    assert (tmp_path / "again" / "posts.npy").read_bytes() == (out / "posts.npy").read_bytes()


def test_build_refuses_too_few_sentences(tmp_path: Path) -> None:
    found = Sentences()
    found.add("https://a.example/feed", ["Only a few cats here."])
    with pytest.raises(ClustersError, match="too few"):
        build(found, fake_embed, tmp_path / "m", tmp_path / "t", tmp_path, min_size=5)


def test_kmeans_centres_are_unit_rows() -> None:
    x = fake_embed([f"{t} {i} words here" for t in TOPICS for i in range(20)])
    centres = kmeans(x, 3)
    assert centres.shape == (3, 8)
    assert np.allclose(np.linalg.norm(centres, axis=1), 1, atol=1e-5)
    assert sorted(np.argmax(centres[:, :3], axis=1)) == [0, 1, 2]  # one centre per topic


def test_clusters_command_defaults() -> None:
    args = parser().parse_args(["clusters", "--posts", "published"])
    assert (args.min_size, args.max_leaves, args.deadline, args.sample) == (30, 2000, 40, 100_000)
    assert (str(args.directory), str(args.proposals)) == ("data/clusters", "data/proposals")
    assert args.posts_commit is None


def test_untrusted_text_becomes_one_code_span() -> None:
    # no backtick can end the span, so links, mentions and markup stay plain text
    assert clusters._code("My `cats`\nmeet @someone at [a](https://x.example)\x07") == (
        "`My 'cats' meet @someone at [a](https://x.example)`"
    )
    assert len(clusters._code("word " * 100)) == 202  # capped at 200 characters, plus the ticks


def topic_rows() -> tuple[np.ndarray, list[frozenset[str]], list[set[str]]]:
    """Centred fake vectors, words and feeds of 30, 20 and 10 sentences on the three topics (not
    the same size, or the first split may cut the middle one), from 4 feeds."""
    sizes = dict(zip(TOPICS, (30, 20, 10), strict=True))
    texts = [f"Post {i} about {t} today" for t in TOPICS for i in range(sizes[t])]
    feeds = [{f"https://{i % 4}.example/feed"} for i in range(len(texts))]
    return centred(fake_embed(texts)), [clusters.words_of(t) for t in texts], feeds


def test_grow_finds_the_topics_and_stops() -> None:
    x, words, feeds = topic_rows()
    tree = grow(x, words, feeds, min_size=5)
    assert (len(tree.leaves), tree.kept, tree.stopped) == (3, 2, None)
    assert sorted(len(rows) for rows in tree.leaves) == [10, 20, 30]
    assert set(tree.why) == {"tight"}  # each topic is one tight cluster


def test_grow_stops_at_its_limits_with_every_row_in_a_leaf() -> None:
    x, words, feeds = topic_rows()
    tree = grow(x, words, feeds, min_size=5, max_leaves=2)
    assert (len(tree.leaves), tree.stopped) == (2, "max_leaves")
    assert sorted(np.concatenate(tree.leaves).tolist()) == list(range(len(x)))
    late = grow(x, words, feeds, min_size=5, deadline=0.0)  # long past
    assert (len(late.leaves), late.why, late.stopped, late.tried) == (1, ["limit"], "deadline", 0)


def test_grow_does_not_split_small_or_one_feed_clusters() -> None:
    x, words, feeds = topic_rows()
    assert grow(x, words, feeds, min_size=31).why == ["small"]  # 60 rows, under 2 x 31
    one_feed = [{"https://one.example/feed"} for _ in feeds]
    assert grow(x, words, one_feed, min_size=5).why == ["one_feed"]


def test_grow_keeps_no_split_whose_halves_share_their_top_words() -> None:
    x, _, feeds = topic_rows()
    same = [frozenset({"post", "today"})] * len(x)  # as if every topic used the same words
    assert grow(x, same, feeds, min_size=5).why == ["same_words"]


def test_dip_test_tells_one_hump_from_two() -> None:
    rng = np.random.default_rng(1)
    one = rng.normal(size=1000)
    two = np.r_[rng.normal(0, 1, 500), rng.normal(5, 1, 500)]
    assert dip.dip(two) > 3 * dip.dip(one)
    assert dip.p_value(two) < 0.01 < 0.5 < dip.p_value(one)
    assert dip.p_value(rng.uniform(size=300)) > 0.01  # flat is still one hump
    assert dip.dip([1.0, 1.0, 1.0]) == 0 and dip.dip([2.0]) == 0
    assert dip.p_value([0.0, 1.0]) == 1  # too few to tell


def test_a_halfs_top_words_leave_out_what_both_halves_say() -> None:
    texts = ["football season nfl draft"] * 6 + ["football season premier league"] * 6
    texts += ["football nfl"] * 6  # half the nfl half doesn't say "season"
    words = [clusters.words_of(t) for t in texts]
    nfl, premier = clusters._tops((np.r_[0:6, 12:18], np.arange(6, 12)), words)
    assert "football" not in nfl + premier  # most of both halves say it: it names the parent
    assert (set(nfl), set(premier)) == ({"nfl", "draft", "season"}, {"league", "premier", "season"})
    assert nfl.index("season") == 2  # the nfl half's least typical word


def test_build_embeds_a_seeded_sample_only(tmp_path: Path) -> None:
    found = Sentences()
    for i in range(40):
        found.add(f"https://{i % 4}.example/feed", [f"Post {i} about {TOPICS[i % 3]} today."])
    seen: list[str] = []

    def counting(texts: Sequence[str]) -> np.ndarray:
        seen.extend(texts)
        return fake_embed(texts)

    (tmp_path / "m").write_bytes(b"m")
    (tmp_path / "t").write_bytes(b"t")
    build(found, counting, tmp_path / "m", tmp_path / "t", tmp_path / "a", min_size=5, sample=25)
    meta = json.loads((tmp_path / "a" / "posts.json").read_text(encoding="utf-8"))
    assert (len(seen), meta["sentences"], meta["sentences_in_all"]) == (25, 25, 40)
    assert sum(c["sentences"] for c in meta["clusters"]) == 25
    first = sorted(seen)
    seen.clear()
    build(found, counting, tmp_path / "m", tmp_path / "t", tmp_path / "b", min_size=5, sample=25)
    assert sorted(seen) == first  # the same sample every time


def test_embed_all_keeps_the_texts_order() -> None:
    texts = ["a much longer text about cakes", "cats", "short cars"]
    assert np.array_equal(clusters.embed_all(texts, fake_embed), fake_embed(texts))
