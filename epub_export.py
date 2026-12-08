"""Export a shelf book as a standards-compliant EPUB 3 file.

This is the offline bridge for iPhone / iPad: download the EPUB in Safari,
open it in Apple Books (or any EPUB reader), and the whole book works without
the computer being online.
"""

from __future__ import annotations

import html
import io
import mimetypes
import re
import time
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape as xml_escape

import store

VOID_RE = re.compile(r"<(img|br|hr|source|area|col|embed|input|link|meta)([^>]*?)(?<!/)>", re.I)
LOCAL_ASSET_RE = re.compile(r'src="(?:/assets/[0-9]{14}-[0-9a-f]{6}/)?([^"/]+)"', re.I)
REMOTE_SRC_RE = re.compile(r'\ssrc="(?:https?:)?//[^"]*"', re.I)
NAMED_ENTITIES = {
    "nbsp": "&#160;",
    "mdash": "&#8212;",
    "ndash": "&#8211;",
    "hellip": "&#8230;",
    "ldquo": "&#8220;",
    "rdquo": "&#8221;",
    "lsquo": "&#8216;",
    "rsquo": "&#8217;",
    "middot": "&#183;",
    "times": "&#215;",
    "copy": "&#169;",
}

STYLE = """\
body { margin: 0; padding: 1.2em 1.4em; font-family: serif; line-height: 1.85; color: #2c2620; }
h1, h2, h3 { line-height: 1.4; font-weight: 600; }
p { margin: 0.7em 0; text-indent: 2em; }
img { max-width: 100%; height: auto; display: block; margin: 1em auto; }
.comic-page { text-align: center; break-inside: avoid; }
.comic-page img { margin: 0 auto; }
blockquote { margin: 1em 0; padding-left: 1em; border-left: 3px solid #b08a5a; color: #555; }
"""


def _chapter_body(book: dict, index: int) -> str:
    raw = store.read_chapter_html(book, index)
    if not raw:
        text = store.read_chapter_text(book, index)
        return "".join(f"<p>{xml_escape(line)}</p>" for line in text.splitlines() if line.strip())
    body = LOCAL_ASSET_RE.sub(r'src="../assets/\1"', raw)
    # Remote images cannot work offline; leave the alt text by dropping the tag.
    body = REMOTE_SRC_RE.sub("", body)
    for name, value in NAMED_ENTITIES.items():
        body = body.replace(f"&{name};", value)
    body = VOID_RE.sub(r"<\1\2/>", body)
    wrapped = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><meta charset="utf-8"/>'
        '<title>正文</title></head><body><div>' + body + "</div></body></html>"
    )
    try:
        ET.fromstring(wrapped)
        return body
    except ET.ParseError:
        text = store.read_chapter_text(book, index)
        return "".join(f"<p>{xml_escape(line)}</p>" for line in text.splitlines() if line.strip())


def _xhtml(title: str, body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN">\n'
        '<head><meta charset="utf-8"/><title>' + xml_escape(title) + "</title>"
        '<link rel="stylesheet" type="text/css" href="../style.css"/></head>\n'
        "<body><div class=\"chapter\">" + body + "</div></body></html>\n"
    )


def _asset_media(name: str) -> str:
    ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return ctype


def build_epub(book: dict) -> bytes:
    chapters = book.get("chapters") or []
    if not chapters:
        raise ValueError("这本书没有章节")
    book_id = book["id"]
    assets_dir = store.book_dir(book_id) / "assets"
    assets = sorted(path for path in assets_dir.iterdir() if path.is_file()) if assets_dir.is_dir() else []
    asset_map = {path.name: path for path in assets}

    cover_name = ""
    cover = book.get("cover") or ""
    if cover:
        cover_name = cover.rsplit("/", 1)[-1]
        if cover_name not in asset_map:
            cover_name = ""

    chapters_out = []
    for index, chapter in enumerate(chapters):
        title = chapter.get("title") or f"第 {index + 1} 章"
        chapters_out.append((title, _xhtml(title, _chapter_body(book, index))))

    modified = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    title = book.get("title") or "未命名"
    author = book.get("author") or ""

    manifest = [
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
    ]
    spine = []
    for index, (chapter_title, _) in enumerate(chapters_out):
        manifest.append(
            f'<item id="ch{index}" href="chapters/{index}.xhtml" '
            'media-type="application/xhtml+xml"/>'
        )
        spine.append(f'<itemref idref="ch{index}"/>')
    for index, path in enumerate(assets):
        media = _asset_media(path.name)
        if media.startswith("image/") or media == "application/octet-stream":
            extra = ""
            if path.name == cover_name:
                extra = ' properties="cover-image"'
            manifest.append(
                f'<item id="img{index}" href="assets/{xml_escape(path.name)}" '
                f'media-type="{media}"{extra}/>'
            )

    nav_items = "\n".join(
        f'<li><a href="chapters/{index}.xhtml">{xml_escape(name)}</a></li>'
        for index, (name, _) in enumerate(chapters_out)
    )
    nav = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE html>\n'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="zh-CN">'
        '<head><meta charset="utf-8"/><title>' + xml_escape(title) + "</title></head>"
        '<body><nav epub:type="toc" id="toc"><h1>' + xml_escape(title) + "</h1><ol>"
        + nav_items + "</ol></nav></body></html>"
    )

    creator = f"<dc:creator>{xml_escape(author)}</dc:creator>" if author else ""
    opf = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
        'unique-identifier="bookid">\n'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'<dc:identifier id="bookid">urn:shiye:{book_id}</dc:identifier>\n'
        f"<dc:title>{xml_escape(title)}</dc:title>\n"
        f"<dc:language>zh-CN</dc:language>\n"
        f"{creator}\n"
        f'<meta property="dcterms:modified">{modified}</meta>\n'
        "</metadata>\n<manifest>\n" + "\n".join(manifest) + "\n</manifest>\n"
        "<spine>\n" + "\n".join(spine) + "\n</spine>\n</package>\n"
    )

    container = (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" '
        'media-type="application/oebps-package+xml"/></rootfiles></container>'
    )

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/content.opf", opf, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav, compress_type=zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/style.css", STYLE, compress_type=zipfile.ZIP_DEFLATED)
        for index, (_, body) in enumerate(chapters_out):
            zf.writestr(
                f"OEBPS/chapters/{index}.xhtml", body, compress_type=zipfile.ZIP_DEFLATED
            )
        for path in assets:
            zf.write(path, f"OEBPS/assets/{path.name}", compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue()
