"""Classic MOBI / PalmDOC import (unencrypted, no Huff-CDIC).

AZW3 / KF8 files are attempted with the same text-record reader. Some KF8
files keep their text in flow fragments; when no readable text is produced the
reader asks the user to convert to EPUB instead.
"""

from __future__ import annotations

import hashlib
import html
import re
import struct

import assets_local
import bookbuild
import store
import text_import

MAX_RECORDS = 20000
MAX_TEXT_BYTES = 80 * 1024 * 1024


def _palm_records(data: bytes) -> list[bytes]:
    if len(data) < 78:
        raise bookbuild.ImportFailed("MOBI 文件太小或已损坏")
    count = struct.unpack(">H", data[76:78])[0]
    if count <= 0 or count > MAX_RECORDS:
        raise bookbuild.ImportFailed("MOBI 文件记录数量异常")
    if len(data) < 78 + count * 8:
        raise bookbuild.ImportFailed("MOBI 文件目录损坏")
    offsets = []
    for index in range(count):
        offset = struct.unpack(">I", data[78 + index * 8 : 82 + index * 8])[0]
        if offset < 78 or offset > len(data):
            raise bookbuild.ImportFailed("MOBI 文件目录损坏")
        offsets.append(offset)
    records = []
    for index, start in enumerate(offsets):
        end = offsets[index + 1] if index + 1 < len(offsets) else len(data)
        if end < start:
            raise bookbuild.ImportFailed("MOBI 文件记录顺序异常")
        records.append(data[start:end])
    return records


def _palmdoc_decompress(src: bytes) -> bytes:
    out = bytearray()
    i = 0
    size = len(src)
    while i < size:
        byte = src[i]
        i += 1
        if byte == 0:
            out.append(0)
        elif byte <= 8:
            out.extend(src[i : i + byte])
            i += byte
        elif byte <= 0x7F:
            out.append(byte)
        elif byte <= 0xBF:
            if i >= size:
                break
            pair = (byte << 8) | src[i]
            i += 1
            distance = (pair >> 3) & 0x07FF
            length = (pair & 0x07) + 3
            if distance == 0 or distance > len(out):
                continue
            for _ in range(length):
                out.append(out[-distance])
        else:
            out.extend(b" ")
            count = byte - 0xC0
            out.extend(src[i : i + count])
            i += count
    return bytes(out)


def _decode_text(data: bytes, encoding: int) -> str:
    codec = "utf-8" if encoding == 65001 else "cp1252"
    try:
        return data.decode(codec, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _exth(rec0: bytes, mobi_header_len: int) -> dict[int, list[bytes]]:
    start = 16 + mobi_header_len
    values: dict[int, list[bytes]] = {}
    if rec0[start : start + 4] != b"EXTH":
        return values
    try:
        count = struct.unpack(">I", rec0[start + 8 : start + 12])[0]
    except struct.error:
        return values
    pos = start + 12
    for _ in range(min(count, 1000)):
        if pos + 8 > len(rec0):
            break
        kind, length = struct.unpack(">II", rec0[pos : pos + 8])
        if length < 8 or pos + length > len(rec0):
            break
        values.setdefault(kind, []).append(rec0[pos + 8 : pos + length])
        pos += length
    return values


def _first_text(values: dict[int, list[bytes]], kind: int) -> str:
    for raw in values.get(kind, []):
        try:
            text = raw.decode("utf-8").strip("\x00").strip()
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace").strip("\x00").strip()
        if text:
            return text
    return ""


def _html_to_text(raw: str) -> str:
    text = raw
    text = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", text)
    text = re.sub(
        r"(?i)<\s*(?:br|/p|/div|/h[1-6]|mbp:pagebreak|/mbp:pagebreak)[^>]*>",
        "\n",
        text,
    )
    text = re.sub(r"(?is)<[^>]+>", "", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ").replace("\u00ad", "")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def import_mobi(data: bytes, filename: str) -> dict:
    records = _palm_records(data)
    rec0 = records[0]
    if len(rec0) < 16:
        raise bookbuild.ImportFailed("MOBI 文件头损坏")
    compression, _unused, text_length, text_records, record_size, encryption = struct.unpack(
        ">HHIHHH", rec0[:14]
    )
    if encryption != 0:
        raise bookbuild.ImportFailed("这个 MOBI 有 DRM 加密，无法导入")
    if compression not in (1, 2):
        raise bookbuild.ImportFailed(
            "这个 MOBI 使用了不支持的压缩（HUFF/CDIC），请先用 Calibre 转成 EPUB"
        )
    if text_records <= 0 or text_records > len(records) - 1:
        raise bookbuild.ImportFailed("MOBI 正文记录不完整")

    mobi = rec0[16:]
    mobi_type = 2
    encoding = 1252
    header_len = 0
    full_name = ""
    exth: dict[int, list[bytes]] = {}
    first_image = -1
    if len(mobi) >= 0x70 and mobi[:4] == b"MOBI":
        header_len = struct.unpack(">I", mobi[4:8])[0]
        mobi_type = struct.unpack(">I", mobi[8:12])[0]
        encoding = struct.unpack(">I", mobi[12:16])[0]
        full_offset = struct.unpack(">I", mobi[0x40:0x44])[0]
        full_length = struct.unpack(">I", mobi[0x44:0x48])[0]
        if 0 < full_length <= 4096:
            for base in (rec0, mobi):
                if full_offset + full_length <= len(base):
                    candidate = base[full_offset : full_offset + full_length]
                    try:
                        full_name = candidate.decode("utf-8", errors="replace").strip("\x00").strip()
                    except Exception:
                        full_name = ""
                    if full_name:
                        break
        try:
            first_image = struct.unpack(">I", mobi[0x58:0x5C])[0]
        except struct.error:
            first_image = -1
        exth = _exth(rec0, header_len)

    if mobi_type not in (2, 3, 8):
        raise bookbuild.ImportFailed("这个 MOBI 的格式版本暂不支持，请转成 EPUB")

    chunks = []
    total = 0
    for record in records[1 : 1 + text_records]:
        raw = _palmdoc_decompress(record) if compression == 2 else record
        total += len(raw)
        if total > MAX_TEXT_BYTES:
            raise bookbuild.ImportFailed("MOBI 正文太大，请拆分后再导入")
        chunks.append(raw)
    text_bytes = b"".join(chunks)
    if text_length and text_length <= len(text_bytes):
        text_bytes = text_bytes[:text_length]
    plain = _html_to_text(_decode_text(text_bytes, encoding))
    if len(plain.strip()) < 30:
        if mobi_type == 8:
            raise bookbuild.ImportFailed(
                "这个 AZW3 的正文结构无法直接读取，请先用 Calibre 转成 EPUB"
            )
        raise bookbuild.ImportFailed("没有从 MOBI 里提取到可读正文")

    book_id = store.new_book_id()
    sections = text_import.split_sections(plain, markdown=False)
    chapters = [text_import.chapter_payload(title, body) for title, body in sections]

    title = _first_text(exth, 503) or full_name
    if not title:
        title = (filename.rsplit(".", 1)[0] or "MOBI").strip()
    author = _first_text(exth, 100)
    book = bookbuild.create_book(
        title=title,
        author=author,
        source={
            "type": "mobi",
            "label": "AZW3" if mobi_type == 8 else "MOBI",
            "filename": filename,
            "identity": "file:" + hashlib.sha1(data).hexdigest(),
        },
        chapters=chapters,
        book_id=book_id,
    )

    cover = _cover_image(records, first_image, exth, book_id)
    if cover:
        book["cover"] = cover
        store.save_book(book)
    return book


def _cover_image(records: list[bytes], first_image: int, exth: dict, book_id: str) -> str:
    candidates = []
    for raw in exth.get(201, []):
        try:
            offset = struct.unpack(">I", raw[:4])[0]
        except struct.error:
            continue
        index = first_image + offset
        if 0 <= index < len(records):
            candidates.append(records[index])
    if 0 < first_image < len(records):
        candidates.append(records[first_image])
    for raw in candidates:
        ext = assets_local.detect_ext(raw)
        if ext in ("jpg", "png", "gif", "webp", "bmp"):
            return assets_local.save_asset(
                book_id, raw, ext, "mobi-cover:" + hashlib.sha1(raw).hexdigest()
            )
    return ""
