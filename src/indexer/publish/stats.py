"""The statistics page (output/docs/stats/index.html) and its numbers (output/stats.json), written
by `indexer stats` after `indexer export`, from what already exists: aggregates over the database
(`DatabaseStats`, read by `Database.stats`), the export's previews and topics.txt, and the posts
branch's files. Nothing is fetched and no feed is named.

Two populations, each section saying which: the listed feeds (the previews: what the site
lists) and the working feeds (each URL's latest successful check in the last `success_days`
days, listed or not: what a feed reader meets). The output branch keeps no history, so every
number is a snapshot, except the inputs added per month (inputs are never deleted).

Generator names and hosting domains are the only text from feeds or their URLs on the page, and
only for groups of at least MIN_GROUP feeds, so no single feed can put words on it; the
template escapes them like everything else.
"""

import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from publicsuffixlist import PublicSuffixList

from indexer.net.fetch import FetchConfig
from indexer.publish import site
from indexer.publish.export import DAY, topic_slug

MIN_GROUP = 20  # a generator or hosting domain is shown only with at least this many feeds
TOP_GROUPS = 15  # generators, hosting domains shown at most
TOP_TOPICS = 20
TOP_LANGUAGES = 12
HOSTING_SHARE = 0.005  # a hosting domain is shown only with at least this share of working feeds
# Common Crawl's inputs (data/sources.toml): stored under the URL they redirect to
CRAWL_LICENSE = "LicenseRef-CommonCrawl-ToU"
_FETCH = FetchConfig()  # the limits every check runs with (check.yml changes only concurrency)
ACTIVE_DAYS = (7, 30, 90, 365)  # listed feeds with a post within each
NAME_CHARS = 40  # a generator's name, cut beyond this
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")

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
    outcomes: Sequence[tuple[str | None, int, int]]  # (error or None, checks in 7 days, in 1 day)
    generators: Sequence[tuple[str, int]]  # (generator as declared, working feeds)
    domains: Sequence[tuple[str, int]]  # (registrable domain, working feeds)
    inputs: Sequence[tuple[str, str, int]]  # (first seen YYYY-MM, inputs.source, inputs)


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
    posts_dir: Path | None,
    generated: datetime,
    success_days: int,
) -> dict[str, Any]:
    """Every number on the page, as written to stats.json."""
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
        "listed": len(previews),
        "topics": len(published),
        "tracked": sum(n for _, _, n in db.inputs),
        "checks_day": sum(n for _, _, n in db.outcomes),
        "checks_week": week,
        "active": _active(previews, today),
        "sources": _sources(previews, db.inputs),
        "growth": _growth(db.inputs, today),
        "top_topics": _top_topics(previews, published),
        "no_topic": sum(1 for p in previews if not p.get("topics")),
        "languages": _languages(previews),
        "weekdays": _weekdays(posts_dir, today),
        "checks": checks,
        "outcomes": [
            {"error": error or "ok", "checks": n}
            for error, n, _ in sorted(db.outcomes, key=lambda o: (-o[1], o[0] or ""))
        ],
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


def _active(previews: Sequence[Mapping[str, Any]], today: date) -> list[dict[str, int]]:
    days = [(today - date.fromisoformat(p["last"])).days for p in previews if p.get("last")]
    return [{"days": d, "feeds": sum(1 for x in days if x <= d)} for d in ACTIVE_DAYS]


def _sources(
    previews: Sequence[Mapping[str, Any]], inputs: Sequence[tuple[str, str, int]]
) -> list[dict[str, Any]]:
    """Per source of the site's table (then Unknown): inputs tracked and feeds listed."""
    tracked: Counter[str] = Counter()
    for _, source, n in inputs:
        known = site.source_of(source)
        tracked[known.name if known else site.UNKNOWN_SOURCE] += n
    listed = Counter((p.get("source") or {}).get("name") or site.UNKNOWN_SOURCE for p in previews)
    rows = [(s.name, s.license) for s in site.SOURCES] + [(site.UNKNOWN_SOURCE, "")]
    return [
        {"name": name, "license": license, "tracked": tracked[name], "listed": listed[name]}
        for name, license in rows
        if tracked[name] or listed[name]
    ]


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


def _top_topics(
    previews: Sequence[Mapping[str, Any]], published: Sequence[str]
) -> list[dict[str, Any]]:
    counts = Counter(t for p in previews for t in p.get("topics") or ())
    names = published[:TOP_TOPICS]  # topics.txt is most feeds first
    return [{"name": n, "slug": topic_slug(n), "feeds": counts[n]} for n in names]


def _languages(previews: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    counts = Counter(code for p in previews for code in p.get("languages") or ())
    top = sorted(counts.items(), key=lambda c: (-c[1], c[0]))[:TOP_LANGUAGES]
    return [{"code": code, "feeds": n} for code, n in top]


def _weekdays(posts_dir: Path | None, today: date) -> dict[str, Any]:
    """The weekday of every post dated in the last year in the posts branch's files."""
    counts = [0] * 7
    feeds = 0
    if posts_dir is not None:
        oldest = today - timedelta(days=365)
        for path in (posts_dir / "data" / "posts").glob("*/*.json"):
            feeds += 1
            for post in json.loads(path.read_text(encoding="utf-8")).get("posts") or ():
                day = post.get("date")
                if isinstance(day, str) and DAY.fullmatch(day):
                    when = date.fromisoformat(day)
                    if oldest <= when <= today:
                        counts[when.weekday()] += 1
    return {
        "feeds": feeds,
        "days": [{"day": d, "posts": n} for d, n in zip(WEEKDAYS, counts, strict=True)],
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
