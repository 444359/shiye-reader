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

    # ---------------- blocked formats ----------------
    try:
        book_import.import_file("x.pdf", b"%PDF-1.7\n...")
        check("pdf rejected", False)
    except bookbuild.ImportFailed as exc:
        check("pdf rejected", "PDF" in str(exc), str(exc))

    try:
        book_import.import_file("x.mobi", b"\x00" * 60 + b"BOOKMOBI" + b"\x00" * 20)
        check("mobi rejected", False)
    except bookbuild.ImportFailed as exc:
        check("mobi rejected", "MOBI" in str(exc), str(exc))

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
