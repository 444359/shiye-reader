"""A tiny tolerant HTML tree builder, article extractor and sanitizer.

Only the standard library is used. The sanitizer is allow-list based: imported
web pages / EPUB chapters are never rendered with scripts, styles, event
handlers or unknown tags.
"""

from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import urljoin

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
}

# Tags dropped together with their subtree.
DROP_TAGS = {
    "script", "style", "iframe", "noscript", "svg", "canvas", "video", "audio",
    "form", "input", "button", "select", "textarea", "object", "embed",
    "template", "link", "meta", "base", "map", "area", "dialog", "source",
    "track", "frame", "frameset", "applet", "param",
}

ALLOWED_TAGS = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre",
    "code", "ul", "ol", "li", "dl", "dt", "dd", "strong", "b", "em", "i", "u",
    "s", "del", "ins", "sub", "sup", "span", "div", "section", "article",
    "figure", "figcaption", "img", "a", "table", "caption", "thead", "tbody",
    "tfoot", "tr", "td", "th", "ruby", "rt", "rp", "small", "mark", "abbr",
    "cite", "q", "time", "address", "details", "summary", "wbr",
}

BLOCK_START = {
    "address", "article", "aside", "blockquote", "details", "div", "dl",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
    "h4", "h5", "h6", "header", "hr", "main", "nav", "ol", "p", "pre",
    "section", "table", "ul",
}

AUTO_CLOSE = {
    "li": {"li"},
    "dt": {"dt", "dd"},
    "dd": {"dt", "dd"},
    "tr": {"tr"},
    "td": {"td", "th"},
    "th": {"td", "th"},
    "thead": {"thead", "tbody", "tfoot"},
    "tbody": {"thead", "tbody", "tfoot"},
    "tfoot": {"thead", "tbody", "tfoot"},
    "option": {"option"},
}

NOISE_TAGS = {"nav", "header", "footer", "aside", "menu", "menuitem"}

NOISE_TOKENS = {
    "comment", "comments", "footer", "header", "nav", "navbar", "navigation",
    "sidebar", "side", "related", "share", "social", "ads", "ad", "advert",
    "advertisement", "banner", "recommend", "toolbar", "menu", "breadcrumb",
    "breadcrumbs", "pagination", "pager", "copyright", "tags", "tag",
    "subscribe", "login", "popup", "modal", "hidden", "offscreen", "skip",
    "widget", "sponsor", "promo", "outbrain", "taboola",
}

REMOVABLE_EMPTY = {
    "span", "div", "section", "article", "p", "blockquote", "figure",
    "figcaption", "li", "ul", "ol", "a", "strong", "b", "em", "i", "u", "s",
    "small", "mark", "code", "pre", "h1", "h2", "h3", "h4", "h5", "h6",
}

BLOCK_TAGS = BLOCK_START | {
    "li", "td", "th", "figcaption", "pre", "blockquote", "h5", "h6", "dd",
    "dt", "caption", "summary",
}

IMAGE_SRC_KEYS = ("data-src", "data-original", "data-lazy-src", "data-actualsrc", "src")
ABS_URL_RE = re.compile(r"^(?:https?:)?//", re.I)
SAFE_SCHEME_RE = re.compile(r"^(?:https?:|mailto:)", re.I)
WS_RE = re.compile(r"[ \t\r\f\v\u00a0]+")


class Node:
    __slots__ = ("tag", "attrs", "children", "parent", "text")

    def __init__(self, tag=None, attrs=None, text=None, parent=None):
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Node] = []
        self.parent = parent
        self.text = text

    @property
    def is_text(self) -> bool:
        return self.tag is None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        if self.is_text:
            return f"Text({self.text[:20]!r})"
        return f"<{self.tag} {self.attrs}>"


class TreeBuilder(HTMLParser):
    """Builds a forgiving tree; mismatched tags are closed or ignored."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#document")
        self.stack = [self.root]

    def _append(self, node: Node) -> None:
        parent = self.stack[-1]
        node.parent = parent
        parent.children.append(node)

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        # Close an open <p> when a block starts (HTML implicit end tags).
        if tag == "p" or tag in BLOCK_START:
            while len(self.stack) > 1 and self.stack[-1].tag == "p":
                self.stack.pop()
        while len(self.stack) > 1 and self.stack[-1].tag in AUTO_CLOSE.get(tag, ()):
            self.stack.pop()
        if tag == "a":
            for i in range(len(self.stack) - 1, 0, -1):
                if self.stack[i].tag == "a":
                    del self.stack[i:]
                    break
        node = Node(tag, {k.lower(): (v if v is not None else "") for k, v in attrs})
        self._append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        tag = tag.lower()
        node = Node(tag, {k.lower(): (v if v is not None else "") for k, v in attrs})
        self._append(node)

    def handle_endtag(self, tag):
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if not data:
            return
        last = self.stack[-1].children[-1] if self.stack[-1].children else None
        if last is not None and last.is_text:
            last.text += data
        else:
            self._append(Node(text=data))

    def handle_comment(self, data):
        pass


def parse_html(text: str) -> Node:
    builder = TreeBuilder()
    try:
        builder.feed(text)
        builder.close()
    except Exception:
        pass
    return builder.root


def iter_elements(node: Node):
    for child in node.children:
        if child.is_text:
            continue
        yield child
        yield from iter_elements(child)


def text_content(node: Node) -> str:
    parts: list[str] = []
    stack = [node]
    while stack:
        cur = stack.pop()
        if cur.is_text:
            parts.append(cur.text)
        else:
            stack.extend(reversed(cur.children))
    return "".join(parts)


def _norm_text(s: str) -> str:
    return WS_RE.sub(" ", s).strip()


def text_len(node: Node) -> int:
    return len(_norm_text(text_content(node)))


def link_text_len(node: Node) -> int:
    total = 0
    for el in iter_elements(node):
        if el.tag == "a":
            total += text_len(el)
    return total


def image_count(node: Node) -> int:
    return sum(1 for el in iter_elements(node) if el.tag == "img")


def paragraph_count(node: Node) -> int:
    return sum(1 for el in iter_elements(node) if el.tag == "p")


def _ident_tokens(node: Node) -> set[str]:
    raw = (node.attrs.get("class", "") + " " + node.attrs.get("id", "")).lower()
    return {t for t in re.split(r"[^a-z0-9\u4e00-\u9fff]+", raw) if t}


def is_noisy(node: Node) -> bool:
    return bool(_ident_tokens(node) & NOISE_TOKENS)


PAGE_WORDS = ("上一页", "下一页", "上页", "下页", "首页", "末页")


def is_pagination_block(node: Node) -> bool:
    if node.is_text or text_len(node) > 320:
        return False
    links = [el for el in iter_elements(node) if el.tag == "a"]
    if not links:
        return False
    page_links = 0
    link_len = 0
    for link in links:
        text = _norm_text(text_content(link))
        link_len += len(text)
        if any(word in text for word in PAGE_WORDS) or text.lower() == "next":
            page_links += 1
    if not page_links:
        return False
    ratio = link_len / max(text_len(node), 1)
    return page_links >= 2 or ratio > 0.35


def is_site_footer(node: Node) -> bool:
    if node.is_text:
        return False
    text = _norm_text(text_content(node))
    if len(text) > 90:
        return False
    return (
        text in ("【打 印】", "【打印】")
        or "【来源：" in text
        or "【來源：" in text
    )


def strip_noise(node: Node) -> None:
    """Remove navigation/comment/share blocks from the content subtree."""
    for child in list(node.children):
        if child.is_text:
            continue
        if child.tag in NOISE_TAGS:
            node.children.remove(child)
            continue
        if is_pagination_block(child):
            node.children.remove(child)
            continue
        if is_site_footer(child):
            node.children.remove(child)
            continue
        noisy = is_noisy(child)
        if noisy:
            tl = text_len(child)
            ld = link_text_len(child) / max(tl, 1)
            if tl < 80 or ld > 0.55:
                node.children.remove(child)
                continue
        strip_noise(child)


def _escape_attr(value: str) -> str:
    return escape(value, quote=True)


def serialize(node: Node, out: list[str] | None = None) -> str:
    if out is None:
        out = []
    if node.is_text:
        out.append(escape(node.text, quote=False))
        return "".join(out)
    tag = node.tag
    attrs = ""
    if node.attrs:
        attrs = "".join(f' {k}="{_escape_attr(str(v))}"' for k, v in node.attrs.items() if v != "")
    out.append(f"<{tag}{attrs}>")
    if tag in VOID_TAGS:
        return "".join(out)
    for child in node.children:
        serialize(child, out)
    out.append(f"</{tag}>")
    if tag in BLOCK_TAGS:
        out.append("\n")
    return "".join(out)


def serialize_children(node: Node) -> str:
    out: list[str] = []
    for child in node.children:
        serialize(child, out)
    return "".join(out).strip()


def to_plain_text(node: Node) -> str:
    raw: list[str] = []

    def walk(cur: Node) -> None:
        if cur.is_text:
            raw.append(cur.text)
            return
        block = cur.tag in BLOCK_TAGS or cur.tag == "br"
        if block:
            raw.append("\n")
        for child in cur.children:
            walk(child)
        if block:
            raw.append("\n")

    walk(node)
    lines = []
    for line in "".join(raw).split("\n"):
        line = _norm_text(line)
        if line:
            lines.append(line)
    return "\n".join(lines)


def count_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def extract_title(root: Node) -> str:
    # An article <h1> is usually the cleanest title. Skip site chrome.
    for el in iter_elements(root):
        if el.tag != "h1" or text_len(el) < 2:
            continue
        parent = el.parent
        in_chrome = False
        while parent is not None:
            if parent.tag in ("header", "nav", "footer", "aside"):
                in_chrome = True
                break
            parent = parent.parent
        if in_chrome:
            continue
        title = _norm_text(text_content(el))
        if 2 <= len(title) <= 160:
            return title
    for el in iter_elements(root):
        if el.tag == "meta":
            prop = (el.attrs.get("property") or el.attrs.get("name") or "").lower()
            if prop in ("og:title", "twitter:title") and el.attrs.get("content", "").strip():
                return _clean_title(_norm_text(el.attrs["content"]))
    for el in iter_elements(root):
        if el.tag == "title" and text_len(el) >= 2:
            return _clean_title(_norm_text(text_content(el)))
    return ""


def _clean_title(title: str) -> str:
    title = _norm_text(title)
    if len(title) <= 4:
        return title
    for sep in (" | ", " - ", " — ", " – ", " _ ", "_"):
        if sep in title:
            parts = [p.strip() for p in title.split(sep) if p.strip()]
            if len(parts) >= 2:
                candidate = max(parts, key=len)
                if len(candidate) >= 4:
                    return candidate
    return title


AUTHOR_LINE_RE = re.compile(r"作\s*者\s*[:：]\s*([^\s，。！？、|｜【（(]{1,24})")
BYLINE_PREFIX_RE = re.compile(r"^\s*(?:文|撰文|作者|by)\s*[/／:：]?\s*", re.I)


def _clean_byline(text: str) -> str:
    text = BYLINE_PREFIX_RE.sub("", text or "")
    text = re.split(r"[·|｜]", text)[0].strip()
    text = BYLINE_PREFIX_RE.sub("", text)
    return text.strip()[:80]


def extract_author(root: Node) -> str:
    # Visible bylines first: meta[name=author] is often the site name.
    for el in iter_elements(root):
        if (el.attrs.get("rel") or "").lower() == "author":
            value = _norm_text(text_content(el))
            if value:
                return value[:80]
    for el in iter_elements(root):
        if el.tag != "a":
            continue
        href = (el.attrs.get("href") or "").lower()
        if "/author/" not in href and "/authors/" not in href:
            continue
        value = _norm_text(text_content(el))
        if 1 < len(value) <= 60:
            return value[:80]
    for el in iter_elements(root):
        ident = (el.attrs.get("class", "") + " " + el.attrs.get("id", "")).lower()
        if "author" not in ident and "byline" not in ident and "zuozhe" not in ident:
            continue
        text = _norm_text(text_content(el))
        match = AUTHOR_LINE_RE.search(text)
        if match:
            return match.group(1).strip()[:80]
        if 1 < len(text) <= 60:
            cleaned = _clean_byline(text)
            if cleaned:
                return cleaned
    for el in iter_elements(root):
        if el.tag not in ("p", "div", "span", "a", "li", "td", "strong", "b"):
            continue
        text = _norm_text(text_content(el))
        if not (4 <= len(text) <= 80):
            continue
        match = AUTHOR_LINE_RE.search(text)
        if match:
            return match.group(1).strip()[:80]
    meta_author = ""
    for el in iter_elements(root):
        if el.tag != "meta":
            continue
        prop = (el.attrs.get("property") or "").lower()
        if prop in ("article:author", "og:article:author"):
            value = _norm_text(el.attrs.get("content", ""))
            if value:
                return value[:80]
    for el in iter_elements(root):
        if el.tag == "meta" and (el.attrs.get("name") or "").lower() == "author":
            value = _norm_text(el.attrs.get("content", ""))
            if value:
                meta_author = value[:80]
    return meta_author


def extract_cover_url(root: Node) -> str:
    """Best-effort social cover image for the shelf."""
    for el in iter_elements(root):
        if el.tag == "meta":
            prop = (el.attrs.get("property") or el.attrs.get("name") or "").lower()
            if prop in ("og:image", "og:image:url", "twitter:image", "twitter:image:src"):
                value = (el.attrs.get("content") or "").strip()
                if value:
                    return value
    for el in iter_elements(root):
        if el.tag == "link" and "image_src" in (el.attrs.get("rel") or "").lower():
            value = (el.attrs.get("href") or "").strip()
            if value:
                return value
    return ""


def _is_abs_url(src: str) -> bool:
    return bool(ABS_URL_RE.match(src))


def find_content(root: Node) -> Node:
    """Pick the densest plausible article container."""
    body = next((el for el in iter_elements(root) if el.tag == "body"), None)
    fallback = body or root

    best: Node | None = None
    best_score = -1e18
    depth_map: dict[int, int] = {}

    def walk(node: Node, depth: int) -> None:
        nonlocal best, best_score
        depth_map[id(node)] = depth
        for child in node.children:
            if child.is_text:
                continue
            if child.tag in DROP_TAGS or child.tag in NOISE_TAGS:
                continue
            walk(child, depth + 1)

    walk(root, 0)

    for el in iter_elements(root):
        if el.tag not in ("article", "main", "section", "div", "td", "body"):
            continue
        tl = text_len(el)
        if tl < 80:
            continue
        ll = link_text_len(el)
        link_ratio = ll / max(tl, 1)
        score = (
            tl
            + paragraph_count(el) * 80
            + image_count(el) * 90
            - link_ratio * 2200
            - depth_map.get(id(el), 0) * 8
        )
        ident = (el.attrs.get("id", "") + " " + el.attrs.get("class", "")).lower()
        if el.tag == "article":
            score += 120
        if el.tag == "main":
            score += 80
        if "js_content" in ident or "articlebody" in ident or "article-body" in ident:
            score += 400
        if is_noisy(el):
            score -= 150
        if score > best_score:
            best_score = score
            best = el

    if best is None or text_len(best) < 180:
        return fallback
    return best


class SanitizeResult:
    __slots__ = ("headings", "images")

    def __init__(self):
        self.headings: list[dict] = []
        self.images: list[tuple[Node, str]] = []


def sanitize(
    root: Node,
    *,
    base_url: str = "",
    base_ref: str = "",
    image_resolver=None,
    link_resolver=None,
    collect_images: bool = False,
    heading_prefix: str = "sec",
    allow_fragments: bool = False,
    keep_ids: bool = False,
) -> SanitizeResult:
    """Mutate the tree into safe reading HTML. Returns headings + image nodes."""
    result = SanitizeResult()

    def clean_children(node: Node) -> list[Node]:
        kept: list[Node] = []
        for child in list(node.children):
            if child.is_text:
                kept.append(child)
                continue
            tag = child.tag
            if tag in DROP_TAGS:
                continue
            if tag not in ALLOWED_TAGS:
                # Unknown wrapper: keep its content, drop the tag itself.
                for gc in clean_children(child):
                    gc.parent = node
                    kept.append(gc)
                continue

            child.children = clean_children(child)
            new_attrs: dict[str, str] = {}

            if tag == "img":
                src = ""
                for key in IMAGE_SRC_KEYS:
                    value = (child.attrs.get(key) or "").strip()
                    if value:
                        src = value
                        break
                if not src or src.lower().startswith("data:"):
                    continue
                if src.startswith("//"):
                    src = "https:" + src
                if image_resolver is not None:
                    resolved = image_resolver(src, base_ref)
                    if not resolved:
                        continue
                    src = resolved
                else:
                    if not _is_abs_url(src):
                        if not base_url:
                            continue
                        src = urljoin(base_url, src)
                    if not _is_abs_url(src):
                        continue
                new_attrs["src"] = src
                alt = (child.attrs.get("alt") or child.attrs.get("title") or "").strip()
                if alt:
                    new_attrs["alt"] = alt[:300]
                for dim in ("width", "height"):
                    value = (child.attrs.get(dim) or "").strip()
                    if value.isdigit() and int(value) <= 20000:
                        new_attrs[dim] = value
                new_attrs["loading"] = "lazy"
                new_attrs["decoding"] = "async"
                new_attrs["referrerpolicy"] = "no-referrer"
                if collect_images:
                    result.images.append((child, src))
            elif tag == "a":
                href = (child.attrs.get("href") or "").strip()
                if href:
                    if link_resolver is not None:
                        href = link_resolver(href, base_ref) or ""
                    elif href.startswith("#"):
                        href = "" if not allow_fragments else href
                    elif not _is_abs_url(href):
                        href = urljoin(base_url, href) if base_url else ""
                if href.startswith("#") and allow_fragments:
                    new_attrs["href"] = href
                elif href and SAFE_SCHEME_RE.match(href):
                    new_attrs["href"] = href
                    new_attrs["target"] = "_blank"
                    new_attrs["rel"] = "noopener noreferrer"
                else:
                    # Keep the text, drop the link.
                    for gc in child.children:
                        gc.parent = node
                    for gc in child.children:
                        kept.append(gc)
                    continue
            elif tag in ("td", "th"):
                for dim in ("colspan", "rowspan"):
                    value = (child.attrs.get(dim) or "").strip()
                    if value.isdigit() and 1 <= int(value) <= 100:
                        new_attrs[dim] = value
            elif tag == "ol":
                start = (child.attrs.get("start") or "").strip()
                if start.isdigit():
                    new_attrs["start"] = start

            if keep_ids and tag not in ("h1", "h2", "h3", "h4"):
                original_id = (child.attrs.get("id") or "").strip()
                if re.fullmatch(r"[A-Za-z][\w:.\-]{0,80}", original_id):
                    new_attrs["id"] = original_id

            if tag in ("h1", "h2", "h3", "h4"):
                heading_text = _norm_text(text_content(child))
                if heading_text:
                    hid = f"{heading_prefix}-{len(result.headings)}"
                    new_attrs["id"] = hid
                    result.headings.append(
                        {"id": hid, "title": heading_text[:120], "level": int(tag[1])}
                    )

            child.attrs = new_attrs

            if tag in REMOVABLE_EMPTY:
                has_media = any(el.tag == "img" for el in iter_elements(child))
                if not has_media and not _norm_text(text_content(child)):
                    continue
            kept.append(child)
        return kept

    root.children = clean_children(root)
    for child in root.children:
        child.parent = root
    return result


def extract_images_from_css(text: str) -> list[str]:
    """Best-effort: CSS background images are not imported, but inline
    `style="background-image:url(...)"` is common in WeChat articles."""
    urls = []
    for match in re.finditer(r"url\(\s*['\"]?([^'\")]+)['\"]?\s*\)", text or ""):
        urls.append(match.group(1).strip())
    return urls
