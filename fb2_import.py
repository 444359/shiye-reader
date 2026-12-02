"""FB2 (FictionBook 2) import: sections as chapters, cover image."""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET

import assets_local
import bookbuild


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _text(node: ET.Element) -> str:
    return " ".join("".join(node.itertext()).split())


def _metadata(root: ET.Element) -> dict[str, str]:
    meta = {"title": "", "author": ""}
    for node in root.iter():
        if _local(node.tag) == "book-title" and not meta["title"]:
            meta["title"] = _text(node)
        elif _local(node.tag) == "author" and not meta["author"]:
            parts = []
            for child in node:
                if _local(child.tag) in ("first-name", "middle-name", "last-name", "nickname"):
                    parts.append(_text(child))
            meta["author"] = " ".join(part for part in parts if part)
    return meta


def _cover_url(root: ET.Element, book_id: str) -> str:
    href = ""
    for node in root.iter():
        if _local(node.tag) == "coverpage":
            for image in node.iter():
                if _local(image.tag) == "image":
                    href = (image.get("{http://www.w3.org/1999/xlink}href") or "").lstrip("#")
                    break
    if not href:
        return ""
    for node in root.iter():
        if _local(node.tag) != "binary":
            continue
        if (node.get("id") or "") != href:
            continue
        try:
            raw = base64.b64decode("".join((node.text or "").split()))
        except (ValueError, TypeError):
            return ""
        ctype = node.get("content-type") or ""
        ext = assets_local.detect_ext(raw, ctype) or "jpg"
        return assets_local.save_asset(book_id, raw, ext, "fb2:" + href)
    return ""


def _section_text(section: ET.Element) -> str:
    parts: list[str] = []
    for child in section:
        tag = _local(child.tag)
        if tag in ("section", "title"):
            continue
        if tag in ("p", "subtitle", "text-author", "date"):
            parts.append(_text(child))
        elif tag == "empty-line":
            parts.append("")
        elif tag in ("poem", "stanza", "cite", "epigraph"):
            for line in child.iter():
                if _local(line.tag) == "v":
                    parts.append(_text(line))
            for line in child:
                if _local(line.tag) == "p":
                    parts.append(_text(line))
    return "\n".join(part for part in parts if part)


def parse(data: bytes, book_id: str = "") -> tuple[list[tuple[str, str]], dict[str, str], str]:
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise bookbuild.ImportFailed("这个 FB2 文件无法解析") from exc

    meta = _metadata(root)
    cover = _cover_url(root, book_id) if book_id else ""
    sections: list[tuple[str, str]] = []

    def walk(section: ET.Element, inherited: str = "") -> None:
        title = ""
        for child in section:
            if _local(child.tag) == "title":
                title = _text(child)
                break
        body = _section_text(section)
        if body.strip():
            sections.append((title or inherited or "正文", body))
        for child in section:
            if _local(child.tag) == "section":
                walk(child, title or inherited)

    bodies = [node for node in root.iter() if _local(node.tag) == "body"]
    for body in bodies:
        for child in body:
            if _local(child.tag) == "section":
                walk(child)
    if not sections:
        raise bookbuild.ImportFailed("这个 FB2 里没有找到可读的章节")
    return sections, meta, cover
