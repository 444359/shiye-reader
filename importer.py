"""Import a web article: fetch, follow pagination, extract the body, localize images."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

import assets_local
import bookbuild
import htmlutil
import net
import store

MAX_PAGES = 12
PAGE_WORDS = ("下一页", "下一頁", "下页", "下頁")


def _domain(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _find_next_page(root: htmlutil.Node, base_url: str) -> str:
    base_host = urlparse(base_url).netloc.lower()
    for el in htmlutil.iter_elements(root):
        if el.tag == "link":
            rel = (el.attrs.get("rel") or "").lower()
            href = (el.attrs.get("href") or "").strip()
            if "next" in rel and href:
                absolute = urljoin(base_url, href)
                if urlparse(absolute).netloc.lower() == base_host:
                    return absolute
    for el in htmlutil.iter_elements(root):
        if el.tag != "a":
            continue
        text = htmlutil._norm_text(htmlutil.text_content(el))
        if not (any(word in text for word in PAGE_WORDS) or text.lower() == "next"):
            continue
        href = (el.attrs.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = urljoin(base_url, href)
        if urlparse(absolute).netloc.lower() != base_host:
            continue
        if absolute != base_url:
            return absolute
    return ""


def _strip_repeated_header(content: htmlutil.Node, title: str) -> None:
    """Continuation pages usually repeat the book title/byline; drop that chrome."""
    for el in list(htmlutil.iter_elements(content)):
        if el.tag == "h1" and htmlutil._norm_text(htmlutil.text_content(el)) == title:
            if el.parent and el in el.parent.children:
                el.parent.children.remove(el)
            continue
        text = htmlutil._norm_text(htmlutil.text_content(el))
        if not text or len(text) > 90:
            continue
        if text.startswith("作者：") or text.startswith("作者:"):
            if el.parent and el in el.parent.children:
                el.parent.children.remove(el)
        elif el.tag == "a" and text in ("目 录", "目录"):
            if el.parent and el in el.parent.children:
                el.parent.children.remove(el)


def _extract_page(text: str, page_url: str, page_no: int, drop_title: str = "") -> dict:
    root = htmlutil.parse_html(text)
    page = {
        "title": htmlutil.extract_title(root),
        "author": htmlutil.extract_author(root),
        "cover": htmlutil.extract_cover_url(root),
        "next": _find_next_page(root, page_url),
    }
    content = htmlutil.find_content(root)
    if drop_title:
        _strip_repeated_header(content, drop_title)
    htmlutil.strip_noise(content)
    page["content"] = content
    page["result"] = htmlutil.sanitize(
        content,
        base_url=page_url,
        collect_images=True,
        heading_prefix=f"sec{page_no}-",
    )
    page["html"] = htmlutil.serialize_children(content)
    page["text"] = htmlutil.to_plain_text(content)
    return page


def import_url(raw_url: str) -> dict:
    url = net.normalize_url(raw_url)
    final_url, ctype, body = net.fetch(url)
    ctype_l = (ctype or "").lower()
    if ctype_l and "html" not in ctype_l and "xml" not in ctype_l:
        if not body[:512].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            raise bookbuild.ImportFailed(f"这个链接返回的不是网页（{ctype_l}）")

    identity = "url:" + final_url
    duplicate = store.find_duplicate(identity)
    if duplicate:
        raise bookbuild.DuplicateFound(
            duplicate["id"], duplicate.get("title") or "已在书架", duplicate.get("chapterCount", 0)
        )

    book_id = store.new_book_id()
    page_url = final_url
    page_ctype = ctype
    page_body = body
    page_no = 0
    seen: set[str] = set()
    title = ""
    author = ""
    cover_href = ""
    cover_base = final_url
    parts: list[str] = []
    texts: list[str] = []
    headings: list[dict] = []
    image_count = 0

    while page_url and page_no < MAX_PAGES and page_url not in seen:
        seen.add(page_url)
        page_text = net.decode_html(page_body, page_ctype)
        page = _extract_page(
            page_text,
            page_url,
            page_no,
            drop_title=title if page_no > 0 else "",
        )
        if not title:
            title = page["title"]
        if not author:
            author = page["author"]
        if not cover_href:
            cover_href = page["cover"]
            cover_base = page_url
        if page["result"].images:
            assets_local.localize_images(
                book_id, page["result"].images, referer=page_url
            )
            image_count += len(page["result"].images)
        page_html = htmlutil.serialize_children(page["content"])
        page_plain = htmlutil.to_plain_text(page["content"])
        if page_html and page_plain and page_plain not in texts:
            parts.append(page_html)
            texts.append(page_plain)
            for heading in page["result"].headings:
                if not any(item.get("title") == heading.get("title") for item in headings):
                    headings.append(heading)

        next_url = page["next"]
        if not next_url or page_no + 1 >= MAX_PAGES or next_url in seen:
            break
        try:
            next_final, next_ctype, next_body = net.fetch(next_url, referer=page_url)
        except net.FetchError:
            break
        if next_ctype and "html" not in next_ctype.lower():
            break
        page_url = next_final or next_url
        page_ctype = next_ctype
        page_body = next_body
        page_no += 1

    chapter_html = "\n".join(parts)
    plain = "\n\n".join(texts)
    chars = htmlutil.count_chars(plain)
    if chars < 80 and image_count == 0:
        raise bookbuild.ImportFailed(
            "没有提取到正文。这个页面可能需要 JavaScript 渲染，或者禁止了抓取。"
        )
    if not chapter_html.strip():
        raise bookbuild.ImportFailed("没有提取到可读的正文内容")

    cover_url = ""
    if cover_href:
        cover_url = assets_local.download_one(
            book_id, urljoin(cover_base, cover_href), referer=cover_base
        )

    if not title:
        path = urlparse(final_url).path.rstrip("/").split("/")[-1]
        title = path.replace("-", " ").replace("_", " ") or _domain(final_url) or "网页文章"
    title = re.sub(r"\s+", " ", title).strip()

    book = bookbuild.create_book(
        title=title,
        author=author,
        source={
            "type": "web",
            "label": _domain(final_url) or "网页",
            "url": final_url,
            "identity": identity,
        },
        chapters=[
            {
                "title": "正文",
                "html": chapter_html,
                "text": plain,
                "headings": headings,
            }
        ],
        book_id=book_id,
    )
    if cover_url:
        book["cover"] = cover_url
        store.save_book(book)
    return book
