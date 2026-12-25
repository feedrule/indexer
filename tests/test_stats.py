"""The statistics page and stats.json, from a real export's output and fake
database aggregates (no database needed)."""

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from indexer.publish.export import ListedFeed, write_output
from indexer.publish.site import url_hash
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
    "items_p10": 3,
    "items_p25": 7,
    "items_p50": 10,
    "items_p75": 20,
    "items_p90": 50,
    "items_p99": 250,
    "items_max": 9_999,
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
def output(tmp_path: Path) -> Path:
    out = tmp_path / "out"
    feeds = [
        feed(1, datetime(2026, 11, 28, tzinfo=UTC), "rust, wasm"),
        feed(2, datetime(2026, 11, 20, tzinfo=UTC), "rust"),
        feed(3, datetime(2026, 8, 1, tzinfo=UTC), None, "de, en"),
    ]
    write_output(out, feeds, top=None, generated=NOW, success_days=180, item_years=1)
    return out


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


def test_stats_numbers(output: Path) -> None:
    out = output
    s = compute(db_stats(), out, NOW, 180)
    assert s["listed"] == 3 and s["topics"] == 2 and s["tracked"] == 35
    assert s["with_topic"] == 2  # feed 3 has no topic
    assert s["indexed"] is None  # no listed feed checked
    checks = (datetime(2026, 11, 2, 23, 30, tzinfo=UTC), datetime(2026, 12, 1, 6, tzinfo=UTC))
    dated = compute(db_stats(indexed=checks), out, NOW, 180)
    assert dated["indexed"] == {"oldest": "2026-11-02", "newest": "2026-12-01"}
    write_stats(out, dated, site_url=SITE, data_url=DATA)
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert "<p>Checked between 02-NOV-2026 and 01-DEC-2026.</p>" in html  # the footer
    sized = compute(
        db_stats(database_bytes=250_000_000, table_bytes=[("health_checks", 200_000_000)]),
        out,
        NOW,
        180,
    )
    assert sized["database"] == {
        "bytes": 250_000_000,
        "limit_bytes": 500_000_000,
        "tables": [{"table": "health_checks", "bytes": 200_000_000}],
    }
    write_stats(out, sized, site_url=SITE, data_url=DATA)
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert "250 MB, 50% of the 500 MB its free tier allows" in html
    assert "7,142,857 bytes per feed URL tracked" in html  # 250 MB / 35 inputs
    assert "200 MB · 80%" in html and "50 MB · 20%" in html  # health_checks, everything else
    assert s["searchable"] is None  # no search index
    ids = out / "docs" / "search" / "ids"
    ids.mkdir(parents=True)
    (ids / "0.json").write_text(json.dumps(["a" * 64] * 1000))
    (ids / "1.json").write_text(json.dumps(["b" * 64] * 2))
    assert compute(db_stats(), out, NOW, 180)["searchable"] == 1002
    assert s["checks_day"] == 130 and s["checks_week"] == 1000
    assert [a["feeds"] for a in s["active"]] == [1, 2, 2, 3]  # 7, 30, 90, 365 days
    # from the first month with inputs; a month with none in between is kept
    assert s["growth"] == [{"month": "2026-10", "inputs": 5}, {"month": "2026-11", "inputs": 30}]
    early = compute(db_stats(inputs=[("2026-08", SMALLWEB, 1)]), out, NOW, 180)
    assert [g["inputs"] for g in early["growth"]] == [1, 0, 0, 0]
    assert s["outcomes"][0] == {"outcome": "ok", "checks": 900}
    # groups under MIN_GROUP feeds are left out: no single feed names itself on the page
    assert s["generators"] == [{"name": "WordPress", "feeds": 25}, {"name": "Hugo", "feeds": 20}]
    assert s["hosting"] == [{"domain": "blogspot.com", "feeds": 21}]
    # and hosting domains under 0.5% of the working feeds: 21 of 10,000 would show as 0%
    many = compute(db_stats(checks={**CHECKS, "working": 10_000}), out, NOW, 180)
    assert many["hosting"] == []


def test_page_and_json_are_written(output: Path) -> None:
    out = output
    s = compute(db_stats(), out, NOW, 180)
    write_stats(out, s, site_url=SITE, data_url=DATA)
    assert json.loads((out / "stats.json").read_text()) == s
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert f'<link rel="canonical" href="{SITE}stats/">' in html
    assert 'name="robots"' not in html
    assert f'href="{DATA}stats.json"' in html
    assert "blogspot.com" in html
    assert (
        '<span class="big">\u2013</span><span class="what">searchable</span><span class="why">'
        in html
    )  # no share
    for gone in ("Largest topics", "Languages", "Which day", "Where the feeds"):  # removed
        assert gone not in html
    assert "WordPress" in html and "<script>alert" not in html
    assert "&lt;ttl&gt;" in html and "42 KB" in html and " ms" not in html  # no times
    # one row per percentile: size, then items
    assert '<tr><td>99th</td><td class="num">1200 KB</td><td class="num">250</td></tr>' in html
    assert '<tr><td>Largest</td><td class="num">5000 KB</td><td class="num">9,999</td></tr>' in html
    assert "1200 KB" in html and "at most 5 MB" in html and "within 3 s to connect" in html
    assert "7 s in all" in html and "Of the 80 working feeds not from Common Crawl" in html
    assert 'style="width:12.5%"' in html  # 10 of the 80 not from Common Crawl redirected
    assert 'style="width:90.0%"' in html  # 900 of 1,000 checks succeeded


def test_page_survives_an_empty_database(output: Path) -> None:
    out = output
    empty = {k: None if "_p" in k else 0 for k in CHECKS}
    s = compute(
        db_stats(checks=empty, outcomes=[], generators=[], domains=[], inputs=[]),
        out,
        NOW,
        180,
    )
    write_stats(out, s, site_url=SITE, data_url=DATA)
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert "\u2013" in html


def test_export_links_the_stats_page(output: Path) -> None:
    out = output
    docs = out / "docs"
    assert 'href="stats/"' in (docs / "index.html").read_text()
    assert 'href="../../stats/"' in (docs / "topic" / "rust" / "index.html").read_text()
    assert "/stats/</loc>" in (docs / "sitemap.xml").read_text()


def test_tracked_urls_by_last_check(output: Path) -> None:
    row = {
        "checked_day": 10,
        "checked_week": 25,
        "checked_month": 30,
        "checked_older": 3,
        "never_checked": 2,  # 35 in all: the inputs of db_stats
    }
    s = compute(db_stats(last_checked=row), output, NOW, 180)
    assert [a["urls"] for a in s["last_checked"]] == [10, 15, 5, 3, 2]
    write_stats(output, s, site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    assert "1 to 7 days ago" in html and "What became" not in html
    assert "every URL is checked again about every day." in html  # 35 inputs, 130 checks a day
    assert [a["urls"] for a in compute(db_stats(), output, NOW, 180)["last_checked"]] == [0] * 5


def test_published_file_sizes(output: Path, tmp_path: Path) -> None:
    out = output
    search = out / "docs" / "search"
    (search / "words").mkdir(parents=True)
    (search / "ids").mkdir()
    for i, n in enumerate((100, 300, 2_000)):
        (search / "words" / f"{i}.json").write_bytes(b"a" * n)
    (search / "ids" / "0.json").write_bytes(b"[]")
    (search / "shards.json").write_bytes(b'[""]')
    posts = tmp_path / "posts"
    (posts / "ab").mkdir(parents=True)
    (posts / "ab" / "x.json").write_bytes(b"{}")
    s = compute(db_stats(), out, NOW, 180, posts)
    f = s["files"]
    assert f["search"] == {"files": 5, "bytes": 2_406}
    assert f["posts"] == {"files": 1, "bytes": 2}
    assert f["site"]["bytes"] >= 2_406 and f["output"]["bytes"] > f["site"]["bytes"]
    words = f["words"]
    assert (words["files"], words["min"], words["median"], words["max"]) == (3, 100, 300, 2_000)
    assert words["mean"] == 800 and 0 < words["max_gzip"] < 2_000
    assert f["shards"]["files"] == 1 and f["shards"]["max"] == 4
    write_stats(out, s, site_url=SITE, data_url=DATA)
    html = (out / "docs" / "stats" / "index.html").read_text()
    assert 'id="files"' in html and "2.0 KB" in html and "300 B" in html
    none = compute(db_stats(), out, NOW, 180)  # no posts checkout
    assert none["files"]["posts"] is None


def test_post_length_percentiles_from_the_posts_files(output: Path, tmp_path: Path) -> None:
    posts = tmp_path / "posts"
    lengths = {1: [100, 200, 300], 2: [400, None, 500], 3: [], 4: [9_999]}  # 4 is not listed
    for n, values in lengths.items():
        digest = url_hash(f"https://f{n}.example/feed")
        (posts / digest[:2]).mkdir(parents=True, exist_ok=True)
        doc = {"posts": [{"link": None} if v is None else {"_length": v} for v in values]}
        (posts / digest[:2] / f"{digest}.json").write_text(json.dumps(doc))
    s = compute(db_stats(), output, NOW, 180, posts)
    assert s["post_length"] == {
        "posts": 5, "p10": 100, "p25": 200, "p50": 300, "p75": 400, "p90": 500, "p99": 500,
        "max": 500,
    }  # fmt: skip
    write_stats(output, s, site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    assert 'id="post-length"' in html and '<td>Median</td><td class="num">300</td>' in html
    assert compute(db_stats(), output, NOW, 180)["post_length"] is None  # no posts checkout
    write_stats(output, compute(db_stats(), output, NOW, 180), site_url=SITE, data_url=DATA)
    assert "Not measured yet." in (output / "docs" / "stats" / "index.html").read_text()


def test_contents_link_every_heading(output: Path) -> None:
    write_stats(output, compute(db_stats(), output, NOW, 180), site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    headings = re.findall(r"<h2[^>]*>", html)
    ids = [re.search(r'id="([^"]+)"', h) for h in headings]
    assert all(ids), "a heading without an id"
    toc = html[html.index('<nav class="toc"') : html.index("</nav>", html.index('class="toc"'))]
    assert re.findall(r'href="#([^"]+)"', toc) == [m.group(1) for m in ids if m]


def test_check_outcomes_split_the_successes(output: Path) -> None:
    outcomes = [(None, 600, 80), ("not_modified", 300, 40), ("timeout", 100, 9)]
    s = compute(db_stats(outcomes=outcomes), output, NOW, 180)
    assert s["outcomes"] == [
        {"outcome": "ok", "checks": 600},
        {"outcome": "not_modified", "checks": 300},
        {"outcome": "timeout", "checks": 100},
    ]
    assert (s["checks_week"], s["checks_day"]) == (1_000, 129)
    write_stats(output, s, site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    assert '<h3 id="outcomes">Check outcomes</h3>' in html and "Why checks fail" not in html
    assert '<span class="label">OK (fetched)</span>' in html
    assert '<span class="label">OK (no updates)</span>' in html
    assert '<span class="label">timeout</span>' in html


def test_rate_limits_name_domains_over_3_checks(output: Path) -> None:
    rows = [
        ("alice.bearblog.dev", 3, 1),  # bearblog.dev: 5 checks in all
        ("bob.bearblog.dev", 2, 2),
        ("one.example", 4, 1),  # 4 checks of one feed: named
        ("three.example", 3, 3),  # 3: not named
        (None, 2, 2),
    ]
    s = compute(db_stats(rate_limited=rows), output, NOW, 180)
    r = s["rate_limited"]
    assert (r["checks"], r["feeds"], r["named_over"]) == (14, 9, 3)
    assert r["domains"] == [
        {"domain": "bearblog.dev", "checks": 5, "feeds": 3},
        {"domain": "one.example", "checks": 4, "feeds": 1},
    ]
    write_stats(output, s, site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    assert '<h3 id="rate-limits">Rate limits</h3>' in html
    assert '<span class="label">bearblog.dev (3 feeds)</span>' in html
    assert '<span class="label">one.example (1 feed)</span>' in html
    assert '<span class="label">Other domains</span>' in html and "three.example" not in html
    none = compute(db_stats(), output, NOW, 180)
    assert none["rate_limited"] == {"checks": 0, "feeds": 0, "named_over": 3, "domains": []}
    write_stats(output, none, site_url=SITE, data_url=DATA)
    html = (output / "docs" / "stats" / "index.html").read_text()
    assert "No check in the last 7 days was turned away" in html
