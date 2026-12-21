// A feed's posts as a list (an <ol class="posts">), shared by the preview and topic pages, whose
// scripts include this file. Everything comes from a posts file and is untrusted: text only ever
// goes in through textContent, and only http(s) URLs become links. A post's description_html
// (sanitized HTML) is parsed into an inert document and rebuilt element by element
// (`formatted`), never inserted as HTML.
const Posts = (() => {
  const el = (tag, cls, text) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text != null) e.textContent = text;
    return e;
  };
  const href = (url) => {
    try {
      const u = new URL(url);
      return u.protocol === "http:" || u.protocol === "https:" ? u.href : null;
    } catch { return null; }
  };
  const link = (url, text, cls) => {
    const h = href(url);
    if (!h) return el("span", cls, text);
    const a = el("a", cls, text);
    a.href = h;
    a.rel = "nofollow noopener";
    return a;
  };
  const line = (text) => String(text ?? "").replace(/\s+/g, " ").trim();
  // A description of n characters or more was cut when the feed was checked (mid-word): end it
  // at its last whole word, with an ellipsis.
  const cut = (text, n) => (text.length >= n
    ? (text.slice(0, n).replace(/\s*\S*$/, "") || text.slice(0, n - 1)) + "…" : text);
  // Only these elements are made again (every heading as h4, below the post's title), with
  // createElement and textContent; links and https images keep only their URL (and alt);
  // anything else keeps only its text, script and style not even that.
  const ALLOWED = { P: "p", H1: "h4", H2: "h4", H3: "h4", H4: "h4", H5: "h4", H6: "h4", UL: "ul",
    OL: "ol", LI: "li", BLOCKQUOTE: "blockquote", PRE: "pre", CODE: "code", STRONG: "strong",
    B: "strong", EM: "em", I: "em", U: "u", TABLE: "table", THEAD: "thead", TBODY: "tbody",
    TR: "tr", TH: "th", TD: "td", BR: "br" };
  const SKIPPED = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE"]);
  const image = (node) => {
    const src = href(node.getAttribute("src"));
    if (!src || !src.startsWith("https:")) return null;  // http: blocked on an https page
    const img = el("img");
    img.alt = node.getAttribute("alt") || "";
    img.loading = "lazy";
    // The browser's default referrer (this site's origin, never the page or the query): the
    // image's site sees where it is shown, and its hotlink protection applies.
    img.addEventListener("error", () => img.remove());  // gone or refused (hotlinking)
    img.src = src;
    return img;
  };
  // `mark` turns a text into what goes in its place (the preview marks highlighted words).
  const formatted = (source, mark) => {
    const copy = (from, to) => {
      for (const node of from.childNodes) {
        if (node.nodeType === Node.TEXT_NODE) to.append(mark(node.data));
        else if (node.nodeType !== Node.ELEMENT_NODE || SKIPPED.has(node.tagName)) continue;
        else if (node.tagName === "A") to.append(copy(node, link(node.getAttribute("href"), "", null)));
        else if (node.tagName === "IMG") {
          const img = image(node);
          if (img) to.append(img);
        } else if (ALLOWED[node.tagName]) to.append(copy(node, el(ALLOWED[node.tagName])));
        else copy(node, to);
      }
      return to;
    };
    const doc = new DOMParser().parseFromString(source, "text/html");
    return copy(doc.body, document.createDocumentFragment());
  };
  // Each post: its title (a link), date, and description_html, or else its plain description
  // cut at `excerpt` characters; `extra(post, item)` may add more to the item.
  const list = (posts, { excerpt, mark = (text) => text, extra = () => {} }) => {
    const out = el("ol", "posts");
    for (const post of posts) {
      const item = el("li");
      const ptitle = link(post.link, "", "ptitle");
      ptitle.append(mark(line(post.title) || post.link || "Untitled"));
      item.append(ptitle);
      if (post.date) {
        const t = el("time", null, post.date);
        t.dateTime = post.date;
        item.append(t);
      }
      const body = typeof post.description_html === "string" ? formatted(post.description_html, mark) : null;
      const text = line(Array.isArray(post.description) ? post.description.join(" ") : post.description);
      if (body && body.textContent.trim()) {
        const div = el("div", "pbody");
        div.append(body);
        item.append(div);
      } else if (text) {
        const p = el("p");
        p.append(mark(cut(text, excerpt)));
        item.append(p);
      }
      // the rest of the post is on the author's site: a link to it, by its domain
      const page = href(post.link);
      if (page) {
        const more = link(page, `Continue reading on ${new URL(page).hostname.replace(/^www\./, "")} →`, "pmore");
        item.append(more);
      }
      extra(post, item);
      out.append(item);
    }
    return out;
  };
  return { el, href, link, line, list };
})();
