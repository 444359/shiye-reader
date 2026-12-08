"""Full-library backup and restore for 拾页.

A backup is a ZIP with the books, fonts, library index and reading stats.  It
deliberately leaves out the LAN token, the phone-access switch, images cache
and logs, which belong to one particular installation.
"""

from __future__ import annotations

import io
import json
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

import store

FORMAT = 1
MAX_BACKUP_BYTES = 512 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_MEMBERS = 30000

_TOP_FILES = {"backup.json", "library.json", "stats.json", "inbox.json"}


def create_backup() -> bytes:
    store.ensure_dirs()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.writestr(
            "backup.json",
            json.dumps(
                {
                    "app": "shiye",
                    "kind": "backup",
                    "format": FORMAT,
                    "createdAt": int(time.time()),
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        for name in ("library.json", "stats.json", "inbox.json"):
            path = store.DATA_DIR / name
            if path.is_file():
                zf.write(path, name)
        for folder in ("books", "fonts"):
            base = store.DATA_DIR / folder
            if not base.is_dir():
                continue
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                arcname = path.relative_to(store.DATA_DIR).as_posix()
                zf.write(path, arcname)
    return buf.getvalue()


def _safe_members(zf: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    infos = zf.infolist()
    if len(infos) > MAX_MEMBERS:
        raise ValueError("备份文件数量太多")
    declared = sum(max(0, info.file_size) for info in infos)
    if declared > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("备份解压后太大")
    members: dict[str, zipfile.ZipInfo] = {}
    for info in infos:
        name = info.filename.replace("\\", "/")
        if not name or name.endswith("/"):
            continue
        parts = name.split("/")
        if name.startswith("/") or any(part in ("", ".", "..") for part in parts):
            raise ValueError("备份路径不安全")
        if name not in _TOP_FILES and not (
            name.startswith("books/") or name.startswith("fonts/")
        ):
            continue
        members[name] = info
    return members


def _read_member(zf: zipfile.ZipFile, info: zipfile.ZipInfo, budget: list[int]) -> bytes:
    data = zf.read(info)
    budget[0] += len(data)
    if budget[0] > MAX_UNCOMPRESSED_BYTES:
        raise ValueError("备份解压后太大")
    return data


def _validate_library(raw: bytes, members: dict[str, zipfile.ZipInfo]):
    try:
        items = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("书架索引损坏") from exc
    if not isinstance(items, list):
        raise ValueError("书架索引格式不正确")
    valid = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        book_id = str(item.get("id") or "")
        if not book_id or book_id in seen:
            continue
        try:
            store.book_dir(book_id)
        except ValueError:
            continue
        info = members.get(f"books/{book_id}/book.json")
        if not info:
            raise ValueError(f"备份缺少这本书的内容：{item.get('title') or book_id}")
        seen.add(book_id)
        valid.append(item)
    return valid


def restore_backup(data: bytes) -> dict:
    """Replace the current library with a backup, rolling back on failure."""
    if not data:
        raise ValueError("备份文件为空")
    if len(data) > MAX_BACKUP_BYTES:
        raise ValueError("备份文件太大")
    store.ensure_dirs()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("备份文件损坏") from exc

    with zf:
        members = _safe_members(zf)
        if "backup.json" not in members or "library.json" not in members:
            raise ValueError("这不是拾页备份文件")
        budget = [0]
        try:
            manifest = json.loads(
                _read_member(zf, members["backup.json"], budget).decode("utf-8")
            )
        except (UnicodeDecodeError, ValueError) as exc:
            raise ValueError("备份说明损坏") from exc
        if (
            not isinstance(manifest, dict)
            or manifest.get("app") != "shiye"
            or manifest.get("kind") != "backup"
            or int(manifest.get("format") or 0) != FORMAT
        ):
            raise ValueError("备份版本不兼容")
        books = _validate_library(
            _read_member(zf, members["library.json"], budget), members
        )
        if "inbox.json" in members:
            try:
                inbox_data = json.loads(
                    _read_member(zf, members["inbox.json"], budget).decode("utf-8")
                )
            except (UnicodeDecodeError, ValueError) as exc:
                raise ValueError("稍后读数据损坏") from exc
            if (
                not isinstance(inbox_data, dict)
                or not isinstance(inbox_data.get("items", []), list)
                or not isinstance(inbox_data.get("feeds", []), list)
            ):
                raise ValueError("稍后读数据格式不正确")

        staging = Path(tempfile.mkdtemp(prefix=".restore-", dir=store.DATA_DIR))
        old = Path(tempfile.mkdtemp(prefix=".restore-old-", dir=store.DATA_DIR))
        moved_old: list[str] = []
        moved_new: list[str] = []
        success = False
        try:
            for name, info in members.items():
                if name == "backup.json":
                    continue
                target = staging / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(_read_member(zf, info, budget))

            # Validate every book.json after extraction.
            for item in books:
                path = staging / "books" / item["id"] / "book.json"
                try:
                    book = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError, ValueError) as exc:
                    raise ValueError("书信息损坏") from exc
                if not isinstance(book, dict) or book.get("id") != item["id"]:
                    raise ValueError("书信息与书架索引不一致")
            (staging / "library.json").write_text(
                json.dumps(books, ensure_ascii=False, indent=2), encoding="utf-8"
            )

            replace_names = ["books", "fonts", "library.json", "stats.json"]
            if "inbox.json" in members:
                replace_names.append("inbox.json")
            for name in replace_names:
                current = store.DATA_DIR / name
                if current.exists():
                    shutil.move(str(current), str(old / name))
                    moved_old.append(name)
            for name in replace_names:
                source = staging / name
                if source.exists():
                    shutil.move(str(source), str(store.DATA_DIR / name))
                    moved_new.append(name)
            store.ensure_dirs()
            store.clear_text_cache()
            success = True
        except Exception:
            for name in moved_new:
                path = store.DATA_DIR / name
                if path.is_dir():
                    shutil.rmtree(path, ignore_errors=True)
                elif path.exists():
                    path.unlink()
            for name in moved_old:
                source = old / name
                if source.exists():
                    target = store.DATA_DIR / name
                    if target.is_dir():
                        shutil.rmtree(target, ignore_errors=True)
                    elif target.exists():
                        target.unlink()
                    shutil.move(str(source), str(target))
            store.ensure_dirs()
            store.clear_text_cache()
            raise
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            if success:
                shutil.rmtree(old, ignore_errors=True)

    store.clear_text_cache()
    return {
        "ok": True,
        "books": len(books),
        "createdAt": manifest.get("createdAt") or 0,
    }
