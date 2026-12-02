"""Plain text / Markdown import with automatic chapter splitting."""

from __future__ import annotations

import hashlib
import html
import re

import bookbuild
import net

CHAPTER_UNITS = "章节卷回部集篇话册"
NUMERALS = "0-9零〇一二三四五六七八九十百千万两"
CHAPTER_RE = re.compile(
    r"^\s*[【\[（(]?\s*(?:"
    rf"第[{NUMERALS}]+[{CHAPTER_UNITS}]"
    r"|序章|楔子|引子|前言|序言|序\s*[:：]|尾声|后记|终章|大结局|番外|外传"
    r"|chapter\s+\d+|part\s+\d+|volume\s+\d+"
    r")",
    re.I,
)
MD_HEADING_RE = re.compile(r"^\s{0,3}(#{1,3})\s+(.+?)\s*$")
CHUNK_SIZE = 12000
MAX_HEADING_LEN = 60
# A heading never follows a half-finished sentence. These are the characters
# that make a line look finished; "：" "，" "；" deliberately stay out.
TERMINAL_CHARS = "。！？!?….\"'”’』」）)】]》>"


def _clean_md_inline(text: str) -> str:
    text = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"[*_`~]{1,3}", "", text)
    return text


def is_chapter_heading(line: str, prev_line: str = "", prev_was_heading: bool = False) -> bool:
    """Whether a stripped line starts a new chapter.

    Body text sometimes begins a line with "第二十六节记载：" because the
    source wrapped a sentence there. If the previous line has no sentence
    ending, treat the candidate as a continuation instead of a heading.
    """
    if not line or len(line) > MAX_HEADING_LEN:
        return False
    if not CHAPTER_RE.match(line):
        return False
    if prev_line and not prev_was_heading:
        if prev_line[-1] not in TERMINAL_CHARS:
            return False
    return True


def _split_txt(text: str) -> list[tuple[str, str]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sections: list[tuple[str, list[str]]] = []
    title = ""
    buffer: list[str] = []
    found_heading = False
    prev_line = ""
    prev_heading = False

    def flush() -> None:
        if any(line.strip() for line in buffer):
            sections.append((title or "正文", list(buffer)))
            buffer.clear()

    for line in lines:
        stripped = line.strip()
        if is_chapter_heading(stripped, prev_line, prev_heading):
            found_heading = True
            flush()
            title = stripped
            prev_heading = True
        else:
            buffer.append(line)
            if stripped:
                prev_heading = False
        if stripped:
            prev_line = stripped
        else:
            # A blank line ends the previous sentence: a heading may follow.
            prev_line = ""
    flush()

    if not found_heading and sections:
        body = "\n".join(line for _, lines_ in sections for line in lines_)
        return _chunk(body) if len(body) > CHUNK_SIZE * 1.4 else [("正文", body)]
    return [(chapter_title, "\n".join(lines_)) for chapter_title, lines_ in sections]


def _split_md(text: str) -> list[tuple[str, str]]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    sections: list[tuple[str, list[str]]] = []
    title = ""
    buffer: list[str] = []
    found = False

    def flush() -> None:
        if any(line.strip() for line in buffer):
            sections.append((title or "正文", list(buffer)))
            buffer.clear()

    for line in lines:
        match = MD_HEADING_RE.match(line)
        if match:
            found = True
            flush()
            title = _clean_md_inline(match.group(2)).strip() or "正文"
        else:
            buffer.append(_clean_md_inline(line))
    flush()
    if not found and sections:
        body = "\n".join(line for _, lines_ in sections for line in lines_)
        return _chunk(body) if len(body) > CHUNK_SIZE * 1.4 else [("正文", body)]
    return [(chapter_title, "\n".join(lines_)) for chapter_title, lines_ in sections]


def split_sections(text: str, markdown: bool = False) -> list[tuple[str, str]]:
    """Split text into (chapter title, chapter text) pairs."""
    return _split_md(text) if markdown else _split_txt(text)


def _chunk(text: str) -> list[tuple[str, str]]:
    lines = text.split("\n")
    chunks: list[list[str]] = []
    current: list[str] = []
    size = 0
    for line in lines:
        current.append(line)
        size += len(line) + 1
        if size >= CHUNK_SIZE and not line.strip():
            chunks.append(current)
            current = []
            size = 0
    if current and any(line.strip() for line in current):
        chunks.append(current)
    if not chunks:
        return [("正文", text)]
    return [
        (f"第 {index + 1} 部分", "\n".join(chunk))
        for index, chunk in enumerate(chunks)
    ]


def chapter_html(text: str, markdown: bool = False) -> tuple[str, str]:
    """Return (chapter html, searchable plain text) for one chapter body."""
    if markdown:
        paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    else:
        paragraphs = [line.strip() for line in text.split("\n") if line.strip()]
    if not paragraphs:
        paragraphs = [text.strip() or "（空白）"]
    parts = []
    for paragraph in paragraphs:
        parts.append(f"<p>{html.escape(paragraph)}</p>")
    return "".join(parts), "\n".join(paragraphs)


def chapter_payload(title: str, text: str, markdown: bool = False) -> dict:
    chapter_html_text, plain = chapter_html(text, markdown)
    return {
        "title": (title or "正文").strip() or "正文",
        "html": chapter_html_text,
        "text": plain,
        "headings": [],
    }


def import_text(
    data: bytes,
    filename: str = "",
    *,
    title_hint: str = "",
    source_url: str = "",
) -> dict:
    text = net.decode_html(data).replace("\x00", "").lstrip("\ufeff")
    if not text.strip():
        raise bookbuild.ImportFailed("这段文字是空的")
    lower = (filename or "").lower()
    markdown = lower.endswith(".md") or lower.endswith(".markdown")
    sections = split_sections(text, markdown)

    first_line = next((line.strip() for line in text.split("\n") if line.strip()), "")
    first_line_title = re.sub(r"^#{1,3}\s*", "", first_line).strip()
    looks_like_title = (
        0 < len(first_line_title) <= 40
        and not CHAPTER_RE.match(first_line_title)
        and not re.search(r"[，。！？；：]", first_line_title)
    )
    if looks_like_title and sections:
        section_title, section_text = sections[0]
        if (
            section_title in ("正文", "")
            and section_text.strip() == first_line
        ):
            sections = sections[1:]

    file_stem = re.sub(r"\.(txt|md|markdown|text)$", "", filename or "", flags=re.I).strip()
    file_stem = re.sub(r"^[\s\d]+[._\-、 ]+", "", file_stem) or file_stem
    if sections and sections[0][0] in ("正文", "") and file_stem:
        sections[0] = (file_stem, sections[0][1])

    chapters = []
    for chapter_title, chapter_text in sections:
        chapter = chapter_payload(chapter_title, chapter_text, markdown)
        if chapter["text"].strip():
            chapters.append(chapter)
    if not chapters:
        raise bookbuild.ImportFailed("没有提取到可读的文字")

    book_title = (title_hint or "").strip()
    if not book_title and looks_like_title:
        book_title = first_line_title
    if not book_title:
        book_title = file_stem or "未命名文本"

    identity = "file:" + hashlib.sha1(data).hexdigest()
    return bookbuild.create_book(
        title=book_title,
        author="",
        source={
            "type": "text",
            "label": "Markdown" if markdown else "TXT",
            "filename": filename,
            "identity": identity,
            "url": source_url,
        },
        chapters=chapters,
    )
