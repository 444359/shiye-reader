"""Local custom-font storage for the reader.

Fonts are kept under data/fonts so they travel with a data backup and can be
served to both the desktop and phone browser.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from pathlib import Path

import store

FONT_DIR = store.DATA_DIR / "fonts"
INDEX_PATH = FONT_DIR / "fonts.json"
MAX_FONT_BYTES = 20 * 1024 * 1024
MIN_FONT_BYTES = 1024
FONT_ID_RE = re.compile(r"^[0-9a-f]{12}$")
FONT_FILE_RE = re.compile(r"^([0-9a-f]{12})\.(ttf|otf|woff2?)$")
ALLOWED_EXT = {".ttf", ".otf", ".woff", ".woff2"}
MAGIC = {
    ".ttf": (b"\x00\x01\x00\x00", b"true"),
    ".otf": (b"OTTO", b"\x00\x01\x00\x00"),
    ".woff": (b"wOFF",),
    ".woff2": (b"wOF2",),
}
MIME = {
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


class FontError(ValueError):
    pass


def _ensure() -> None:
    FONT_DIR.mkdir(parents=True, exist_ok=True)


def _load_index() -> list[dict]:
    _ensure()
    try:
        raw = json.loads(INDEX_PATH.read_text("utf-8"))
        if isinstance(raw, list):
            return [item for item in raw if isinstance(item, dict)]
    except (OSError, ValueError):
        pass
    return []


def _save_index(items: list[dict]) -> None:
    _ensure()
    tmp = INDEX_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), "utf-8")
    os.replace(tmp, INDEX_PATH)


def _clean_name(filename: str) -> str:
    stem = Path(str(filename or "")).stem
    stem = re.sub(r"[\x00-\x1f\x7f]", "", stem).strip()
    return stem[:60] or "自定义字体"


def _entry(item: dict) -> dict:
    filename = str(item.get("file") or "")
    return {
        "id": item.get("id", ""),
        "name": item.get("name", "自定义字体"),
        "file": filename,
        "url": f"/fonts/{filename}" if filename else "",
        "size": int(item.get("size") or 0),
        "addedAt": item.get("addedAt", ""),
    }


def list_fonts() -> list[dict]:
    items = []
    changed = False
    for item in _load_index():
        filename = str(item.get("file") or "")
        if not FONT_FILE_RE.fullmatch(filename):
            changed = True
            continue
        if not (FONT_DIR / filename).is_file():
            changed = True
            continue
        items.append(_entry(item))
    if changed:
        _save_index([
            {key: value for key, value in item.items() if key != "url"}
            for item in items
        ])
    return items


def get_font(font_id: str) -> dict | None:
    if not FONT_ID_RE.fullmatch(font_id or ""):
        return None
    for item in list_fonts():
        if item["id"] == font_id:
            return item
    return None


def save_font(filename: str, data: bytes) -> dict:
    if not data or len(data) < MIN_FONT_BYTES:
        raise FontError("字体文件太小，可能不是有效字体")
    if len(data) > MAX_FONT_BYTES:
        raise FontError("字体文件太大，最多 20 MB")
    suffix = Path(str(filename or "")).suffix.lower()
    if suffix not in ALLOWED_EXT:
        raise FontError("只支持 TTF / OTF / WOFF / WOFF2 字体")
    if not any(data.startswith(magic) for magic in MAGIC[suffix]):
        raise FontError("这个文件不是有效的字体")

    _ensure()
    digest = hashlib.sha1(data).hexdigest()
    font_id = digest[:12]
    target = FONT_DIR / f"{font_id}{suffix}"
    items = _load_index()
    existing = next((item for item in items if item.get("id") == font_id), None)
    if existing:
        return _entry(existing)

    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)
    entry = {
        "id": font_id,
        "name": _clean_name(filename),
        "file": target.name,
        "size": len(data),
        "addedAt": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    items.insert(0, entry)
    _save_index(items)
    return _entry(entry)


def delete_font(font_id: str) -> bool:
    if not FONT_ID_RE.fullmatch(font_id or ""):
        return False
    items = _load_index()
    keep = []
    removed = None
    for item in items:
        if item.get("id") == font_id:
            removed = item
        else:
            keep.append(item)
    if not removed:
        return False
    filename = str(removed.get("file") or "")
    if FONT_FILE_RE.fullmatch(filename):
        try:
            (FONT_DIR / filename).unlink()
        except OSError:
            pass
    _save_index(keep)
    return True


def font_file(filename: str) -> tuple[Path, str] | None:
    match = FONT_FILE_RE.fullmatch(filename or "")
    if not match:
        return None
    path = FONT_DIR / filename
    if not path.is_file():
        return None
    return path, MIME["." + match.group(2)]
