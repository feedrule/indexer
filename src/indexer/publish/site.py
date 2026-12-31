"""The published website: static HTML pages in output/docs/, served by GitHub Pages from the output
branch's /docs folder. An index of the topics, one page per topic (its most recently active
feeds), one preview page (preview/?sha=<SHA-256 of a feed URL>: a script fetches that feed's
preview and posts files and shows them), one newsletter page (newsletter/?sha=...: who runs the
email digest, before feedrule.com's form), one report page (report/?sha=...: how to report a
feed or ask for its removal, by email or a GitHub issue), one review page
(review/?p=<yyyymmdd-HHMMSS>: with a GitHub token typed in the page, a script lists the open
proposal branches of the private repository, loads a proposal file and lets the operator decide
feed by feed, then downloads the edited file), a 3D map of the topics (topics.html), a stylesheet,
feedrule.com's icon, a sitemap and .nojekyll. The data files (links.txt, OPML, previews) stay
outside docs/ and are linked on raw.githubusercontent.com, so they don't count toward the Pages
size limit.

The pages are Jinja templates (publish/templates/) with autoescaping on, so every value from
a feed is escaped unless marked safe (nothing is). Escaping does not make a URL safe, so a link
is only written for an http(s) URL (`safe_href`: a feed's site URL could be `javascript:`).
Links repeated for every feed (the feed, its site, the email digest) are rel="nofollow". The
preview, newsletter and report pages' scripts take only a 64-hex parameter, build the page with
textContent (never HTML) and link only http(s) URLs. The review page does the same with the
proposal file it loads (parsed with the vendored js-yaml, JS_YAML), and edits only the file's
accept, learn and reason lines, as `proposals.review` does.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import urllib.request
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from importlib.resources import files
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import urlsplit

from jinja2 import Environment, PackageLoader, StrictUndefined, select_autoescape

from indexer.net.fetch import USER_AGENT
from indexer.net.robots import TOKEN

if TYPE_CHECKING:
    from indexer.publish.export import ListedFeed, Topic


PAGE_ROWS = 20  # feeds in a topic page's HTML (its links.txt's first); "Show more" adds as many
# The row "Show more" copies per feed it adds: every part present, set or removed by the script.
TEMPLATE_ROW = {
    "label": "", "subtitle": "-", "feed": "", "site": "", "host": "", "newsletter": "",
    "report": "", "preview": "", "topics": [("-", None)], "date": "-", "source": "",
}  # fmt: skip
UNKNOWN_SOURCE = "Unknown"  # the source selector's name for a feed not in SOURCES (or inputs)
SUBTITLE_CHARS = 200  # a feed's subtitle on its row, cut beyond this
FILTER_MATCHES = 100  # topics the filter box shows at most
SEARCH_CARDS = 5  # matching feeds the search box shows at first, and adds per "Show more"
FEEDRULE = "https://feedrule.com/"
FEEDRULE_FORM = "https://feedrule.com/?feed="  # the email-digest form, prefilled with a feed
SUPPORT_EMAIL = "support@feedrule.com"  # where the report page sends reports and removal requests
REPO = "https://github.com/feedrule/indexer"
# The repository's stargazers_count: read once per build (anonymously: 60 calls an hour per IP) and
# shown beside the header's GitHub link, so no visitor's browser calls GitHub for it.
REPO_API = "https://api.github.com/repos/feedrule/indexer"
FILES = files("indexer.publish")  # the templates, stylesheet and icon sit next to this module
ICON = "feedrule.svg"
# Link previews (og:image): a 1200x630 image in the dark theme, made by hand: a framed screenshot
# of the top of the home page, with a 40px margin that X's 2:1 crop does not reach.
OG_IMAGE = "og.png"
# The topic map's own: sites crop it to a square or less, so all that matters is in the middle.
MAP_OG_IMAGE = "og-topics.png"
# Google Search Console's ownership proof for the site: it must stay at docs/<name>.
GOOGLE_VERIFICATION = "googleb49cf20fcade157e.html"
# js-yaml 4.1.0 (MIT), dist/js-yaml.min.js of the npm package, whose sha512 integrity was checked:
# the review page parses proposal files with it. Pinned: replace the file to update it.
JS_YAML = "js-yaml.min.js"
# The proposals' private repository: the review page reads its branches and files through the API
# (+ git/matching-refs/..., contents/<path>?ref=<branch>) with a token the reviewer types, and
# links its edit and upload pages.
PROPOSALS_REPO = "https://github.com/feedrule/proposals"
PROPOSALS_API = "https://api.github.com/repos/feedrule/proposals/"
# The review page's Content-Security-Policy: it connects only to GitHub's API (where the token
# goes), loads only its own files, and runs only its own scripts (the inline one by its hash).
REVIEW_CSP = (
    "default-src 'none'; script-src 'self' {hashes}; style-src 'self'; img-src 'self'; "
    "connect-src https://api.github.com; base-uri 'none'; form-action 'none'"
)
_CSP_SLOT = "@@CSP@@"
_INLINE_SCRIPT = re.compile(r"<script>(.*?)</script>", re.DOTALL)
# The listed feeds that came from accepted proposals, one URL per line, at the top of the output
# (export writes it): the public face of the private proposals repository.
PROPOSALS_LIST = "feedrule-indexer.txt"
DATA = "https://raw.githubusercontent.com/feedrule/indexer/output/"  # the output branch, raw
STYLE = "style.css"
# Pages link the stylesheet as style.css?v=<hash of its content>: GitHub Pages lets browsers
# cache it for 10 minutes, and a new URL makes them load a changed stylesheet right away.
STYLE_VERSION = hashlib.sha256(FILES.joinpath(STYLE).read_bytes()).hexdigest()[:12]
# The topics in the sitemap, one slug per line, hand-picked: those whose
# page matches its name well, niche ones above all; at most PICKED_MAX.
PICKED_TOPICS = "picked-topics.txt"
PICKED_MAX = 100
PICKED_SHOWN = 24  # the home page shows the first ones, in the file's order
# Topic pages with fewer feeds are published (and linked) but marked noindex and left out of the
# sitemap: near-empty pages would count as thin content against the whole site. A page loses the
# mark on its own once its topic grows.
MIN_INDEXED_FEEDS = 3
STATS_PAGE = "stats/"  # docs/stats/index.html, written by `indexer stats` after the export
API_PAGE = "api/"  # docs/api/index.html: a tutorial on using the data files and the search index
MAP_PAGE = "topics"  # docs/topics.html: GitHub Pages serves it without .html too


_env = Environment(
    loader=PackageLoader("indexer.publish", "templates"),
    autoescape=select_autoescape(["html", "xml"]),
    undefined=StrictUndefined,  # a typo in a template fails the export instead of rendering ""
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
)
_env.filters["num"] = lambda n: f"{n:,}"
MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def short_date(iso: str) -> str:
    """'2026-11-02' -> '02-NOV-2026': no locale, so every build writes the same text."""
    year, month, day = (int(p) for p in iso.split("-"))
    return f"{day:02d}-{MONTHS[month - 1]}-{year}"


_env.filters["short_date"] = short_date
_env.policies["json.dumps_kwargs"] = {"separators": (",", ":")}  # compact topic list
_env.globals.update(
    icon=ICON,
    og_image=OG_IMAGE,
    og_image_alt="The home page of Search RSS feeds: a search box and the most popular topics.",
    style=f"{STYLE}?v={STYLE_VERSION}",
    feedrule=FEEDRULE,
    repo=REPO,
    stats_page=STATS_PAGE,
    api_page=API_PAGE,
    map_page=MAP_PAGE,
    scheme="light dark",
    noindex=False,
    stars=None,  # the header's star count: none shown until set_stars
)


def fetch_stars(timeout: float = 10) -> int | None:
    """The repository's star count, or None (no count shown) when GitHub can't be reached or
    answers anything else: a build never fails for it."""
    request = urllib.request.Request(
        REPO_API, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            count = json.load(response).get("stargazers_count")
    except (OSError, ValueError, AttributeError):
        return None
    return count if type(count) is int and count >= 0 else None


def stars() -> int | None:
    """The header's star count: `STARS` when the workflow set it (looked up with its token, so
    no anonymous rate limit), otherwise an anonymous `fetch_stars`. A missing count is logged."""
    given = os.environ.get("STARS", "").strip()
    count = (
        (int(given) if given.isascii() and given.isdigit() else None) if given else fetch_stars()
    )
    if count is None:
        print("No star count: the header shows none", file=sys.stderr)
    return count


def set_stars(count: int | None) -> None:
    """Show `count` beside the header's GitHub link on every page rendered after this."""
    _env.globals["stars"] = count


class Source(NamedTuple):
    name: str
    url: str
    license: str
    license_url: str  # or ""
    feeds: str  # what it has
    how: str  # a "how" link, or ""
    path: str = ""  # what its inputs.source URLs hold (source_of), if not the name


def source_of(url: str | None) -> Source | None:
    """The entry of SOURCES an inputs.source URL belongs to: the first whose path (else name,
    without a trailing slash) is in the URL's path. That matches a list's raw file URLs
    (raw.githubusercontent.com/kagisearch/smallweb/...) and this repository's files under any
    branch or old name (.../data/survivors.txt). Feeds loaded from data/survivors/ (the proposals
    before they moved to the proposals branch) keep that source: they belong to data/proposals/.
    None if no entry matches."""
    path = urlsplit(url).path if url else ""
    for old, new in _OLD_NAMES.items():
        path = path.replace(old, new)
    return next((s for s in SOURCES if (s.path or s.name).rstrip("/") in path), None)


_OLD_NAMES = {"data/survivors": "data/proposals"}  # an inputs.source path -> its entry's


class SourceCount(NamedTuple):
    """A row of the index's sources table: the source (None: Unknown), its inputs and how many
    of them are listed."""

    source: Source | None
    tracked: int
    listed: int


def source_counts(feeds: Iterable[ListedFeed], tracked: Mapping[str, int]) -> list[SourceCount]:
    """Per entry of SOURCES, most listed feeds first (ties in SOURCES order), then Unknown (an
    inputs.source no entry matches, or a feed not in inputs) if it has any: its inputs
    (`tracked`: inputs per inputs.source) and the listed `feeds` from it."""
    inputs: dict[str | None, int] = {}
    for source, n in tracked.items():
        known = source_of(source)
        key = known.name if known else None
        inputs[key] = inputs.get(key, 0) + n
    listed: dict[str | None, int] = {}
    for feed in feeds:
        known = source_of(feed.source)
        key = known.name if known else None
        listed[key] = listed.get(key, 0) + 1
    rows = [SourceCount(s, inputs.get(s.name, 0), listed.get(s.name, 0)) for s in SOURCES]
    rows.sort(key=lambda row: -row.listed)  # stable: ties keep SOURCES order
    if inputs.get(None) or listed.get(None):
        rows.append(SourceCount(None, inputs.get(None, 0), listed.get(None, 0)))
    return rows


def safe_href(url: str | None) -> str | None:
    """An untrusted URL usable as a link (the template escapes it), or None unless it is
    http(s)."""
    if not url or urlsplit(url.strip()).scheme.lower() not in ("http", "https"):
        return None
    return url.strip()


def url_hash(url: str) -> str:
    """The SHA-256 (hex) of a feed URL in UTF-8: its preview's and posts file's name, and the
    preview page's parameter."""
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def other_topics(
    feed: ListedFeed, current: str, published: Mapping[str, str]
) -> list[tuple[str, str | None]]:
    """The feed's topics other than `current`, most similar first, each with its page's slug
    (None if the topic has no page). `published` maps a topic name to its page's slug."""
    return [(name, published.get(name)) for name in feed.topic_names() if name != current]


def subtitle_line(feed: ListedFeed, label: str) -> str:
    """The feed's subtitle on one line, cut at SUBTITLE_CHARS (with an ellipsis); empty when it
    has none or only repeats the title."""
    text = " ".join((feed.subtitle or "").split())
    if text.casefold() == label.casefold():
        return ""
    if len(text) > SUBTITLE_CHARS:
        text = text[: SUBTITLE_CHARS - 1].rstrip() + "…"
    return text


def render_topic_page(
    topic: Topic,
    generated: datetime,
    *,
    site_url: str,
    data_url: str,
    posts_url: str,
    opml_max: int,
    links_max: int,
    published: Mapping[str, str] | None = None,
    similar: Sequence[Topic] = (),
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """`published` maps the name of each topic with a page to its slug (a feed's other topics
    link to theirs); `similar` are the similar topics, shown with their feed counts. A row's
    "Recent posts" read its posts file from `posts_url`."""
    total = len(topic.feeds)
    rows = [_row(f, topic.name, published or {}) for f in topic.feeds[:PAGE_ROWS]]
    return _env.get_template("topic.html").render(
        title=f"{topic.name} blogs and RSS feeds ({total:,} active)",
        description=(
            f"{total:,} active blogs and RSS feeds on {topic.name}, those with the most recent"
            " posts about it first."
            " Download them as OPML, or get any of them by email."
        ),
        canonical=f"{site_url}topic/{topic.slug}/",
        site_url=site_url,
        root="../../",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        topic=topic.name,
        total=total,
        data=f"{data_url}topic/{topic.slug}/",
        opml_max=opml_max,
        links_max=links_max,
        rows=rows,
        similar=[(t.name, t.slug, len(t.feeds)) for t in similar],
        listed=min(total, links_max),  # the feeds of links.txt
        sources=[s.name for s in SOURCES],  # the same on every page (Unknown only under All)
        template_row=TEMPLATE_ROW,
        subtitle_chars=SUBTITLE_CHARS,
        unknown_source=UNKNOWN_SOURCE,
        posts_url=posts_url,
        noindex=not indexed(topic),
    )


def indexed(topic: Topic) -> bool:
    """Whether search engines should index the topic's page (and the sitemap list it)."""
    return len(topic.feeds) >= MIN_INDEXED_FEEDS


def indexed_dates(checks: tuple[datetime, datetime] | None) -> dict[str, str] | None:
    """The footer's "Checked between": the oldest and newest of the listed feeds' latest
    checks, whatever their outcome, as UTC dates (YYYY-MM-DD); None with no listed feed."""
    if checks is None:
        return None
    oldest, newest = (c.astimezone(UTC).date().isoformat() for c in checks)
    return {"oldest": oldest, "newest": newest}


def render_index(
    topics: Sequence[Topic],
    listed: int,
    generated: datetime,
    success_days: int,
    item_years: int,
    total: int,
    *,
    site_url: str,
    data_url: str,
    posts_url: str,
    sources: Sequence[SourceCount] = (),
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """`sources`: the sources table's rows (`source_counts`). The search box reads the matching
    feeds' previews from `data_url` and their posts files (for excerpts) from `posts_url`."""
    entries = [(t.name, t.slug, len(t.feeds)) for t in topics]
    by_slug = {entry[1]: entry for entry in entries}
    return _env.get_template("index.html").render(
        title="RSS feed directory and search: active feeds by topic",
        description=(
            f"Search and browse {total:,} working RSS and Atom feeds in {len(topics):,} topics,"
            " checked regularly."
            " Download them as OPML, or get any of them by email."
        ),
        canonical=site_url,
        site_url=site_url,
        root="",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        posts_url=posts_url,
        total=total,
        listed=listed,
        success_days=success_days,
        item_years=item_years,
        picked=[by_slug[s] for s in picked_topics()[:PICKED_SHOWN] if s in by_slug],
        topics=entries,  # all of them, for the filter box (tojson escapes </script>)
        filter_matches=FILTER_MATCHES,
        search_cards=SEARCH_CARDS,
        subtitle_chars=SUBTITLE_CHARS,
        sources=sources or [SourceCount(s, 0, 0) for s in SOURCES],
    )


def render_preview_page(
    generated: datetime,
    *,
    site_url: str,
    data_url: str,
    posts_url: str,
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """The one preview page (docs/preview/index.html): its script reads ?sha=<64 hex>, fetches
    the feed's preview from `data_url` and its posts file from `posts_url`, and shows them.
    noindex and not in the sitemap: what it shows is the feeds' own text."""
    return _env.get_template("preview.html").render(
        title="RSS feed preview",
        description="A feed's latest posts, topics and languages.",
        canonical=f"{site_url}preview/",
        site_url=site_url,
        root="../",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        posts_url=posts_url,
        noindex=True,
    )


def render_newsletter_page(
    generated: datetime,
    *,
    site_url: str,
    data_url: str,
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """The one newsletter page (docs/newsletter/index.html), between a feed's Newsletter link and
    feedrule.com's form: its script reads ?sha=<64 hex>, fetches the feed's preview from
    `data_url`, and says who runs the digest (not the blog) before linking to the form.
    noindex and not in the sitemap."""
    return _env.get_template("newsletter.html").render(
        title="Get a feed by email",
        description="An email digest of a feed's new posts, by Feedrule.",
        canonical=f"{site_url}newsletter/",
        site_url=site_url,
        root="../",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        feedrule_form=FEEDRULE_FORM,
        noindex=True,
    )


def render_report_page(
    generated: datetime,
    *,
    site_url: str,
    data_url: str,
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """The one report page (docs/report/index.html), behind each feed's Report link: its script
    reads ?sha=<64 hex>, fetches the feed's preview from `data_url`, and shows a section per
    reason of the report.yml form: the robots.txt lines that remove the feed (our TOKEN) for its
    owner, an email to SUPPORT_EMAIL or a GitHub issue for the rest, both prefilled.
    noindex and not in the sitemap."""
    return _env.get_template("report.html").render(
        title="Report a feed",
        description="Report a feed listed by Feedrule Indexer, or ask for its removal.",
        canonical=f"{site_url}report/",
        site_url=site_url,
        root="../",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        support_email=SUPPORT_EMAIL,
        issue_url=f"{REPO}/issues/new",
        robot=TOKEN,
        noindex=True,
    )


def render_review_page(
    generated: datetime,
    *,
    site_url: str,
    data_url: str,
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """The proposal review page (docs/review/index.html): with a GitHub token typed in the page,
    its script lists the open proposals-* branches of the private repository, loads one's file
    through the API (or a merged one from the proposals branch), shows one feed at a time to
    accept, reject (no reason: a reject drops any reason line) or mark unsure, and downloads the
    file with those decisions. Only the token is stored, in the browser, once it works. Its CSP
    allows connections to api.github.com only, and its inline script by hash. noindex and not in
    the sitemap."""
    html = _env.get_template("review.html").render(
        title="Review proposals",
        description="Review proposed feeds one at a time.",
        canonical=f"{site_url}review/",
        site_url=site_url,
        root="../",
        generated=generated,
        index_dates=index_dates,
        data_url=data_url,
        proposals_api=PROPOSALS_API,
        repo_url=PROPOSALS_REPO,
        js_yaml=JS_YAML,
        noindex=True,
        csp=_CSP_SLOT,
    )
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(m.group(1).encode()).digest()).decode() + "'"
        for m in _INLINE_SCRIPT.finditer(html)
    )
    return html.replace(_CSP_SLOT, REVIEW_CSP.format(hashes=hashes), 1)


def render_api_page(
    generated: datetime, *, site_url: str, index_dates: Mapping[str, str] | None = None
) -> str:
    """The API page (docs/api/index.html): a tutorial whose examples build on each other, with
    illustrative outputs."""
    return _env.get_template("api.html").render(
        title="API: build on the feeds",
        description="Use the feeds, topics, posts and search index from your own code: plain "
        "files on GitHub, no key and no server.",
        canonical=f"{site_url}{API_PAGE}",
        site_url=site_url,
        root="../",
        generated=generated,
        index_dates=index_dates,
    )


def map_data(
    topics: Iterable[Topic],
    similar: Mapping[str, Sequence[str]],
    positions: Mapping[str, tuple[float, float, float]],
) -> dict[str, list[Any]]:
    """What the map page needs: the topics with a position, as [name, slug, feeds, x, y, z]; the
    links between similar ones, as pairs of indexes; and the other topics, as [name, slug, feeds],
    which only its search box shows."""
    topics = list(topics)
    placed = [t for t in topics if t.name in positions]
    index = {t.name: i for i, t in enumerate(placed)}
    links: set[tuple[int, int]] = set()
    for name, i in index.items():
        others = [index[other] for other in similar.get(name, ()) if other in index]
        links.update((min(i, other), max(i, other)) for other in others)
    return {
        "topics": [[t.name, t.slug, len(t.feeds), *positions[t.name]] for t in placed],
        "links": [list(link) for link in sorted(links)],
        "others": [[t.name, t.slug, len(t.feeds)] for t in topics if t.name not in positions],
    }


def render_map_page(
    data: Mapping[str, list[Any]],
    generated: datetime,
    *,
    site_url: str,
    index_dates: Mapping[str, str] | None = None,
) -> str:
    """The topic map (docs/topics.html) of `map_data`, drawn on a canvas by its own script;
    #<topic name> opens it at a topic."""
    return _env.get_template("map.html").render(
        title="Topic map: blog topics in 3D",
        description="An interactive 3D map of the topics blogs write about: similar topics are "
        "close to each other, and each one leads to its active RSS feeds.",
        canonical=f"{site_url}{MAP_PAGE}",
        og_image=MAP_OG_IMAGE,
        og_image_alt="A cloud of topics joined by thin lines, with hiking and its similar topics"
        " lit up in orange. What blogs write about, in 3D.",
        site_url=site_url,
        root="",
        scheme="dark",
        generated=generated,
        index_dates=index_dates,
        map=data,
    )


# The stats page's names for the two successful outcomes; failures show their error identifier.
OUTCOME_LABELS = {"ok": "OK (fetched)", "not_modified": "OK (no updates)"}


def _rate_limited_rows(r: Mapping[str, Any]) -> list[tuple[str, int, None]]:
    """The named domains (with their rate-limited feeds), then the rest if any."""
    rows = [
        (f"{d['domain']} ({d['feeds']:,} feed{'' if d['feeds'] == 1 else 's'})", d["checks"], None)
        for d in r["domains"]
    ]
    other = r["checks"] - sum(d["checks"] for d in r["domains"])
    return rows + ([("Other domains", other, None)] if other else [])


def render_stats_page(stats: Mapping[str, Any], *, site_url: str, data_url: str) -> str:
    """The statistics page (docs/stats/index.html) from `indexer.publish.stats.compute`'s
    numbers: each list of numbers becomes rows of (label, value, link or None) for bars."""
    s, c = stats, stats["checks"]
    active = [
        ("Last year" if a["days"] == 365 else f"Last {a['days']} days", a["feeds"], None)
        for a in s["active"]
    ]
    growth = [(g["month"], g["inputs"], None) for g in s["growth"]]
    return _env.get_template("stats.html").render(
        title="RSS feed statistics",
        description=(
            f"{s['listed']:,} active RSS and Atom feeds in numbers: how often they post, where"
            " they come from, HTTP caching, generators, hosting and why feeds fail."
        ),
        canonical=f"{site_url}{STATS_PAGE}",
        site_url=site_url,
        root="../",
        generated=datetime.fromisoformat(s["generated"]),
        index_dates=s.get("indexed"),
        data_url=data_url,
        s=s,
        c=c,
        success_days=s["success_days"],
        min_group=s["min_group"],
        hosting_share=s["hosting_share"],
        active=active,
        growth=growth,
        growth_max=max((g[1] for g in growth), default=0),
        caching=[
            ("ETag", c["etag"], None),
            ("Last-Modified", c["last_modified"], None),
            ("Both", c["both_validators"], None),
            ("Neither", c["no_validator"], None),
            ("<ttl>", c["ttl"], None),
        ],
        redirects=[
            ("Redirected", c["redirected"], None),
            ("Permanently (301, 308)", c["permanent_redirects"], None),
            ("Temporarily (302, 303, 307)", c["temporary_redirects"], None),
        ],
        outcomes=[
            (OUTCOME_LABELS.get(o["outcome"], o["outcome"]), o["checks"], None)
            for o in s["outcomes"]
        ],
        rate_limited=_rate_limited_rows(s["rate_limited"]),
        generators=[(g["name"], g["feeds"], None) for g in s["generators"]],
        hosting=[(h["domain"], h["feeds"], None) for h in s["hosting"]],
        database=[(t["table"], t["bytes"], None) for t in s["database"]["tables"]]
        + [
            (
                "Everything else",
                s["database"]["bytes"] - sum(t["bytes"] for t in s["database"]["tables"]),
                None,
            )
        ],
        last_checked=[
            (
                {
                    "1 day": "In the last 24 hours",
                    "7 days": "1 to 7 days ago",
                    "30 days": "7 to 30 days ago",
                    "longer": "Longer ago",
                    "never": "Never",
                }[a["ago"]],
                a["urls"],
                None,
            )
            for a in s["last_checked"]
        ],
        metadata=[
            ("An icon or logo", c["image"], None),
            ("Rights or a license", c["rights"], None),
            ("A self link", c["self_link"], None),
            ("A new feed URL (moved)", c["new_feed_url"], None),
        ],
    )


def picked_topics() -> list[str]:
    """The hand-picked topic slugs in the sitemap, the home page's first (PICKED_TOPICS)."""
    text = FILES.joinpath(PICKED_TOPICS).read_text(encoding="utf-8")
    return [line.strip() for line in text.splitlines() if line.strip()]


def render_sitemap(topics: Iterable[Topic], generated: datetime, site_url: str) -> str:
    """The index, the stats page (written by `indexer stats` after the export: publish.yml fails
    before pushing if it does not), the API page, the map and the hand-picked topics (PICKED_TOPICS)
    that are published and indexed. Other topic pages are left to crawlers following links."""
    urls = [site_url, f"{site_url}{STATS_PAGE}", f"{site_url}{API_PAGE}", f"{site_url}{MAP_PAGE}"]
    by_slug = {t.slug: t for t in topics if indexed(t)}
    urls += [f"{site_url}topic/{s}/" for s in picked_topics() if s in by_slug]
    return _env.get_template("sitemap.xml").render(urls=urls, day=generated.date().isoformat())


# The source lists and their licenses, shown on the index. Update with data/sources.toml.
SOURCES = (
    Source("kagisearch/smallweb", "https://github.com/kagisearch/smallweb",
           "MIT", "https://github.com/kagisearch/smallweb/blob/main/LICENSE", "personal sites", ""),
    Source("outcoldman/hackernews-personal-blogs",
           "https://github.com/outcoldman/hackernews-personal-blogs",
           "MIT", "https://github.com/outcoldman/hackernews-personal-blogs/blob/master/LICENSE",
           "Hacker News users' blogs", ""),
    Source("simevidas/web-dev-feeds", "https://github.com/simevidas/web-dev-feeds",
           "MIT", "https://github.com/simevidas/web-dev-feeds/blob/master/LICENSE",
           "web development blogs", ""),
    Source("plenaryapp/awesome-rss-feeds", "https://github.com/plenaryapp/awesome-rss-feeds",
           "CC0-1.0", "https://github.com/plenaryapp/awesome-rss-feeds/blob/master/LICENSE",
           "by topic, and news sites by country", ""),
    Source("tuan3w/awesome-tech-rss", "https://github.com/tuan3w/awesome-tech-rss",
           "CC0-1.0", "https://github.com/tuan3w/awesome-tech-rss/blob/main/LICENSE",
           "startups, science, technology", ""),
    Source("matthiasjost/dotnet-creators-opml",
           "https://github.com/matthiasjost/dotnet-creators-opml",
           "MIT", "https://github.com/matthiasjost/dotnet-creators-opml/blob/main/LICENSE",
           ".NET blogs", ""),
    # The proposal files are in a private repository: the name links to the public list of the
    # accepted proposals that are listed (PROPOSALS_LIST, written by export), the rest to how
    # proposals work.
    # The list is this project's work (found in Common Crawl, reviewed by hand): CC BY 4.0, so
    # reuse credits it. Shown here only: sources.toml keeps the Common Crawl terms for ranking.
    Source("Feedrule Indexer", f"{REPO}/blob/output/{PROPOSALS_LIST}",
           "CC-BY-4.0", "https://creativecommons.org/licenses/by/4.0/",
           "old feeds found in Common Crawl, still active today, reviewed by hand",
           f"{REPO}/blob/develop/develop/03-proposals.md", "data/proposals/"),
    Source("Feedrule Submissions", f"{REPO}/blob/develop/data/submissions.txt",
           "MIT", f"{REPO}/blob/develop/LICENSE", "feeds submitted to the project", "",
           "data/submissions.txt"),
)  # fmt: skip
PROPOSALS_SOURCE = next(s for s in SOURCES if s.name == "Feedrule Indexer")


def _row(feed: ListedFeed, current: str, published: Mapping[str, str]) -> dict[str, object]:
    parts = urlsplit(feed.url)
    # the feed's website, or else the home page of the feed's own domain
    site = safe_href(feed.site_url) or safe_href(f"{parts.scheme}://{parts.netloc}/") or ""
    label = " ".join((feed.title or "").split()) or feed.url
    source = source_of(feed.source)
    return {
        "label": label,
        "subtitle": subtitle_line(feed, label),
        "feed": safe_href(feed.url) or "",
        "site": site,
        "host": urlsplit(site).hostname or "",
        "newsletter": f"newsletter/?sha={url_hash(feed.url)}",
        "report": f"report/?sha={url_hash(feed.url)}",
        "preview": f"preview/?sha={url_hash(feed.url)}",
        "topics": other_topics(feed, current, published),
        "date": feed.last_item_date.date().isoformat() if feed.last_item_date else "",
        "source": source.name if source else UNKNOWN_SOURCE,
    }
