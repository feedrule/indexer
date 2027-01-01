"""Publishing lists per topic and the website: selection, escaping of untrusted text, and the output
directory."""

import base64
import hashlib
import html
import io
import json
import re
import unicodedata
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pytest
import yaml
from defusedxml import ElementTree as SafeET

from indexer.net.fetch import TOKEN
from indexer.publish import site
from indexer.publish.export import (
    LINKS_MAX,
    MARKER,
    OPML_MAX,
    POSTS_URL,
    ExportError,
    ListedFeed,
    clean_output_dir,
    posts_path,
    preview_path,
    render_links,
    render_opml,
    render_posts,
    render_preview,
    top_topics,
    topic_scores,
    topic_slug,
    write_output,
)
from indexer.publish.similar import MIN_SHARED_POSTS
from indexer.publish.site import (
    MIN_INDEXED_FEEDS,
    PAGE_ROWS,
    SOURCES,
    STYLE_VERSION,
    SUBTITLE_CHARS,
    other_topics,
    render_topic_page,
    safe_href,
    source_counts,
)
from indexer.text.clusters import Known

SITE = "https://s.example/feeds/"
DATA = "https://d.example/out/"


NOW = datetime(2026, 11, 16, tzinfo=UTC)


ROOT = Path(__file__).resolve().parents[1]


def page(topic: object) -> str:
    return render_topic_page(
        topic,  # type: ignore[arg-type]
        NOW,
        site_url=SITE,
        data_url=DATA,
        posts_url="https://p.example/posts/",
        opml_max=OPML_MAX,
        links_max=LINKS_MAX,
    )


def rows(html: str) -> list[str]:
    return re.findall(r'<a class="digest" href="([^"]*)"', untemplated(html))


def feed_links(html: str) -> list[str]:
    return re.findall(r'<a class="rss" href="([^"]*)"', untemplated(html))


def untemplated(html: str) -> str:
    """The page without its row template (the empty row "Show more" fills in)."""
    return re.sub(r'<template id="row">.*?</template>', "", html, flags=re.S)


def chips(index: str) -> list[str]:
    """The topic names shown on the home page, in order."""
    return re.findall(r'<li><a href="topic/[^"]+/">([^<]+)<span', index)


def feed(n: int, topics: str | None = None, *, day: int = 1, title: str = "T") -> ListedFeed:
    return ListedFeed(
        url=f"https://f{n}.example/feed",
        title=title,
        site_url=f"https://f{n}.example/",
        last_item_date=datetime(2026, 10, day, tzinfo=UTC),
        language="en",
        topics=topics,
    )


def test_topic_names_most_similar_first() -> None:
    assert feed(1, "rust, c++, web-development").topic_names() == ["rust", "c++", "web-development"]
    assert feed(2).topic_names() == [] and feed(3, " , ").topic_names() == []
    assert topic_slug("c++") == "cplusplus" and topic_slug("c#") == "csharp"
    assert topic_slug("apple-tv+") == "apple-tvplus" and topic_slug("rust") == "rust"


@pytest.mark.parametrize(
    "bad", ["../etc", "a/b", "UPPER", "x" * 101, ".", "dot.ted", "a?b", "a%2f"]
)
def test_unsafe_topic_names_never_become_directories(bad: str) -> None:
    assert feed(1, bad).topic_names() == []


def test_top_topics_by_feed_count_then_name() -> None:
    feeds = [feed(1, "a, b, c"), feed(2, "a, b"), feed(3, "a, d"), feed(4, "d")]
    topics = top_topics(feeds, limit=3)
    assert [(t.name, len(t.feeds)) for t in topics] == [("a", 3), ("b", 2), ("d", 2)]


def test_feeds_in_a_topic_newest_first() -> None:
    feeds = [feed(1, "x", day=3), feed(2, "x", day=9), feed(3, "x", day=9)]
    (topic,) = top_topics(feeds, 1)
    assert [f.url for f in topic.feeds] == [
        "https://f2.example/feed",
        "https://f3.example/feed",
        "https://f1.example/feed",
    ]


def posted(days_ago: float, *topics: str) -> dict[str, object]:
    """A recent post from `days_ago` days before NOW, about `topics`."""
    return {
        "date": f"{datetime.fromtimestamp(NOW.timestamp() - days_ago * 86400, UTC):%Y-%m-%d}",
        "topics": list(topics),
    }


def test_topic_scores_halve_every_30_days() -> None:
    scores = topic_scores([posted(0, "x", "y"), posted(30, "x"), posted(60, "x", "x")], NOW)
    assert scores == pytest.approx({"x": 1 + 0.5 + 0.25, "y": 1.0})
    # any number of posts counts; a post without a valid date or topics adds nothing
    many = [posted(0, "x")] * 10
    assert topic_scores(many, NOW) == pytest.approx({"x": 10.0})
    bad = [
        {"date": None, "topics": ["x"]},
        {"date": "2026-13-45", "topics": ["x"]},
        {"date": "2026-11-16"},
        {"date": "2026-11-16", "topics": "x"},
    ]
    assert topic_scores(bad, NOW) == {}
    assert topic_scores([posted(-5, "x")], NOW) == {"x": 1.0}  # a future date counts as today


def test_feeds_in_a_topic_by_score_then_newest() -> None:
    # neither count nor recency wins on its own: two posts this week beat three a year ago and
    # one today; feeds with no post about the topic come last, newest post first
    old_burst = replace(feed(1, "x", day=9), recent_posts=[posted(d, "x") for d in (300, 320, 340)])
    fresh_two = replace(feed(2, "x", day=3), recent_posts=[posted(2, "x"), posted(5, "x")])
    one_today = replace(feed(3, "x", day=4), recent_posts=[posted(0, "x"), posted(1, "y")])
    other = replace(feed(4, "x", day=9), recent_posts=[posted(0, "y")])
    unknown = feed(5, "x", day=8)
    (topic,) = top_topics([unknown, other, one_today, old_burst, fresh_two], 1, now=NOW)
    assert [f.url[8:10] for f in topic.feeds] == ["f2", "f3", "f1", "f4", "f5"]
    # given posts (a posts branch's) take the place of the feed's own
    (topic,) = top_topics([other, unknown], 1, posts={unknown.url: [posted(0, "x")]}, now=NOW)
    assert [f.url[8:10] for f in topic.feeds] == ["f5", "f4"]


def test_only_http_links_are_written() -> None:
    # returned as is: the templates escape it
    assert safe_href(" https://a.example/x?a=1&b=2") == "https://a.example/x?a=1&b=2"
    for bad in ("javascript:alert(1)", " JavaScript:alert(1)", "data:text/html,x", "", None):
        assert safe_href(bad) is None


def test_topic_page_rows_are_escaped_and_capped() -> None:
    evil = '<script>alert(1)</script> & "x"'
    feeds = [feed(i, "x", title=evil) for i in range(PAGE_ROWS + 5)]
    feeds.append(
        ListedFeed("https://f0.example/feed", "ok", "javascript:alert(1)", None, "en", None, "x")
    )
    (topic,) = top_topics(feeds, 1)
    html = page(topic)
    assert len(rows(html)) == PAGE_ROWS
    assert "<script>" not in html.split("<table")[1].split("</table>")[0]
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &#34;x&#34;" in html  # autoescaped
    assert f"{PAGE_ROWS + 6} active feeds on <b>x</b>, those with the most recent posts" in html
    # past the page's rows, "Show more" reads the rest from links.txt and the previews
    assert '<button id="more"' in html
    assert f'const STEP = {PAGE_ROWS}, LINKS = "{DATA}topic/x/links.txt"' in html
    assert '<template id="row">' in html
    assert f'DATA = "{DATA}"' in html
    # a non-http site URL is never a link: the feed's home page replaces it
    (only,) = top_topics([feeds[-1]], 1)
    assert "javascript:" not in page(only)
    assert '<a class="title" href="https://f0.example/" rel="nofollow">ok</a>' in page(only)


def test_topic_rows_link_the_newsletter_page() -> None:
    (topic,) = top_topics([feed(1, "x")], 1)
    html = page(topic)
    digest = hashlib.sha256(b"https://f1.example/feed").hexdigest()
    assert rows(html) == [f"../../newsletter/?sha={digest}"]
    # the row starts with the title; no icon in the row: the digest is the Newsletter link
    assert '<td class="feed">\n<a class="title"' in html
    assert "corner" not in html.split("<tbody>")[1].split("</tbody>")[0]
    # the title and "Site" link to the website; "Feed" to the feed
    assert '<a class="title" href="https://f1.example/" rel="nofollow">T</a>' in html
    # one cell per feed: the domain under the title; the date; at the bottom, Site, Feed, Preview
    # and Newsletter on one line with Posts; links repeated for every feed are nofollow
    # the domain, then Report (the report page: removal requests and problems)
    assert (
        '>T</a>\n<span class="meta host"><span class="hostname">f1.example</span>'
        f' · <a class="report" href="../../report/?sha={digest}" rel="nofollow">Report</a></span>\n'
    ) in html
    assert (
        '<span class="meta links">'
        '<a class="site" href="https://f1.example/" rel="nofollow">Site</a>'
        ' · <a class="rss" href="https://f1.example/feed" rel="nofollow">Feed</a>'
        f' · <a class="preview" href="../../preview/?sha={digest}">Preview</a>'
        f' · <a class="digest" href="../../newsletter/?sha={digest}"'
        ' rel="nofollow" title="Email digest by Feedrule: get this feed\'s new posts by email">'
        "Newsletter</a> ·</span>\n"
        '<details class="fposts" name="posts">' in html
    )
    assert html.count("<td") == html.count('<td class="feed">') == 1
    assert 'Last indexed post: <time datetime="' in html
    assert 'href="https://feedrule.com/" rel' not in html
    assert "Click Newsletter" not in html  # no promotional tip box above the feeds


def test_topic_page_rows_open_their_posts_about_the_topic() -> None:
    (topic,) = top_topics([feed(i, "x") for i in range(PAGE_ROWS + 5)], 1)
    html = page(topic)
    details = '<details class="fposts" name="posts"><summary>Posts</summary></details>'
    # every row, "Show more"'s template included; one name: one open at a time
    assert html.count(details) == PAGE_ROWS + 1
    assert 'POSTS = "https://p.example/posts/";' in html
    assert "${POSTS}data/posts/${sha.slice(0, 2)}/${sha}.json" in html
    assert "post.topics.includes(TOPIC)" in html  # only the posts about the page's topic
    # preloaded once the pointer rests on a summary (or focus reaches it), fetched once per row
    assert '"pointerover"' in html and "setTimeout(() => load(details)" in html
    assert '"focusin"' in html and "if (!loads.has(details))" in html
    # the same renderer as the preview page: description_html rebuilt, never inserted
    assert "const Posts = (() => {" in html and "Posts.list(posts)" in html
    assert 'new DOMParser().parseFromString(source, "text/html")' in html
    for unsafe in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "setHTML"):
        assert unsafe not in html


def test_other_topics_most_similar_first() -> None:
    f = feed(1, "rare, cur, c++")
    published = {"c++": "cplusplus", "cur": "cur"}
    # the page's own topic left out; the stored order kept; linked (by slug) if published
    assert other_topics(f, "cur", published) == [("rare", None), ("c++", "cplusplus")]
    assert other_topics(feed(2, "cur"), "cur", {}) == []


def test_topic_pages_show_each_feeds_other_topics(tmp_path: Path) -> None:
    out = tmp_path / "out"
    feeds = [feed(1, "css, rare, c++"), feed(2, "css, c++"), feed(3, "c++")]
    write_output(out, feeds, top=2, generated=NOW, success_days=60, item_years=5)
    css = (out / "docs" / "topic" / "css" / "index.html").read_text()
    assert '<span class="ftopics"><span>rare</span><a href="../cplusplus/">c++</a></span>' in css
    cpp = (out / "docs" / "topic" / "cplusplus" / "index.html").read_text()
    assert "<h1>c++ <span" in cpp and (out / "topic" / "cplusplus" / "links.txt").exists()


def test_opml_is_well_formed_and_escaped() -> None:
    evil = feed(1, "x", title='A & B "quoted" <tag>')
    (topic,) = top_topics([evil, feed(2, "x", title="")], 1)
    root = SafeET.fromstring(render_opml(topic, NOW).encode())
    outlines = root.findall("./body/outline")
    assert [o.get("xmlUrl") for o in outlines] == [
        "https://f1.example/feed",
        "https://f2.example/feed",
    ]
    assert outlines[0].get("title") == 'A & B "quoted" <tag>'
    assert outlines[1].get("title") == "https://f2.example/feed"  # no title: the URL
    assert outlines[0].get("htmlUrl") == "https://f1.example/"


def test_clean_output_dir_refuses_unrelated_directory(tmp_path: Path) -> None:
    (tmp_path / "precious.txt").write_text("keep me")
    with pytest.raises(ExportError, match="refusing"):
        clean_output_dir(tmp_path)
    assert (tmp_path / "precious.txt").exists()


def test_clean_output_dir_refuses_a_file(tmp_path: Path) -> None:
    target = tmp_path / "out"
    target.write_text("x")
    with pytest.raises(ExportError, match="not a directory"):
        clean_output_dir(target)


def test_clean_output_dir_replaces_previous_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    clean_output_dir(out)
    (out / "topic" / "old").mkdir(parents=True)
    (out / "topic" / "old" / "links.txt").write_text("stale")
    clean_output_dir(out)
    assert sorted(p.name for p in out.iterdir()) == [MARKER]


def test_write_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    feeds = [feed(1, "css, web-dev"), feed(2, "css"), feed(3, "rust")]
    topics = write_output(
        out,
        feeds,
        top=2,
        generated=NOW,
        success_days=60,
        item_years=5,
        site_url=SITE,
        data_url=DATA,
    )
    assert [t.name for t in topics] == ["css", "rust"]
    css = out / "topic" / "css"
    assert sorted(p.name for p in css.iterdir()) == ["feeds.opml", "links.txt"]
    assert (css / "links.txt").read_text() == ("https://f1.example/feed\nhttps://f2.example/feed\n")
    assert not (out / "topic" / "web-dev").exists()  # not in the top 2
    assert not list(out.rglob("*.md"))  # no Markdown: the site is HTML
    docs = out / "docs"
    assert sorted(p.name for p in docs.iterdir()) == [
        ".nojekyll",
        "api",
        "feedrule.svg",
        "googleb49cf20fcade157e.html",
        "index.html",
        "js-yaml.min.js",
        "newsletter",
        "og-topics.png",
        "og.png",
        "preview",
        "report",
        "review",
        "sitemap.xml",
        "style.css",
        "topic",
        "topics.html",
    ]
    assert (docs / "feedrule.svg").read_bytes().startswith(b"<svg ")
    index = (docs / "index.html").read_text()
    assert '<a href="topic/css/">css<span class="n">2</span></a>' in index
    assert "Search 3 feeds by any word or topic" in index
    assert f'<link rel="canonical" href="{SITE}">' in index
    assert f'<meta property="og:image" content="{SITE}og.png">' in index
    assert (docs / "og.png").read_bytes().startswith(b"\x89PNG")
    topic_page = (docs / "topic" / "css" / "index.html").read_text()
    assert f'<a class="button" href="{DATA}topic/css/feeds.opml">' in topic_page
    assert f'href="{DATA}topic/css/links.txt"' in topic_page
    assert f'<link rel="stylesheet" href="../../style.css?v={STYLE_VERSION}">' in topic_page
    assert len(STYLE_VERSION) == 12
    assert '<meta name="robots" content="noindex">' in topic_page  # 2 feeds: too few
    assert "noindex" not in index
    assert f'<link rel="canonical" href="{SITE}topic/css/">' in topic_page
    sitemap = SafeET.fromstring((docs / "sitemap.xml").read_bytes())
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    # no topic has 3 feeds; the stats page is written later, by indexer stats
    assert [u.findtext(f"{ns}loc") for u in sitemap] == [
        SITE,
        f"{SITE}stats/",
        f"{SITE}api/",
        f"{SITE}topics",
    ]


def test_small_topics_are_published_but_not_indexed(tmp_path: Path) -> None:
    out = tmp_path / "out"
    feeds = [feed(i, "unpicked" if i <= MIN_INDEXED_FEEDS else "rust") for i in range(1, 6)]
    topics = write_output(
        out, feeds, top=None, generated=NOW, success_days=60, item_years=5, site_url=SITE
    )
    assert [t.name for t in topics] == ["unpicked", "rust"]  # no cap: every topic gets a page
    docs = out / "docs"
    unpicked = (docs / "topic" / "unpicked" / "index.html").read_text()
    rust = (docs / "topic" / "rust" / "index.html").read_text()
    assert "noindex" not in unpicked and '<meta name="robots" content="noindex">' in rust
    sitemap = (docs / "sitemap.xml").read_text()
    assert "topic/unpicked/" not in sitemap  # indexed, but not hand-picked for the sitemap
    assert "topic/rust/" not in sitemap  # hand-picked, but too few feeds
    index = (docs / "index.html").read_text()
    assert 'href="topic/rust/"' in index  # still linked and searchable


def test_top_topics_without_a_limit_keeps_all() -> None:
    feeds = [feed(1, "a, b"), feed(2, "c")]
    assert [t.name for t in top_topics(feeds)] == ["a", "b", "c"]
    assert [t.name for t in top_topics(feeds, 1)] == ["a"]


def test_header_links_the_repository(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(out, [feed(1, "css")], top=None, generated=NOW, success_days=60, item_years=5,
                 site_url=SITE, data_url=DATA)  # fmt: skip
    index = (out / "docs" / "index.html").read_text()
    topic_page = (out / "docs" / "topic" / "css" / "index.html").read_text()
    for page in (index, topic_page):
        nav = page.split('<nav class="nav"')[1].split("</nav>")[0]
        # outside the bar and the Menu, so narrow screens show it too, and only once
        before_bar = nav.split('<ul class="nav-bar">')[0]
        assert (
            '<a class="repo" href="https://github.com/feedrule/indexer" rel="nofollow"'
            in before_bar
        )
        assert nav.count('href="https://github.com/feedrule/indexer"') == 1
        assert 'class="stars"' not in nav  # no count until set_stars
    # a topic page links the site's own pages from two levels down
    assert '<a href="../../stats/"' in topic_page and '<a href="../../api/"' in topic_page


def test_urls_must_end_with_a_slash(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="end with"):
        write_output(
            tmp_path / "o",
            [],
            top=1,
            generated=NOW,
            success_days=1,
            item_years=1,
            site_url="https://s.example",
        )


def test_all_lists_every_feed_with_a_topic_or_not(tmp_path: Path) -> None:
    out = tmp_path / "out"
    feeds = [feed(1, "css"), feed(2, ""), feed(3), feed(4, "rare")]
    write_output(
        out,
        feeds,
        top=1,
        generated=NOW,
        success_days=180,
        item_years=5,
        data_url=DATA,
    )
    urls = [f"https://f{i}.example/feed" for i in range(1, 5)]
    assert (out / "all" / "links.txt").read_text().splitlines() == urls
    root = SafeET.fromstring((out / "all" / "feeds.opml").read_bytes())
    assert root.findtext("./head/title") == "All active feeds"
    assert [o.get("xmlUrl") for o in root.findall("./body/outline")] == urls
    index = (out / "docs" / "index.html").read_text()
    assert "Search 4 feeds by any word or topic" in index
    assert '<th>List</th><th>License</th><th class="num">Active</th>' in index
    assert "all/links.txt" not in index and "all/feeds.opml" not in index  # too big to offer
    assert not (out / "topic" / "all").exists()  # all/ is outside topic/: no clash


def test_all_is_not_capped() -> None:
    (topic,) = top_topics([feed(i, "x") for i in range(OPML_MAX + 5)], 1)
    assert len(render_links(topic, None).splitlines()) == OPML_MAX + 5
    root = SafeET.fromstring(render_opml(topic, NOW, None).encode())
    assert len(root.findall("./body/outline")) == OPML_MAX + 5


def test_per_file_caps_keep_the_most_recently_active() -> None:
    # feed i posted on day (i % 28) + 1: the newest feeds have the highest day numbers
    feeds = [feed(i, "x", day=(i % 28) + 1) for i in range(LINKS_MAX + 300)]
    (topic,) = top_topics(feeds, 1)
    newest = topic.feeds  # newest post first

    links = render_links(topic).splitlines()
    assert len(links) == LINKS_MAX
    assert set(links) == {f.url for f in newest[:LINKS_MAX]}
    assert links == [f.url for f in newest[:LINKS_MAX]]  # newest post first

    root = SafeET.fromstring(render_opml(topic, NOW).encode())
    opml = [o.get("xmlUrl") for o in root.findall("./body/outline")]
    assert len(opml) == OPML_MAX
    assert set(opml) == {f.url for f in newest[:OPML_MAX]}

    html = page(topic)
    assert feed_links(html) == opml[:PAGE_ROWS]  # the page shows the start of feeds.opml
    assert f"{LINKS_MAX + 300:,} active feeds on <b>x</b>" in html
    assert f"has the first {OPML_MAX}" in html
    assert f"lists the first {LINKS_MAX:,}" in html


def test_small_topic_lists_everything() -> None:
    (topic,) = top_topics([feed(i, "x") for i in range(3)], 1)
    assert len(render_links(topic).splitlines()) == 3
    assert "Subscribe to all of them" in page(topic)


def test_topic_page_says_all_when_files_are_not_capped() -> None:
    (topic,) = top_topics([feed(i, "x") for i in range(PAGE_ROWS + 10)], 1)
    html = page(topic)
    assert f"has all {PAGE_ROWS + 10}; links.txt lists all {PAGE_ROWS + 10}," in html


def test_index_sorted_by_feed_count(tmp_path: Path) -> None:
    feeds = [feed(1, "b, a, c"), feed(2, "c, a"), feed(3, "c"), feed(4, "d")]
    write_output(tmp_path / "o", feeds, top=3, generated=NOW, success_days=180, item_years=5)
    # topic/topics.txt: the published topics, most feeds first, ties by name (b and d have 1)
    assert (tmp_path / "o" / "topic" / "topics.txt").read_text() == "c\na\nb\n"
    index = (tmp_path / "o" / "docs" / "index.html").read_text()
    data = re.search(r'id="topics">(.*?)</script>', index)
    assert data and [t[0] for t in json.loads(data[1])] == ["c", "a", "b"]  # 3, 2, 1 feeds


def test_previews(tmp_path: Path) -> None:
    out = tmp_path / "out"
    long_url = "https://f9.example/feed?" + "q=x&" * 200  # hex of it would not fit a file name
    feeds = [
        ListedFeed(
            "https://f1.example/feed",
            '  A <b>"x"</b>\n',
            None,
            datetime(2026, 10, 3, tzinfo=UTC),
            "en, fr, de",
            48213,
            "rust, web-development",
            "  Notes on\n <i>Rust</i> ",
            "https://raw.githubusercontent.com/simevidas/web-dev-feeds/master/feeds.opml",
            "MIT",
            [
                {
                    "link": "https://f1.example/a",
                    "title": " New\n <b>post</b>",
                    "description": None,
                },
                {"link": "javascript:alert(1)", "title": None, "description": "  text "},
            ],
        ),
        ListedFeed(long_url, "", None, None, None, None),
    ]
    write_output(out, feeds, top=1, generated=NOW, success_days=180, item_years=5)
    digest = hashlib.sha256(b"https://f1.example/feed").hexdigest()
    assert preview_path("https://f1.example/feed") == f"previews/{digest[:2]}/{digest}.json"
    doc = json.loads((out / preview_path("https://f1.example/feed")).read_text(encoding="utf-8"))
    # every language; every topic of the feed, published or not (only rust is)
    assert doc == {
        "url": "https://f1.example/feed",
        "title": 'A <b>"x"</b>',  # plain text: the page must not render it as HTML
        "subtitle": "Notes on <i>Rust</i>",  # whitespace collapsed, also plain text
        "site": None,
        "bytes": 48213,
        "last": "2026-10-03",
        "languages": ["de", "en", "fr"],
        "topics": ["rust", "web-development"],  # as stored: most similar first
        "source": {  # as the site's sources table shows it
            "name": "simevidas/web-dev-feeds",
            "license": "MIT",
        },
        "posts_url": None,  # no posts directory given
    }
    other = json.loads((out / preview_path(long_url)).read_text(encoding="utf-8"))
    assert other == {
        "url": long_url,
        "title": None,
        "subtitle": None,
        "site": None,
        "bytes": None,
        "last": None,
        "languages": [],
        "topics": [],
        "source": None,  # not in inputs
        "posts_url": None,
    }
    assert len(list((out / "previews").rglob("*.json"))) == 2


def write_with_posts(out: Path, posts: Path, feeds: list[ListedFeed]) -> None:
    write_output(
        out,
        feeds,
        top=None,
        generated=NOW,
        success_days=180,
        item_years=5,
        posts_dir=posts,
        posts_url="https://p.example/posts/",
    )


def test_posts_files_keep_the_posts_and_previews_link_them(tmp_path: Path) -> None:
    out, posts = tmp_path / "out", tmp_path / "posts"
    posts.mkdir()
    with_posts = replace(
        feed(1),
        recent_posts=[
            {
                "link": "javascript:alert(1)",
                "title": " New\n <b>post</b>",
                "description": None,
                "date": "2026-11-14",
            }
        ],
    )
    write_with_posts(out, posts, [with_posts, feed(2)])
    digest = hashlib.sha256(b"https://f1.example/feed").hexdigest()
    assert posts_path("https://f1.example/feed") == f"data/posts/{digest[:2]}/{digest}.json"
    stored = json.loads((posts / posts_path(with_posts.url)).read_text(encoding="utf-8"))
    assert stored == {
        "url": "https://f1.example/feed",
        "posts": [
            {"link": None, "title": "New <b>post</b>", "description": None, "date": "2026-11-14"}
        ],
    }
    preview = json.loads((out / preview_path(with_posts.url)).read_text(encoding="utf-8"))
    assert preview["posts_url"] == f"https://p.example/posts/{posts_path(with_posts.url)}"
    assert "posts" not in preview
    other = json.loads((out / preview_path(feed(2).url)).read_text(encoding="utf-8"))
    assert other["posts_url"] is None  # no posts, no file
    assert [p.name for p in posts.rglob("*.json")] == [f"{digest}.json"]

    # Later: the database cleared the posts; the file stays and the preview still links it.
    write_with_posts(out, posts, [feed(1)])
    assert json.loads((posts / posts_path(with_posts.url)).read_text()) == stored
    preview = json.loads((out / preview_path(with_posts.url)).read_text(encoding="utf-8"))
    assert preview["posts_url"] == f"https://p.example/posts/{posts_path(with_posts.url)}"


def test_posts_files_give_each_post_its_topics() -> None:
    post = {"link": "https://f1.example/a", "title": "A", "description": None, "date": None}
    topics = (["rust", "c++", "../evil", 7], [], None)
    posts = [post if t is None else {**post, "topics": t} for t in topics]
    out = json.loads(render_posts(replace(feed(1), recent_posts=posts)))["posts"]
    assert out[0]["topics"] == ["rust", "c++"]  # names that make a safe directory only
    assert out[1]["topics"] == []
    assert "topics" not in out[2]  # last read before topics were kept per post: unknown


def test_posts_files_keep_each_post_text_length() -> None:
    post = {"link": "https://f1.example/a", "title": "A", "description": None, "date": None}
    lengths = (1234, 0, -1, "12", True, None)
    posts = [post if n is None else {**post, "_length": n} for n in lengths]
    out = json.loads(render_posts(replace(feed(1), recent_posts=posts)))["posts"]
    assert [p.get("_length") for p in out] == [1234, 0, None, None, None, None]


def test_posts_files_change_only_with_the_posts(tmp_path: Path) -> None:
    out, posts = tmp_path / "out", tmp_path / "posts"
    posts.mkdir()
    first = replace(
        feed(1), recent_posts=[{"link": "https://f1.example/a", "title": "A", "description": "x"}]
    )
    write_with_posts(out, posts, [first])
    path = posts / posts_path(first.url)
    before = path.read_bytes()
    write_with_posts(out, posts, [replace(first, file_size=99)])  # a recheck, same posts
    assert path.read_bytes() == before  # same bytes: no change for git
    newer = replace(
        first, recent_posts=[{"link": "https://f1.example/b", "title": "B", "description": None}]
    )
    write_with_posts(out, posts, [newer])
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["posts"] == [
        {"link": "https://f1.example/b", "title": "B", "description": None, "date": None}
    ]


def test_preview_gives_the_website_and_post_dates_only_when_valid() -> None:
    evil = replace(
        feed(1),
        site_url="javascript:alert(1)",
        recent_posts=[{"link": "https://f1.example/a", "title": "A", "date": "<b>"}],
    )
    assert json.loads(render_preview(evil))["site"] is None
    assert json.loads(render_preview(feed(1)))["site"] == "https://f1.example/"
    out = json.loads(render_posts(evil))
    assert out["posts"][0]["date"] is None


def test_preview_page_fetches_by_hash_only(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(
        out,
        [feed(1, "x"), feed(2, "x"), feed(3, "x")],
        top=1,
        generated=NOW,
        success_days=180,
        item_years=5,
        site_url=SITE,
        data_url=DATA,
        posts_url="https://p.example/posts/",
    )
    html = (out / "docs" / "preview" / "index.html").read_text()
    assert '<meta name="robots" content="noindex">' in html
    assert f'<link rel="canonical" href="{SITE}preview/">' in html
    assert 'DATA = "https://d.example/out/", POSTS = "https://p.example/posts/"' in html
    assert "/^[0-9a-f]{64}$/.test(sha)" in html  # the feed: a SHA-256
    assert 'params.get("highlight")' in html  # and the words to mark
    index = (out / "docs" / "index.html").read_text()
    split = 'normalize("NFKC").toLowerCase().normalize("NFKD")'
    assert split in html and split in index  # both split words as search.words does
    assert "&highlight=${encodeURIComponent(searched)}" in index  # the index passes its query
    assert (
        'URLSearchParams(location.search).get("q")' in index
        and 'address.searchParams.set("q", query)' in index
    )
    assert "${DATA}previews/${name}" in html and "${POSTS}data/posts/${name}" in html
    assert "innerHTML" not in html and "insertAdjacentHTML" not in html  # text only
    assert "outerHTML" not in html and "document.write" not in html and "setHTML" not in html
    # description_html: parsed into an inert document, rebuilt from a fixed list of elements
    assert 'new DOMParser().parseFromString(source, "text/html")' in html
    assert "ALLOWED[node.tagName]" in html and '"A") to.append(copy(node, link(' in html
    assert '"IMG"' not in html and 'el("img")' not in html  # images are never shown
    allowed = html.split("const ALLOWED = ")[1].split("};")[0]
    for tag in ("IFRAME", "SCRIPT", "STYLE", "SVG", "FORM", "INPUT", "OBJECT", "IMG", "DIV"):
        assert f"{tag}:" not in allowed  # links have their own code; images are dropped
    assert '"Imported from "' in html and 'a.href = "../#sources"' in html
    # the email digest: a Newsletter link after Website and Feed, no icon
    assert 'el("a", "digest", "Newsletter")' in html and "corner" not in html
    assert "digest.href = `../newsletter/?sha=${sha}`" in html and "feedrule.com/?feed" not in html
    assert 'href="../style.css?v=' in html
    sitemap = (out / "docs" / "sitemap.xml").read_text()
    assert "preview" not in sitemap


def test_newsletter_page_says_who_runs_the_digest(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(
        out,
        [feed(1, "x")],
        top=1,
        generated=NOW,
        success_days=180,
        item_years=5,
        site_url=SITE,
        data_url=DATA,
        posts_url="https://p.example/posts/",
    )
    html = (out / "docs" / "newsletter" / "index.html").read_text()
    assert '<meta name="robots" content="noindex">' in html
    assert f'<link rel="canonical" href="{SITE}newsletter/">' in html
    assert "newsletter" not in (out / "docs" / "sitemap.xml").read_text()
    assert "/^[0-9a-f]{64}$/.test(sha)" in html  # the feed: a SHA-256, so only listed feeds
    assert f'DATA = "{DATA}", FEEDRULE = "https://feedrule.com/?feed="' in html
    assert "${DATA}previews/${sha.slice(0, 2)}/${sha}.json" in html
    # not affiliated with the blog; the form prefilled with the feed, encoded as one query value
    assert 'It is not "\n        + `affiliated with ${host} or its author' in html
    assert 'go.href = FEEDRULE + encodeURIComponent(feed.url).replace(/%3A/gi, ":")' in html
    assert 'go.rel = "nofollow noopener"' in html
    # Back: history.back() when the reader came from this site, else the home page
    assert 'el("a", "button ghost", "Back")' in html and 'back.href = "../"' in html
    assert "document.referrer.startsWith(location.origin" in html and "history.back()" in html
    for unsafe in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "setHTML"):
        assert unsafe not in html
    # every Newsletter link (topic, preview, search results) leads here, never to the form
    index = (out / "docs" / "index.html").read_text()
    assert "digest.href = `newsletter/?sha=${sha}`" in index and "feedrule.com/?feed" not in index
    # search results: the topic rows' links (Site, Feed, Preview, Newsletter) and Posts, no icon
    assert 'link(site, "Site", "site")' in index and 'el("a", "digest", "Newsletter")' in index
    assert 'el("details", "fposts")' in index and 'details.name = "posts"' in index
    assert "const Posts = (() => {" in index and "Posts.list(posts, { mark:" in index
    assert "corner" not in index and "Website" not in index
    assert "Click Newsletter" not in index


def test_report_page_offers_email_and_a_github_issue(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(
        out,
        [feed(1, "x")],
        top=1,
        generated=NOW,
        success_days=180,
        item_years=5,
        site_url=SITE,
        data_url=DATA,
        posts_url="https://p.example/posts/",
    )
    html = (out / "docs" / "report" / "index.html").read_text()
    assert '<meta name="robots" content="noindex">' in html
    assert f'<link rel="canonical" href="{SITE}report/">' in html
    assert "report" not in (out / "docs" / "sitemap.xml").read_text()
    assert "/^[0-9a-f]{64}$/.test(sha)" in html  # the feed: a SHA-256, so only listed feeds
    assert f'DATA = "{DATA}", EMAIL = "support@feedrule.com"' in html
    assert 'ISSUE = "https://github.com/feedrule/indexer/issues/new"' in html
    # both prefilled with the feed's URL, each value encoded on its own
    assert "mail.href = `mailto:${EMAIL}?subject=${encodeURIComponent(subject)}" in html
    assert "?template=report.yml&title=${encodeURIComponent(subject)}" in html
    assert "&feed=${encodeURIComponent(url.href)}&reason=${encodeURIComponent(reason)}" in html
    # the owner's own way: robots.txt, with the name our check obeys; writing to us comes after
    assert f'ROBOT = "{TOKEN}"' in html
    assert "`User-agent: ${ROBOT}\\nDisallow: /`" in html
    assert "the next daily publish removes the feed" in html
    assert (
        html.index("rules,") < html.index("I can't edit robots.txt") < html.index("contact(mine)")
    )
    # a section per reason of the issue form, in its order and words
    form = yaml.safe_load((ROOT / ".github/ISSUE_TEMPLATE/report.yml").read_text())
    reasons = next(f for f in form["body"] if f.get("id") == "reason")["attributes"]["options"]
    places = [html.index(f'"{reason}"') for reason in reasons]
    assert places == sorted(places)
    assert 'href="mailto:support@feedrule.com"' in html  # without JavaScript too
    for unsafe in ("innerHTML", "insertAdjacentHTML", "outerHTML", "document.write", "setHTML"):
        assert unsafe not in html
    # the preview page and the search results link it next to the feed's domain
    index = (out / "docs" / "index.html").read_text()
    assert "report.href = `report/?sha=${sha}`" in index
    preview = (out / "docs" / "preview" / "index.html").read_text()
    assert "report.href = `../report/?sha=${sha}`" in preview


def test_review_page_loads_proposals_and_shows_text_only(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(
        out, [feed(1, "x")], top=1, generated=NOW, success_days=180, item_years=5, site_url=SITE
    )
    html = (out / "docs" / "review" / "index.html").read_text()
    assert '<meta name="robots" content="noindex">' in html
    assert f'<link rel="canonical" href="{SITE}review/">' in html
    assert '<script src="../js-yaml.min.js"></script>' in html
    assert (out / "docs" / "js-yaml.min.js").read_text().startswith("/*! js-yaml 4.1.0 ")
    assert "/^(\\d{6})(\\d{2})-(\\d{6})$/" in html  # the only parameter: a proposal's stamp
    # the proposals, through the API, with the typed repository and token
    assert "`https://api.github.com/repos/${repo()}/${path}`" in html
    assert "if (!REPO.test(repo())) {" in html and 'id="repo" class="filter" type="text"' in html
    assert "https://github.com/${file.repo}/edit/" in html
    assert "if (file && file.repo !== repo()) {" in html  # pushed only where it came from
    assert '"git/matching-refs/heads/proposals-"' in html
    assert '"git/trees/proposals?recursive=1"' in html  # the merged ones, in the same list
    assert 'id="stamp"' not in html and 'type="submit"' not in html  # one drop-down, no Load
    assert "contents/${path}?ref=${commit || b}" in html and '"application/vnd.github.raw"' in html
    assert 'id="token" class="filter" type="password"' in html
    assert "Authorization: `Bearer ${token()}`" in html and 'credentials: "omit"' in html
    assert (
        'searchParams.get("token")' not in html and 'get("token")' not in html
    )  # never in the URL
    # connections to GitHub's API only; the inline script runs by its hash
    csp = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    assert csp is not None
    assert "connect-src https://api.github.com;" in csp[1] and "default-src 'none'" in csp[1]
    assert "unsafe-inline" not in csp[1]
    scripts = re.findall(r"<script>(.*?)</script>", html, re.DOTALL)
    assert len(scripts) == 1
    assert "raw.githubusercontent.com" not in scripts[0] and "feedrule/" not in scripts[0]
    digest = base64.b64encode(hashlib.sha256(scripts[0].encode()).digest()).decode()
    assert f"'sha256-{digest}'" in csp[1]
    assert "Content-Security-Policy" not in (out / "docs" / "index.html").read_text()
    assert "REASONS" not in html and "data-reason" not in html  # a reject takes no reason
    # an Accept and a Learn checkbox per feed, set from the file; Previous and Next buttons
    assert (
        '<input id="accept" type="checkbox">' in html
        and '<input id="learn" type="checkbox">' in html
    )
    assert 'id="prev"' in html and 'id="next"' in html and "data-verdict" not in html
    assert "({ accept: feed.accept === true, learn: feed.learn !== false })" in html
    # only a feed whose boxes differ is rewritten; its reason goes only if accept changed
    assert "(changed(i) ? edit(p, file.values[i]) : p)" in html
    assert "const dropReason = keys.accept !== fromFile(original).accept;" in html
    assert "schema: jsyaml.CORE_SCHEMA" in html
    # a feed already rejected (accept: false with a reason or learn: true) is not shown, but kept
    # (learn: true counts only in a reviewed file: a fresh proposal has it on every feed)
    assert (
        'feed.accept === false && (line(feed.reason) !== "" || (reviewed && feed.learn === true))'
        in html
    )
    assert "reviewed = feeds.some((f) => f.accept === true || f.learn === false);" in html
    assert "score(feeds[x]) - score(feeds[y]) || x - y" in html  # lowest score first
    # rejected and unsure feeds: a drop-down each (hide, only, include), hidden at first; no query
    # parameter but the proposal's stamp
    for kind in ("rejected", "unsure"):
        assert (
            f'<option value="hide">Hide {kind}</option><option value="only">Only {kind}</option>'
            f'<option value="all">Include {kind}</option>' in html
        )
    assert 'return v === "all" || (v === "only") === is(f);' in html
    assert 'history.replaceState(null, "", `?p=${stamp}`);' in html
    assert 'get("rejected")' not in html and 'get("unsure")' not in html
    assert "innerHTML" not in html and "insertAdjacentHTML" not in html  # text only
    # stored: the repository and the token, once they have listed the proposals (a 401 or Forget
    # removes the token), and per proposal the Seen marks and the changed boxes (Reset removes them)
    assert (
        html.count("localStorage.setItem(") == 3 and "localStorage.setItem(SAVED, token())" in html
    )
    assert (
        "localStorage.setItem(stored(file.stamp), JSON.stringify({ seen: [...seen], values }))"
        in html
    )
    assert "localStorage.setItem(SAVED_REPO, repo())" in html
    assert "localStorage.removeItem(SAVED)" in html and "sessionStorage" not in html
    assert "localStorage.removeItem(stored(file.stamp))" in html
    # Seen: a checkbox and a filter (hidden at first); Next marks seen, unticking moves on
    assert '<input id="seen" type="checkbox">' in html
    assert '<option value="hide">Hide seen</option>' in html
    assert "if (value) render(); else step(1);" in html
    # the changes so far: one line per feed the download rewrites, with a jump and an Undo
    assert '<details id="changes" class="rv-changes" hidden>' in html
    assert "`${k} ${was[k]} → ${now[k]}`" in html and '"reason dropped"' in html
    assert "file.values[x] = fromFile(feed);" in html
    # Commit to the branch: a PUT of the file, naming the blob loaded (409 if it changed), on an
    # open proposal's branch only
    assert 'id="commit"' in html and 'method: body ? "PUT" : "GET"' in html
    assert "sha: file.sha," in html and "branch: file.branch," in html
    assert 'if (!file.branch.startsWith("proposals-")) {' in html
    assert "r.status === 409" in html
    # links to the site in its crawl's year in the Wayback Machine, and to a search for its name
    assert 'https://web.archive.org/web/${crawl ? crawl[1] : ""}*/${host}' in html
    assert "https://duckduckgo.com/?q=${encodeURIComponent(" in html
    assert "Penalties: " not in html and "posts in the feed" in html
    assert "feed.topics" not in html and "post.topics" in html  # each post's, not the feed's
    assert "review" not in (out / "docs" / "sitemap.xml").read_text()


def test_posts_dir_must_exist(tmp_path: Path) -> None:
    with pytest.raises(ExportError, match="posts branch"):
        write_with_posts(tmp_path / "out", tmp_path / "missing", [feed(1)])
    assert not (tmp_path / "out").exists()


def test_posts_url_must_end_with_a_slash(tmp_path: Path) -> None:
    assert POSTS_URL.endswith("/posts/")
    (tmp_path / "posts").mkdir()
    with pytest.raises(ExportError, match="end with"):
        write_output(
            tmp_path / "o",
            [],
            top=1,
            generated=NOW,
            success_days=1,
            item_years=1,
            posts_dir=tmp_path / "posts",
            posts_url="https://p.example/posts",
        )


def test_preview_is_indented() -> None:
    text = render_preview(feed(1, "css, rust", title="T"))
    assert text.startswith('{\n  "url": "https://f1.example/feed",\n') and text.endswith("}\n")
    assert '\n    "css",\n' in text and '"languages": [\n    "en"\n  ]' in text


def test_spec_is_copied(tmp_path: Path) -> None:
    out, spec = tmp_path / "out", tmp_path / "SPEC.md"
    spec.write_text("# spec\n")
    write_output(
        out,
        [feed(1, "css")],
        top=1,
        generated=NOW,
        success_days=180,
        item_years=5,
        spec=spec,
    )
    assert (out / "SPEC.md").read_text() == "# spec\n"


def test_missing_spec_fails_before_touching_the_output(tmp_path: Path) -> None:
    out = tmp_path / "out"
    with pytest.raises(ExportError, match="not found"):
        write_output(
            out,
            [],
            top=1,
            generated=NOW,
            success_days=180,
            item_years=5,
            spec=tmp_path / "missing.md",
        )
    assert not out.exists()


def test_repository_spec_matches_the_output() -> None:
    """SPEC.md is hand-written: it must list every data file pattern and the current limits."""
    spec = (ROOT / "SPEC.md").read_text(encoding="utf-8")
    for pattern in (
        "topic/topics.txt",
        "topic/<slug>/links.txt",
        "topic/<slug>/feeds.opml",
        "all/links.txt",
        "all/feeds.opml",
        "previews/<h:2>/<h>.json",
        "stats.json",
        "docs/search/",
    ):
        assert f"`{pattern}`" in spec
    assert f"{LINKS_MAX:,}" in spec and f"the first {OPML_MAX} feeds" in spec
    assert "SHA-256" in spec
    assert "`cplusplus`" in spec and "`csharp`" in spec  # the slug rule
    for field in (
        "url",
        "title",
        "subtitle",
        "site",
        "bytes",
        "last",
        "languages",
        "topics",
        "posts_url",
        "posts",
        "date",
    ):
        assert f"`{field}`" in spec
    assert "`data/posts/<h:2>/<h>.json`" in spec  # the posts branch's files


def test_index_shows_the_picked_topics_and_searches_all(tmp_path: Path) -> None:
    feeds = [feed(1, "rust, c#"), feed(2, "birds, c++, c#"), feed(3, "c#")]
    write_output(tmp_path / "o", feeds, top=1000, generated=NOW, success_days=180, item_years=5)
    index = (tmp_path / "o" / "docs" / "index.html").read_text()
    # the file's order, not size: c# is the largest but not picked, and c++ is only in the sitemap
    shown = site.picked_topics()[: site.PICKED_SHOWN]
    assert "csharp" not in site.picked_topics() and "cplusplus" not in shown
    assert chips(index) == sorted(["birds", "rust"], key=shown.index)
    assert "<h2>Featured topics</h2>" in index  # not all of them
    topics = json.loads(
        re.search(r'<script type="application/json" id="topics">(.*?)</script>', index).group(1)
    )  # type: ignore[union-attr]
    assert len(topics) == 4
    assert topics[0] == ["c#", "csharp", 3]  # name, slug (the filter links to topic/<slug>/), feeds
    assert (tmp_path / "o" / "docs" / "topic" / "csharp" / "index.html").exists()
    # the same box searches the feeds: search/ (indexer search-index) and the previews
    assert 'SEARCH = "search/"' in index and "previews/" in index
    assert "CARDS = 5," in index
    assert (
        'POSTS = "https://raw.githubusercontent.com/feedrule/indexer/posts/"' in index
    )  # excerpts
    assert index.index('id="results"') < index.index('id="found"')  # topics below the feeds
    nav = index.split('<nav class="nav"')[1].split("</nav>")[0]  # the links, on every page
    bar, menu = nav.split('<details class="nav-menu">')  # the same links, twice
    for links in (bar, menu):
        assert '<a href="https://feedrule.com/"' in links  # feedrule.com: followed
        assert '<a href="stats/"' in links and '<a href="api/"' in links
        assert 'blob/output/SPEC.md" rel="nofollow"' in links
    assert '<summary aria-label="Menu" title="Menu"><svg' in menu  # a burger, named for readers
    assert "RSQL queries" in menu  # with what each link is
    assert "statistics</a>" not in index.split("<main")[1]  # not in the lead
    footer = index.split("<footer")[1]
    assert "See also" not in footer and "<a " not in footer
    assert "Checked" not in footer  # no feed has a check date


def test_footer_gives_the_listed_feeds_check_dates(tmp_path: Path) -> None:
    checked = [datetime(2026, 11, 2, 23, tzinfo=UTC), datetime(2026, 12, 1, 6, tzinfo=UTC)]
    feeds = [replace(feed(n, "rust"), last_checked_at=c) for n, c in enumerate(checked)]
    write_output(tmp_path / "o", feeds, top=None, generated=NOW, success_days=180, item_years=5)
    for page in ("index.html", "topic/rust/index.html", "api/index.html"):
        html = (tmp_path / "o" / "docs" / page).read_text()
        assert "<p>Checked between 02-NOV-2026 and 01-DEC-2026.</p>" in html, page
    write_output(tmp_path / "o", feeds[1:], top=None, generated=NOW, success_days=180, item_years=5)
    assert "<p>Checked on 01-DEC-2026.</p>" in (tmp_path / "o" / "docs" / "index.html").read_text()
    years = [datetime(2025, 12, 30, tzinfo=UTC), datetime(2026, 1, 2, tzinfo=UTC)]
    feeds = [replace(feed(n, "rust"), last_checked_at=c) for n, c in enumerate(years)]
    write_output(tmp_path / "o", feeds, top=None, generated=NOW, success_days=180, item_years=5)
    html = (tmp_path / "o" / "docs" / "index.html").read_text()
    assert "<p>Checked between 30-DEC-2025 and 02-JAN-2026.</p>" in html


def test_api_page_examples_compile(tmp_path: Path) -> None:
    """The API page's examples build on each other: together they are one Python file
    (compiled here only: tests never touch the network)."""
    write_output(
        tmp_path / "o", [feed(1, "css")], top=1, generated=NOW, success_days=180, item_years=5
    )
    page = (tmp_path / "o" / "docs" / "api" / "index.html").read_text()
    code = re.findall(r'<pre class="code"><code>(.*?)</code></pre>', page, re.DOTALL)
    assert len(code) == 6  # the setup, then 5 examples
    compile("\n\n".join(html.unescape(c) for c in code), "examples", "exec")
    # Its words() splits text as the index does (the fixture shared with the site's JS).
    split = next(html.unescape(c) for c in code if "def words(" in c).split("\n\ndef search(")[0]
    names: dict[str, object] = {"unicodedata": unicodedata}
    exec(split, names)  # only function definitions: nothing is downloaded
    fixture = Path(__file__).parent / "fixtures" / "search_words.json"
    for text, expected in json.loads(fixture.read_text(encoding="utf-8")):
        assert names["words"](text) == expected, text  # type: ignore[operator]
    assert re.search(r'<link rel="canonical" href="https://[^"]+/api/">', page)
    assert "noindex" not in page


def test_index_lists_the_sources_and_licenses(tmp_path: Path) -> None:
    out = tmp_path / "out"
    smallweb = "https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt"
    feeds = [replace(feed(1, "css"), source=smallweb), feed(2, "css")]  # feed 2: not in inputs
    tracked = {smallweb: 4, "https://gone.example/list.txt": 3}
    write_output(out, feeds, top=1, generated=NOW, success_days=180, item_years=5, tracked=tracked)
    index = (out / "docs" / "index.html").read_text()
    assert '<h2 id="sources">Where the feeds come from</h2>' in index
    assert (
        '<tr><td><a href="https://github.com/kagisearch/smallweb">kagisearch/smallweb</a></td>'
        '<td><a href="https://github.com/kagisearch/smallweb/blob/main/LICENSE">MIT</a></td>'
        '<td class="num">1</td></tr>' in index
    )  # exact counts, not "~44,000": 1 listed
    assert '<tr><td>Unknown</td><td></td><td class="num">1</td></tr>' in index
    assert "~" not in index.split('id="sources"')[1]
    table = index.split('id="sources"')[1].split("</table>")[0]
    assert table.index("kagisearch/smallweb") < table.index("<td>Unknown</td>")  # Unknown last
    assert 'href="data/' not in index  # links are absolute: the site is not the repository


def test_sources_are_sorted_by_listed_feeds() -> None:
    feeds = [replace(feed(n), source=SOURCES[-1].url) for n in range(3)]
    feeds += [replace(feed(9), source=SOURCES[1].url)]
    rows = source_counts(feeds, {})
    assert [r.source for r in rows[:2]] == [SOURCES[-1], SOURCES[1]]  # 3 listed, then 1
    assert [r.source for r in rows[2:]] == [s for s in SOURCES[:-1] if s is not SOURCES[1]]


def test_rows_show_the_subtitle_escaped_and_cut() -> None:
    def with_subtitle(n: int, title: str, subtitle: str | None) -> ListedFeed:
        return ListedFeed(
            f"https://f{n}.example/feed", title, None, None, "en", None, "x", subtitle
        )

    feeds = [
        with_subtitle(1, "Food in Jars", "  Canning,\n <b>pickling</b> & preserving "),
        with_subtitle(2, "Same", "same"),  # only the title again: not shown
        with_subtitle(3, "Long", "word " * 100),
        with_subtitle(4, "None", None),
    ]
    (topic,) = top_topics(feeds, 1)
    html = page(topic)
    assert '<span class="sub">Canning, &lt;b&gt;pickling&lt;/b&gt; &amp; preserving</span>' in html
    subs = re.findall(r'<span class="sub">([^<]*)</span>', html)
    assert len(subs) == 2  # feeds 2 and 4 have no line
    assert len(subs[1]) == SUBTITLE_CHARS and subs[1].endswith("…")


def test_show_more_loads_the_rest_of_the_rows() -> None:
    (topic,) = top_topics([feed(i, "x") for i in range(PAGE_ROWS + 5)], 1)
    html = page(topic)
    assert len(rows(html)) == PAGE_ROWS  # the rest come from links.txt
    assert '<button id="more" class="button ghost" type="button" hidden>Show more</button>' in html
    (small,) = top_topics([feed(i, "x") for i in range(PAGE_ROWS)], 1)
    assert 'id="more"' not in page(small) and 'id="row"' not in page(small)  # nothing more


def test_source_selector_lists_every_source_on_every_topic_page() -> None:
    smallweb = "https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt"
    proposals = "https://github.com/feedrule/indexer/blob/proposals/data/proposals/x.yaml"
    feeds = [
        replace(feed(1, "x"), source=proposals),
        replace(feed(2, "x"), source=smallweb),
        replace(feed(3, "x"), source=smallweb),
        feed(4, "x"),  # not in inputs
    ]
    (topic,) = top_topics(feeds, 1)
    html = page(topic)
    every = [("", "All sources")] + [(s.name, s.name) for s in SOURCES]  # no Unknown: none today
    assert re.findall(r'<option value="([^"]*)">([^<]*)</option>', html) == every
    assert sorted(re.findall(r'<tr data-source="([^"]*)">', html)) == [
        "Feedrule Indexer",
        "Unknown",
        "kagisearch/smallweb",
        "kagisearch/smallweb",
    ]
    assert 'id="source-pick" hidden' in html  # shown by the script only
    (single,) = top_topics([feed(i, "x") for i in range(3)], 1)  # one source: the same list
    assert re.findall(r'<option value="([^"]*)">([^<]*)</option>', page(single)) == every


def test_feedrule_indexer_txt_lists_the_listed_proposals(tmp_path: Path) -> None:
    repo = "https://github.com/feedrule/indexer"
    feeds = [
        replace(feed(3), source=f"{repo}/tree/proposals/data/proposals"),
        replace(feed(1), source=f"{repo}/tree/develop/data/survivors"),  # before the move
        replace(feed(2), source="https://raw.githubusercontent.com/kagisearch/smallweb/main/x.txt"),
        feed(4),  # not in inputs
    ]
    out = tmp_path / "out"
    write_output(out, feeds, top=None, generated=NOW, success_days=60, item_years=5)
    # the listed feeds from accepted proposals only, sorted
    assert (out / "feedrule-indexer.txt").read_text() == (
        "https://f1.example/feed\nhttps://f3.example/feed\n"
    )
    # the sources table links the source's name to it, on github.com
    index = (out / "docs" / "index.html").read_text()
    github = "https://github.com/feedrule/indexer/blob/output/feedrule-indexer.txt"
    assert f'<a href="{github}">Feedrule Indexer</a>' in index


def test_every_source_links_its_license() -> None:
    assert all(s.license_url.startswith("https://") for s in SOURCES)


def test_preview_source_names_the_list() -> None:
    def source(url: str | None, license: str | None = None) -> object:
        doc = json.loads(render_preview(replace(feed(1), source=url, source_license=license)))
        return doc["source"]

    repo = "https://github.com/feedrule/indexer"
    proposals = {"name": "Feedrule Indexer", "license": "CC-BY-4.0"}
    branch = f"{repo}/tree/proposals/data/proposals"
    assert source(branch, "LicenseRef-CommonCrawl-ToU") == proposals
    # loaded before the proposals moved to their branch: their old folder and file
    assert source(f"{repo}/tree/develop/data/survivors", "LicenseRef-CommonCrawl-ToU") == proposals
    assert source(f"{repo}/blob/develop/data/survivors.txt", "x") == proposals
    assert source("https://raw.githubusercontent.com/kagisearch/smallweb/main/smallweb.txt") == {
        "name": "kagisearch/smallweb",
        "license": "MIT",
    }
    unknown = "https://lists.example/feeds.opml"
    assert source(unknown, "CC0-1.0") == {"name": None, "license": "CC0-1.0"}
    assert source(None) is None


def test_sitemap_lists_only_the_hand_picked_topics(tmp_path: Path) -> None:
    out = tmp_path / "out"
    picked = site.picked_topics()
    small = MIN_INDEXED_FEEDS - 1
    names = [picked[0]] * MIN_INDEXED_FEEDS + [picked[1]] * small + ["unpicked"] * MIN_INDEXED_FEEDS
    feeds = [feed(i, name) for i, name in enumerate(names, 1)]
    write_output(out, feeds, top=None, generated=NOW, success_days=60, item_years=5, site_url=SITE)
    sitemap = SafeET.fromstring((out / "docs" / "sitemap.xml").read_bytes())
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    locs = [u.findtext(f"{ns}loc") for u in sitemap]
    # picked[1] has too few feeds (noindex), unpicked is not picked, the rest are not published
    assert locs == [
        SITE,
        f"{SITE}stats/",
        f"{SITE}api/",
        f"{SITE}topics",
        f"{SITE}topic/{picked[0]}/",
    ]


def test_map_page_places_the_published_topics(tmp_path: Path) -> None:
    out = tmp_path / "out"
    centres = np.array([[1, 0, 0], [1, 0.1, 0], [0, 1, 0], [1, 0.2, 0]], dtype=np.float32)
    centres /= np.linalg.norm(centres, axis=1, keepdims=True)
    labels = ["c++", "rust", "birds", "unpublished"]
    known = Known(labels, centres, np.ones(4, dtype=np.float32), labels)
    feeds = [feed(1, "rust"), feed(2, "c++"), feed(3, "rust, birds"), feed(4, "not-kept")]
    write_output(
        out, feeds, top=None, generated=NOW, success_days=60, item_years=5, site_url=SITE,
        known=known,
    )  # fmt: skip
    page = (out / "docs" / "topics.html").read_text()
    data = json.loads(page.split('id="map-data">')[1].split("</script>")[0])
    # the topics with a similar one, with their slugs and counts, each at a point
    assert [t[:3] for t in data["topics"]] == [["rust", "rust", 2], ["c++", "cplusplus", 1]]
    assert all(len(t) == 6 for t in data["topics"])
    assert data["links"] == [[0, 1]]
    # the search box still finds the others: without a similar topic, or not kept
    assert sorted(data["others"]) == [["birds", "birds", 1], ["not-kept", "not-kept", 1]]
    assert f'<link rel="canonical" href="{SITE}topics">' in page
    assert '<meta name="color-scheme" content="dark">' in page
    assert f'<meta property="og:image" content="{SITE}og-topics.png">' in page
    assert '<li><a href="topics">See more...</a></li>' in (out / "docs" / "index.html").read_text()


def test_topic_pages_have_what_the_map_reads(tmp_path: Path) -> None:
    # map.js (fetchBlogs) finds the blogs of a topic with these selectors
    out = tmp_path / "out"
    write_output(out, [feed(1, "rust")], top=None, generated=NOW, success_days=60, item_years=5)
    page = (out / "docs" / "topic" / "rust" / "index.html").read_text()
    row = page.split('<table class="feeds">')[1].split("<tbody>")[1].split("</tr>")[0]
    assert '<a class="title" href="https://f1.example' in row
    assert '<span class="hostname">f1.example</span>' in row
    script = (site.FILES / "templates" / "map.js").read_text()
    for selector in (".feeds tbody tr", ".title", ".hostname"):
        assert f'"{selector}"' in script


def test_map_page_is_empty_without_the_kept_clusters(tmp_path: Path) -> None:
    out = tmp_path / "out"
    write_output(out, [feed(1, "rust")], top=None, generated=NOW, success_days=60, item_years=5)
    page = (out / "docs" / "topics.html").read_text()
    assert 'id="map-data">{"topics":[],"links":[],"others":[["rust","rust",1]]}</script>' in page


def test_picked_topics_are_few_and_unique() -> None:
    picked = site.picked_topics()
    assert 0 < len(picked) <= site.PICKED_MAX
    assert len(set(picked)) == len(picked)


def test_topic_order_reads_the_posts_branch(tmp_path: Path) -> None:
    # the database cleared f2's posts, but its file on the posts branch still has one about x
    out, posts = tmp_path / "out", tmp_path / "posts"
    newer, cleared = feed(1, "x", day=9), feed(2, "x", day=3)
    kept = posts / posts_path(cleared.url)
    kept.parent.mkdir(parents=True)
    kept.write_text(json.dumps({"url": cleared.url, "posts": [posted(1, "x")]}))
    write_with_posts(out, posts, [newer, cleared])
    links = (out / "topic" / "x" / "links.txt").read_text().splitlines()
    assert links == [cleared.url, newer.url]


def test_search_box_weights_match_the_index(tmp_path: Path) -> None:
    from indexer import search

    out = tmp_path / "o"
    write_output(out, [feed(1, "x")], top=None, generated=NOW, success_days=60, item_years=5)
    index = (out / "docs" / "index.html").read_text()
    weights = re.search(r"WEIGHTS = \[([^\]]*)\]", index)
    assert weights and [float(w) for w in weights[1].split(",")] == list(search.WEIGHTS)


def test_old_description_html_is_cut_to_the_current_length() -> None:
    from indexer.check.post_html import MAX_TEXT
    from indexer.publish.export import _post

    # a row checked before the 500-character cap: 1,000 characters of text
    old = "<p>" + "word " * 200 + "</p>"
    rich = _post({"link": "https://x.example/p", "description_html": old})["description_html"]
    text = rich.removeprefix("<p>").removesuffix("</p>")
    assert text.endswith("…") and len(text) <= MAX_TEXT + 1


def test_header_shows_the_star_count_once_set(tmp_path: Path) -> None:
    feeds = [feed(0, "rust")]
    try:
        site.set_stars(1234)
        write_output(tmp_path / "o", feeds, top=None, generated=NOW, success_days=180, item_years=5)
        for page in ("index.html", "topic/rust/index.html", "api/index.html"):
            nav = (tmp_path / "o" / "docs" / page).read_text().split('<nav class="nav"')[1]
            github = nav.split('<a class="repo"')[1].split("</a>")[0]
            assert 'aria-label="GitHub, starred 1,234 times"' in github, page
            assert '<span class="stars" aria-hidden="true">★ 1,234</span>' in github, page
            assert nav.split("</nav>")[0].count('class="stars"') == 1, page
    finally:
        site.set_stars(None)
    write_output(tmp_path / "o", feeds, top=None, generated=NOW, success_days=180, item_years=5)
    index = (tmp_path / "o" / "docs" / "index.html").read_text()
    assert 'class="stars"' not in index and 'aria-label="GitHub"' in index


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        (b'{"stargazers_count": 8}', 8),
        (b'{"stargazers_count": "8"}', None),
        (b'{"stargazers_count": true}', None),
        (b'{"stargazers_count": -1}', None),
        (b'{"message": "API rate limit exceeded"}', None),
        (b"[1]", None),
        (b"<html>", None),
    ],
)
def test_fetch_stars_takes_only_a_count(
    monkeypatch: pytest.MonkeyPatch, body: bytes, expected: int | None
) -> None:
    monkeypatch.setattr(site.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(body))
    assert site.fetch_stars() == expected


@pytest.mark.parametrize(
    ("given", "expected"), [("9", 9), (" 12\n", 12), ("-1", None), ("x", None)]
)
def test_stars_takes_the_workflow_count(
    monkeypatch: pytest.MonkeyPatch, given: str, expected: int | None
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise AssertionError("GitHub called although STARS is set")

    monkeypatch.setenv("STARS", given)
    monkeypatch.setattr(site.urllib.request, "urlopen", fail)
    assert site.stars() == expected


def test_stars_asks_github_without_the_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STARS", "")
    monkeypatch.setattr(
        site.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b'{"stargazers_count": 8}')
    )
    assert site.stars() == 8


def test_fetch_stars_is_none_when_github_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise site.urllib.error.URLError("offline")

    monkeypatch.setattr(site.urllib.request, "urlopen", fail)
    assert site.fetch_stars() is None


def test_topic_pages_link_similar_topics(tmp_path: Path) -> None:
    shared = [
        {"link": f"https://x.example/{i}", "topics": ["c++", "rust"]}
        for i in range(MIN_SHARED_POSTS)
    ]
    feeds = [replace(feed(1, "rust, c++"), recent_posts=shared), feed(2, "birds")]
    out = tmp_path / "out"
    write_output(out, feeds, top=None, generated=NOW, success_days=60, item_years=5)
    docs = out / "docs" / "topic"
    rust = (docs / "rust" / "index.html").read_text()
    assert 'Similar topics</b><a href="../cplusplus/">c++<span class="n">1</span></a></nav>' in rust
    assert "Similar topics" not in (docs / "birds" / "index.html").read_text()  # none: no row
