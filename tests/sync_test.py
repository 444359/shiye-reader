"""Sync bundle round-trip / merge / safety checks.

Run: python tests/sync_test.py
"""

from __future__ import annotations

import io
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["SHIYE_DATA_DIR"] = tempfile.mkdtemp(prefix="shiye-sync-test-")

import store  # noqa: E402
import sync  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def make_book(book_id: str) -> dict:
    book = {
        "id": book_id,
        "title": "同步测试书",
        "author": "拾页",
        "source": {"identity": "test:sync"},
        "chapters": [
            {"title": "第一章", "headings": [], "chars": 4},
            {"title": "第二章", "headings": [], "chars": 4},
        ],
        "chars": 8,
    }
    store.save_book(book)
    store.write_chapter_files(book_id, 0, "<p>第一章</p>", "第一章")
    store.write_chapter_files(book_id, 1, "<p>第二章</p>", "第二章")
    store.add_annotation(book_id, {"chapter": 0, "block": 0, "text": "本地批注"})
    store.update_progress(book_id, 0, 0.25, block=1, anchor="第一章", updated_at=100)
    return store.get_book(book_id)


def main() -> None:
    store.ensure_dirs()
    book_id = "20261203120000-abcdef"
    make_book(book_id)
    manifest = sync.manifest("test")
    item = next((b for b in manifest["books"] if b["id"] == book_id), None)
    check("manifest has book", item is not None)
    check("manifest progress timestamp", bool(item and item.get("progressUpdatedAt") == 100))
    check("manifest annotation count", bool(item and item.get("annotationCount") == 1))

    bundle = sync.export_bundle(book_id)
    check("bundle exported", bool(bundle and len(bundle) > 100))
    with zipfile.ZipFile(io.BytesIO(bundle or b"")) as zf:
        names = set(zf.namelist())
    check("bundle book.json", "book.json" in names)
    check("bundle chapter html", "chapters/0.html" in names)
    check("bundle annotations", "annotations.json" in names)

    store.delete_book(book_id)
    result = sync.import_bundle(bundle or b"")
    restored = store.get_book(book_id)
    check("import creates book", bool(result.get("created") and restored))
    check("import restores progress", bool(restored and restored["progress"]["chapter"] == 0))
    check("import restores annotations", len(store.list_annotations(book_id)) == 1)
    check(
        "import restores chapter",
        (store.book_dir(book_id) / "chapters" / "1.html").read_text("utf-8")
        == "<p>第二章</p>",
    )

    # A newer local progress must not be rolled back by an older bundle.
    older = sync.export_bundle(book_id) or b""
    store.update_progress(book_id, 1, 0.9, updated_at=300)
    sync.import_bundle(older)
    current = store.get_book(book_id) or {}
    check("older bundle keeps newer progress", current["progress"]["chapter"] == 1)
    check("older bundle keeps newer ratio", current["progress"]["ratio"] == 0.9)

    # The same source imported on both devices must collapse to one book,
    # keeping the newer phone progress and both annotations.
    other_id = "20261203120001-123abc"
    other = make_book(other_id)
    other["source"] = {"identity": "test:same-source"}
    other["title"] = "重复的书"
    store.save_book(other)
    store.update_progress(other_id, 1, 0.8, updated_at=900)
    store.add_annotation(other_id, {"chapter": 1, "block": 0, "text": "手机批注"})
    other_bundle = sync.export_bundle(other_id) or b""
    third_id = "20261203120002-456def"
    third = make_book(third_id)
    third["source"] = {"identity": "test:same-source"}
    third["title"] = "重复的书"
    store.save_book(third)
    store.update_progress(third_id, 0, 0.2, updated_at=500)
    store.add_annotation(third_id, {"chapter": 0, "block": 0, "text": "电脑批注"})
    dedupe = sync.import_bundle(other_bundle)
    check("duplicate replaced", dedupe.get("replacedId") == third_id)
    check("duplicate removed", store.get_book(third_id) is None)
    merged_dup = store.get_book(other_id) or {}
    check("duplicate keeps newer progress", merged_dup.get("progress", {}).get("chapter") == 1)
    check(
        "duplicate keeps both annotations",
        len(store.list_annotations(other_id)) >= 2,
        str(len(store.list_annotations(other_id))),
    )

    # apply_progress refuses stale writes.
    stale = sync.apply_progress(book_id, {"chapter": 0, "ratio": 0.1, "updatedAt": 200})
    check("stale progress refused", stale.get("applied") is False)
    fresh = sync.apply_progress(book_id, {"chapter": 0, "ratio": 0.5, "updatedAt": 400})
    check("fresh progress applied", fresh.get("applied") is True)

    # Zip-slip must be rejected before extraction.
    bad = io.BytesIO()
    with zipfile.ZipFile(bad, "w") as zf:
        zf.writestr("../evil.txt", "x")
        zf.writestr("book.json", "{}")
    try:
        sync.import_bundle(bad.getvalue())
        rejected = False
    except ValueError:
        rejected = True
    check("zip-slip rejected", rejected)

    shutil.rmtree(os.environ["SHIYE_DATA_DIR"], ignore_errors=True)
    if failures:
        print("\nFAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("\nAll sync checks passed.")


if __name__ == "__main__":
    main()
