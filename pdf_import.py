"""PDF text import.

Uses the bundled pure-Python pypdf package. Text PDFs become one chapter per
page; scanned image-only PDFs are rejected with a clear message instead of
pretending they were imported.
"""

from __future__ import annotations

import hashlib
import io
import re
import sys
from pathlib import Path

import bookbuild
import store
import text_import

_VENDOR = Path(__file__).resolve().parent / "vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
    sys.path.insert(0, str(_VENDOR))

try:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
except ImportError as exc:  # pragma: no cover - packaging problem
    raise bookbuild.ImportFailed("PDF 组件没有打包进来，请重新安装拾页") from exc

MAX_PDF_PAGES = 2000


def _outline_titles(reader: PdfReader, page_count: int) -> dict[int, str]:
    titles: dict[int, str] = {}
    try:
        outline = reader.outline
    except Exception:
        return titles

    def walk(items):
        for item in items:
            if isinstance(item, list):
                walk(item)
                continue
            title = getattr(item, "title", "") or ""
            try:
                page = reader.get_destination_page_number(item)
            except Exception:
                continue
            if 0 <= page < page_count and page not in titles:
                titles[page] = str(title).strip()[:120]

    try:
        walk(outline)
    except Exception:
        pass
    return titles


def _clean_page_text(value: str) -> str:
    text = (value or "").replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def import_pdf(data: bytes, filename: str, *, title_hint: str = "") -> dict:
    if not data.startswith(b"%PDF") and b"%PDF" not in data[:1024]:
        raise bookbuild.ImportFailed("这个文件不是有效的 PDF")
    try:
        reader = PdfReader(io.BytesIO(data))
    except (PdfReadError, ValueError, OSError) as exc:
        raise bookbuild.ImportFailed("PDF 无法打开，文件可能损坏") from exc
    if reader.is_encrypted:
        try:
            unlocked = reader.decrypt("")
        except Exception:
            unlocked = 0
        if not unlocked:
            raise bookbuild.ImportFailed("这个 PDF 有密码保护，请先解除密码再导入")

    pages = list(reader.pages)
    if not pages:
        raise bookbuild.ImportFailed("PDF 里没有页面")
    if len(pages) > MAX_PDF_PAGES:
        raise bookbuild.ImportFailed(f"PDF 页数太多（{len(pages)} 页），请拆分后再导入")

    meta = getattr(reader, "metadata", None) or {}
    title = str(getattr(meta, "title", "") or "").strip()
    author = str(getattr(meta, "author", "") or "").strip()
    if title.lower() in ("untitled", "unknown", "无标题"):
        title = ""
    if author.lower() in ("anonymous", "unknown", "匿名"):
        author = ""
    title = title or title_hint
    titles = _outline_titles(reader, len(pages))
    chapters = []
    empty_pages = 0
    for index, page in enumerate(pages):
        try:
            text = _clean_page_text(page.extract_text() or "")
        except Exception:
            text = ""
        if not text:
            empty_pages += 1
            continue
        name = titles.get(index) or f"第 {index + 1} 页"
        chapters.append(text_import.chapter_payload(name, text))

    if not chapters:
        raise bookbuild.ImportFailed(
            "这个 PDF 没有可提取的文字，可能是扫描版。请先用 OCR 转成文字版 PDF 或 EPUB。"
        )
    if empty_pages == len(pages):
        raise bookbuild.ImportFailed("没有从 PDF 里提取到文字")
    if not title:
        title = (filename.rsplit(".", 1)[0] or "PDF").strip()
    book = bookbuild.create_book(
        title=title,
        author=author,
        source={
            "type": "pdf",
            "label": "PDF",
            "filename": filename,
            "identity": "file:" + hashlib.sha1(data).hexdigest(),
        },
        chapters=chapters,
    )
    if empty_pages:
        book["importNote"] = f"{empty_pages} 页没有文字（可能是图片页）"
        store.save_book(book)
    return book
