import json
from dataclasses import replace

from test_export import feed

from indexer.check.feed import RecentPost, parse_feed, read_stored_post, stored_post
from indexer.check.post_html import MAX_HTML, MAX_IMAGES, MAX_TEXT, description_html
from indexer.publish.export import render_posts

BASE = "https://blog.example/2026/12/post.html"


def test_structure_and_emphasis_are_kept_styling_is_not() -> None:
    source = (
        '<div class="entry" style="color:red"><h2 id="intro">Intro</h2>'
        "<p>Some <strong>bold</strong>, <i>italic</i> and <u>underlined</u> text, "
        '<span style="font-size:40px">spans</span> and <font color="red">fonts</font>.</p>'
        "<ul><li>one</li><li>two</li></ul><ol><li>first</li></ol>"
        "<blockquote>quoted</blockquote><pre><code>x = 1</code></pre>"
        "<table><tr><th>a</th><td>b</td></tr></table></div>"
    )
    assert description_html(source, BASE) == (
        "<h2>Intro</h2><p>Some <strong>bold</strong>, <i>italic</i> and <u>underlined</u> text, "
        "spans and fonts.</p><ul><li>one</li><li>two</li></ul><ol><li>first</li></ol>"
        "<blockquote>quoted</blockquote><pre><code>x = 1</code></pre>"
        "<table><tbody><tr><th>a</th><td>b</td></tr></tbody></table>"
    )


def test_hostile_html_is_removed() -> None:
    source = (
        '<p onclick="steal()">ok<img src=x onerror="steal()"><script>steal()</script>'
        '<style>body{display:none}</style><iframe src="https://evil.example/"></iframe>'
        '<svg onload="steal()"><circle/></svg><form action="https://evil.example/">'
        '<input name="p"></form><a href="javascript:steal()">js</a> '
        '<a href="data:text/html,x">data</a> <a href="vbscript:x">vb</a></p>'
        '<!-- a comment --><object data="https://evil.example/x.swf">obj</object>'
    )
    # <form> ends the paragraph (HTML parsing rules); src=x is a relative URL, so resolved
    assert description_html(source, BASE) == (
        '<p>ok<img src="https://blog.example/2026/12/x"></p><a>js</a> <a>data</a> <a>vb</a><p></p>'
    )


def test_links_are_absolute_http_and_have_no_other_attributes() -> None:
    source = (
        '<p><a href="/about" title="t" target="_blank" rel="sponsored">about</a> '
        '<a href="#fn1">1</a> <a href="https://other.example/x?a=1&amp;b=2">x</a> '
        '<a href="ftp://files.example/f">ftp</a></p>'
    )
    assert description_html(source, BASE) == (
        '<p><a href="https://blog.example/about">about</a> '
        '<a href="https://blog.example/2026/12/post.html#fn1">1</a> '
        '<a href="https://other.example/x?a=1&amp;b=2">x</a> <a>ftp</a></p>'
    )
    # without a usable base, relative URLs go
    assert description_html('<a href="/about">about</a>', None) == "<a>about</a>"


def test_images_keep_src_and_alt_only_and_are_capped() -> None:
    images = "".join(
        f'<img src="/i{n}.png" alt="image {n}" width="9" srcset="x 2x" loading="lazy">'
        for n in range(MAX_IMAGES + 2)
    )
    out = description_html(f"<p>{images}text</p>", BASE)
    kept = "".join(
        f'<img src="https://blog.example/i{n}.png" alt="image {n}">' for n in range(MAX_IMAGES)
    )
    assert out == f"<p>{kept}text</p>"


def test_cut_after_the_text_limit_closing_what_is_open() -> None:
    url = "https://other.example/a/long/path/that/must/stay/whole"
    words = "word " * MAX_TEXT
    out = description_html(
        f'<ul><li>a <a href="{url}"><b>{words}</b></a></li></ul><p>after</p>', BASE
    )
    assert out is not None and out.endswith("…</b></a></li></ul>") and "after" not in out
    assert f'<a href="{url}">' in out  # a cut inside a link never touches its URL
    text = out.replace(f'<a href="{url}">', "")
    for tag in ("<ul>", "<li>", "<b>", "</b>", "</a>", "</li>", "</ul>"):
        text = text.replace(tag, "")
    assert len(text) == MAX_TEXT + 1  # the limit, then the ellipsis
    assert description_html("<p>short</p>", BASE) == "<p>short</p>"  # nothing cut: no ellipsis


def test_too_much_markup_for_its_text_gives_none() -> None:
    url = "https://a.example/?" + "&" * 2000  # each & is 5 characters of HTML
    assert description_html(f'<a href="{url}">x</a>', BASE) is None
    assert description_html("x" + "<b>" * MAX_HTML, BASE) is None  # all closed at the end
    under = '<a href="https://a.example/">x</a>' * (MAX_HTML // 40)
    assert description_html(under, BASE) == under


def test_whitespace_runs_count_once() -> None:
    spaced = "a" + " \n\t " * 2000 + "b"
    assert description_html(spaced, BASE) == "a b"  # 3 characters of text: not cut
    code = "<pre>x\n    y</pre>"
    assert description_html(f"<p>a  \n b</p>{code}", BASE) == f"<p>a b</p>{code}"


def test_nothing_to_show_is_none() -> None:
    assert description_html("<script>x()</script><div> </div><br>", BASE) is None
    assert description_html('<img src="/a.png">', BASE) == '<img src="https://blog.example/a.png">'


def test_feeds_give_it_from_escaped_html_or_xhtml() -> None:
    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><title>t</title>
      <entry><title>X</title><link href="https://a.example/x"/><updated>2026-12-01T00:00:00Z</updated>
        <content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml"><h3>Head</h3>
          <p>A <a href="/y" onclick="z()">link</a> &amp; &lt;text&gt;</p></div></content></entry>
      <entry><title>Y</title><link href="https://a.example/y"/><updated>2026-11-01T00:00:00Z</updated>
        <content type="html">&lt;p&gt;Escaped &lt;em&gt;html&lt;/em&gt;&lt;/p&gt;</content></entry>
    </feed>"""
    first, second = parse_feed(atom).recent_posts
    assert first.description_html == (
        '<h3>Head</h3> <p>A <a href="https://a.example/y">link</a> &amp; &lt;text&gt;</p>'
    )
    assert second.description_html == "<p>Escaped <em>html</em></p>"


def test_stored_only_when_present() -> None:
    post = RecentPost("https://a.example/1", "T", "text", description_html="<p>text</p>")
    assert read_stored_post(stored_post(post)) == post
    assert "description_html" not in stored_post(post._replace(description_html=None))


def test_posts_files_clean_it_again() -> None:
    stored = {
        "link": "https://a.example/1",
        "title": "T",
        "description": "x",
        "description_html": '<p onclick="x()">x<script>y()</script></p>',  # a tampered row
    }
    doc = json.loads(render_posts(replace(feed(1), recent_posts=[stored])))
    assert doc["posts"][0]["description_html"] == "<p>x</p>"
