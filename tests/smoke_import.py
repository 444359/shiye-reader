"""Import smoke test against the generated fixtures.

Run: python tests/smoke_import.py http://127.0.0.1:8899/index.html
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import epub_import  # noqa: E402
import html_import  # noqa: E402
import importer  # noqa: E402
import stats  # noqa: E402
import store  # noqa: E402
import text_import  # noqa: E402

FIX = HERE / "fixtures"
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8899/index.html"

    # ---------------- web article ----------------
    web = importer.import_url(url)
    chapter_html = (store.book_dir(web["id"]) / "chapters" / "0.html").read_text("utf-8")
    assets = list((store.book_dir(web["id"]) / "assets").glob("*"))
    check("web title", web["title"] == "晨雾里的旧书店", web["title"])
    check("web author", web["author"] == "林小满", web["author"])
    check("web chapters", len(web["chapters"]) == 1)
    check("web headings >= 3", len(web["chapters"][0]["headings"]) >= 3,
          str([h["title"] for h in web["chapters"][0]["headings"]]))
    check("web images localized", len(assets) >= 2, f"{len(assets)} assets")
    check("web img rewritten", '/assets/' in chapter_html and chapter_html.count("<img") >= 2)
    check("web script stripped", "<script" not in chapter_html.lower())
    check("web onclick stripped", "onclick" not in chapter_html.lower())
    check("web style attr stripped", ' style="' not in chapter_html.lower())
    check("web comments removed", "读者甲" not in chapter_html)
    check("web nav removed", "山间札记 · 本页仅用于" not in chapter_html)
    check("web data-src used", "fig2" in chapter_html or chapter_html.count("/assets/") >= 2)

    hits = store.search_book(web, "旧书店")
    check("web search", hits["total"] > 0, str(hits["total"]))
    store.update_progress(web["id"], 0, 0.42, block=3, anchor="清晨")
    refreshed = store.get_book(web["id"])
    check("progress persisted", refreshed and abs(refreshed["progress"]["ratio"] - 0.42) < 1e-6)
    check("paragraph anchor persisted",
          refreshed and refreshed["progress"].get("block") == 3
          and refreshed["progress"].get("anchor") == "清晨")

    # ---------------- html folder / zip ----------------
    zip_bytes = (FIX / "山中来信.zip").read_bytes()
    folder = html_import.import_zip(zip_bytes, "山中来信.zip")
    check("zip title", folder["title"] == "山中来信", folder["title"])
    check("zip chapters", len(folder["chapters"]) == 2,
          str([c["title"] for c in folder["chapters"]]))
    folder_assets = list((store.book_dir(folder["id"]) / "assets").glob("*"))
    check("zip images localized", len(folder_assets) >= 2, f"{len(folder_assets)} assets")
    folder_html = (store.book_dir(folder["id"]) / "chapters" / "0.html").read_text("utf-8")
    check("zip img rewritten", "/assets/" in folder_html)
    check("zip chapter order", "雾起" in folder["chapters"][0]["title"])

    # ---------------- epub ----------------
    epub_bytes = (FIX / "sample.epub").read_bytes()
    epub = epub_import.import_epub(epub_bytes, "sample.epub")
    check("epub title", epub["title"] == "雾岭来信", epub["title"])
    check("epub author", epub["author"] == "沈青", epub["author"])
    check("epub chapters", len(epub["chapters"]) == 2,
          str([c["title"] for c in epub["chapters"]]))
    check("epub toc names", epub["chapters"][0]["title"] == "第一章 山雨",
          epub["chapters"][0]["title"])
    check("epub cover", bool(epub.get("cover")), epub.get("cover", ""))
    epub_html = (store.book_dir(epub["id"]) / "chapters" / "0.html").read_text("utf-8")
    epub_assets = list((store.book_dir(epub["id"]) / "assets").glob("*"))
    check("epub images", len(epub_assets) >= 2, f"{len(epub_assets)} assets")
    check("epub style stripped", "<style" not in epub_html.lower())
    check("epub internal link kept", "#epub-" in epub_html)
    check("epub link map", bool(epub.get("linkMap")), str(epub.get("linkMap")))
    check("epub footnote anchor kept", 'href="#fn1"' in epub_html and 'id="fn1"' in epub_html)
    check("epub img rewritten", "/assets/" in epub_html)
    check("epub duplicate identity", bool(store.find_duplicate("file:" + hashlib.sha1(epub_bytes).hexdigest())))

    # ---------------- txt ----------------
    txt_bytes = (FIX / "sample.txt").read_bytes()
    txt = text_import.import_text(txt_bytes, "sample.txt")
    check("txt title", txt["title"] == "山中纪事", txt["title"])
    check("txt chapters", len(txt["chapters"]) == 3, str([c["title"] for c in txt["chapters"]]))
    check("txt chapter names", "入山" in txt["chapters"][0]["title"],
          txt["chapters"][0]["title"])
    check("txt searchable", "茶棚" in store.search_book(txt, "茶棚")["hits"][0]["before"]
          or store.search_book(txt, "茶棚")["total"] > 0)

    # ---------------- annotations / stats ----------------
    annotation = store.add_annotation(
        epub["id"],
        {"chapter": 0, "block": 2, "start": 0, "end": 8,
         "text": "山路在雨后", "note": "测试笔记", "color": "green"},
    )
    check("annotation saved", any(a["id"] == annotation["id"] for a in store.list_annotations(epub["id"])))
    check("annotation all view", any(a.get("bookTitle") == "雾岭来信" for a in store.all_annotations()))
    check("annotation count", store.count_annotations() >= 1)
    check("annotation deleted", store.delete_annotation(epub["id"], annotation["id"]))
    check("annotation removed", not store.list_annotations(epub["id"]))

    stats.add_seconds(epub["id"], 120)
    summary = stats.summary()
    check("stats today", summary["todaySeconds"] >= 120, str(summary["todaySeconds"]))
    check("stats streak", summary["streak"] >= 1, str(summary["streak"]))

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("ALL IMPORT CHECKS PASSED")
    print("books:", web["id"], folder["id"], epub["id"])


if __name__ == "__main__":
    main()
