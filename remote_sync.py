"""Two-way sync between this reader and another Shiye computer.

The local reader stays fully offline. When a link is configured, a background
thread pulls missing/newer books and pushes local progress on a schedule; the
browser can also trigger an immediate progress push when leaving a book.
"""

from __future__ import annotations

import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import stats
import store
import sync

CONFIG_FILE = Path(store.DATA_DIR) / "remote.json"
MAX_BUNDLE = sync.MAX_BUNDLE_BYTES
USER_AGENT = "ShiyeReader/2.5 remote-sync"
AUTO_INTERVAL = 180
# Large books can take many minutes over a Tailscale relay; per-socket reads
# must not time out while the upload/download is still moving.
TRANSFER_TIMEOUT = 900
_sync_lock = threading.Lock()
_job_lock = threading.RLock()
_job: dict | None = None
_auto_thread = None
_wake_event = threading.Event()
logger = logging.getLogger("shiye.remote")


def parse_link(raw: str) -> tuple[str, str]:
    value = (raw or "").strip()
    if not value:
        raise ValueError("请先粘贴电脑书架链接")
    parts = urllib.parse.urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("链接需要以 http:// 或 https:// 开头")
    token = (urllib.parse.parse_qs(parts.query).get("t") or [""])[0]
    path = parts.path.rstrip("/")
    base = f"{parts.scheme}://{parts.netloc}{'' if path in ('', '/') else path}"
    return base, token


def _request(
    base: str,
    path: str,
    token: str,
    *,
    data: bytes | None = None,
    content_type: str = "",
    timeout: int = 30,
    progress=None,
) -> bytes:
    query = "?" + urllib.parse.urlencode({"t": token}) if token else ""
    request = urllib.request.Request(
        base + path + query,
        data=data,
        headers={
            "User-Agent": USER_AGENT,
            **({"Content-Type": content_type} if content_type else {}),
        },
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if progress is None:
                return response.read()
            total = 0
            try:
                total = int(response.headers.get("Content-Length") or 0)
            except (TypeError, ValueError):
                total = 0
            chunks: list[bytes] = []
            received = 0
            last_report = 0.0
            while True:
                chunk = response.read(64 * 1024)
                if not chunk:
                    break
                chunks.append(chunk)
                received += len(chunk)
                now = time.monotonic()
                if total and (now - last_report >= 0.4 or received >= total):
                    progress(received, total)
                    last_report = now
            return b"".join(chunks)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            payload = json.loads(exc.read().decode("utf-8"))
            detail = str(payload.get("error") or "")
        except Exception:
            detail = ""
        if exc.code == 403:
            raise ValueError("链接里的令牌无效，或对方没有开启手机访问") from exc
        raise ValueError(detail or f"对方电脑返回 {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise ValueError(f"连不上对方电脑：{exc.reason}") from exc


def _json(base: str, path: str, token: str, payload=None, timeout=30) -> dict:
    data = None
    ctype = ""
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        ctype = "application/json"
    raw = _request(base, path, token, data=data, content_type=ctype, timeout=timeout)
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("对方返回的不是拾页数据") from exc
    return value if isinstance(value, dict) else {}


def _tighten_config_permissions() -> None:
    """remote.json contains the access token; keep it readable only by the owner."""
    if os.name != "posix":
        return
    try:
        if CONFIG_FILE.exists():
            os.chmod(CONFIG_FILE, 0o600)
    except OSError:
        pass


def load_config() -> dict:
    data = store.read_json(CONFIG_FILE, {})
    if not isinstance(data, dict):
        return {}
    _tighten_config_permissions()
    url = str(data.get("url") or "").strip()
    token = str(data.get("token") or "").strip()
    if not url:
        return {}
    link = url + ("?" + urllib.parse.urlencode({"t": token}) if token else "")
    return {
        "url": url,
        "token": token,
        "link": link,
        "lastSync": int(data.get("lastSync") or 0),
    }


def save_config(base: str, token: str) -> None:
    store.write_json(
        CONFIG_FILE,
        {"url": base, "token": token, "lastSync": int(time.time())},
    )
    # On POSIX make it owner-only; older versions left it at 0644.
    _tighten_config_permissions()
    # Do not wake the auto-sync loop here: save_config runs at the end of a
    # full sync, and waking the loop made it immediately grab the sync lock
    # for push_progress_all(), so clicking "sync again" right away got a
    # transient "正在同步，请稍候" 422.


def forget() -> None:
    try:
        CONFIG_FILE.unlink()
    except OSError:
        pass


def _sync_stats(base: str, token: str, report=None) -> bool:
    """Two-way merge of per-device reading-day stats.

    Idempotent: each device's daily contribution is merged with max(), so
    repeated syncs never double count but days/minutes from both computers
    combine. Returns True when local stats changed.
    """
    if report:
        report("正在同步阅读足迹…")
    remote = _json(base, "/api/sync/stats", token)
    merged = stats.merge_remote(remote)
    local = stats.export_sync()
    _json(base, "/api/sync/stats", token, local)
    return bool(merged.get("changed"))


def _stamp(book: dict) -> int:
    progress = book.get("progress") if isinstance(book.get("progress"), dict) else {}
    saved = book.get("progressSavedAt") or progress.get("savedAt")
    if saved:
        return store.normalize_millis(saved)
    return sync.progress_timestamp(book) * 1000


def _manifest(base: str, token: str) -> dict[str, dict]:
    payload = _json(base, "/api/sync/manifest", token)
    if payload.get("app") != "shiye":
        raise ValueError("这个链接不是拾页阅读器")
    return {
        str(item.get("id")): item
        for item in (payload.get("books") or [])
        if isinstance(item, dict) and item.get("id")
    }


def sync_all(raw_url: str, progress=None) -> dict:
    if not _sync_lock.acquire(blocking=False):
        raise ValueError("正在同步，请稍候")
    try:
        return _sync_all(raw_url, progress)
    finally:
        _sync_lock.release()


def _human_size(num: int) -> str:
    if num >= 1048576:
        return f"{num / 1048576:.1f}MB"
    if num >= 1024:
        return f"{num / 1024:.0f}KB"
    return f"{num}B"


def _progress_payload(
    book_id: str, local_book: dict, local_stamp: int
) -> dict | None:
    progress_data = (
        local_book.get("progress") if isinstance(local_book.get("progress"), dict) else {}
    )
    if not progress_data:
        return None
    payload = {
        "bookId": book_id,
        "chapter": int(progress_data.get("chapter") or 0),
        "ratio": float(progress_data.get("ratio") or 0),
        "updatedAt": sync.progress_timestamp(local_book),
        "savedAt": local_stamp,
    }
    if progress_data.get("block") is not None:
        payload["block"] = progress_data.get("block")
    if progress_data.get("anchor"):
        payload["anchor"] = progress_data.get("anchor")
    return payload


def _sync_all(raw_url: str, progress=None) -> dict:
    base, token = parse_link(raw_url)

    def report(message: str) -> None:
        if progress:
            progress(message)

    report("正在读取两台电脑的书架…")
    remote_books = _manifest(base, token)
    local_books = {item["id"]: item for item in store.list_books()}

    pulled = 0
    skipped = 0
    pending: list[tuple[str, dict]] = []
    for book_id, remote_book in remote_books.items():
        local_book = local_books.get(book_id)
        local_stamp = _stamp(local_book) if local_book else 0
        remote_stamp = _stamp(remote_book)
        local_notes = len(store.list_annotations(book_id)) if local_book else 0
        remote_notes = int(remote_book.get("annotationCount") or 0)
        if local_book and remote_stamp <= local_stamp and remote_notes <= local_notes:
            skipped += 1
            continue
        pending.append((book_id, remote_book))

    for index, (book_id, remote_book) in enumerate(pending, 1):
        title = remote_book.get("title") or "未命名"
        count = len(pending)
        report(f"正在下载《{title}》（{index}/{count}）…")

        def on_download(
            received: int,
            total: int,
            _title: str = title,
            _index: int = index,
            _count: int = count,
        ) -> None:
            pct = int(received * 100 / total) if total else 0
            report(
                f"正在下载《{_title}》（{_index}/{_count}）"
                f" {pct}% · {_human_size(received)}/{_human_size(total)}"
            )

        try:
            bundle = _request(
                base,
                f"/api/sync/book/{book_id}",
                token,
                timeout=TRANSFER_TIMEOUT,
                progress=on_download if progress else None,
            )
        except ValueError as exc:
            logger.warning("remote download failed: %s", exc)
            continue
        if not bundle or len(bundle) > MAX_BUNDLE:
            continue
        report(f"正在写入《{title}》（{index}/{count}）…")
        try:
            sync.import_bundle(bundle)
            pulled += 1
        except ValueError:
            continue

    report("正在回传本机进度…")
    pushed_progress = 0
    pushed_books = 0
    try:
        remote_after = _manifest(base, token)
    except ValueError:
        remote_after = remote_books
    actions: list[tuple[str, dict]] = []
    for book_id, local_book in {item["id"]: item for item in store.list_books()}.items():
        remote_book = remote_after.get(book_id)
        local_stamp = _stamp(local_book)
        remote_stamp = _stamp(remote_book) if remote_book else 0
        local_notes = len(store.list_annotations(book_id))
        remote_notes = int(remote_book.get("annotationCount") or 0) if remote_book else -1
        if remote_book is None or local_notes > remote_notes:
            actions.append(("book", local_book))
            continue
        if local_stamp <= remote_stamp:
            continue
        if _progress_payload(book_id, local_book, local_stamp):
            actions.append(("progress", local_book))

    for index, (kind, local_book) in enumerate(actions, 1):
        book_id = local_book["id"]
        title = local_book.get("title") or "未命名"
        count = len(actions)
        if kind == "book":
            report(f"正在回传《{title}》（{index}/{count}）…")
            bundle = sync.export_bundle(book_id)
            if not bundle:
                continue
            try:
                _request(
                    base,
                    "/api/sync/import",
                    token,
                    data=bundle,
                    content_type="application/zip",
                    timeout=TRANSFER_TIMEOUT,
                )
                pushed_books += 1
            except ValueError as exc:
                logger.warning("remote upload failed: %s", exc)
            continue
        payload = _progress_payload(book_id, local_book, _stamp(local_book))
        if not payload:
            continue
        report(f"正在回传进度《{title}》（{index}/{count}）…")
        try:
            _json(base, "/api/sync/progress", token, payload)
            pushed_progress += 1
        except ValueError:
            pass

    stats_changed = False
    try:
        stats_changed = _sync_stats(base, token, report)
    except ValueError as exc:
        logger.warning("remote stats sync failed: %s", exc)

    save_config(base, token)
    report("同步完成")
    return {
        "ok": True,
        "pulled": pulled,
        "skipped": skipped,
        "pushedProgress": pushed_progress,
        "pushedBooks": pushed_books,
        "statsChanged": stats_changed,
        "base": base,
        "link": base + ("?" + urllib.parse.urlencode({"t": token}) if token else ""),
        "lastSync": int(time.time()),
    }


def _job_view() -> dict:
    with _job_lock:
        if not _job:
            return {
                "state": "idle",
                "message": "",
                "startedAt": 0,
                "finishedAt": 0,
                "result": None,
                "error": "",
            }
        view = dict(_job)
    if view.get("state") == "running":
        view["elapsed"] = max(0, int(time.time()) - int(view.get("startedAt") or 0))
    return view


def job_status() -> dict:
    """Return the current/last manual sync job so the UI can poll progress."""
    return _job_view()


def start_sync_job(raw_url: str, broadcast=None) -> dict:
    """Start a full sync in the background and return immediately.

    Starting is idempotent while a job is running: the same job snapshot is
    returned. Each HTTP request that downloads a book can be slow over a relay,
    so keeping the job server-side means a browser/script timeout no longer
    interrupts the sync.
    """
    global _job
    parse_link(raw_url)
    with _job_lock:
        if _job and _job.get("state") == "running":
            return _job_view()
        job = {
            "id": secrets.token_hex(4),
            "state": "running",
            "message": "正在连接另一台电脑…",
            "startedAt": int(time.time()),
            "finishedAt": 0,
            "result": None,
            "error": "",
        }
        _job = job
    threading.Thread(
        target=_run_sync_job,
        args=(job, raw_url, broadcast),
        name="shiye-sync-job",
        daemon=True,
    ).start()
    return _job_view()


def _run_sync_job(job: dict, raw_url: str, broadcast=None) -> None:
    def progress(message: str) -> None:
        with _job_lock:
            if _job is job:
                job["message"] = message

    try:
        deadline = time.time() + 15
        while True:
            try:
                result = sync_all(raw_url, progress=progress)
                break
            except ValueError as exc:
                if "正在同步" in str(exc) and time.time() < deadline:
                    progress("等待另一项同步完成…")
                    time.sleep(0.3)
                    continue
                raise
    except ValueError as exc:
        with _job_lock:
            if _job is job:
                job.update(
                    state="error",
                    error=str(exc),
                    message=str(exc),
                    finishedAt=int(time.time()),
                )
        return
    except Exception:
        logger.exception("remote sync job failed")
        with _job_lock:
            if _job is job:
                job.update(
                    state="error",
                    error="同步失败，请稍后重试",
                    message="同步失败，请稍后重试",
                    finishedAt=int(time.time()),
                )
        return
    with _job_lock:
        if _job is job:
            job.update(
                state="done",
                result=result,
                message="同步完成",
                finishedAt=int(time.time()),
            )
    if broadcast and (
        result.get("pulled") or result.get("pushedBooks") or result.get("statsChanged")
    ):
        try:
            broadcast()
        except Exception:
            logger.debug("sync broadcast failed", exc_info=True)


def push_progress_all() -> dict:
    """Push only local newer progress; cheap enough for hide/close events."""
    config = load_config()
    if not config:
        return {"ok": True, "pushed": 0, "configured": False}
    if not _sync_lock.acquire(blocking=False):
        return {"ok": True, "pushed": 0, "busy": True}
    try:
        base, token = config["url"], config["token"]
        remote_books = _manifest(base, token)
        pushed = 0
        for local_book in store.list_books():
            book_id = local_book["id"]
            remote_book = remote_books.get(book_id)
            local_stamp = _stamp(local_book)
            remote_stamp = _stamp(remote_book) if remote_book else 0
            if remote_book is not None and local_stamp <= remote_stamp:
                continue
            progress_data = (
                local_book.get("progress")
                if isinstance(local_book.get("progress"), dict)
                else {}
            )
            if not progress_data:
                continue
            payload = {
                "bookId": book_id,
                "chapter": int(progress_data.get("chapter") or 0),
                "ratio": float(progress_data.get("ratio") or 0),
                "updatedAt": sync.progress_timestamp(local_book),
                "savedAt": local_stamp,
            }
            if progress_data.get("block") is not None:
                payload["block"] = progress_data.get("block")
            if progress_data.get("anchor"):
                payload["anchor"] = progress_data.get("anchor")
            try:
                _json(base, "/api/sync/progress", token, payload)
                pushed += 1
            except ValueError:
                continue
        stats_changed = False
        try:
            stats_changed = _sync_stats(base, token)
        except ValueError:
            pass
        return {
            "ok": True,
            "pushed": pushed,
            "configured": True,
            "statsChanged": stats_changed,
        }
    finally:
        _sync_lock.release()


def start_auto_sync(broadcast=None) -> None:
    global _auto_thread
    if _auto_thread and _auto_thread.is_alive():
        return
    _auto_thread = threading.Thread(
        target=_auto_loop, args=(broadcast,), name="shiye-auto-sync", daemon=True
    )
    _auto_thread.start()


def _auto_loop(broadcast=None) -> None:
    time.sleep(6)
    next_full = 0.0
    while True:
        config = load_config()
        if config:
            now = time.time()
            if now >= next_full:
                try:
                    result = sync_all(config["link"])
                    if broadcast and (
                        result.get("pulled")
                        or result.get("pushedBooks")
                        or result.get("statsChanged")
                    ):
                        broadcast()
                except ValueError as exc:
                    logger.info("auto sync skipped: %s", exc)
                except Exception:
                    logger.exception("auto sync failed")
                next_full = now + AUTO_INTERVAL
            else:
                try:
                    push_progress_all()
                except Exception:
                    logger.debug("progress push failed", exc_info=True)
        _wake_event.wait(60)
        _wake_event.clear()
