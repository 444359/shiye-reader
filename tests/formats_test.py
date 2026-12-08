# -*- coding: utf-8 -*-
"""Format coverage test for the unified local-file importer (stdlib only).

Run: python tests/formats_test.py
"""

from __future__ import annotations

import base64
import html
import io
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

DATA_DIR = tempfile.mkdtemp(prefix="shiye-formats-")
os.environ["SHIYE_DATA_DIR"] = DATA_DIR

import book_import  # noqa: E402
import bookbuild  # noqa: E402
import epub_export  # noqa: E402
import store  # noqa: E402
import text_import  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def make_docx(title: str, author: str, chapters: list[tuple[str, list[str]]]) -> bytes:
    document = [
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>',
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>',
    ]
    for heading, paragraphs in chapters:
        document.append(
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            f"<w:r><w:t>{html.escape(heading)}</w:t></w:r></w:p>"
        )
        for paragraph in paragraphs:
            document.append(
                '<w:p><w:r><w:t xml:space="preserve">'
                f"{html.escape(paragraph)}</w:t></w:r></w:p>"
            )
    document.append("</w:body></w:document>")
    styles = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/></w:style>'
        "</w:styles>"
    )
    core = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{html.escape(title)}</dc:title>"
        f"<dc:creator>{html.escape(author)}</dc:creator>"
        "</cp:coreProperties>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", "".join(document))
        archive.writestr("word/styles.xml", styles)
        archive.writestr("docProps/core.xml", core)
    return buffer.getvalue()


def make_fb2(title: str, author: str, chapters: list[tuple[str, str]]) -> bytes:
    sections = "".join(
        f"<section><title><p>{html.escape(heading)}</p></title><p>{html.escape(body)}</p></section>"
        for heading, body in chapters
    )
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">'
        "<description><title-info>"
        f"<book-title>{html.escape(title)}</book-title>"
        f"<author><first-name>{html.escape(author)}</first-name></author>"
        "</title-info></description>"
        f"<body>{sections}</body></FictionBook>"
    ).encode("utf-8")


def make_rtf() -> bytes:
    text = (
        r"{\rtf1\ansi\ansicpg1252{\fonttbl{\f0 SimSun;}}"
        r"\pard Chapter 1\par Hello world.\par "
        r"Chapter 2\par Second part.\par}"
    )
    return text.encode("latin-1")


def make_mht() -> bytes:
    png = base64.b64encode(
        base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
    ).decode("ascii")
    body = (
        "MIME-Version: 1.0\r\n"
        'Content-Type: multipart/related; boundary="BOUND"\r\n\r\n'
        "--BOUND\r\n"
        'Content-Type: text/html; charset="utf-8"\r\n'
        "Content-Location: http://example.com/index.html\r\n\r\n"
        "<html><head><title>MHT 测试</title></head><body>"
        "<h1>第一章</h1><p>这是网页正文。</p><img src=\"cid:pic1\">"
        "</body></html>\r\n"
        "--BOUND\r\n"
        "Content-Type: image/png\r\n"
        "Content-Transfer-Encoding: base64\r\n"
        "Content-ID: <pic1>\r\n"
        "Content-Location: http://example.com/pic.png\r\n\r\n"
        f"{png}\r\n"
        "--BOUND--\r\n"
    )
    return body.encode("utf-8")


def make_tar_gz() -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for name, text in {
            "测试书/第1章.txt": "第一章 开始\n正文一。",
            "测试书/第2章.txt": "第二章 继续\n正文二。",
        }.items():
            data = text.encode("utf-8")
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def make_zip_txt() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("测试书/第1章.txt", "第一章 开始\n正文一。")
        archive.writestr("测试书/第2章.txt", "第二章 继续\n正文二。")
    return buffer.getvalue()


def make_zip_epub() -> bytes:
    epub = (HERE / "fixtures" / "sample.epub").read_bytes()
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("sample.epub", epub)
    return buffer.getvalue()


def make_pdf(text: str = "Hello PDF reader") -> bytes:
    stream = f"BT /F1 14 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, body in enumerate(objects, 1):
        offsets.append(len(out))
        out.extend(f"{index} 0 obj\n".encode())
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    out.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        out.extend(f"{offset:010d} 00000 n \n".encode())
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return bytes(out)


def make_cbz() -> bytes:
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
        "z8BQDwAFgwJ/lY3Z7wAAAABJRU5ErkJggg=="
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("pages/10.png", png)
        archive.writestr("pages/2.png", png + b"\0")
    return buffer.getvalue()


def make_mobi(text: str, *, mobi_type: int = 2) -> bytes:
    html = (
        "<html><body><h1>第一章 雾中</h1><p>" + text + "</p>"
        "<h1>第二章 灯下</h1><p>第二段正文。</p></body></html>"
    ).encode("utf-8")
    name = "雾中书".encode("utf-8")
    header_len = 232
    mobi_header = bytearray(header_len)
    mobi_header[0:4] = b"MOBI"
    mobi_header[4:8] = header_len.to_bytes(4, "big")
    mobi_header[8:12] = mobi_type.to_bytes(4, "big")
    mobi_header[12:16] = (65001).to_bytes(4, "big")
    mobi_header[0x40:0x44] = (16 + header_len).to_bytes(4, "big")
    mobi_header[0x44:0x48] = len(name).to_bytes(4, "big")
    mobi_header[0x58:0x5C] = (0xFFFFFFFF).to_bytes(4, "big")
    mobi_header[0x6C:0x70] = (0).to_bytes(4, "big")
    rec0 = (
        (1).to_bytes(2, "big")
        + (0).to_bytes(2, "big")
        + len(html).to_bytes(4, "big")
        + (1).to_bytes(2, "big")
        + (4096).to_bytes(2, "big")
        + (0).to_bytes(2, "big")
        + (0).to_bytes(2, "big")
        + bytes(mobi_header)
        + name
    )
    records = [rec0, html]
    out = bytearray()
    out.extend(b"TestBook".ljust(32, b"\0"))
    out.extend((0).to_bytes(2, "big"))
    out.extend((0).to_bytes(2, "big"))
    out.extend((0).to_bytes(4, "big") * 3)
    out.extend((0).to_bytes(4, "big") * 3)
    out.extend(b"BOOK")
    out.extend(b"MOBI")
    out.extend((1).to_bytes(4, "big"))
    out.extend((0).to_bytes(4, "big"))
    out.extend(len(records).to_bytes(2, "big"))
    offset = 78 + 8 * len(records)
    offsets = []
    for index, record in enumerate(records):
        offsets.append(offset)
        offset += len(record)
    for index, start in enumerate(offsets):
        out.extend(start.to_bytes(4, "big"))
        out.extend(b"\0")
        out.extend((index + 1).to_bytes(3, "big"))
    for record in records:
        out.extend(record)
    return bytes(out)


def titles(book: dict) -> list[str]:
    return [chapter["title"] for chapter in book["chapters"]]


def main() -> None:
    store.ensure_dirs()

    # ---------------- TXT folder ----------------
    folder = book_import.import_files([
        ("测试书/第1章.txt", "第一章 开始\n正文一。".encode("utf-8")),
        ("测试书/第2章.txt", "第二章 继续\n正文二。".encode("utf-8")),
        ("测试书/封面.jpg", b"\xff\xd8\xff\xe0binary"),
    ])
    check("txt folder title", folder["title"] == "测试书", folder["title"])
    check("txt folder chapters", len(folder["chapters"]) == 2, str(titles(folder)))
    check("txt folder order", titles(folder) == ["第一章 开始", "第二章 继续"], str(titles(folder)))

    # filename fallback + continuation guard
    plain = book_import.import_files([
        ("无名/001 山中笔记.txt", "《人祖传》第四章\n第二十六节记载：\n人祖的女人被困住了。\n第一章 真正的开始\n这是正文。".encode("utf-8")),
    ])
    check("filename fallback", plain["chapters"][0]["title"] == "山中笔记",
          plain["chapters"][0]["title"])
    check("continuation not a chapter", len(plain["chapters"]) == 2, str(titles(plain)))
    check("real heading kept", titles(plain)[1] == "第一章 真正的开始", str(titles(plain)))

    # ---------------- DOCX ----------------
    docx = book_import.import_file(
        "小说.docx", make_docx("测试之书", "作者甲", [("第一章 山雨", ["雨。"]), ("第二章 夜谈", ["灯。"])])
    )
    check("docx title", docx["title"] == "测试之书", docx["title"])
    check("docx author", docx["author"] == "作者甲", docx["author"])
    check("docx chapters", titles(docx) == ["第一章 山雨", "第二章 夜谈"], str(titles(docx)))

    # ---------------- FB2 ----------------
    fb2 = book_import.import_file(
        "书.fb2", make_fb2("雾书", "阿三", [("第一章", "正文一。"), ("第二章", "正文二。")])
    )
    check("fb2 title", fb2["title"] == "雾书", fb2["title"])
    check("fb2 author", fb2["author"] == "阿三", fb2["author"])
    check("fb2 chapters", len(fb2["chapters"]) == 2, str(titles(fb2)))

    # ---------------- RTF ----------------
    rtf = book_import.import_file("notes.rtf", make_rtf())
    check("rtf chapters", len(rtf["chapters"]) == 2, str(titles(rtf)))
    rtf_html = (store.book_dir(rtf["id"]) / "chapters" / "0.html").read_text("utf-8")
    check("rtf text", "Hello world." in rtf_html)

    # ---------------- MHT ----------------
    mht = book_import.import_file("page.mht", make_mht())
    check("mht title", mht["title"] == "MHT 测试", mht["title"])
    check("mht chapters", len(mht["chapters"]) == 1, str(titles(mht)))
    assets = list((store.book_dir(mht["id"]) / "assets").glob("*"))
    check("mht image saved", len(assets) >= 1, str(len(assets)))
    chapter_html = (store.book_dir(mht["id"]) / "chapters" / "0.html").read_text("utf-8")
    check("mht image rewritten", "/assets/" in chapter_html)

    # ---------------- TAR / ZIP ----------------
    tar_book = book_import.import_file("测试书.tar.gz", make_tar_gz())
    check("tar title", tar_book["title"] == "测试书", tar_book["title"])
    check("tar chapters", len(tar_book["chapters"]) == 2, str(titles(tar_book)))

    zip_book = book_import.import_file("测试书.zip", make_zip_txt())
    check("zip txt title", zip_book["title"] == "测试书", zip_book["title"])
    check("zip txt chapters", len(zip_book["chapters"]) == 2, str(titles(zip_book)))

    epub_in_zip = book_import.import_file("打包.zip", make_zip_epub())
    check("zip epub title", epub_in_zip["title"] == "雾岭来信", epub_in_zip["title"])
    check("zip epub chapters", len(epub_in_zip["chapters"]) == 2, str(titles(epub_in_zip)))

    # ---------------- PDF / MOBI / CBZ ----------------
    pdf = book_import.import_file("文字版.pdf", make_pdf())
    check("pdf title", pdf["title"] == "文字版", pdf["title"])
    check("pdf chapter", len(pdf["chapters"]) == 1, str(titles(pdf)))
    pdf_html = (store.book_dir(pdf["id"]) / "chapters" / "0.html").read_text("utf-8")
    check("pdf text extracted", "Hello PDF reader" in pdf_html, pdf_html[:120])

    mobi = book_import.import_file("雾中书.mobi", make_mobi("这是 MOBI 正文。"))
    check("mobi title", mobi["title"] == "雾中书", mobi["title"])
    check("mobi chapters", len(mobi["chapters"]) == 2, str(titles(mobi)))
    mobi_html = (store.book_dir(mobi["id"]) / "chapters" / "0.html").read_text("utf-8")
    check("mobi text", "这是 MOBI 正文。" in mobi_html, mobi_html[:120])

    azw3 = book_import.import_file("雾中书.azw3", make_mobi("这是 KF8 正文。", mobi_type=8))
    check("azw3 label", azw3["source"].get("label") == "AZW3", str(azw3["source"]))
    check("azw3 chapters", len(azw3["chapters"]) == 2, str(titles(azw3)))

    cbz = book_import.import_file("漫画.cbz", make_cbz())
    check("cbz pages", len(cbz["chapters"]) == 2, str(titles(cbz)))
    check("cbz cover", bool(cbz.get("cover")), str(cbz.get("cover")))
    first_page = (store.book_dir(cbz["id"]) / "chapters" / "0.html").read_text("utf-8")
    second_page = (store.book_dir(cbz["id"]) / "chapters" / "1.html").read_text("utf-8")
    check("cbz natural order", first_page != second_page and "comic-page" in first_page)
    check("cbz assets", len(list((store.book_dir(cbz["id"]) / "assets").glob("*"))) >= 2)

    zip_comic = book_import.import_file("图片包.zip", make_cbz())
    check("image zip becomes cbz", zip_comic["source"].get("type") == "cbz", str(zip_comic["source"]))

    # ---------------- rejected formats ----------------
    try:
        book_import.import_file("扫描版.pdf", make_pdf(""))
        check("scanned pdf rejected", False)
    except bookbuild.ImportFailed as exc:
        check("scanned pdf rejected", "扫描" in str(exc), str(exc))

    try:
        book_import.import_file("x.cbr", b"Rar!\x1a\x07\x00")
        check("cbr rejected", False)
    except bookbuild.ImportFailed as exc:
        check("cbr rejected", "CBR" in str(exc), str(exc))

    # ---------------- EPUB export / round trip ----------------
    export_data = epub_export.build_epub(cbz)
    with zipfile.ZipFile(io.BytesIO(export_data)) as archive:
        infos = archive.infolist()
        names = archive.namelist()
        check("epub export mimetype first", infos[0].filename == "mimetype")
        check("epub export mimetype stored", infos[0].compress_type == zipfile.ZIP_STORED)
        check("epub export opf", "OEBPS/content.opf" in names)
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        check("epub export chapters", 'href="chapters/0.xhtml"' in opf and
              'href="chapters/1.xhtml"' in opf)
        chapter0 = archive.read("OEBPS/chapters/0.xhtml").decode("utf-8")
        check("epub export image rewrite", "../assets/" in chapter0 and "/assets/20" not in chapter0,
              chapter0[:200])
        check("epub export asset files", any(name.startswith("OEBPS/assets/") for name in names))
    round_trip = book_import.import_file("导出.epub", export_data)
    check("epub round trip chapters", len(round_trip["chapters"]) == 2, str(titles(round_trip)))

    # ---------------- splitter regression ----------------
    sections = text_import.split_sections(
        "序章\n开场。\n第一回 归山\n山上。\n番外 小记\n后来。\n结尾。"
    )
    check("more heading words", [name for name, _ in sections] == ["序章", "第一回 归山", "番外 小记"],
          str([name for name, _ in sections]))

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("ALL FORMAT CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
