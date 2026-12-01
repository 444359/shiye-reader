"""Local reading time statistics (no account, no network)."""

from __future__ import annotations

import json
import threading
import time
from datetime import date, timedelta

import store

STATS_FILE = store.DATA_DIR / "stats.json"
_lock = threading.RLock()


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def _load() -> dict:
    store.ensure_dirs()
    data = store.read_json(STATS_FILE, {})
    if not isinstance(data, dict):
        data = {}
    if not isinstance(data.get("days"), dict):
        data["days"] = {}
    if not isinstance(data.get("totalSeconds"), (int, float)):
        data["totalSeconds"] = 0
    return data


def _save(data: dict) -> None:
    store.write_json(STATS_FILE, data)


def add_seconds(book_id: str = "", seconds: int = 30) -> dict:
    seconds = max(1, min(int(seconds or 30), 300))
    with _lock:
        data = _load()
        day = data["days"].setdefault(_today(), {"seconds": 0, "books": {}})
        day["seconds"] = int(day.get("seconds", 0)) + seconds
        if book_id:
            books = day.setdefault("books", {})
            books[book_id] = int(books.get(book_id, 0)) + seconds
        data["totalSeconds"] = int(data.get("totalSeconds", 0)) + seconds
        _save(data)
        return {"todaySeconds": day["seconds"], "totalSeconds": data["totalSeconds"]}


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
