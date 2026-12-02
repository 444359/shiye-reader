"""DOCX import: Word paragraphs, heading styles, core metadata."""

from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET

import bookbuild
import text_import

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_PARAGRAPH = 2000


def _text_of(paragraph: ET.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == W + "t":
            parts.append(node.text or "")
        elif node.tag == W + "tab":
            parts.append("\t")
        elif node.tag in (W + "br", W + "cr"):
            parts.append("\n")
    return "".join(parts).strip()


def _style_level(paragraph: ET.Element, styles: dict[str, str]) -> int:
    ppr = paragraph.find(W + "pPr")
    if ppr is None:
        return 0
    outline = ppr.find(W + "outlineLvl")
    if outline is not None:
        try:
            return int(outline.get(W + "val", "9")) + 1
        except ValueError:
            pass
    style = ppr.find(W + "pStyle")
    if style is None:
        return 0
    style_id = (style.get(W + "val") or "").strip()
    name = (styles.get(style_id) or style_id).lower()
    if "heading" in name or "标题" in name or re.fullmatch(r"[1-9]", name):
        match = re.search(r"(\d+)", name)
        return int(match.group(1)) if match else 1
    return 0


def _load_styles(archive: zipfile.ZipFile) -> dict[str, str]:
    styles: dict[str, str] = {}
    try:
        root = ET.fromstring(archive.read("word/styles.xml"))
    except (KeyError, ET.ParseError):
        return styles
    for style in root.iter(W + "style"):
        style_id = (style.get(W + "styleId") or "").strip()
        name_node = style.find(W + "name")
        if style_id and name_node is not None:
            styles[style_id] = (name_node.get(W + "val") or "").strip()
    return styles


def _metadata(archive: zipfile.ZipFile) -> dict[str, str]:
    meta = {"title": "", "author": ""}
    try:
        root = ET.fromstring(archive.read("docProps/core.xml"))
    except (KeyError, ET.ParseError):
        return meta
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1].lower()
        value = (node.text or "").strip()
        if not value:
            continue
        if tag == "title" and not meta["title"]:
            meta["title"] = value
        elif tag == "creator" and not meta["author"]:
            meta["author"] = value
    return meta


def parse(data: bytes) -> tuple[list[tuple[str, str]], dict[str, str]]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise bookbuild.ImportFailed("这个 DOCX 文件已损坏") from exc
    with archive:
        try:
            document = ET.fromstring(archive.read("word/document.xml"))
        except KeyError as exc:
            raise bookbuild.ImportFailed("这个文件不是标准的 DOCX（缺少正文）") from exc
        except ET.ParseError as exc:
            raise bookbuild.ImportFailed("DOCX 的正文格式有误") from exc

        styles = _load_styles(archive)
        meta = _metadata(archive)

    sections: list[tuple[str, list[str]]] = []
    title = ""
    buffer: list[str] = []
    found_heading = False
    paragraphs = 0

    def flush() -> None:
        if any(line.strip() for line in buffer):
            sections.append((title or "正文", list(buffer)))
            buffer.clear()

    for paragraph in document.iter(W + "p"):
        line = _text_of(paragraph)
        if not line:
            continue
        paragraphs += 1
        if paragraphs > MAX_PARAGRAPH * 20:
            break
        level = _style_level(paragraph, styles)
        if level and len(line) <= text_import.MAX_HEADING_LEN:
            found_heading = True
            flush()
            title = line
        else:
            buffer.append(line)
    flush()

    if found_heading and len(sections) > 1:
        return [(name, "\n".join(lines_)) for name, lines_ in sections], meta

    body = "\n".join(lines_ for _, lines_ in sections for lines_ in lines_)
    if not body.strip():
        raise bookbuild.ImportFailed("这个 DOCX 里没有可读的文字")
    meta_title = meta.get("title", "")
    if body.strip() == meta_title:
        return [("正文", body)], meta
    return text_import.split_sections(body), meta
