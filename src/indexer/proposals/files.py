"""Feeds found by `indexer proposals`, proposed for review in data/proposals/<timestamp>.yaml on
the `proposals` branch (checked out so that its data/proposals/ is this data/proposals/).

`indexer proposals` does not insert into the database. Each run writes its finds to a new file in
data/proposals/<year><month>/, so no file grows huge and two waiting branches never conflict;
the workflow pushes the file on its own branch from proposals, for review and a merge by hand.
The file is YAML: a comment header, then one document per feed, separated by `---`, with what a
reviewer needs:

    # Proposed 2026-11-12 from CC-MAIN-2021-49.
    # Set accept: true on each feed to keep. ...
    ---
    url: https://missfrugalmommy.com/feed/
    accept: false
    learn: true
    title: Miss Frugal Mommy
    site: https://missfrugalmommy.com/
    language: en
    last_post: 2026-11-12
    oldest_post: 2024-03-02
    item_count: 10
    future_dated: false
    about: Saving money with kids, one small habit at a time, every week
    posts_read: 30
    categories:
      budgeting: 12
      kids: 9
    authors:
      Jo Bloggs: 30
    topics:
      - budgeting
      - children
    penalties: 2
    found_in: https://data.commoncrawl.org/crawl-data/CC-MAIN-2021-49/.../...warc.wat.gz
    recent_posts:
      - link: https://missfrugalmommy.com/ten-ways/
        date: 2026-11-12
        title: Ten ways to save on groceries
        links:
          amazon.com: 3
          budgetbytes.com: 1
        sponsored: true
        topics:
          - budgeting
        description:
          - We spend too much on food. Here are ten things that we
          - changed...

`oldest_post` and `item_count` are the feed's oldest item date and how many items it holds
today: with last_post, how long and how often it has posted (10 items over 3 years, or 4 in
one day). Both are for people: the reviewing model is not shown them.
`future_dated` is true when some post is dated more than a day ahead (a "pinned" post dated
2099, a typo): that date is ignored, so last_post and the posts' dates are the real ones.
`authors` are who wrote the posts read (names only, never an email address; at most 5, most
posts first; left out when no post names one): one name suggests a person's blog, "admin" or
many names a press office or a content farm. A post's `links` are the other sites its HTML
links to (registrable domains, with counts, at most 5, most linked first; left out when there
are none) and `sponsored: true` marks a post with affiliate or sponsored links
(`check.post_links`; left out otherwise). A post's description is a list of lines of at most 60
characters, for reading on a phone.

`topics` are the labels the check pipeline would give the feed (from its English recent posts and
the kept clusters, `indexer.text.topics`), its posts' put together; each post's own are in its
`topics` (left out when it has none: no match, or not English), and `penalties` counts its
sentences that fall in a cluster marked `action: penalty` (promotional, SEO, press-release and
organisation-news text).
Both are recorded to be measured against reviewed proposals later: the reviewing model is not
shown them (`review.REVIEWER_FIELDS`) and the proposal score doesn't read them.

A reviewer sets `accept: true` on each feed they want (optionally `reason: <reason>` on a
rejected one, see training.py REJECT_REASONS; `learn: false` on a feed the proposal model
should not learn from, whatever the decision) and merges; the daily input job (which checks out
the proposals branch too) then loads the accepted URLs (the `proposals` source, format
`proposals`). Proposals left at `accept: false` still count as known, so a feed left out is not
proposed again. Reviewed files are also the proposal model's training data.

Titles, categories and links come from the feeds, so they are untrusted: each is flattened to
one line of printable text and written by yaml.safe_dump, which quotes whatever YAML would
otherwise read as something else, so no feed's text can add a key, a feed or `accept: true`.
The summary file (<dd-HHMMSS>.summary.md, written by the workflow) only says how many feeds were
proposed and the run's summary. Next to the .yaml file, a run also writes the feeds as OPML
(<dd-HHMMSS>.opml, escaped XML attributes; not read as a source), which the summary links to, for
trying them in a feed reader while reviewing.
"""

import textwrap
import unicodedata
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime
from email.utils import format_datetime
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

import yaml

from indexer.proposals.filters import Reason
from indexer.proposals.run import Proposal, ProposalsResult
from indexer.proposals.training import REJECT_REASONS
from indexer.sources import proposal_documents

_MAX_TITLE = 200
_MAX_SUBTITLE = 400
_MAX_POST_LINK = 600
_MAX_DESCRIPTION = 1000
_WIDTH = 60  # characters per line of a post's description, for phones


# The rules' rejection counters and how the run summary names them, in rule order.
REJECTIONS: tuple[tuple[Reason, str], ...] = (
    ("untitled", "without a title"),
    ("podcast", "podcasts"),
    ("keyword", "with an excluded keyword"),
    ("business", "businesses or organisations"),
    ("job_board", "job boards"),
    ("wiki", "wiki edits"),
    ("tracking", "with tracking links"),
    ("seo_footer", "with an SEO footer"),
    ("sample_post", "with WordPress's sample post"),
    ("repeated", "repeating a post"),
    ("seo_summary", "with SEO summaries"),
    ("title_echo", "echoing titles"),
    ("reposted", "reposting other outlets"),
    ("short_text", "with too little post text"),
    ("unwanted_url", "redirected to an unwanted URL"),
    ("low_score", "scored below the minimum"),
)


def known_urls(directory: Path) -> set[str]:
    """The URLs of every feed in the .yaml files under the folder, accepted or not."""
    return {
        str(feed["url"])
        for path in sorted(directory.rglob("*.yaml"))
        for feed in proposal_documents(path.read_bytes())
    }


def file_name(when: datetime) -> str:
    """A run's file under data/proposals/, from its UTC start time: 202611/21-041105.yaml."""
    return when.astimezone(UTC).strftime("%Y%m/%d-%H%M%S") + ".yaml"


def render_entries(proposals: Iterable[Proposal], crawl: str, today: date) -> str:
    """A run's file in data/proposals/: the header, then one YAML document per feed."""
    header = (
        f"# Proposed {today.isoformat()} from {crawl}.\n"
        "# Set accept: true on each feed to keep. A rejected feed may say why, with\n"
        f"# reason: one of {', '.join(REJECT_REASONS)}.\n"
        "# Set learn: false on a feed the proposal filter should not learn from.\n"
    )
    return header + "".join("---\n" + _dump(_entry(s)) for s in proposals)


def _entry(s: Proposal) -> dict[str, Any]:
    """One feed's document, keys in reading order; untrusted text flattened to one line."""
    entry: dict[str, Any] = {"url": s.url, "accept": False, "learn": True}
    if s.score is not None:
        entry["score"] = round(s.score, 3)
    entry["title"] = _one_line(s.title, _MAX_TITLE) or None
    if (site := _one_line(s.site_url, _MAX_POST_LINK)) and _is_http(site):
        entry["site"] = site
    entry["language"] = _one_line(s.language, 200) or None
    entry["last_post"] = s.last_item_date.date()
    if s.oldest_item_date is not None:
        entry["oldest_post"] = s.oldest_item_date.date()
    if s.item_count is not None:
        entry["item_count"] = s.item_count
    entry["future_dated"] = s.future_dated
    if subtitle := _one_line(s.subtitle, _MAX_SUBTITLE):
        entry["about"] = subtitle
    if wat := _wat(s):
        entry["wat"] = wat
    if s.posts_read:
        entry["posts_read"] = s.posts_read
        categories: dict[str, int] = {}
        for name, n in s.categories:
            key = _one_line(name, 50)
            categories[key] = categories.get(key, 0) + n  # two long names may cut alike
        entry["categories"] = categories
        authors: dict[str, int] = {}
        for name, n in s.authors:
            key = _one_line(name, 50)
            authors[key] = authors.get(key, 0) + n
        if authors:
            entry["authors"] = authors
    if s.topics is not None:
        entry["topics"] = [_one_line(t, 50) for t in s.topics]
    if s.penalties is not None:
        entry["penalties"] = s.penalties
    entry["found_in"] = s.wat_url
    posts = []
    for post in s.recent_posts:
        item: dict[str, Any] = {"link": _one_line(post.link, _MAX_POST_LINK)}
        if post.date:
            item["date"] = date.fromisoformat(post.date)  # written like last_post
        if title := _one_line(post.title, _MAX_TITLE):
            item["title"] = title
        if post.links:
            linked: dict[str, int] = {}
            for domain, n in post.links:
                key = _one_line(domain, 100)
                linked[key] = linked.get(key, 0) + n
            item["links"] = linked
        if post.sponsored:
            item["sponsored"] = True
        if post.topics:
            item["topics"] = [_one_line(t, 50) for t in post.topics]
        if description := _one_line(post.description, _MAX_DESCRIPTION):
            item["description"] = textwrap.wrap(
                description, _WIDTH, break_long_words=False, break_on_hyphens=False
            )
        posts.append(item)
    entry["recent_posts"] = posts
    return entry


def _wat(s: Proposal) -> dict[str, Any]:
    """What the advertising pages said in the crawl, for people only (the model reviewing the
    feed doesn't see it): `generator`, `og_type` and `theme` (the WordPress theme), each left
    out when unknown. (A feed whose pages link a phone number is never proposed.)"""
    wat: dict[str, Any] = {}
    for key, value in (("generator", s.generator), ("og_type", s.og_type), ("theme", s.theme)):
        if text := _one_line(value, _MAX_TITLE):
            wat[key] = text
    return wat


def _is_http(url: str) -> bool:
    return url.lower().startswith(("http://", "https://"))


class _Dumper(yaml.SafeDumper):
    """safe_dump's writer, with nested lists indented under their key and never an alias
    (&id001 / *id001) when two values happen to be the same object."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)

    def ignore_aliases(self, data: Any) -> bool:
        return True


def _dump(entry: dict[str, Any]) -> str:
    # Block style (one key or list item per line), keys in the order given, text as is (not
    # \u escapes), and no folding of long lines (a URL or title stays on one line).
    return yaml.dump(
        entry,
        Dumper=_Dumper,
        default_flow_style=False,
        sort_keys=False,
        allow_unicode=True,
        width=1_000_000,
    )


def log_line(s: Proposal) -> str:
    """One line for the run's log: the URL, the newest item's date and the title."""
    title = _one_line(s.title, _MAX_TITLE) or "(no title)"
    return f"  + {s.url}  {s.last_item_date.date().isoformat()}  {title}"


def acceptance(proposed: int, checked: int) -> str:
    """`proposed` as a share of `checked` (feed URLs checked or advertised), e.g. "0.87% (104 of
    11944)"."""
    share = f"{100 * proposed / checked:.2f}%" if checked else "n/a"
    return f"{share} ({proposed} of {checked})"


def render_report(
    proposed: int, crawl: str, steps: Sequence[str], rejected: Sequence[tuple[int, str]]
) -> str:
    """Markdown for the summary file: how many feeds were proposed, the run's steps and what each
    rule rejected (most first, zero counts left out), as bullet lists. The feeds themselves are
    reviewed in the proposal file (untrusted text stays out of the summary)."""
    lines = [f"**{proposed} feeds** from `{crawl}`, still active today.", "", "**Run**", ""]
    lines += [f"- {step}" for step in steps]
    lines += ["", "**Rejected by the rules**", ""]
    by_count = sorted(rejected, key=lambda r: -r[0])
    lines += [f"- {n} {label}" for n, label in by_count] or ["- none"]
    return "\n".join(lines) + "\n"


def render_opml(proposals: Iterable[Proposal], crawl: str, generated: datetime) -> str:
    """The proposed feeds as OPML (the .opml file next to the run's .yaml), in proposal order,
    for importing into a feed reader during review. Titles are flattened to one printable line
    (no control characters, which XML forbids) and every value is escaped."""
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<opml version="2.0">',
        "  <head>",
        f"    <title>{escape(f'Proposed feeds from {crawl}')}</title>",
        f"    <dateCreated>{format_datetime(generated)}</dateCreated>",
        "  </head>",
        "  <body>",
    ]
    for s in proposals:
        title = quoteattr(_one_line(s.title, _MAX_TITLE) or s.url)
        lines.append(
            f'    <outline type="rss" text={title} title={title} xmlUrl={quoteattr(s.url)}/>'
        )
    lines += ["  </body>", "</opml>"]
    return "\n".join(lines) + "\n"


def funnel(result: ProposalsResult, active_days: int) -> list[str]:
    """The run's steps, from the WAT files to the feeds that passed the rules, one line each,
    for the log and the summary file."""
    passed = len(result.rows)
    names = ", ".join(path.rsplit("/", 1)[-1] for path in result.scan.paths)
    to_check = result.candidates - result.phone - result.known - result.over_site_limit
    stopped = " (stopped: enough feeds)" if result.checked < to_check else ""
    return [
        f"{result.scan.size / 1e6:.0f} MB in {names}",
        f"{result.candidates} feed URLs ({result.phone} with a phone link,"
        f" {result.known} already known)",
        f"{result.checked} checked{stopped}",
        f"{result.working} working today",
        f"{result.active} with an item in the last {active_days} days",
        f"{result.english} in English",
        f"{passed} passed the rules: {acceptance(passed, result.checked)} of the checked",
    ]


def rejections(result: ProposalsResult) -> list[tuple[int, str]]:
    """How many feeds each rule rejected, with its name, in rule order; rules that rejected none
    are left out."""
    return [(n, label) for key, label in REJECTIONS if (n := result.rejected[key])]


def write_files(path: Path, proposals: Sequence[Proposal], crawl: str, started: datetime) -> None:
    """The proposal file at `path` (for review) and the same feeds as OPML beside it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_entries(proposals, crawl, started.date()), "utf-8")
    path.with_suffix(".opml").write_text(render_opml(proposals, crawl, datetime.now(UTC)), "utf-8")


def _one_line(text: str | None, limit: int) -> str:
    """Untrusted text as one line of printable characters, at most `limit` long."""
    printable = "".join(
        c if unicodedata.category(c)[0] not in "CZ" or c == " " else " " for c in text or ""
    )
    flat = " ".join(printable.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"
