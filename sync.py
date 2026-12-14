"""Device-to-device sync bundles for 拾页.

The desktop reader exports one ZIP per book (metadata, chapters, images and
annotations).  A phone imports that ZIP into its own local library with the
same book id, so reading progress and books can move between devices without
re-importing or losing annotations.
"""

from __future__ import annotations

import io
import json
import re
import shutil
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path

import store

BUNDLE_VERSION = 1
MAX_BUNDLE_BYTES = 256 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 512 * 1024 * 1024
MAX_MEMBERS = 5000
MAX_ANNOTATIONS = 5000

_CHAPTER_RE = re.compile(r"chapters/(\d+)\.(html|txt)")
_ASSET_RE = re.compile(r"assets/([0-9a-f]{12}\.[a-z0-9]+)")


def _json_bytes(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8")


def _parse_time(value) -> int:
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    if text.endswith("Z"):
        text = text[:-1] + "+0000"
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z"):
        try:
            return int(datetime.strptime(text, fmt).timestamp())
        except ValueError:
            continue
    return 0


def progress_timestamp(book: dict) -> int:
    """Epoch seconds for the last progress write, with a legacy fallback."""
    progress = book.get("progress") if isinstance(book.get("progress"), dict) else {}
    for candidate in (progress.get("updatedAt"), book.get("progressUpdatedAt")):
        if isinstance(candidate, (int, float)) and candidate > 0:
            return store.normalize_seconds(candidate)
    return _parse_time(book.get("lastReadAt"))


def progress_saved_at(book: dict) -> int:
    """Epoch milliseconds for the high-resolution save sequence (0 if legacy)."""
    progress = book.get("progress") if isinstance(book.get("progress"), dict) else {}
    return store.normalize_millis(
        book.get("progressSavedAt") or progress.get("savedAt") or 0
    )


def _book_payload(book: dict) -> dict:
    summary = store._summary(book)
    summary["progressUpdatedAt"] = progress_timestamp(book)
    summary["annotationCount"] = len(store.list_annotations(book["id"]))
    return summary


def manifest(version: str = "") -> dict:
    books = []
    for item in store.list_books():
        book = store.get_book(item.get("id") or "")
        if book:
            books.append(_book_payload(book))
        else:
            books.append(item)
    return {
        "app": "shiye",
        "version": version,
        "bundleVersion": BUNDLE_VERSION,
        "generatedAt": int(time.time()),
        "books": books,
    }


def export_bundle(book_id: str) -> bytes | None:
    book = store.get_book(book_id)
    if not book:
        return None
    bdir = store.book_dir(book_id)
    buf = io.BytesIO()
    payload = _book_payload(book)
    try:
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr(
                "manifest.json",
                _json_bytes(
                    {
                        "app": "shiye",
                        "bundleVersion": BUNDLE_VERSION,
                        "generatedAt": int(time.time()),
                        "book": payload,
                    }
                ),
            )
            zf.writestr("book.json", _json_bytes(book))
            chapters = bdir / "chapters"
            if chapters.is_dir():
                for path in sorted(chapters.iterdir()):
                    if path.is_file() and re.fullmatch(r"\d+\.(?:html|txt)", path.name):
                        zf.write(path, f"chapters/{path.name}")
            annotations = bdir / store.ANNOTATIONS_FILE
            if annotations.is_file():
                zf.writestr(store.ANNOTATIONS_FILE, annotations.read_bytes())
            assets = bdir / "assets"
            if assets.is_dir():
                for path in sorted(assets.iterdir()):
                    if path.is_file() and re.fullmatch(
                        r"[0-9a-f]{12}\.[a-z0-9]+", path.name
                    ):
                        zf.write(path, f"assets/{path.name}")
    except OSError:
        return None
    return buf.getvalue()


def _safe_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_MEMBERS:
        raise ValueError("同步包文件太多")
    declared = sum(max(0, info.file_size) for info in infos)
    if declared > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("同步包太大")
    members: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        parts = name.split("/")
        if name.startswith("/") or any(part in ("", ".", "..") for part in parts):
            raise ValueError("同步包路径不安全")
        members[name] = info
    return members


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: list[int]) -> bytes:
    data = zf.read(info)
    budget[0] += len(data)
    if budget[0] > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("同步包解压后太大")
    return data


def _valid_annotations(value) -> list[dict]:
    if not isinstance(value, list):
        return []
    result = []
    for item in value:
        if not isinstance(item, dict):
            continue
        if not item.get("id") or not str(item.get("text") or "").strip():
            continue
        result.append(item)
        if len(result) >= MAX_ANNOTATIONS:
            break
    return result


def import_bundle(data: bytes) -> dict:
    """Merge a bundle into the local library.

    The incoming copy wins for book content and, when its progress timestamp
    is newer, for reading progress.  Annotations are merged by id so neither
    device loses its notes.
    """
    if not data:
        raise ValueError("同步包为空")
    if len(data) > MAX_BUNDLE_BYTES:
        raise ValueError("同步包太大")
    store.ensure_dirs()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("同步包损坏") from exc

    with zf:
        members = _safe_members(zf)
        book_info = members.get("book.json")
        if not book_info:
            raise ValueError("同步包里没有 book.json")
        budget = [0]
        try:
            book = json.loads(_read_member(zf, book_info, budget).decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("书信息损坏") from exc
        if not isinstance(book, dict):
            raise ValueError("书信息损坏")
        book_id = str(book.get("id") or "")
        try:
            store.book_dir(book_id)
        except ValueError as exc:
            raise ValueError("书编号不正确") from exc

        incoming_annotations = []
        if store.ANNOTATIONS_FILE in members:
            try:
                incoming_annotations = _valid_annotations(
                    json.loads(
                        _read_member(zf, members[store.ANNOTATIONS_FILE], budget).decode(
                            "utf-8"
                        )
                    )
                )
            except (UnicodeDecodeError, ValueError):
                incoming_annotations = []

        temp_root = Path(tempfile.mkdtemp(prefix=".sync-", dir=store.DATA_DIR))
        try:
            chapters_dir = temp_root / "chapters"
            assets_dir = temp_root / "assets"
            chapters_dir.mkdir(parents=True, exist_ok=True)
            assets_dir.mkdir(parents=True, exist_ok=True)

            for name, info in members.items():
                chapter = _CHAPTER_RE.fullmatch(name)
                asset = _ASSET_RE.fullmatch(name)
                if chapter:
                    (chapters_dir / f"{chapter.group(1)}.{chapter.group(2)}").write_bytes(
                        _read_member(zf, info, budget)
                    )
                elif asset:
                    (assets_dir / asset.group(1)).write_bytes(
                        _read_member(zf, info, budget)
                    )

            # If the same book was imported separately on both devices, it has
            # two ids.  Adopt the desktop id, but carry over the phone's newer
            # progress and annotations before removing the duplicate.
            duplicate_id = ""
            identity = (book.get("source") or {}).get("identity") or ""
            if identity:
                duplicate = store.find_duplicate(identity, exclude_id=book_id)
                if duplicate and duplicate.get("id") != book_id:
                    duplicate_book = store.get_book(duplicate.get("id") or "")
                    if duplicate_book:
                        duplicate_id = duplicate_book["id"]
                        duplicate_ts = progress_timestamp(duplicate_book)
                        duplicate_saved = progress_saved_at(duplicate_book)
                        incoming_saved = progress_saved_at(book)
                        duplicate_newer = (
                            duplicate_saved > incoming_saved
                            if duplicate_saved or incoming_saved
                            else duplicate_ts > progress_timestamp(book)
                        )
                        if duplicate_newer:
                            book["progress"] = duplicate_book.get("progress")
                            book["progressUpdatedAt"] = duplicate_ts
                            if duplicate_saved:
                                book["progressSavedAt"] = duplicate_saved
                            book["lastReadAt"] = duplicate_book.get("lastReadAt")
                        if not book.get("category"):
                            book["category"] = duplicate_book.get("category") or ""
                        book["addedAt"] = duplicate_book.get("addedAt") or book.get(
                            "addedAt"
                        )
                        by_id = {
                            str(item.get("id")): item
                            for item in incoming_annotations
                            if item.get("id")
                        }
                        for item in store.list_annotations(duplicate_id):
                            if item.get("id") and str(item["id"]) not in by_id:
                                by_id[str(item["id"])] = item
                        incoming_annotations = list(by_id.values())

            existing = store.get_book(book_id)
            incoming_ts = progress_timestamp(book)
            local_ts = progress_timestamp(existing) if existing else 0
            incoming_saved = progress_saved_at(book)
            local_saved = progress_saved_at(existing) if existing else 0
            if incoming_saved or local_saved:
                use_incoming_progress = existing is None or incoming_saved >= local_saved
            else:
                use_incoming_progress = existing is None or incoming_ts >= local_ts
            created = existing is None

            if existing:
                merged = dict(existing)
                for key, value in book.items():
                    merged[key] = value
                merged["addedAt"] = existing.get("addedAt") or book.get("addedAt")
                if not merged.get("category"):
                    merged["category"] = existing.get("category") or ""
                if use_incoming_progress:
                    merged["progress"] = book.get("progress") or existing.get("progress")
                    merged["progressUpdatedAt"] = incoming_ts
                    if incoming_saved:
                        merged["progressSavedAt"] = incoming_saved
                    merged["lastReadAt"] = book.get("lastReadAt") or existing.get(
                        "lastReadAt"
                    )
                else:
                    merged["progress"] = existing.get("progress")
                    merged["progressUpdatedAt"] = local_ts
                    if local_saved:
                        merged["progressSavedAt"] = local_saved
                    else:
                        merged.pop("progressSavedAt", None)
                    merged["lastReadAt"] = existing.get("lastReadAt")
            else:
                merged = dict(book)
                merged.setdefault("progressUpdatedAt", incoming_ts)

            store.save_book(merged)

            target_chapters = store.book_dir(book_id) / "chapters"
            target_assets = store.book_dir(book_id) / "assets"
            target_chapters.mkdir(parents=True, exist_ok=True)
            target_assets.mkdir(parents=True, exist_ok=True)
            for path in chapters_dir.iterdir():
                shutil.copyfile(path, target_chapters / path.name)
            for path in assets_dir.iterdir():
                shutil.copyfile(path, target_assets / path.name)
            store.invalidate_text_cache(book_id)

            merged_annotations: dict[str, dict] = {}
            for item in store.list_annotations(book_id) if existing else []:
                if item.get("id"):
                    merged_annotations[str(item["id"])] = item
            for item in incoming_annotations:
                merged_annotations[str(item["id"])] = item
            if merged_annotations:
                store.write_json(
                    store.annotations_path(book_id),
                    list(merged_annotations.values()),
                )
            elif incoming_annotations:
                store.write_json(store.annotations_path(book_id), [])
            if duplicate_id and duplicate_id != book_id:
                store.delete_book(duplicate_id)
        finally:
            shutil.rmtree(temp_root, ignore_errors=True)

    return {
        "ok": True,
        "bookId": book_id,
        "created": created,
        "replacedId": duplicate_id,
        "progressUpdated": bool(use_incoming_progress),
        "annotations": len(merged_annotations),
    }


def apply_progress(book_id: str, data: dict) -> dict:
    # The timestamp check and the write must be one critical section. Two
    # progress saves arriving together could otherwise both pass the check and
    # the older one could land last.
    with store._lock:
        book = store.get_book(book_id)
        if not book:
            raise ValueError("book not found")
        incoming = data.get("updatedAt")
        incoming_ts = store.normalize_seconds(incoming) if incoming else 0
        incoming_saved = store.normalize_millis(data.get("savedAt")) if data.get("savedAt") else 0
        current_ts = progress_timestamp(book)
        progress = book.get("progress") if isinstance(book.get("progress"), dict) else {}
        current_saved = store.normalize_millis(
            book.get("progressSavedAt") or progress.get("savedAt") or 0
        )
        if incoming_saved and current_saved:
            if incoming_saved <= current_saved:
                return {
                    "applied": False,
                    "progressUpdatedAt": current_ts,
                    "progressSavedAt": current_saved,
                    "progress": progress,
                }
        elif incoming_ts and (
            incoming_ts < current_ts or (current_saved and incoming_ts == current_ts)
        ):
            return {
                "applied": False,
                "progressUpdatedAt": current_ts,
                "progressSavedAt": current_saved,
                "progress": progress,
            }
        try:
            chapter = int(data.get("chapter", 0))
            ratio = float(data.get("ratio", 0))
        except (TypeError, ValueError) as exc:
            raise ValueError("bad progress") from exc
        if not incoming_saved and incoming_ts:
            # Old clients only have second precision; retain a millisecond
            # sequence so later browser saves can be ordered against this one.
            incoming_saved = max(incoming_ts * 1000, current_saved + 1)
        summary = store.update_progress(
            book_id,
            chapter,
            ratio,
            block=data.get("block"),
            anchor=str(data.get("anchor") or ""),
            updated_at=incoming_ts or None,
            saved_at=incoming_saved or None,
        )
        if not summary:
            raise ValueError("book not found")
        return {
            "applied": True,
            "progressUpdatedAt": summary.get("progressUpdatedAt") or 0,
            "progressSavedAt": summary.get("progressSavedAt") or incoming_saved or 0,
            "progress": summary.get("progress") or {},
        }
