"""One entry point for local files: detect the format and build a book.

Supported: EPUB, PDF (text PDFs), MOBI (unencrypted classic), CBZ comics,
TXT/Markdown (single file or a folder of chapters), DOCX, FB2, RTF, MHT/MHTML,
HTML (single/folder), ZIP and TAR archives (including a folder of TXT chapters
and an EPUB packed inside a ZIP).
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import tarfile
import zipfile

import bookbuild
import cbz_import
import docx_import
import epub_import
import fb2_import
import html_import
import mht_import
import mobi_import
import net
import pdf_import
import rtf_import
import store
import text_import

TEXT_EXTS = {"txt", "text", "md", "markdown", "log"}
DOC_EXTS = {"docx", "fb2", "rtf"}
ARCHIVE_EXTS = {"zip", "tar", "tgz", "tbz2", "txz", "gz"}
MOBI_EXTS = {"mobi", "azw", "azw3", "prc"}
BLOCKED_EXTS = {
    "cbr": "CBR 需要先解压或转换成 CBZ / PDF 再导入",
    "doc": "旧版 .doc 不支持，请在 Word 里另存为 .docx 再导入",
    "rar": "RAR 压缩包需要先解压，或重新压成 ZIP 再导入",
    "7z": "7z 压缩包需要先解压，或重新压成 ZIP 再导入",
}
IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif"}
MAX_ARCHIVE_FILES = 5000
MAX_ARCHIVE_TOTAL = 400 * 1024 * 1024
MAX_ARCHIVE_DEPTH = 2
IGNORED_DIRS = {
    ".git", ".svn", ".hg", "node_modules", "__macosx", "$recycle.bin",
    ".idea", ".vscode", "build_cache",
}
GENERIC_FILE_RE = re.compile(
    r"^(readme|license|licence|copying|changelog|说明|使用说明|目录)(\.|$)", re.I
)
SUPPORTED = "EPUB、PDF（文字版）、MOBI、AZW3、CBZ 漫画、TXT / Markdown、DOCX、FB2、RTF、MHT、HTML、ZIP / TAR 压缩包"


def _norm(path: str) -> str:
    return html_import.norm_path(path)


def _ext(path: str) -> str:
    return posixpath.splitext(posixpath.basename(path))[1].lstrip(".").lower()


def _stem(path: str) -> str:
    return posixpath.splitext(posixpath.basename(path))[0]


def _is_ignored(path: str) -> bool:
    parts = path.casefold().split("/")
    return any(part in IGNORED_DIRS for part in parts[:-1])


def _top_dir(entries: list[tuple[str, bytes]]) -> str:
    tops = {path.split("/", 1)[0] for path, _ in entries if "/" in path}
    return tops.pop() if len(tops) == 1 else ""


def _file_title(path: str) -> str:
    stem = _stem(path).strip()
    stem = re.sub(r"^[\s\d]+[._\-、 ]*", "", stem).strip(" _-")
    return stem or _stem(path) or "正文"


def _ascii_only(value: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z0-9 ._\-]+", value or ""))


def _guess_title(sample: str) -> str:
    match = re.search(r"《([^》\n]{1,40})》", sample or "")
    return match.group(1).strip() if match else ""


def _guess_author(sample: str) -> str:
    match = re.search(r"作者\s*[:：]\s*([^\s，。；、|/]{1,20})", sample or "")
    return match.group(1).strip() if match else ""


def _book_title(top_dir: str, fallback: str, sample: str) -> str:
    top = top_dir if top_dir and top_dir.casefold() not in html_import.GENERIC_DIRS else ""
    fb = fallback if fallback and fallback.casefold() not in html_import.GENERIC_DIRS else ""
    for candidate in (top, fb):
        if candidate and not _ascii_only(candidate):
            return candidate
    guessed = _guess_title(sample)
    if guessed:
        return guessed
    return top or fb or "本地书"


def _looks_text(data: bytes) -> bool:
    if b"\x00" in data[:4096]:
        return False
    text = net.decode_html(data[:8000])
    if not text:
        return False
    bad = text.count("\ufffd")
    return bad <= max(4, len(text) // 40)


def _zip_member_names(data: bytes) -> list[str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return []


def _is_epub_zip(data: bytes) -> bool:
    if data[:2] != b"PK":
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return archive.read("mimetype").strip() == b"application/epub+zip"
    except (KeyError, zipfile.BadZipFile, OSError):
        return False


def _is_docx_zip(data: bytes) -> bool:
    if data[:2] != b"PK":
        return False
    return "word/document.xml" in _zip_member_names(data)


def _looks_tar(data: bytes) -> bool:
    if len(data) > 262 and data[257:262] == b"ustar":
        return True
    if data[:2] != b"\x1f\x8b":
        return False
    try:
        return tarfile.is_tarfile(io.BytesIO(data))
    except (tarfile.TarError, OSError):
        return False


def detect_kind(name: str, data: bytes) -> str:
    ext = _ext(name)
    head = data[:4096]
    if ext == "epub" or _is_epub_zip(data):
        return "epub"
    if ext == "docx" or _is_docx_zip(data):
        return "docx"
    if ext == "cbz":
        return "cbz"
    if ext == "pdf" or head.startswith(b"%PDF"):
        return "pdf"
    if ext in MOBI_EXTS:
        return "mobi"
    if len(data) > 68 and data[60:68] in (b"BOOKMOBI", b"TEXtREAd"):
        return "mobi"
    if ext == "zip" or data[:4] in (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08"):
        return "zip"
    if ext in ("tar", "tgz", "tbz2", "txz", "gz") or _looks_tar(data):
        return "tar"
    if ext == "fb2" or b"<FictionBook" in head:
        return "fb2"
    if ext == "rtf" or head.startswith(b"{\\rtf"):
        return "rtf"
    if ext in ("mht", "mhtml") or (b"MIME-Version" in head and b"multipart/" in head.lower()):
        return "mht"
    if ext in html_import.HTML_EXTS:
        return "html"
    if ext in TEXT_EXTS:
        return "text"
    if ext in ARCHIVE_EXTS:
        return "tar" if ext == "gz" else "zip"
    if ext in BLOCKED_EXTS:
        return ext
    lowered = head.lower()
    if b"<!doctype html" in lowered or b"<html" in lowered or b"<body" in lowered:
        return "html"
    if _looks_text(data):
        return "text"
    return "unknown"


def _chapters_from_sections(sections: list[tuple[str, str]]) -> list[dict]:
    chapters = []
    for title, body in sections:
        if not body.strip():
            continue
        chapters.append(text_import.chapter_payload(title, body))
    return chapters


def _create_book(
    *,
    title: str,
    author: str,
    chapters: list[dict],
    source: dict,
    book_id: str | None = None,
    cover: str = "",
) -> dict:
    if not chapters:
        raise bookbuild.ImportFailed("没有提取到可读的正文内容")
    book = bookbuild.create_book(
        title=title or "未命名",
        author=author or "",
        source=source,
        chapters=chapters,
        book_id=book_id,
    )
    if cover:
        book["cover"] = cover
        store.save_book(book)
    return book


def _import_sections(
    sections: list[tuple[str, str]],
    *,
    title: str,
    author: str = "",
    source: dict,
    book_id: str | None = None,
    cover: str = "",
) -> dict:
    return _create_book(
        title=title,
        author=author,
        chapters=_chapters_from_sections(sections),
        source=source,
        book_id=book_id,
        cover=cover,
    )


def _import_zip(data: bytes, filename: str, depth: int = 0) -> dict:
    if _is_epub_zip(data):
        return epub_import.import_epub(data, filename)
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise bookbuild.ImportFailed("这个压缩包无法打开") from exc
    entries: list[tuple[str, bytes]] = []
    total = 0
    image_names: list[str] = []
    other_names: list[str] = []
    with archive:
        infos = archive.infolist()
        for info in infos:
            if info.is_dir():
                continue
            name = _norm(info.filename)
            if not name or _is_ignored(name):
                continue
            ext = _ext(name)
            if ext in IMAGE_EXTS:
                image_names.append(name)
            elif ext not in ("xml", "txt", "json", "nfo"):
                other_names.append(name)
        if image_names and not other_names and len(image_names) >= 2:
            return cbz_import.import_cbz(data, _stem(filename) + ".cbz")
        for info in infos:
            if info.is_dir():
                continue
            name = _norm(info.filename)
            if not name or _is_ignored(name):
                continue
            if info.flag_bits & 0x1:
                continue
            if info.file_size > MAX_ARCHIVE_TOTAL:
                continue
            total += info.file_size
            if total > MAX_ARCHIVE_TOTAL or len(entries) >= MAX_ARCHIVE_FILES:
                break
            try:
                entries.append((name, archive.read(info)))
            except (RuntimeError, zipfile.BadZipFile, OSError):
                continue
    if not entries:
        raise bookbuild.ImportFailed("压缩包里没有可读取的文件")
    return _import_entries(entries, _stem(filename), "压缩包", depth + 1)


def _import_tar(data: bytes, filename: str, depth: int = 0) -> dict:
    try:
        archive = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.TarError as exc:
        raise bookbuild.ImportFailed("这个 TAR 压缩包无法打开") from exc
    entries: list[tuple[str, bytes]] = []
    total = 0
    with archive:
        for member in archive:
            if not member.isfile():
                continue
            name = _norm(member.name)
            if not name or _is_ignored(name):
                continue
            if member.size > MAX_ARCHIVE_TOTAL:
                continue
            total += member.size
            if total > MAX_ARCHIVE_TOTAL or len(entries) >= MAX_ARCHIVE_FILES:
                break
            handle = archive.extractfile(member)
            if handle is None:
                continue
            entries.append((name, handle.read()))
    if not entries:
        raise bookbuild.ImportFailed("压缩包里没有可读取的文件")
    return _import_entries(entries, _stem(filename), "压缩包", depth + 1)


def _import_text_folder(
    entries: list[tuple[str, bytes]],
    fallback_title: str,
    hint: str,
) -> dict:
    items = [
        (path, data) for path, data in entries
        if _ext(path) in TEXT_EXTS and data
    ]
    items.sort(key=lambda item: html_import.natural_key(item[0]))
    if len(items) > 3:
        items = [
            (path, data) for path, data in items
            if not GENERIC_FILE_RE.match(posixpath.basename(path))
        ]
    if not items:
        raise bookbuild.ImportFailed("文件夹里没有找到可读的文本文件")

    sample = ""
    sections: list[tuple[str, str]] = []
    for path, data in items:
        text = net.decode_html(data).replace("\x00", "")
        if not text.strip():
            continue
        if not sample:
            sample = text[:6000]
        markdown = _ext(path) in ("md", "markdown")
        pieces = text_import.split_sections(text, markdown)
        if pieces and pieces[0][0] in ("正文", ""):
            pieces[0] = (_file_title(path), pieces[0][1])
        sections.extend(pieces)

    digest = hashlib.sha256()
    for path, data in items:
        digest.update(path.encode("utf-8", "ignore"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")

    title = _book_title(_top_dir(entries), fallback_title, sample)
    return _import_sections(
        sections,
        title=title,
        author=_guess_author(sample),
        source={
            "type": "text",
            "label": hint or "文本文件夹",
            "filename": posixpath.basename(items[0][0]),
            "identity": "file:" + digest.hexdigest(),
        },
    )


def _import_document_folder(
    entries: list[tuple[str, bytes]],
    fallback_title: str,
    hint: str,
) -> dict:
    items = [
        (path, data) for path, data in entries
        if (_ext(path) in DOC_EXTS or _ext(path) in TEXT_EXTS) and data
    ]
    items.sort(key=lambda item: html_import.natural_key(item[0]))
    if len(items) > 3:
        items = [
            (path, data) for path, data in items
            if not GENERIC_FILE_RE.match(posixpath.basename(path))
        ]
    if not items:
        raise bookbuild.ImportFailed("没有找到可读的正文文件")

    book_id = store.new_book_id()
    sections: list[tuple[str, str]] = []
    meta_title = ""
    meta_author = ""
    cover = ""
    sample = ""
    for path, data in items:
        ext = _ext(path)
        try:
            if ext in TEXT_EXTS:
                text = net.decode_html(data).replace("\x00", "")
                if not text.strip():
                    continue
                if not sample:
                    sample = text[:6000]
                pieces = text_import.split_sections(text, ext in ("md", "markdown"))
                meta = {}
            elif ext == "docx":
                pieces, meta = docx_import.parse(data)
            elif ext == "fb2":
                pieces, meta, cover_url = fb2_import.parse(data, book_id)
                cover = cover or cover_url
            elif ext == "rtf":
                pieces, meta = rtf_import.parse(data)
            else:
                continue
        except bookbuild.ImportFailed:
            continue

        if not sample and pieces:
            sample = pieces[0][1][:6000]
        meta_title = meta_title or (meta.get("title") or "")
        meta_author = meta_author or (meta.get("author") or "")
        if pieces and pieces[0][0] in ("正文", ""):
            pieces[0] = (_file_title(path), pieces[0][1])
        sections.extend(pieces)

    digest = hashlib.sha256()
    for path, data in items:
        digest.update(path.encode("utf-8", "ignore"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")

    title = meta_title or _book_title(_top_dir(entries), fallback_title, sample)
    return _import_sections(
        sections,
        title=title,
        author=meta_author or _guess_author(sample),
        source={
            "type": "document",
            "label": hint or "文档",
            "filename": posixpath.basename(items[0][0]),
            "identity": "file:" + digest.hexdigest(),
        },
        book_id=book_id,
        cover=cover,
    )


def import_file(name: str, data: bytes, *, fallback_title: str = "", hint: str = "") -> dict:
    if not data:
        raise bookbuild.ImportFailed("这个文件是空的")
    filename = posixpath.basename(_norm(name)) or "未命名"
    kind = detect_kind(filename, data)

    if kind == "epub":
        return epub_import.import_epub(data, filename)
    if kind == "pdf":
        return pdf_import.import_pdf(data, filename, title_hint=fallback_title)
    if kind == "mobi":
        return mobi_import.import_mobi(data, filename)
    if kind == "cbz":
        return cbz_import.import_cbz(data, filename)
    if kind == "docx":
        sections, meta = docx_import.parse(data)
        return _import_sections(
            sections,
            title=meta.get("title") or fallback_title or _stem(filename),
            author=meta.get("author", ""),
            source={"type": "docx", "label": "DOCX", "filename": filename,
                    "identity": "file:" + hashlib.sha1(data).hexdigest()},
        )
    if kind == "fb2":
        book_id = store.new_book_id()
        sections, meta, cover = fb2_import.parse(data, book_id)
        return _import_sections(
            sections,
            title=meta.get("title") or fallback_title or _stem(filename),
            author=meta.get("author", ""),
            source={"type": "fb2", "label": "FB2", "filename": filename,
                    "identity": "file:" + hashlib.sha1(data).hexdigest()},
            book_id=book_id,
            cover=cover,
        )
    if kind == "rtf":
        sections, meta = rtf_import.parse(data)
        return _import_sections(
            sections,
            title=fallback_title or _stem(filename),
            source={"type": "rtf", "label": "RTF", "filename": filename,
                    "identity": "file:" + hashlib.sha1(data).hexdigest()},
        )
    if kind == "mht":
        return mht_import.import_mht(data, filename)
    if kind == "html":
        return html_import.import_folder(
            [(filename, data)],
            fallback_title=fallback_title or _stem(filename),
            hint=hint or "本地网页",
        )
    if kind == "text":
        return text_import.import_text(
            data, filename, title_hint=fallback_title or _stem(filename)
        )
    if kind == "zip":
        return _import_zip(data, filename, 0)
    if kind == "tar":
        return _import_tar(data, filename, 0)
    if kind in BLOCKED_EXTS:
        raise bookbuild.ImportFailed(BLOCKED_EXTS[kind])
    raise bookbuild.ImportFailed(f"无法识别这个文件类型，支持 {SUPPORTED}")


def _import_entries(
    entries: list[tuple[str, bytes]],
    fallback_title: str,
    hint: str,
    depth: int,
) -> dict:
    entries = [(_norm(path), data) for path, data in entries if path and data]
    entries = [(path, data) for path, data in entries if path and not _is_ignored(path)]
    if not entries:
        raise bookbuild.ImportFailed("没有收到可读取的文件")
    if len(entries) == 1:
        return import_file(
            entries[0][0], entries[0][1],
            fallback_title=fallback_title, hint=hint,
        )
    if depth > MAX_ARCHIVE_DEPTH:
        raise bookbuild.ImportFailed("压缩包嵌套太深，请解压后再导入")

    kinds: dict[str, list[tuple[str, bytes]]] = {}
    for path, data in entries:
        kinds.setdefault(detect_kind(path, data), []).append((path, data))

    epubs = kinds.get("epub", [])
    if epubs:
        if len(epubs) > 1:
            raise bookbuild.ImportFailed("一次只能导入一本 EPUB，请逐个添加")
        path, data = epubs[0]
        return epub_import.import_epub(data, posixpath.basename(path))

    if kinds.get("html"):
        return html_import.import_folder(entries, fallback_title=fallback_title, hint=hint or "本地文件夹")

    if kinds.get("docx") or kinds.get("fb2") or kinds.get("rtf"):
        return _import_document_folder(entries, fallback_title, hint or "文档文件夹")

    if kinds.get("text"):
        return _import_text_folder(entries, fallback_title, hint or "文本文件夹")

    archives = kinds.get("zip", []) + kinds.get("tar", [])
    if len(archives) == 1:
        path, data = archives[0]
        if detect_kind(path, data) == "zip":
            return _import_zip(data, posixpath.basename(path), depth + 1)
        return _import_tar(data, posixpath.basename(path), depth + 1)
    if len(archives) > 1:
        raise bookbuild.ImportFailed("一个文件夹里有多个压缩包，请逐个导入")

    blocked = [kind for kind in BLOCKED_EXTS if kinds.get(kind)]
    if blocked:
        raise bookbuild.ImportFailed(BLOCKED_EXTS[blocked[0]])
    raise bookbuild.ImportFailed(f"没有找到可读的书页，支持 {SUPPORTED}")


def import_files(files: list[tuple[str, bytes]], *, fallback_title: str = "", hint: str = "") -> dict:
    return _import_entries(
        [(path, data) for path, data in files],
        fallback_title,
        hint,
        0,
    )
