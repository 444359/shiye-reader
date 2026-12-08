"""CBZ comic import: one image per page/chapter."""

from __future__ import annotations

import hashlib
import html
import io
import re
import zipfile

import assets_local
import bookbuild
import store

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp", "avif", "svg"}
MAX_PAGES = 2000
MAX_PAGE_BYTES = 25 * 1024 * 1024
MAX_TOTAL_BYTES = 500 * 1024 * 1024


def _natural_key(name: str):
    return [int(part) if part.isdigit() else part.casefold() for part in re.split(r"(\d+)", name)]


def import_cbz(data: bytes, filename: str) -> dict:
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise bookbuild.ImportFailed("这个 CBZ 压缩包无法打开") from exc

    pages = []
    total = 0
    with archive:
        for info in archive.infolist():
            if info.is_dir() or info.flag_bits & 0x1:
                continue
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("__MACOSX/") or "/." in name:
                continue
            ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
            if ext not in IMAGE_EXTS:
                continue
            if info.file_size > MAX_PAGE_BYTES:
                continue
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise bookbuild.ImportFailed("这本漫画太大了，请拆分后再导入")
            pages.append(info)
            if len(pages) > MAX_PAGES:
                raise bookbuild.ImportFailed(f"页数太多（超过 {MAX_PAGES} 页），请拆分后再导入")

        if not pages:
            raise bookbuild.ImportFailed("这个 CBZ 里没有找到图片页")
        pages.sort(key=lambda info: _natural_key(info.filename))

        book_id = store.new_book_id()
        chapters = []
        cover = ""
        for info in pages:
            raw = archive.read(info)
            ext = assets_local.detect_ext(raw, url=info.filename)
            if ext not in IMAGE_EXTS:
                continue
            url = assets_local.save_asset(
                book_id, raw, ext, "cbz:" + hashlib.sha1(raw).hexdigest()
            )
            if not cover:
                cover = url
            page_number = len(chapters) + 1
            body = (
                f'<div class="comic-page"><img src="{html.escape(url)}" '
                f'alt="第 {page_number} 页" loading="lazy"></div>'
            )
            chapters.append(
                {
                    "title": f"第 {page_number} 页",
                    "html": body,
                    "text": "",
                    "headings": [],
                    "image_only": True,
                }
            )

    if not chapters:
        raise bookbuild.ImportFailed("CBZ 里的图片无法识别")
    title = (filename.rsplit(".", 1)[0] or "漫画").strip()
    book = bookbuild.create_book(
        title=title,
        author="",
        source={
            "type": "cbz",
            "label": "CBZ",
            "filename": filename,
            "identity": "file:" + hashlib.sha1(data).hexdigest(),
        },
        chapters=chapters,
        book_id=book_id,
    )
    if cover:
        book["cover"] = cover
        store.save_book(book)
    return book
