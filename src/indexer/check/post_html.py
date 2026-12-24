"""A post's description as sanitized HTML (`RecentPost.description_html`): its structure
(paragraphs, headings, lists, quotes, code, tables, links) and bold, italic and underline,
nothing else: no images.

nh3 does the sanitizing with an allowlist: other elements keep only their text (scripts, styles
and the like lose it too), `href` is the only URL and must be http(s) (relative ones resolved
against the post's link), and no other attribute is kept. Its output is then cut after `limit`
characters of text (a whitespace run counts once, and is one space outside pre; at most
MAX_TEXT) and cleaned once more, so what is stored has always just come out of nh3 whatever the
cut does. A post whose result is longer than MAX_HTML characters gets none."""

import html
import re
from html.parser import HTMLParser

import nh3

MAX_SOURCE = 100_000  # characters of the feed's HTML read: the text kept is the start of it
MAX_TEXT = 250  # as much text as a stored description at most (`feed.MAX_EXCERPT`)
# Longer HTML (characters, so every script counts alike) is not kept at all: real posts stay well
# under it; markup that carries no text (thousands of empty links, unclosed tags, a URL of
# ampersands) can otherwise make hundreds of KB of it from MAX_TEXT characters of text.
MAX_HTML = 8000
TAGS = {
    *("p", "br", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "blockquote", "pre"),
    *("code", "a", "strong", "b", "em", "i", "u"),
    *("table", "thead", "tbody", "tr", "th", "td"),
}
# "*": none on other elements (nh3 would keep lang and title on any element)
ATTRIBUTES: dict[str, set[str]] = {"*": set(), "a": {"href"}}
# Dropped with their content: code, not text.
DROPPED = {"script", "style", "noscript", "template", "iframe", "object", "svg", "math", "title"}
VOID = {"br"}
_SPACES = re.compile(r"\s+")


def clean(source: str, base: str | None = None) -> str:
    """`source` with only the allowed elements and attributes (nh3); relative URLs resolved
    against `base`, or removed without one."""
    return nh3.clean(
        source,
        tags=TAGS,
        clean_content_tags=DROPPED,
        attributes=ATTRIBUTES,
        url_schemes={"http", "https"},
        link_rel=None,
        url_relative=("rewrite_with_base", base) if base else "deny",
    )


def description_html(source: str, base: str | None, limit: int = MAX_TEXT) -> str | None:
    """The start of a post's HTML `source`, sanitized and cut after `limit` characters of text
    (see the module); None if it has no text, is longer than MAX_HTML, or `limit`
    leaves no room for text before the "…"."""
    if limit < 2:
        return None
    cut = _Cut(min(limit, MAX_TEXT))
    cut.feed(clean(source[:MAX_SOURCE], base))
    cut.close()
    if not cut.text:
        return None
    out = clean(cut.result())
    return out if out and len(out) <= MAX_HTML else None


class _Cut(HTMLParser):
    """nh3's output (well-formed: every element closed) up to `limit` characters of text, with
    "…" where it was cut and the elements still open closed."""

    def __init__(self, limit: int) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.open: list[str] = []
        self.left, self.text, self.done, self.space = limit, False, False, True

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        kept = "".join(f' {k}="{html.escape(v)}"' for k, v in attrs if v is not None)
        self.out.append(f"<{tag}{kept}>")
        if tag not in VOID:
            self.open.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if not self.done and self.open and self.open[-1] == tag:
            self.out.append(f"</{self.open.pop()}>")

    def handle_data(self, data: str) -> None:
        if self.done:
            return
        if "pre" not in self.open:  # browsers show a run of whitespace as one space anyway
            data = _SPACES.sub(" ", data)
        for i, c in enumerate(data):
            if c.isspace():
                if self.space:
                    continue
                self.space = True
            else:
                self.space, self.text = False, True
            if self.left == 0:
                self.out.append(html.escape(data[:i].rstrip(), quote=False) + "…")
                self.done = True
                return
            self.left -= 1
        self.out.append(html.escape(data, quote=False))

    def result(self) -> str:
        return "".join(self.out) + "".join(f"</{tag}>" for tag in reversed(self.open))
