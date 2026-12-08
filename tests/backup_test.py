"""Backup / restore round-trip checks.

Run: python tests/backup_test.py
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
os.environ["SHIYE_DATA_DIR"] = tempfile.mkdtemp(prefix="shiye-backup-test-")

import backup  # noqa: E402
import store  # noqa: E402

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def main() -> None:
    store.ensure_dirs()
    book_id = "20261208100000-abcdef"
    book = {
        "id": book_id,
        "title": "备份测试书",
        "author": "拾页",
        "source": {"identity": "file:backup-test"},
        "chapters": [{"title": "第一章", "headings": [], "chars": 3}],
        "chars": 3,
    }
    store.save_book(book)
    store.write_chapter_files(book_id, 0, "<p>正文</p>", "正文")
    store.add_annotation(book_id, {"chapter": 0, "block": 0, "text": "备份批注"})
    store.update_progress(book_id, 0, 0.5, updated_at=123)
    inbox_file = store.DATA_DIR / "inbox.json"
    inbox_file.write_text(
        '{"items":[{"id":"abc123","url":"https://example.com/a"}],"feeds":[]}',
        encoding="utf-8",
    )

    data = backup.create_backup()
    check("backup created", bool(data and len(data) > 100))
    with zipfile.ZipFile(__import__("io").BytesIO(data)) as zf:
        names = set(zf.namelist())
    check("backup manifest", "backup.json" in names)
    check("backup library", "library.json" in names)
    check("backup inbox", "inbox.json" in names)
    check("backup book", f"books/{book_id}/book.json" in names)
    check("backup chapter", f"books/{book_id}/chapters/0.html" in names)
    check("backup annotations", f"books/{book_id}/annotations.json" in names)

    store.delete_book(book_id)
    inbox_file.write_text('{"items":[],"feeds":[]}', encoding="utf-8")
    result = backup.restore_backup(data)
    check("restore reports book", result.get("books") == 1, str(result))
    check("restore inbox", '"abc123"' in inbox_file.read_text(encoding="utf-8"))
    restored = store.get_book(book_id)
    check("restore book", bool(restored))
    check("restore progress", bool(restored and restored["progress"]["ratio"] == 0.5))
    check("restore annotation", len(store.list_annotations(book_id)) == 1)
    check(
        "restore chapter",
        (store.book_dir(book_id) / "chapters" / "0.html").read_text("utf-8")
        == "<p>正文</p>",
    )

    before = store.list_books()
    try:
        backup.restore_backup(b"not a zip")
        rejected = False
    except ValueError:
        rejected = True
    check("bad backup rejected", rejected)
    check("bad restore keeps library", len(store.list_books()) == len(before))

    shutil.rmtree(os.environ["SHIYE_DATA_DIR"], ignore_errors=True)
    if failures:
        print("\nFAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("\nAll backup checks passed.")


if __name__ == "__main__":
    main()
