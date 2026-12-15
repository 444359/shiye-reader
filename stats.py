"""Local reading time statistics (no account, no network).

Stats are stored per day with per-device cumulative contributions so two
computers can merge them without double counting:

    days["YYYY-MM-DD"] = {
        "seconds": total, "books": {bookId: total},
        "devices": {deviceId: {"seconds": n, "books": {bookId: n}}}
    }

Merging uses max() per device/day/book, which is idempotent and additive
across devices. Legacy stats.json files without "devices" are migrated by
assigning their existing totals to this installation's generated deviceId.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from datetime import date, timedelta

import store

STATS_FILE = store.DATA_DIR / "stats.json"
_lock = threading.RLock()
_DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DEVICE_RE = re.compile(r"^[0-9a-zA-Z_-]{4,64}$")
_MAX_DAY_SECONDS = 10**9


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _clean_books(value) -> dict:
    if not isinstance(value, dict):
        return {}
    books: dict[str, int] = {}
    for key, raw in value.items():
        try:
            seconds = int(raw or 0)
        except (TypeError, ValueError):
            continue
        if seconds > 0:
            books[str(key)] = min(seconds, _MAX_DAY_SECONDS)
    return books


def _clean_seconds(value) -> int:
    try:
        seconds = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(seconds, _MAX_DAY_SECONDS))


def _new_device_id() -> str:
    return secrets.token_hex(4)


def _normalize(data) -> dict:
    if not isinstance(data, dict):
        data = {}
    device_id = str(data.get("deviceId") or "").strip()
    if not _DEVICE_RE.fullmatch(device_id):
        device_id = _new_device_id()
    data["deviceId"] = device_id

    raw_days = data.get("days") if isinstance(data.get("days"), dict) else {}
    days: dict[str, dict] = {}
    for day_key, entry in raw_days.items():
        key = str(day_key)
        if not _DAY_RE.fullmatch(key) or not isinstance(entry, dict):
            continue
        raw_devices = entry.get("devices")
        devices: dict[str, dict] = {}
        if isinstance(raw_devices, dict) and raw_devices:
            for dev_id, contrib in raw_devices.items():
                dev_key = str(dev_id)
                if not _DEVICE_RE.fullmatch(dev_key) or not isinstance(contrib, dict):
                    continue
                devices[dev_key] = {
                    "seconds": _clean_seconds(contrib.get("seconds")),
                    "books": _clean_books(contrib.get("books")),
                }
        else:
            # Legacy file (pre-stats-sync): assign this day to this device.
            devices[device_id] = {
                "seconds": _clean_seconds(entry.get("seconds")),
                "books": _clean_books(entry.get("books")),
            }
        total_books: dict[str, int] = {}
        for contrib in devices.values():
            for book_id, seconds in contrib["books"].items():
                total_books[book_id] = total_books.get(book_id, 0) + seconds
        days[key] = {
            "seconds": sum(contrib["seconds"] for contrib in devices.values()),
            "books": total_books,
            "devices": devices,
        }

    data["days"] = days
    data["totalSeconds"] = sum(entry["seconds"] for entry in days.values())
    return data


def _fingerprint(data: dict) -> str:
    return json.dumps(data, sort_keys=True, ensure_ascii=False)


def _load() -> dict:
    store.ensure_dirs()
    with _lock:
        raw = store.read_json(STATS_FILE, {})
        # Capture before _normalize mutates raw in place; otherwise the
        # migration fingerprint would compare equal and deviceId/devices would
        # never be persisted (generating a new random deviceId on every call).
        before = _fingerprint(raw)
        data = _normalize(raw)
        if before != _fingerprint(data):
            # Persist migration (deviceId / per-device buckets) once.
            _save(data)
        return data


def _save(data: dict) -> None:
    store.write_json(STATS_FILE, data)


def add_seconds(book_id: str = "", seconds: int = 30) -> dict:
    seconds = max(1, min(int(seconds or 30), 300))
    with _lock:
        data = _load()
        day = data["days"].setdefault(
            _today(), {"seconds": 0, "books": {}, "devices": {}}
        )
        device = day["devices"].setdefault(
            data["deviceId"], {"seconds": 0, "books": {}}
        )
        device["seconds"] = int(device.get("seconds", 0)) + seconds
        if book_id:
            books = device.setdefault("books", {})
            books[book_id] = int(books.get(book_id, 0)) + seconds
        day["seconds"] = int(day.get("seconds", 0)) + seconds
        if book_id:
            books = day.setdefault("books", {})
            books[book_id] = int(books.get(book_id, 0)) + seconds
        data["totalSeconds"] = int(data.get("totalSeconds", 0)) + seconds
        _save(data)
        return {"todaySeconds": day["seconds"], "totalSeconds": data["totalSeconds"]}


def export_sync() -> dict:
    """Return all device-attributed contributions for two-way sync."""
    with _lock:
        data = _load()
        return {
            "app": "shiye",
            "deviceId": data["deviceId"],
            "generatedAt": int(time.time()),
            "days": data["days"],
            "totalSeconds": data["totalSeconds"],
        }


def merge_remote(payload) -> dict:
    """Merge remote per-device stats using max() per device/day/book.

    Idempotent: repeated merges of the same snapshot do not double count.
    Returns {"ok", "changed", "totalSeconds"}.
    """
    if not isinstance(payload, dict):
        return {"ok": False, "changed": False, "totalSeconds": 0}
    with _lock:
        data = _load()
        incoming_days = payload.get("days")
        if not isinstance(incoming_days, dict):
            return {
                "ok": True,
                "changed": False,
                "totalSeconds": int(data.get("totalSeconds", 0)),
            }
        remote_device = str(payload.get("deviceId") or "legacy-device")
        if not _DEVICE_RE.fullmatch(remote_device):
            remote_device = "legacy-device"
        changed = False
        for day_key, incoming in incoming_days.items():
            key = str(day_key)
            if not _DAY_RE.fullmatch(key) or not isinstance(incoming, dict):
                continue
            raw_devices = incoming.get("devices")
            if isinstance(raw_devices, dict) and raw_devices:
                incoming_devices = raw_devices
            else:
                incoming_devices = {
                    remote_device: {
                        "seconds": _clean_seconds(incoming.get("seconds")),
                        "books": _clean_books(incoming.get("books")),
                    }
                }
            day = data["days"].setdefault(
                key, {"seconds": 0, "books": {}, "devices": {}}
            )
            devices = day.setdefault("devices", {})
            for dev_id, contrib in incoming_devices.items():
                dev_key = str(dev_id)
                if not _DEVICE_RE.fullmatch(dev_key):
                    continue
                if not isinstance(contrib, dict):
                    continue
                in_seconds = _clean_seconds(contrib.get("seconds"))
                in_books = _clean_books(contrib.get("books"))
                old = devices.get(dev_key)
                if old is None:
                    if in_seconds <= 0 and not in_books:
                        continue
                    devices[dev_key] = {"seconds": in_seconds, "books": in_books}
                    changed = True
                    continue
                old_seconds = _clean_seconds(old.get("seconds"))
                old_books = _clean_books(old.get("books"))
                merged_seconds = max(old_seconds, in_seconds)
                merged_books = dict(old_books)
                for book_id, seconds in in_books.items():
                    if seconds > int(merged_books.get(book_id, 0)):
                        merged_books[book_id] = seconds
                if merged_seconds != old_seconds or merged_books != old_books:
                    devices[dev_key] = {
                        "seconds": merged_seconds,
                        "books": merged_books,
                    }
                    changed = True
        if changed:
            data = _normalize(data)
            _save(data)
        return {
            "ok": True,
            "changed": changed,
            "totalSeconds": int(data.get("totalSeconds", 0)),
        }


def _streak(days: dict) -> int:
    if not days:
        return 0
    cursor = date.today()
    if str(cursor) not in days or int(days[str(cursor)].get("seconds", 0)) <= 0:
        cursor = cursor - timedelta(days=1)
    count = 0
    while count < 3650:
        entry = days.get(str(cursor))
        if not entry or int(entry.get("seconds", 0)) <= 0:
            break
        count += 1
        cursor = cursor - timedelta(days=1)
    return count


def summary() -> dict:
    with _lock:
        data = _load()
        days = data["days"]
        today_seconds = int(days.get(_today(), {}).get("seconds", 0))
        series = []
        for offset in range(29, -1, -1):
            key = str(date.today() - timedelta(days=offset))
            series.append(
                {"date": key, "seconds": int(days.get(key, {}).get("seconds", 0))}
            )
        week = series[-7:]
        total_week = sum(item["seconds"] for item in week)
        return {
            "todaySeconds": today_seconds,
            "weekSeconds": total_week,
            "totalSeconds": int(data.get("totalSeconds", 0)),
            "streak": _streak(days),
            "days": week,
            "month": series,
            "bookCount": len(store.list_books()),
            "annotationCount": store.count_annotations(),
        }
