"""`indexer proposals`: feeds advertised in a ~5-year-old Common Crawl crawl that are still
active today, proposed for review.

    1. pick the crawl closest to `years_ago` and `wat_files` random WAT files   wat.py
    2. download each whole file and list the feeds its pages advertise,         wat.py,
       minus those the URL rules skip                                          feed_links.py
    3. drop the feeds whose advertising pages link a phone number (`tel:`), and
       the feeds we already know; at most 10 per site, the shortest first
    4. check them in random order, a batch at a time, keep those that pass      filters.py
       (and, given a minimum, score at least that) and, of those on one site, the shortest URL
    5. stop once `max_feeds` sites have one

The fetching and checking functions are passed in (the CLI gives the real ones, tests give fakes),
and so are the feeds we already know.
"""

import logging
import random
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from indexer.check.feed import RecentPost
from indexer.check.runner import CheckRow
from indexer.net.urls import KnownFeeds
from indexer.proposals.feed_links import WatScan, scan_wat
from indexer.proposals.filters import (
    Reason,
    Rules,
    rejection,
    served_url,
)
from indexer.proposals.wat import DATA_URL, Fetch, pick_wat_files

# Progress of a run: `indexer proposals` shows it (INFO) on stderr.
log = logging.getLogger("indexer.proposals")

_CHECK_BATCH = 200  # feeds checked at a time, so a run can stop once it has enough
_MAX_CATEGORIES = 8  # categories shown per proposed feed
_MAX_AUTHORS = 5  # authors shown per proposed feed
_MAX_PER_SITE = 10  # feeds checked per site, shortest URLs first (the shortest that passes wins)

type _Check = Callable[[Sequence[str]], Awaitable[Iterable[CheckRow]]]
# The model's score of each proposal (0 to 1), given the crawl they come from.
type _Score = Callable[[Sequence[Proposal], str], list[float]]


@dataclass(frozen=True, slots=True)
class Proposal:
    """A feed proposed for review: the URL to add, and what a reviewer needs to judge it."""

    url: str  # as served today (https, after redirects)
    wat_url: str  # the WAT file it was advertised in
    title: str | None
    language: str | None  # detected on the items: "en, fr"
    last_item_date: datetime
    subtitle: str | None = None
    recent_posts: tuple[RecentPost, ...] = ()  # newest first (untrusted text)
    categories: tuple[tuple[str, int], ...] = ()  # the authors' categories: (name, posts), top
    posts_read: int = 0  # posts whose categories were counted
    score: float | None = None  # probability of being accepted (training.py's model)
    site_url: str | None = None  # the website the feed names (untrusted, never fetched)
    authors: tuple[tuple[str, int], ...] = ()  # the posts' authors: (name, posts), top
    future_dated: bool = False  # some post dated in the future (that date ignored)
    item_count: int | None = None  # items in the feed today
    oldest_item_date: datetime | None = None  # its oldest item date (none in the future)
    # What the pages advertising it said in the crawl (feed_links.Advertisers; untrusted):
    generator: str | None = None  # their `<meta name="generator">`
    og_type: str | None = None  # their `<meta property="og:type">`
    theme: str | None = None  # the WordPress theme they load
    # From the English recent posts and the kept clusters (`with_topics`), for people only: to
    # measure later against reviewed proposals; the reviewing model and the score don't see them.
    topics: tuple[str, ...] | None = None  # as the check pipeline assigns them; None: not run
    penalties: int | None = None  # sentences in clusters marked `action: penalty`


@dataclass(slots=True)
class ProposalsResult:
    crawl: str
    scan: WatScan  # the WAT files that were read
    candidates: int = 0  # distinct feed URLs
    phone: int = 0  # advertised by pages linking a phone number (a business): skipped
    known: int = 0  # already proposed or in inputs (before or after redirects): skipped
    over_site_limit: int = 0  # new, but beyond a site's _MAX_PER_SITE shortest: not checked
    checked: int = 0  # fewer than candidates when the run stopped early
    rejected: Counter[Reason] = field(default_factory=Counter)  # checked, failed a rule
    rows: list[Proposal] = field(default_factory=list)  # passed every rule: the proposals

    # The funnel, for the summary: each count is the previous one minus a rejection reason.
    @property
    def working(self) -> int:
        return self.checked - self.rejected["failed"]

    @property
    def active(self) -> int:
        return self.working - self.rejected["inactive"]

    @property
    def english(self) -> int:
        return self.active - self.rejected["not_english"]


async def propose(
    fetch: Fetch,
    check: _Check,
    *,
    years_ago: int,
    wat_files: int = 1,
    active_days: int,
    max_feeds: int | None = None,
    known: KnownFeeds | None = None,
    exclude: frozenset[str] = frozenset(),
    keywords: frozenset[str] = frozenset(),
    rng: random.Random | None = None,
    now: datetime | None = None,
    score: _Score | None = None,
    min_score: float | None = None,
) -> ProposalsResult:
    """Runs steps 1-5 above. `fetch` downloads Common Crawl's files; `known` (if
    given) holds the feeds we already have, dropped under any of their URLs; `exclude` holds
    excluded domains, `keywords` excluded title words. Given `score` and `min_score`, a feed
    scoring below the minimum is dropped like one failing a rule, so the run goes on until
    `max_feeds` pass it too. At most `max_feeds` proposals are returned (all of them if None)."""
    rng = rng or random.Random()
    now = now or datetime.now(UTC)
    known = known or KnownFeeds()
    rules = Rules(now, active_days, exclude, keywords)

    # 1-2. The WAT files and the feeds they advertise, one file in memory at a time.
    target = now - timedelta(days=round(365.25 * years_ago))  # no Feb 29 surprise
    crawl, paths = await pick_wat_files(fetch, target, rng, wat_files)
    log.info("crawl %s (ended closest to %s)", crawl, target.date())
    scan = WatScan()
    for path in paths:
        log.info("downloading %s", DATA_URL + path)
        size = scan.size
        scan_wat(await fetch(DATA_URL + path), path, exclude, into=scan)
        log.info(
            "%.1f MB: %d pages so far, %d advertise a feed",
            (scan.size - size) / 1e6,
            scan.pages,
            scan.pages_with_feed,
        )
    result = ProposalsResult(crawl, scan)

    # 3. The URLs worth checking.
    to_check = _candidates(scan, result, known, rng)
    log.info(
        "%d candidates (%d with a phone link, %d already known, %d beyond %d per site),"
        " %d to check",
        result.candidates,
        result.phone,
        result.known,
        result.over_site_limit,
        _MAX_PER_SITE,
        len(to_check),
    )

    # 4-5. Check a batch at a time until enough pass.
    by_site: dict[str, Proposal] = {}
    for start in range(0, len(to_check), _CHECK_BATCH):
        batch = to_check[start : start + _CHECK_BATCH]
        result.checked += len(batch)
        new = [s for row in await check(batch) if (s := _judge(row, rules, result))]
        new = _unknown(new, known, result)
        if score is not None and min_score is not None and new:
            scored = [replace(p, score=v) for p, v in zip(new, score(new, crawl), strict=True)]
            new = [p for p in scored if p.score is not None and p.score >= min_score]
            result.rejected["low_score"] += len(scored) - len(new)
        for proposal in new:
            site = _site(proposal.url)
            best = by_site.get(site)
            if best is None or (len(proposal.url), proposal.url) < (len(best.url), best.url):
                by_site[site] = proposal
        log.info("checked %d of %d: %d sites pass", result.checked, len(to_check), len(by_site))
        if max_feeds is not None and len(by_site) >= max_feeds:
            break
    result.rows = list(by_site.values())[:max_feeds]
    return result


def _candidates(
    scan: WatScan, result: ProposalsResult, known: KnownFeeds, rng: random.Random
) -> list[str]:
    """Every page's feed links, each once, minus those whose advertising pages link a phone
    number and the feeds we already know, at most _MAX_PER_SITE per site, in random order (so
    stopping early keeps a random subset)."""
    urls = {url for links in scan.page_feeds for url in links}  # a site's pages repeat its feed
    result.candidates = len(urls)
    # A clickable phone number marks a business, clinic, council or club: none of the 32 such
    # feeds that reached review by 2026-12-02 was accepted (agreed 2026-12-02).
    phone = {url for url in urls if (a := scan.advertisers.get(url)) and a.tel}
    result.phone = len(phone)
    urls -= phone
    already = {url for url in urls if known.find(url)}
    result.known += len(already)
    new = _shortest_per_site(urls - already, _MAX_PER_SITE)
    result.over_site_limit = len(urls) - len(already) - len(new)
    order = sorted(new)  # sorted first, so a seeded rng gives the same order every time
    rng.shuffle(order)
    return order


def _shortest_per_site(urls: Iterable[str], limit: int) -> list[str]:
    """The `limit` shortest URLs of each site (ties by name)."""
    by_site: dict[str, list[str]] = defaultdict(list)
    for url in urls:
        by_site[_site(url)].append(url)
    return [
        url
        for site_urls in by_site.values()
        for url in sorted(site_urls, key=lambda url: (len(url), url))[:limit]
    ]


def _judge(row: CheckRow, rules: Rules, result: ProposalsResult) -> Proposal | None:
    """The proposal for a checked feed that passes every rule; else None, its reason counted."""
    if reason := rejection(row, rules):
        result.rejected[reason] += 1
        return None
    url = served_url(row, rules.exclude)
    assert url is not None and row.last_item_date is not None  # rejection() made sure
    advertisers = result.scan.advertisers.get(row.url)
    return Proposal(
        url,
        DATA_URL + result.scan.found_in[row.url],
        row.title,
        row.language,
        row.last_item_date,
        row.subtitle,
        row.recent_posts,
        _top_categories(row.item_tags),
        len(row.item_tags),
        site_url=row.site_url,
        authors=_top_authors(row.item_authors),
        future_dated=row.future_dated,
        item_count=row.item_count,
        oldest_item_date=row.oldest_item_date,
        generator=advertisers.generator if advertisers else None,
        og_type=advertisers.og_type if advertisers else None,
        theme=advertisers.theme if advertisers else None,
    )


def with_topics(
    proposals: Iterable[Proposal],
    assess: Callable[[Sequence[RecentPost]], tuple[list[list[str]], int]],
) -> list[Proposal]:
    """The proposals with each recent post's topics, the feed's (its posts' put together, in
    order, each once) and its penalties, as `assess` finds them (the CLI's: the English posts,
    through `TopicModel.assess`; one list per post). Run on the proposals only, never on every
    checked feed: MiniLM is slow."""
    out = []
    for p in proposals:
        per_post, penalties = assess(p.recent_posts)
        posts = tuple(
            post._replace(topics=tuple(ts))
            for post, ts in zip(p.recent_posts, per_post, strict=True)
        )
        topics = tuple(dict.fromkeys(t for ts in per_post for t in ts))
        out.append(replace(p, recent_posts=posts, topics=topics, penalties=penalties))
    return out


def _top_categories(item_tags: Sequence[Sequence[str]]) -> tuple[tuple[str, int], ...]:
    """The categories the authors gave the feed's first posts, most used first (ties by name):
    (name, number of posts), case ignored, at most _MAX_CATEGORIES. Untrusted text, shown to
    reviewers only."""
    counts = Counter(tag for tags in item_tags for tag in {t.strip().lower() for t in tags} if tag)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple(ranked[:_MAX_CATEGORIES])


def _top_authors(item_authors: Sequence[str | None]) -> tuple[tuple[str, int], ...]:
    """Who wrote the feed's first posts, most posts first (ties by name): (name as first written,
    number of posts), case ignored, at most _MAX_AUTHORS; posts without an author are left out.
    Untrusted text, shown to reviewers only."""
    counts: Counter[str] = Counter()
    names: dict[str, str] = {}
    for author in item_authors:
        if author and (key := author.casefold()):
            counts[key] += 1
            names.setdefault(key, author)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return tuple((names[key], n) for key, n in ranked[:_MAX_AUTHORS])


def _unknown(
    proposals: list[Proposal], known: KnownFeeds, result: ProposalsResult
) -> list[Proposal]:
    """Drops proposals whose served URL is a feed we already have (a redirect can lead to one)."""
    new = [s for s in proposals if known.find(s.url) is None]
    result.known += len(proposals) - len(new)
    return new


def _site(url: str) -> str:
    """The host without www., so users of shared hosts (x.blog.fc2.com, y.free.fr) stay apart."""
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")
