"""Sentence clusters (indexer.text.clusters) with a fake embedder: no MiniLM, no network."""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pytest
import yaml

from indexer.cli import parser
from indexer.text import clusters
from indexer.text.clusters import ClustersError, Sentences, build, kmeans, split

TOPICS = ("cats", "cars", "cakes")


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


NOW = datetime(2026, 12, 14, 1, 6, 43, tzinfo=UTC)
NEXT = datetime(2026, 12, 15, 12, 0, 0, tzinfo=UTC)


def read_clusters(out: Path) -> list[dict[str, Any]]:
    return [
        yaml.safe_load((f / "cluster.yaml").read_text(encoding="utf-8"))
        for f in sorted(p for p in out.iterdir() if p.is_dir())
    ]


def test_build_writes_a_folder_per_cluster_metadata_and_an_index(
    tmp_path: Path,
) -> None:
    found = Sentences()
    for i in range(12):
        for topic in TOPICS:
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

    count = build(found, fake_embed, model, tokenizer, out, k=3, posts_commit="abc123", now=NOW)

    assert count == 37
    meta = json.loads((out / "posts.json").read_text(encoding="utf-8"))
    assert (meta["clusters"], meta["dim"], meta["sentences"], meta["posts_commit"]) == (
        3,
        8,
        37,
        "abc123",
    )
    assert (meta["sentences_in_all"], meta["built_at"]) == (37, "2026-12-14T01:06:43+00:00")
    assert (meta["listed_feeds"], meta["rejected_feeds"]) == (8, 1)
    folders = sorted(p.name for p in out.iterdir() if p.is_dir())
    assert folders == [
        "20261214-010643-0001-cats",
        "20261214-010643-0002-cakes",
        "20261214-010643-0003-cars",
    ]
    found_clusters = read_clusters(out)
    assert [c["id"] for c in found_clusters] == [f[:20] for f in folders]
    stats = [(c["label"], c["sentences"], c["feeds"], c["rejected_feeds"]) for c in found_clusters]
    assert stats == [("cats", 13, 3, 0), ("cakes", 12, 3, 0), ("cars", 12, 3, 1)]
    for c in found_clusters:
        spread = c["similarity"]
        assert list(spread) == ["min", "p5", "p10", "p25", "p50", "p75", "p90", "max"]
        assert list(spread.values()) == sorted(spread.values())
        assert c["match"] == {"similarity": spread["p10"]}
        assert c["nearest"]["id"] in {f["id"] for f in found_clusters} - {c["id"]}
        assert list(c["samples"]) == [
            "p90-max",
            "p75-p90",
            "p50-p75",
            "p25-p50",
            "p10-p25",
            "p5-p10",
            "min-p5",
        ]
        picks = [p for band in c["samples"].values() for p in band]
        assert picks and all(len(band) <= 3 for band in c["samples"].values())
        assert all(spread["min"] <= p["similarity"] <= spread["max"] for p in picks)
        centre = np.load(out / next(f for f in folders if f.startswith(c["id"])) / "centre.npy")
        assert centre.shape == (8,) and centre.dtype == np.float16
        assert abs(np.linalg.norm(centre.astype(np.float32)) - 1) < 1e-2
    assert sorted(p.name for p in out.glob("*.md")) == ["index.md"]
    index = (out / "index.md").read_text(encoding="utf-8")
    assert index.startswith("# 3 clusters of 37 sentences\n")
    links = [line for line in index.splitlines() if line.startswith("- ")]
    assert links == [
        f"- [{f}]({f}/cluster.yaml): {c['sentences']} sentences"
        for f, c in zip(folders, found_clusters, strict=True)
    ]
    # the same input gives the same clusters
    build(found, fake_embed, model, tokenizer, tmp_path / "again", k=3, now=NOW)
    assert read_clusters(tmp_path / "again") == found_clusters
    for f in folders:
        again = (tmp_path / "again" / f / "centre.npy").read_bytes()
        assert again == (out / f / "centre.npy").read_bytes()
    with pytest.raises(ClustersError, match="already holds clusters"):
        build(found, fake_embed, model, tokenizer, out, k=3)


def test_samples_skip_near_duplicates() -> None:
    texts = ["cats a", "cats b", "cats c", "cars a"]
    x = np.array([[1, 0], [1, 0], [1, 0], [0.8, 0.6]], dtype=np.float32)
    members = np.arange(4)
    similarity = x @ np.array([1, 0], dtype=np.float32)
    spread = clusters._percentiles(similarity)
    picks = clusters._samples(texts, x, members, similarity, spread, 0)
    shown = [p["text"] for band in picks.values() for p in band]
    assert len(shown) == 2 and "cars a" in shown  # the three identical cats vectors show once


def test_folder_name_is_the_id_and_a_plain_hint_of_the_label() -> None:
    assert clusters.folder_name("20261214-010643-0001", "vibe coding") == (
        "20261214-010643-0001-vibe-coding"
    )
    assert clusters.folder_name("x", "llm's") == "x-llm-s"
    assert clusters.folder_name("x", "Café ../../etc") == "x-cafe-etc"
    assert clusters.folder_name("x", "中文") == "x"
    assert clusters.folder_name("x", "a" * 60) == "x-" + "a" * clusters.SLUG_LENGTH


def test_build_refuses_too_few_sentences(tmp_path: Path) -> None:
    found = Sentences()
    found.add("https://a.example/feed", ["Only a few cats here."])
    with pytest.raises(ClustersError, match="too few"):
        build(found, fake_embed, tmp_path / "m", tmp_path / "t", tmp_path, k=3)


def test_kmeans_centres_are_unit_rows() -> None:
    x = fake_embed([f"{t} {i} words here" for t in TOPICS for i in range(20)])
    centres = kmeans(x, 3)
    assert centres.shape == (3, 8)
    assert np.allclose(np.linalg.norm(centres, axis=1), 1, atol=1e-5)
    assert sorted(np.argmax(centres[:, :3], axis=1)) == [0, 1, 2]  # one centre per topic


def test_clusters_command_defaults() -> None:
    args = parser().parse_args(["clusters", "--posts", "published"])
    assert (args.k, str(args.directory), str(args.proposals)) == (
        500,
        "data/clusters",
        "data/proposals",
    )
    assert (args.posts_commit, args.sample) == (None, 100_000)
    assert (args.known, args.margin, args.seed) == (None, 0.0, None)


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
    assert (
        build(found, counting, tmp_path / "m", tmp_path / "t", tmp_path / "a", 2, sample=25, seed=7)
        == 25
    )
    meta = json.loads((tmp_path / "a" / "posts.json").read_text(encoding="utf-8"))
    sentences = [s for s in seen if "about" in s]  # the label words are embedded too
    assert (len(sentences), meta["sentences"], meta["sentences_in_all"]) == (25, 25, 40)
    assert sum(c["sentences"] for c in read_clusters(tmp_path / "a")) == 25
    first = sorted(sentences)
    seen.clear()
    build(found, counting, tmp_path / "m", tmp_path / "t", tmp_path / "b", 2, sample=25, seed=7)
    assert sorted(s for s in seen if "about" in s) == first  # the same seed, the same sample
    seen.clear()
    build(found, counting, tmp_path / "m", tmp_path / "t", tmp_path / "c", 2, sample=25, seed=8)
    assert sorted(s for s in seen if "about" in s) != first


def test_build_seeds_from_its_start_by_default(tmp_path: Path) -> None:
    found = Sentences()
    for i in range(40):
        found.add(f"https://{i % 4}.example/feed", [f"Post {i} about {TOPICS[i % 3]} today."])
    (tmp_path / "m").write_bytes(b"m")
    (tmp_path / "t").write_bytes(b"t")
    build(found, fake_embed, tmp_path / "m", tmp_path / "t", tmp_path / "a", 2, now=NOW)
    meta = json.loads((tmp_path / "a" / "posts.json").read_text(encoding="utf-8"))
    assert meta["seed"] == 20261214010643


def test_build_leaves_out_clusters_a_kept_one_would_match(tmp_path: Path) -> None:
    found = Sentences()
    for i in range(12):
        for topic in TOPICS:
            found.add(f"https://{topic}.example/feed", [f"Post number {i} about {topic} here."])
    model, tokenizer = tmp_path / "model.onnx", tmp_path / "tokenizer.json"
    model.write_bytes(b"model")
    tokenizer.write_bytes(b"tokenizer")
    kept = tmp_path / "kept"
    build(found, fake_embed, model, tokenizer, kept, k=3, now=NOW)
    for folder in kept.glob("*-cars"):  # cars is not kept: it comes back as a new cluster
        for f in folder.iterdir():
            f.unlink()
        folder.rmdir()
    cakes = next(kept.glob("*-cakes"))
    cakes.rename(kept / f"{cakes.name[:20]}-relabelled")  # the id counts, not the label
    known = clusters.read_known(kept)
    assert known.ids == sorted(p.name[:20] for p in kept.glob("2026*"))
    assert len(known.ids) == 2
    assert np.allclose(np.linalg.norm(known.centres, axis=1), 1, atol=1e-5)
    assert known.labels == [c["label"] for c in read_clusters(kept)]
    assert list(known.match) == [
        pytest.approx(c["match"]["similarity"]) for c in read_clusters(kept)
    ]
    out = tmp_path / "next"

    build(found, fake_embed, model, tokenizer, out, k=3, now=NEXT, known=known)

    found_clusters = read_clusters(out)
    assert [(c["id"], c["label"]) for c in found_clusters] == [("20261215-120000-0001", "cars")]
    assert found_clusters[0]["nearest"]["id"] in known.ids  # the nearest may be a kept one
    assert found_clusters[0]["nearest"]["similarity"] < min(known.match)
    meta = json.loads((out / "posts.json").read_text(encoding="utf-8"))
    assert (meta["clusters"], meta["known"], meta["margin"]) == (1, 2, 0.0)

    lower = tmp_path / "lower"
    build(found, fake_embed, model, tokenizer, lower, k=3, now=NEXT, known=known, margin=-1)
    assert read_clusters(lower) == []  # with a margin of -1, a kept cluster matches anything
    (kept / "stray").mkdir()
    np.save(kept / "stray" / "centre.npy", known.centres[0])
    with pytest.raises(ClustersError, match="not a cluster folder"):
        clusters.read_known(kept)
    with pytest.raises(ClustersError, match="no "):
        clusters.read_known(tmp_path / "empty")
    (kept / "stray").rename(kept / "20261215-120000-0009-stray")
    with pytest.raises(ClustersError, match="no match similarity or label"):
        clusters.read_known(kept)


def test_embed_all_keeps_the_texts_order() -> None:
    texts = ["a much longer text about cakes", "cats", "short cars"]
    assert np.array_equal(clusters.embed_all(texts, fake_embed), fake_embed(texts))
