"""The statistics page (output/docs/stats/index.html) and its numbers (output/stats.json), written
by `indexer stats` after `indexer export`, from what already exists: aggregates over the database
(`DatabaseStats`, read by `Database.stats`), the export's previews and topics.txt, and the search
index (docs/search/, written by `indexer search-index` before this), and the sizes of the
published files (the output branch, the site in it, the search index and the posts branch's
checkout), and the length of the posts in that checkout. Nothing is fetched and no feed is named.

Two populations, each section saying which: the listed feeds (the previews: what the site
lists) and the working feeds (each URL's latest successful check in the last `success_days`
days, listed or not: what a feed reader meets). The output branch keeps no history, so every
number is a snapshot, except the inputs added per month (inputs are never deleted).

Generator names and hosting domains are the only text from feeds or their URLs on the page. The
Generators and By domain sections show only groups of at least MIN_GROUP feeds; Rate limits names
any domain rate-limited more than RATE_LIMITED_OVER times. The template escapes them like
everything else.
"""

import gzip
import json
import math
import re
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from publicsuffixlist import PublicSuffixList

from indexer.net.fetch import fetch_config
from indexer.posts import url_hash
from indexer.publish import site

MIN_GROUP = 20  # Generators, By domain: a group is shown only with at least this many feeds
RATE_LIMITED_OVER = 3  # Rate limits: a domain is named with more rate-limited checks than this
TOP_GROUPS = 15  # generators, hosting domains shown at most
HOSTING_SHARE = 0.005  # a hosting domain is shown only with at least this share of working feeds
# Common Crawl's inputs (data/sources.toml): stored under the URL they redirect to
CRAWL_LICENSE = "LicenseRef-CommonCrawl-ToU"
_FETCH = fetch_config()  # the limits every check runs with (check.yml changes only concurrency)
ACTIVE_DAYS = (7, 30, 90, 365)  # listed feeds with a post within each
NAME_CHARS = 40  # a generator's name, cut beyond this
DATABASE_LIMIT = 500_000_000  # bytes: Supabase's free tier (CLAUDE.md: a hard limit)
SITE_LIMIT = 300_000_000  # bytes: the published site, docs/ (CLAUDE.md)
FETCHED_LIMIT = 100_000  # bytes, compressed: a file the site's pages fetch (CLAUDE.md)

# Generators grouped under one name: the URL WordPress writes in RSS, the name in Atom...
_GENERATORS = {
    "wordpress": "WordPress",
    "wordpress.org": "WordPress",
    "wordpress.com": "WordPress.com",
    "blogger": "Blogger",
    "blogger.com": "Blogger",
    "hugo": "Hugo",
    "gohugo.io": "Hugo",
    "jekyll": "Jekyll",
    "jekyllrb.com": "Jekyll",
    "ghost": "Ghost",
    "ghost.org": "Ghost",
    "medium": "Medium",
    "medium.com": "Medium",
    "substack": "Substack",
    "substack.com": "Substack",
    "eleventy": "Eleventy",
    "11ty.dev": "Eleventy",
    "astro": "Astro",
    "astro.build": "Astro",
}
_GENERATOR_URL = re.compile(r"https?://(?:www\.)?([a-z0-9.-]+)", re.IGNORECASE)
# the name before a version, URL or separator: "Hugo -- gohugo.io", "Jekyll v4.3.2", "Ghost 5.8"
_GENERATOR_NAME = re.compile(r"[A-Za-z][A-Za-z.+!' ]*")


@dataclass(frozen=True, slots=True)
class DatabaseStats:
    """What `Database.stats` reads: aggregates only."""

    checks: Mapping[str, int | None]  # the one row of stats_checks.sql, by column
    # (error, "not_modified" or None for a parsed success; checks in 7 days, in 1 day)
    outcomes: Sequence[tuple[str | None, int, int]]
    generators: Sequence[tuple[str, int]]  # (generator as declared, working feeds)
    domains: Sequence[tuple[str, int]]  # (registrable domain, working feeds)
    inputs: Sequence[tuple[str, str, int]]  # (first seen YYYY-MM, inputs.source, inputs)
    # the oldest and newest of the listed feeds' latest successful checks; None with no feed
    indexed: tuple[datetime, datetime] | None = None
    database_bytes: int = 0  # the whole database: what Supabase's limit counts
    table_bytes: Sequence[tuple[str, int]] = ()  # (this project's table, bytes with indexes)
    last_checked: Mapping[str, int] | None = None  # the one row of stats_last_checked.sql
    # the rate-limited checks of the last 7 days: (registrable domain, checks, distinct feeds)
    rate_limited: Sequence[tuple[str | None, int, int]] = ()


def generator_name(raw: str) -> str | None:
    """The generator's name without its version: "WordPress 6.4" and
    "https://wordpress.org/?v=6.4" -> "WordPress"; None if there is no name."""
    text = " ".join(raw.split())
    if (url := _GENERATOR_URL.match(text)) is not None:
        key = url.group(1).lower().rstrip(".")
    elif (name := _GENERATOR_NAME.match(text)) is not None:
        key = re.sub(r"\s+v$", "", name.group().strip(" .")).casefold()
    else:
        return None
    return _GENERATORS.get(key, key[:NAME_CHARS]) or None


def hosting_domain(domain: str) -> str:
    """The ICANN registrable domain: alice.blogspot.com and bob.github.io (each its own
    parent_domain) count under blogspot.com and github.io."""
    found: str | None = _icann().privatesuffix(domain)
    return found or domain


@lru_cache(maxsize=1)
def _icann() -> PublicSuffixList:
    return PublicSuffixList(only_icann=True)


def compute(
    db: DatabaseStats,
    output: Path,
    generated: datetime,
    success_days: int,
    posts: Path | None = None,
) -> dict[str, Any]:
    """Every number on the page, as written to stats.json. `posts` is the posts branch's
    data/posts/ checkout, if there is one."""
    previews = _previews(output)
    published = (output / "topic" / "topics.txt").read_text(encoding="utf-8").split()
    checks = dict(db.checks)
    week = sum(n for _, n, _ in db.outcomes)
    today = generated.date()
    return {
        "generated": generated.isoformat(timespec="seconds"),
        "success_days": success_days,  # what counts as a working feed
        "min_group": MIN_GROUP,
        "hosting_share": HOSTING_SHARE,
        "limits": {  # what a check allows: a feed beyond them fails (too_large, timeout)
            "max_bytes": _FETCH.max_body_bytes,
            "deadline_s": _FETCH.deadline,
            "connect_s": _FETCH.connect_timeout,
        },
        "indexed": site.indexed_dates(db.indexed),
        "listed": len(previews),
        "topics": len(published),
        "with_topic": _with_topic(previews, set(published)),
        "searchable": _searchable(output),
        "tracked": sum(n for _, _, n in db.inputs),
        "checks_day": sum(n for _, _, n in db.outcomes),
        "checks_week": week,
        "active": _active(previews, today),
        "post_length": _post_length(previews, posts),
        "growth": _growth(db.inputs, today),
        "checks": checks,
        "last_checked": _last_checked(db.last_checked),
        "database": {
            "bytes": db.database_bytes,
            "limit_bytes": DATABASE_LIMIT,
            "tables": [{"table": name, "bytes": n} for name, n in db.table_bytes],
        },
        "files": _files(output, posts),
        "outcomes": [
            {"outcome": outcome or "ok", "checks": n}
            for outcome, n, _ in sorted(db.outcomes, key=lambda o: (-o[1], o[0] or ""))
        ],
        "rate_limited": _rate_limited(db.rate_limited),
        "generators": _groups(((generator_name(g), n) for g, n in db.generators), "name"),
        "hosting": _groups(
            ((hosting_domain(d), n) for d, n in db.domains),
            "domain",
            math.ceil(HOSTING_SHARE * (checks.get("working") or 0)),
        ),
    }


def write_stats(output: Path, stats: Mapping[str, Any], *, site_url: str, data_url: str) -> None:
    """Write docs/stats/index.html and stats.json into the export's `output`."""
    page = output / "docs" / "stats"
    page.mkdir(parents=True, exist_ok=True)
    html = site.render_stats_page(stats, site_url=site_url, data_url=data_url)
    (page / "index.html").write_text(html, encoding="utf-8")
    text = json.dumps(stats, indent=1, ensure_ascii=False) + "\n"
    (output / "stats.json").write_text(text, encoding="utf-8")


def _previews(output: Path) -> list[dict[str, Any]]:
    return [
        json.loads(p.read_text(encoding="utf-8"))
        for p in sorted((output / "previews").glob("*/*.json"))
    ]


def _last_checked(row: Mapping[str, int] | None) -> list[dict[str, Any]]:
    """The tracked feed URLs by how long ago they were last checked, whatever the outcome:
    within 1 day, 1-7 days, 7-30 days, longer, never."""
    row = row or {}
    day, week, month, older, never = (
        row.get(k) or 0
        for k in ("checked_day", "checked_week", "checked_month", "checked_older", "never_checked")
    )
    return [
        {"ago": "1 day", "urls": day},
        {"ago": "7 days", "urls": week - day},
        {"ago": "30 days", "urls": month - week},
        {"ago": "longer", "urls": older},
        {"ago": "never", "urls": never},
    ]


def _with_topic(previews: Sequence[Mapping[str, Any]], published: set[str]) -> int:
    """The listed feeds in at least one published topic (one with a folder in topic/)."""
    return sum(1 for p in previews if published.intersection(p["topics"]))


def _searchable(output: Path) -> int | None:
    """The feeds in the search index (one id each in ids/), or None if there is no index."""
    files = list((output / "docs" / "search" / "ids").glob("*.json"))
    if not files:
        return None
    return sum(len(json.loads(p.read_text(encoding="utf-8"))) for p in files)


def _post_length(
    previews: Sequence[Mapping[str, Any]], posts: Path | None
) -> dict[str, int] | None:
    """Percentiles of the text length (characters, in the feed, before any cut) of the listed
    feeds' recent posts: the posts files' `_length`, which posts checked before it was kept lack.
    None without a posts checkout or a post with one."""
    if posts is None:
        return None
    lengths = []
    for preview in previews:
        digest = url_hash(preview["url"])
        try:
            doc = json.loads((posts / digest[:2] / f"{digest}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for post in doc.get("posts") or []:
            n = post.get("_length") if isinstance(post, dict) else None
            if type(n) is int and n >= 0:
                lengths.append(n)
    if not lengths:
        return None
    lengths.sort()
    at = {f"p{p}": lengths[max(math.ceil(p / 100 * len(lengths)) - 1, 0)] for p in _PERCENTILES}
    return {"posts": len(lengths), **at, "max": lengths[-1]}


_PERCENTILES = (10, 25, 50, 75, 90, 99)


def _files(output: Path, posts: Path | None) -> dict[str, Any]:
    """The published files' sizes as written (before Git compresses them): the output branch,
    the site in it, the posts branch's files and the search index, file by file."""
    search = output / "docs" / "search"
    return {
        "output": _tree(output),
        "site": _tree(output / "docs"),
        "site_limit_bytes": SITE_LIMIT,
        "posts": _tree(posts) if posts is not None else None,
        "search": _tree(search),
        "fetched_limit_bytes": FETCHED_LIMIT,
        "words": _spread(sorted((search / "words").glob("*.json"))),
        "ids": _spread(sorted((search / "ids").glob("*.json"))),
        "shards": _spread([search / "shards.json"] if (search / "shards.json").is_file() else []),
    }


def _tree(root: Path) -> dict[str, int] | None:
    """The files under `root` and their bytes, or None if there is no such directory."""
    if not root.is_dir():
        return None
    sizes = [p.stat().st_size for p in root.rglob("*") if p.is_file()]
    return {"files": len(sizes), "bytes": sum(sizes)}


def _spread(paths: Sequence[Path]) -> dict[str, int] | None:
    """The sizes of these files (bytes), and the largest gzipped: about what a browser downloads."""
    if not paths:
        return None
    sizes = sorted(p.stat().st_size for p in paths)
    return {
        "files": len(sizes),
        "bytes": sum(sizes),
        "min": sizes[0],
        "median": round(statistics.median(sizes)),
        "mean": round(statistics.fmean(sizes)),
        "max": sizes[-1],
        "max_gzip": max(len(gzip.compress(p.read_bytes(), mtime=0)) for p in paths),
    }


def _active(previews: Sequence[Mapping[str, Any]], today: date) -> list[dict[str, int]]:
    days = [(today - date.fromisoformat(p["last"])).days for p in previews if p.get("last")]
    return [{"days": d, "feeds": sum(1 for x in days if x <= d)} for d in ACTIVE_DAYS]


def _growth(inputs: Sequence[tuple[str, str, int]], today: date) -> list[dict[str, Any]]:
    """Inputs added per month, from the first month with any to the current one."""
    added: Counter[str] = Counter()
    for first_seen, _, n in inputs:
        added[first_seen] += n
    if not added:
        return []
    year, month = map(int, min(added).split("-"))
    months: list[str] = []
    while (year, month) <= (today.year, today.month):
        months.append(f"{year:04d}-{month:02d}")
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)
    return [{"month": m, "inputs": added[m]} for m in months]


def _rate_limited(rows: Iterable[tuple[str | None, int, int]]) -> dict[str, Any]:
    """The rate-limited checks of the last 7 days, in all and by hosting domain: the TOP_GROUPS
    domains with more than RATE_LIMITED_OVER of these checks are named."""
    checks: defaultdict[str, int] = defaultdict(int)
    feeds: defaultdict[str, int] = defaultdict(int)
    total_checks = total_feeds = 0
    for domain, n, f in rows:
        total_checks, total_feeds = total_checks + n, total_feeds + f
        if domain:
            checks[hosting_domain(domain)] += n
            feeds[hosting_domain(domain)] += f
    named = sorted(
        (d for d in checks if checks[d] > RATE_LIMITED_OVER), key=lambda d: (-checks[d], d)
    )
    return {
        "checks": total_checks,
        "feeds": total_feeds,
        "named_over": RATE_LIMITED_OVER,
        "domains": [
            {"domain": d, "checks": checks[d], "feeds": feeds[d]} for d in named[:TOP_GROUPS]
        ],
    }


def _groups(
    pairs: Iterable[tuple[str | None, int]], key: str, least: int = 0
) -> list[dict[str, Any]]:
    """(name, feeds) pairs summed by name; the TOP_GROUPS largest of at least MIN_GROUP (and
    `least`) feeds."""
    totals: defaultdict[str, int] = defaultdict(int)
    for name, n in pairs:
        if name:
            totals[name] += n
    big = sorted(
        (t for t in totals.items() if t[1] >= max(MIN_GROUP, least)), key=lambda t: (-t[1], t[0])
    )
    return [{key: name, "feeds": n} for name, n in big[:TOP_GROUPS]]
