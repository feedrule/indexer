"""The statistics page and stats.json, from a real export's output, a posts directory and fake
database aggregates (no database needed)."""

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from indexer.publish.export import ListedFeed, posts_path, write_output
from indexer.publish.stats import (
    MIN_GROUP,
    DatabaseStats,
    compute,
    generator_name,
    hosting_domain,
    write_stats,
)

NOW = datetime(2026, 11, 29, 12, tzinfo=UTC)
SITE = "https://s.example/feeds/"
DATA = "https://d.example/out/"
SMALLWEB = "https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt"

CHECKS: dict[str, int | None] = {
    "working": 100,
    "etag": 60,
    "last_modified": 70,
    "both_validators": 50,
    "no_validator": 20,
    "ttl": 5,
    "not_crawled": 80,
    "redirected": 10,
    "permanent_redirects": 7,
    "temporary_redirects": 3,
    "bytes_p10": 3_000,
    "bytes_p25": 12_000,
    "bytes_p50": 42_000,
    "bytes_p75": 90_000,
    "bytes_p90": 250_000,
    "bytes_p99": 1_200_000,
    "bytes_max": 5_000_000,
    "items_p50": 10,
    "items_p90": 50,
    "response_ms_p50": 180,
    "response_ms_p90": 900,
    "image": 30,
    "rights": 4,
    "self_link": 55,
    "new_feed_url": 1,
}


def feed(n: int, last: datetime, topics: str | None, language: str = "en") -> ListedFeed:
    return ListedFeed(
        url=f"https://f{n}.example/feed",
        title=f"Feed {n}",
        site_url=f"https://f{n}.example/",
        last_item_date=last,
        language=language,
        topics=topics,
        source=SMALLWEB if n % 2 else None,
        source_license="MIT" if n % 2 else None,
    )


def db_stats(**changes: Any) -> DatabaseStats:
    values: dict[str, Any] = {
        "checks": CHECKS,
        "outcomes": [(None, 900, 120), ("dns_nxdomain", 60, 8), ("timeout", 40, 2)],
        "generators": [
            ("https://wordpress.org/?v=6.4.2", 15),
            ("WordPress 6.5", 10),
            ("Hugo 0.120.0", MIN_GROUP),
            ("<script>alert(1)</script>", 1),
        ],
        "domains": [("alice.blogspot.com", 12), ("bob.blogspot.com", 9), ("solo.example", 3)],
        "inputs": [("2026-11", SMALLWEB, 30), ("2026-10", "https://other.example/list", 5)],
    }
    values.update(changes)
    return DatabaseStats(**values)


@pytest.fixture
def output(tmp_path: Path) -> tuple[Path, Path]:
    out, posts = tmp_path / "out", tmp_path / "posts"
    posts.mkdir()
    feeds = [
        feed(1, datetime(2026, 11, 28, tzinfo=UTC), "rust, wasm"),
        feed(2, datetime(2026, 11, 20, tzinfo=UTC), "rust"),
        feed(3, datetime(2026, 8, 1, tzinfo=UTC), None, "de, en"),
    ]
    write_output(out, feeds, top=None, generated=NOW, success_days=180, item_years=1)
    # posts on a Monday, a Monday and a Sunday, one too old and one in the future: not counted
    path = posts / posts_path(feeds[0].url)
    path.parent.mkdir(parents=True)
    dates = ["2026-11-23", "2026-11-16", "2026-11-22", "2024-01-01", "2099-01-01", None]
    path.write_text(json.dumps({"url": feeds[0].url, "posts": [{"date": d} for d in dates]}))
    return out, posts


def test_generator_names_lose_versions_and_group() -> None:
    assert generator_name("https://wordpress.org/?v=6.4.2") == "WordPress"
    assert generator_name("WordPress 6.5") == "WordPress"
    assert generator_name("Hugo -- gohugo.io") == "Hugo"
    assert generator_name("Jekyll v4.3.2") == "Jekyll"
    assert generator_name("Some Tool 2.0") == "some tool"
    assert generator_name("1.2.3") is None and generator_name("  ") is None


def test_hosting_domain_groups_blog_platforms() -> None:
    assert hosting_domain("alice.blogspot.com") == "blogspot.com"
    assert hosting_domain("bob.github.io") == "github.io"
    assert hosting_domain("example.co.uk") == "example.co.uk"


def test_stats_numbers(output: tuple[Path, Path]) -> None:
    out, posts = output
    s = compute(db_stats(), out, posts, NOW, 180)
    assert s["listed"] == 3 and s["topics"] == 2 and s["tracked"] == 35
    assert s["checks_day"] == 130 and s["checks_week"] == 1000
    assert [a["feeds"] for a in s["active"]] == [1, 2, 2, 3]  # 7, 30, 90, 365 days
    assert s["top_topics"][0] == {"name": "rust", "slug": "rust", "feeds": 2}
    assert s["no_topic"] == 1
    assert s["languages"] == [{"code": "en", "feeds": 3}, {"code": "de", "feeds": 1}]
    smallweb = next(r for r in s["sources"] if r["name"] == "kagisearch/smallweb")
    assert smallweb["tracked"] == 30 and smallweb["listed"] == 2
    unknown = next(r for r in s["sources"] if r["name"] == "Unknown")
    assert unknown["tracked"] == 5 and unknown["listed"] == 1
    # from the first month with inputs; a month with none in between is kept
    assert s["growth"] == [{"month": "2026-10", "inputs": 5}, {"month": "2026-11", "inputs": 30}]
    early = compute(db_stats(inputs=[("2026-08", SMALLWEB, 1)]), out, posts, NOW, 180)
    assert [g["inputs"] for g in early["growth"]] == [1, 0, 0, 0]
    days = {d["day"]: d["posts"] for d in s["weekdays"]["days"]}
    assert s["weekdays"]["feeds"] == 1 and days["Monday"] == 2 and days["Sunday"] == 1
    assert sum(days.values()) == 3
    assert s["outcomes"][0] == {"error": "ok", "checks": 900}
    # groups under MIN_GROUP feeds are left out: no single feed names itself on the page
    assert s["generators"] == [{"name": "WordPress", "feeds": 25}, {"name": "Hugo", "feeds": 20}]
    assert s["hosting"] == [{"domain": "blogspot.com", "feeds": 21}]
    # and hosting domains under 0.5% of the working feeds: 21 of 10,000 would show as 0%
    many = compute(db_stats(checks={**CHECKS, "working": 10_000}), out, posts, NOW, 180)
    assert many["hosting"] == []


def test_page_and_json_are_written(output: tuple[Path, Path]) -> None:
    out, posts = output
    s = compute(db_stats(), out, posts, NOW, 180)
    write_stats(out, s, site_url=SITE, data_url=DATA)
    assert json.loads((out / "stats.json").read_text()) == s
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert f'<link rel="canonical" href="{SITE}stats/">' in html
    assert 'name="robots"' not in html
    assert f'href="{DATA}stats.json"' in html
    assert 'href="../topic/rust/"' in html and "blogspot.com" in html
    assert "WordPress" in html and "<script>alert" not in html
    assert "&lt;ttl&gt;" in html and "42 KB" in html and "900 ms" in html
    assert "1200 KB" in html and "at most 5 MB" in html and "after 3 s to connect" in html
    assert "7 s in all" in html and "Of the 80 working feeds not from Common Crawl" in html
    assert 'style="width:12.5%"' in html  # 10 of the 80 not from Common Crawl redirected
    assert "classifying feeds easier" in html
    assert 'style="width:90.0%"' in html  # 900 of 1,000 checks succeeded


def test_page_survives_an_empty_database(output: tuple[Path, Path]) -> None:
    out, _ = output
    empty = {k: None if "_p" in k else 0 for k in CHECKS}
    s = compute(
        db_stats(checks=empty, outcomes=[], generators=[], domains=[], inputs=[]),
        out,
        None,
        NOW,
        180,
    )
    write_stats(out, s, site_url=SITE, data_url=DATA)
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert "\u2013" in html and s["weekdays"]["feeds"] == 0


def test_export_links_the_stats_page(output: tuple[Path, Path]) -> None:
    out, _ = output
    docs = out / "docs"
    assert 'href="stats/"' in (docs / "index.html").read_text()
    assert 'href="../../stats/"' in (docs / "topic" / "rust" / "index.html").read_text()
    assert "/stats/</loc>" in (docs / "sitemap.xml").read_text()
