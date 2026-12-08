"""Assemble normalized books and persist them."""

from __future__ import annotations

import store


class ImportFailed(Exception):
    """User-facing import error (message is safe to show in the UI)."""


class DuplicateFound(Exception):
    def __init__(self, book_id: str, title: str, chapter_count: int = 0):
        super().__init__(f"already imported: {book_id}")
        self.book_id = book_id
        self.title = title
        self.chapter_count = chapter_count


def create_book(
    title: str,
    author: str,
    source: dict,
    chapters: list[dict],
    book_id: str | None = None,
) -> dict:
    clean: list[dict] = []
    for chapter in chapters:
        text = (chapter.get("text") or "").strip()
        html = (chapter.get("html") or "").strip()
        if not html or (not text and not chapter.get("image_only")):
            continue
        clean.append(
            {
                "title": (chapter.get("title") or "").strip() or "正文",
                "html": html,
                "text": text,
                "headings": chapter.get("headings") or [],
            }
        )
    if not clean:
        raise ImportFailed("没有提取到可读的正文内容")

    book_id = book_id or store.new_book_id()
    total_chars = 0
    chapter_meta = []
    for index, chapter in enumerate(clean):
        chars = len("".join(chapter["text"].split()))
        total_chars += chars
        chapter_meta.append(
            {
                "title": chapter["title"][:200],
                "headings": chapter["headings"],
                "chars": chars,
            }
        )
        store.write_chapter_files(book_id, index, chapter["html"], chapter["text"])

    book = {
        "id": book_id,
        "title": (title or "未命名").strip()[:300],
        "author": (author or "").strip()[:120],
        "source": source or {},
        "chapters": chapter_meta,
        "chars": total_chars,
        "addedAt": store._now(),
        "lastReadAt": None,
        "progress": {"chapter": 0, "ratio": 0.0},
    }
    store.save_book(book)
    return book
