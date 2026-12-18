"""拾页 reader - local HTTP server (standard library only).

Run:  python server.py --open
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
import mimetypes
import os
import platform
import posixpath
import queue
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import assets_local
import backup
import book_import
import bookbuild
import epub_export
import epub_import
import fonts
import html_import
import importer
import inbox
import logutil
import net
import remote_sync
import stats
import store
import sync as syncmod
import text_import

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = Path(os.environ.get("SHIYE_STATIC_DIR") or (BASE_DIR / "static"))
CACHE_DIR = store.DATA_DIR / "cache" / "img"
MAX_JSON_BODY = 1024 * 1024
MAX_UPLOAD_BODY = 350 * 1024 * 1024
MAX_PROXY_IMAGE = 15 * 1024 * 1024
MAX_FONT_BODY = 20 * 1024 * 1024
VERSION = "2.5.17"
logger = logging.getLogger("shiye.server")

MIME = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".avif": "image/avif",
    ".bmp": "image/bmp",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
    ".woff2": "font/woff2",
    ".txt": "text/plain; charset=utf-8",
}

CSP_APP = (
    "default-src 'self'; "
    "img-src 'self' data: https: http:; "
    "style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; "
    "connect-src 'self'; "
    "font-src 'self'; "
    "media-src 'self'; "
    "object-src 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)

IMAGE_NAME_RE = re.compile(r"^[0-9a-f]{12}\.(?:png|jpg|gif|webp|svg|bmp|avif)$")


def parse_multipart(body: bytes, content_type: str) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    match = re.search(r'boundary=(?:"([^"]+)"|([^;]+))', content_type or "", re.I)
    if not match:
        raise bookbuild.ImportFailed("上传格式无法识别")
    boundary = (match.group(1) or match.group(2)).strip()
    if not boundary or len(boundary) > 200:
        raise bookbuild.ImportFailed("上传格式无法识别")
    delimiter = b"--" + boundary.encode("utf-8", "ignore")
    files: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}
    for raw_part in body.split(delimiter):
        part = raw_part
        if part.startswith(b"--"):
            break
        if part.startswith(b"\r\n"):
            part = part[2:]
        if part.endswith(b"\r\n"):
            part = part[:-2]
        head, sep, data = part.partition(b"\r\n\r\n")
        if not sep:
            continue
        header_text = head.decode("utf-8", "replace")
        headers: dict[str, str] = {}
        for line in header_text.split("\r\n"):
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        disposition = headers.get("content-disposition", "")
        filename = _filename_from_disposition(disposition)
        if filename:
            files.append((filename, data))
        else:
            name_match = re.search(r'name\s*=\s*"([^"]+)"', disposition, re.I)
            if name_match:
                try:
                    fields[name_match.group(1)] = data.decode("utf-8")
                except UnicodeDecodeError:
                    pass
    return files, fields


def _filename_from_disposition(disposition: str) -> str:
    if not disposition:
        return ""
    match = re.search(r"filename\*\s*=\s*(?:UTF-8'')?([^;]+)", disposition, re.I)
    if match:
        value = match.group(1).strip().strip('"')
        try:
            return urllib.parse.unquote(value, encoding="utf-8")
        except Exception:
            return value
    match = re.search(r'filename\s*=\s*"((?:[^"\\]|\\.)*)"', disposition, re.I)
    if match:
        return match.group(1).replace('\\"', '"').replace("\\\\", "\\")
    match = re.search(r"filename\s*=\s*([^;]+)", disposition, re.I)
    if match:
        return match.group(1).strip().strip('"')
    return ""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "ShiyeReader/1.0"
    _response_cookie = ""

    # ---------- plumbing ----------
    def log_message(self, fmt, *args):
        if os.environ.get("READER_VERBOSE"):
            super().log_message(fmt, *args)

    def _send_bytes(
        self,
        data: bytes | str,
        content_type: str,
        status: int = 200,
        cache: str = "no-store",
        extra: dict[str, str] | None = None,
    ) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        if self._response_cookie:
            self.send_header("Set-Cookie", self._response_cookie)
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, payload, status: int = 200) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(data, MIME[".json"], status, cache="no-store")

    def _error(self, message: str, status: int = 400) -> None:
        self._json({"error": message}, status)

    def _read_body(self, limit: int) -> bytes | None:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._error("请求长度无效", 400)
            return None
        if length < 0:
            self._error("请求长度无效", 400)
            return None
        if length > limit:
            self._error("内容太大，请分批导入", 413)
            self.close_connection = True
            return None
        if length == 0:
            return b""
        data = self.rfile.read(length)
        if len(data) != length:
            self._error("上传中断", 400)
            return None
        return data

    def _read_json(self):
        raw = self._read_body(MAX_JSON_BODY)
        if raw is None:
            return None
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except (UnicodeDecodeError, ValueError):
            self._error("请求内容不是有效 JSON", 400)
            return None

    # ---------- LAN access ----------
    def _client_is_local(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    def _cookie_token(self) -> str:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            key, _, value = part.strip().partition("=")
            if key == "shiye_token":
                return urllib.parse.unquote(value)
        return ""

    def _check_access(self) -> bool:
        server = self.server
        if self._client_is_local():
            return True
        if not getattr(server, "lan_mode", False):
            self.close_connection = True
            self._send_bytes(
                "<!doctype html><meta charset='utf-8'><title>手机访问未开启</title>"
                "<body style='font-family:sans-serif;padding:40px;line-height:1.8'>"
                "<h1>手机访问未开启</h1>"
                "<p>请在电脑上的拾页「Aa 设置 → 手机 / 远程阅读」打开开关。</p>",
                "text/html; charset=utf-8",
                403,
            )
            return False
        parsed = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        query_token = (query.get("t") or [""])[0]
        expected = getattr(server, "lan_token", "")
        token = query_token or self._cookie_token()
        if expected and token and hmac.compare_digest(token, expected):
            if query_token:
                # Keep the tokenized URL as the page URL (no redirect), and
                # make the cookie persistent so an iOS Home Screen shortcut
                # keeps working after the app is closed.
                self._response_cookie = (
                    f"shiye_token={urllib.parse.quote(expected)}; "
                    "Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax"
                )
            return True
        self.close_connection = True
        self._send_bytes(
            "<!doctype html><meta charset='utf-8'><title>需要授权链接</title>"
            "<body style='font-family:sans-serif;padding:40px;line-height:1.8'>"
            "<h1>需要阅读器授权链接</h1>"
            "<p>请使用书架「氛围 → 手机阅读」里显示的链接，或重新扫描二维码打开。</p>",
            "text/html; charset=utf-8",
            403,
        )
        return False

    # ---------- routes ----------
    def do_GET(self):
        self._response_cookie = ""
        if not self._check_access():
            return None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path == "/api/events":
                return self._events()
            if path == "/api/library":
                return self._json({"books": store.list_books()})
            if path == "/api/inbox":
                return self._json(inbox.list_data())
            if path == "/api/search":
                query = (query.get("q") or [""])[0].strip()
                if not query:
                    return self._json({"query": "", "total": 0, "hits": []})
                if len(query) > 100:
                    return self._error("搜索词太长", 400)
                hits = []
                total = 0
                for summary in store.list_books():
                    book = store.get_book(summary.get("id") or "")
                    if not book:
                        continue
                    result = store.search_book(book, query, max_hits=30)
                    total += result.get("total") or 0
                    for hit in result.get("hits") or []:
                        hit["bookId"] = book["id"]
                        hit["bookTitle"] = book.get("title") or "未命名"
                        hits.append(hit)
                        if len(hits) >= 120:
                            break
                    if len(hits) >= 120:
                        break
                return self._json(
                    {"query": query, "total": total, "hits": hits[:120]}
                )
            if path == "/api/health":
                return self._json(
                    {
                        "ok": True,
                        "app": "shiye",
                        "version": VERSION,
                        "lan": bool(getattr(self.server, "lan_mode", False)),
                        "time": int(time.time()),
                    }
                )
            if path == "/api/stats":
                return self._json(stats.summary())
            if path == "/api/annotations":
                return self._json({"annotations": store.all_annotations()})
            if path == "/api/diagnostics":
                return self._diagnostics()
            if path == "/api/remote":
                if not self._client_is_local():
                    return self._error("只有本机可以查看电脑同步设置", 403)
                return self._json(remote_sync.load_config())
            if path == "/api/remote/sync/status":
                if not self._client_is_local():
                    return self._error("只有本机可以查看同步状态", 403)
                return self._json(remote_sync.job_status())
            if path == "/api/lan":
                return self._lan_info()
            if path == "/api/fonts":
                return self._json({"fonts": fonts.list_fonts()})
            if path == "/api/backup":
                bundle = backup.create_backup()
                stamp = time.strftime("%Y%m%d-%H%M")
                return self._send_bytes(
                    bundle,
                    "application/zip",
                    extra={
                        "Content-Disposition": (
                            f'attachment; filename="shiye-backup-{stamp}.zip"'
                        )
                    },
                )
            if path == "/api/sync/manifest":
                return self._json(syncmod.manifest(VERSION))
            if path == "/api/sync/stats":
                return self._json(stats.export_sync())

            match = re.fullmatch(
                r"/api/sync/book/([0-9]{14}-[0-9a-f]{6})", path
            )
            if match:
                bundle = syncmod.export_bundle(match.group(1))
                if bundle is None:
                    return self._error("书不存在", 404)
                return self._send_bytes(
                    bundle,
                    "application/zip",
                    extra={
                        "Content-Disposition": (
                            f'attachment; filename="shiye-{match.group(1)}.zip"'
                        )
                    },
                )

            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/export/epub", path
            )
            if match:
                book = store.get_book(match.group(1))
                if not book:
                    return self._error("书不存在", 404)
                try:
                    data = epub_export.build_epub(book)
                except ValueError as exc:
                    return self._error(str(exc), 422)
                title = re.sub(r'[\\/:*?"<>|\r\n]+', " ", book.get("title") or "未命名").strip()[:80] or "book"
                quoted = urllib.parse.quote(f"{title}.epub")
                return self._send_bytes(
                    data,
                    "application/epub+zip",
                    extra={
                        "Content-Disposition": (
                            f"attachment; filename=\"shiye-{match.group(1)}.epub\"; "
                            f"filename*=UTF-8''{quoted}"
                        )
                    },
                )

            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/annotations", path
            )
            if match:
                return self._json({"annotations": store.list_annotations(match.group(1))})

            match = re.fullmatch(r"/api/book/([0-9]{14}-[0-9a-f]{6})", path)
            if match:
                return self._get_book(match.group(1))

            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/chapter/(\d+)", path
            )
            if match:
                return self._get_chapter(match.group(1), int(match.group(2)))

            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/search", path
            )
            if match:
                return self._search(match.group(1), (query.get("q") or [""])[0])

            if path == "/api/img":
                return self._proxy_image(
                    (query.get("u") or [""])[0], (query.get("r") or [""])[0]
                )

            match = re.fullmatch(
                r"/fonts/([0-9a-f]{12}\.(?:ttf|otf|woff2?))", path
            )
            if match:
                return self._serve_font(match.group(1))

            match = re.fullmatch(
                r"/assets/([0-9]{14}-[0-9a-f]{6})/([0-9a-f]{12}\.[a-z0-9]+)", path
            )
            if match:
                return self._serve_asset(match.group(1), match.group(2))

            if path in ("/", "/index.html"):
                return self._serve_static("index.html")
            if path == "/favicon.ico":
                self.send_response(204)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            if path == "/favicon.svg":
                return self._serve_static("favicon.svg")

            # Static assets (only the three top-level names we ship).
            name = path.lstrip("/")
            if name in ("app.js", "style.css", "features.js", "android-tts.js"):
                return self._serve_static(name)
            return self._error("页面不存在", 404)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception:
            logger.exception("request failed: %s", self.path)
            return self._error("服务器内部错误，请查看控制台", 500)

    def do_POST(self):
        self._response_cookie = ""
        if not self._check_access():
            return None
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        try:
            if path.startswith("/api/") and not self._origin_allowed():
                return self._error("来源不被允许", 403)
            if path == "/api/shutdown":
                if not self._origin_allowed():
                    return self._error("来源不被允许", 403)
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            if path == "/api/fonts":
                data = self._read_body(MAX_FONT_BODY)
                if data is None:
                    return None
                name = (query.get("name") or [""])[0]
                try:
                    font = fonts.save_font(name, data)
                except fonts.FontError as exc:
                    return self._error(str(exc), 422)
                return self._json({"font": font})
            if path == "/api/lan":
                data = self._read_json()
                if data is None:
                    return None
                return self._set_lan(data)
            match = re.fullmatch(
                r"/api/trash/([0-9]{14}-[0-9a-f]{6}-\d+)/restore", path
            )
            if match:
                restored = store.restore_trash(match.group(1))
                if not restored:
                    return self._error("无法恢复这本书", 404)
                self.server.broadcast("library", {})
                return self._json({"ok": True, "book": restored})
            if path == "/api/restore":
                if not self._client_is_local():
                    return self._error("只有本机可以恢复书架备份", 403)
                data = self._read_body(backup.MAX_BACKUP_BYTES)
                if data is None:
                    return None
                try:
                    result = backup.restore_backup(data)
                except ValueError as exc:
                    return self._error(str(exc), 422)
                self.server.broadcast("library", {})
                return self._json(result)
            if path == "/api/sync/stats":
                data = self._read_json()
                if data is None:
                    return None
                if not isinstance(data, dict):
                    return self._error("参数不正确", 400)
                result = stats.merge_remote(data)
                if result.get("changed"):
                    self.server.broadcast("library", {})
                return self._json(result)
            if path == "/api/sync/import":
                data = self._read_body(syncmod.MAX_BUNDLE_BYTES)
                if data is None:
                    return None
                try:
                    result = syncmod.import_bundle(data)
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json(result)
            if path == "/api/sync/progress":
                data = self._read_json()
                if data is None:
                    return None
                book_id = str(data.get("bookId") or "")
                try:
                    result = syncmod.apply_progress(book_id, data)
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json(result)
            if path == "/api/remote/sync/start":
                if not self._client_is_local():
                    return self._error("只有本机可以同步电脑书架", 403)
                data = self._read_json()
                if data is None:
                    return None
                broadcast = self.server.broadcast
                try:
                    job = remote_sync.start_sync_job(
                        str(data.get("url") or ""),
                        broadcast=lambda: broadcast("library", {}),
                    )
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json({"ok": True, "job": job})
            if path == "/api/remote/sync":
                if not self._client_is_local():
                    return self._error("只有本机可以同步电脑书架", 403)
                data = self._read_json()
                if data is None:
                    return None
                try:
                    result = remote_sync.sync_all(str(data.get("url") or ""))
                except ValueError as exc:
                    return self._error(str(exc), 422)
                self.server.broadcast("library", {})
                return self._json(result)
            if path == "/api/remote/push":
                if not self._client_is_local():
                    return self._error("只有本机可以回传进度", 403)
                result = remote_sync.push_progress_all()
                if result.get("statsChanged"):
                    self.server.broadcast("library", {})
                return self._json(result)
            if path == "/api/import/url":
                data = self._read_json()
                if data is None:
                    return None
                return self._import_url(data)
            if path == "/api/inbox":
                data = self._read_json()
                if data is None:
                    return None
                if not isinstance(data, dict):
                    return self._error("参数不正确", 400)
                try:
                    item = inbox.add_item(
                        data.get("url") or "",
                        title=data.get("title") or "",
                        note=data.get("note") or "",
                        source=data.get("source") or "manual",
                    )
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json({"ok": True, "item": item})
            match = re.fullmatch(r"/api/inbox/([0-9a-f]{12})/import", path)
            if match:
                item = inbox.get_item(match.group(1))
                if not item:
                    return self._error("这条稍后读不存在", 404)
                try:
                    book = importer.import_url(item.get("url") or "")
                except bookbuild.DuplicateFound as exc:
                    inbox.remove_item(match.group(1))
                    return self._json(
                        {
                            "id": exc.book_id,
                            "title": exc.title,
                            "chapterCount": exc.chapter_count,
                            "duplicate": True,
                        }
                    )
                except (bookbuild.ImportFailed, net.FetchError) as exc:
                    return self._error(str(exc), 422)
                except Exception:
                    logger.exception("inbox import crashed: %s", item.get("url"))
                    return self._error("导入失败：抓取或解析这个网址时出错", 500)
                inbox.remove_item(match.group(1))
                return self._book_response(book)
            if path == "/api/feeds":
                data = self._read_json()
                if data is None:
                    return None
                if not isinstance(data, dict):
                    return self._error("参数不正确", 400)
                try:
                    feed = inbox.add_feed(data.get("url") or "", title=data.get("title") or "")
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json({"ok": True, "feed": feed})
            match = re.fullmatch(r"/api/feeds/([0-9a-f]{12})/refresh", path)
            if match:
                try:
                    result = inbox.refresh_feed(match.group(1))
                except LookupError as exc:
                    return self._error(str(exc), 404)
                except ValueError as exc:
                    return self._error(str(exc), 422)
                return self._json(result)
            if path == "/api/import/text":
                data = self._read_json()
                if data is None:
                    return None
                return self._import_text(data)
            if path == "/api/stats/heartbeat":
                data = self._read_json()
                if data is None:
                    return None
                book_id = str(data.get("bookId") or "")
                try:
                    seconds = int(data.get("seconds", 30))
                except (TypeError, ValueError):
                    seconds = 30
                return self._json(
                    {"ok": True, **stats.add_seconds(book_id, seconds)}
                )
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/annotations", path
            )
            if match:
                data = self._read_json()
                if data is None:
                    return None
                return self._add_annotation(match.group(1), data)
            if path == "/api/import/upload":
                return self._import_upload()
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/progress", path
            )
            if match:
                data = self._read_json()
                if data is None:
                    return None
                return self._save_progress(match.group(1), data)
            return self._error("接口不存在", 404)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception:
            logger.exception("request failed: %s", self.path)
            return self._error("服务器内部错误，请查看控制台", 500)

    def do_PUT(self):
        self._response_cookie = ""
        if not self._check_access():
            return None
        path = urllib.parse.urlparse(self.path).path
        try:
            if path.startswith("/api/") and not self._origin_allowed():
                return self._error("来源不被允许", 403)
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/category", path
            )
            if match:
                data = self._read_json()
                if data is None:
                    return None
                category = str(data.get("category") or "").strip()
                if len(category) > 24:
                    return self._error("分类名太长，最多 24 个字", 400)
                if category in ("all", "__uncat__"):
                    return self._error("这个分类名被系统占用了", 400)
                summary = store.set_category(match.group(1), category)
                if not summary:
                    return self._error("书不存在", 404)
                self.server.broadcast("library", {})
                return self._json({"ok": True, "category": summary.get("category", "")})
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/meta", path
            )
            if match:
                data = self._read_json()
                if data is None:
                    return None
                if not isinstance(data, dict):
                    return self._error("参数不正确", 400)
                try:
                    summary = store.update_meta(
                        match.group(1),
                        status=data.get("status"),
                        tags=data.get("tags") if isinstance(data.get("tags"), list) else None,
                    )
                except ValueError as exc:
                    return self._error(str(exc), 400)
                if not summary:
                    return self._error("书不存在", 404)
                self.server.broadcast("library", {})
                return self._json({"ok": True, "book": summary})
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/cover", path
            )
            if match:
                data = self._read_body(8 * 1024 * 1024)
                if data is None:
                    return None
                ext = assets_local.detect_ext(data)
                if ext not in ("png", "jpg", "webp", "gif"):
                    return self._error("请选择 PNG / JPG / WebP / GIF 图片", 422)
                book = store.get_book(match.group(1))
                if not book:
                    return self._error("书不存在", 404)
                url = assets_local.save_asset(
                    match.group(1),
                    data,
                    ext,
                    "cover:" + hashlib.sha1(data).hexdigest(),
                )
                book["cover"] = url
                store.save_book(book)
                self.server.broadcast("library", {})
                return self._json({"ok": True, "cover": url})
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/progress", path
            )
            if match:
                data = self._read_json()
                if data is None:
                    return None
                return self._save_progress(match.group(1), data)
            if path == "/api/import/upload":
                return self._import_upload()
            return self._error("接口不存在", 404)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception:
            logger.exception("request failed: %s", self.path)
            return self._error("服务器内部错误，请查看控制台", 500)

    def do_DELETE(self):
        self._response_cookie = ""
        if not self._check_access():
            return None
        path = urllib.parse.urlparse(self.path).path
        try:
            match = re.fullmatch(r"/api/fonts/([0-9a-f]{12})", path)
            if match:
                return self._json({"ok": fonts.delete_font(match.group(1))})
            match = re.fullmatch(r"/api/inbox/([0-9a-f]{12})", path)
            if match:
                return self._json({"ok": inbox.remove_item(match.group(1))})
            match = re.fullmatch(r"/api/feeds/([0-9a-f]{12})", path)
            if match:
                return self._json({"ok": inbox.remove_feed(match.group(1))})
            if path == "/api/remote":
                if not self._client_is_local():
                    return self._error("只有本机可以清除电脑同步设置", 403)
                remote_sync.forget()
                return self._json({"ok": True})
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})/annotations/(a[0-9a-f]{10})", path
            )
            if match:
                ok = store.delete_annotation(match.group(1), match.group(2))
                return self._json({"ok": ok})
            match = re.fullmatch(
                r"/api/book/([0-9]{14}-[0-9a-f]{6})", path
            )
            if not match:
                return self._error("接口不存在", 404)
            trashed = store.trash_book(match.group(1))
            if not trashed:
                return self._error("书不存在", 404)
            self.server.broadcast("library", {})
            return self._json({"ok": True, **trashed})
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception:
            logger.exception("request failed: %s", self.path)
            return self._error("删除失败", 500)

    # ---------- handlers ----------
    def _origin_allowed(self) -> bool:
        """Block cross-site POSTs while allowing both localhost and LAN access."""
        origin = (self.headers.get("Origin") or "").strip()
        if not origin:
            return True
        host = (self.headers.get("Host") or "").strip().lower()
        try:
            parsed = urllib.parse.urlparse(origin)
        except ValueError:
            return False
        return bool(host) and parsed.netloc.lower() == host

    def _get_book(self, book_id: str):
        book = store.get_book(book_id)
        if not book:
            return self._error("书不存在", 404)
        chars = book.get("chars") or 0
        payload = {
            "id": book["id"],
            "title": book.get("title") or "",
            "author": book.get("author") or "",
            "source": book.get("source") or {},
            "cover": book.get("cover") or "",
            "category": book.get("category") or "",
            "chars": chars,
            "readingMinutes": max(1, round(chars / 400)) if chars else 0,
            "addedAt": book.get("addedAt"),
            "lastReadAt": book.get("lastReadAt"),
            "progressUpdatedAt": syncmod.progress_timestamp(book),
            "progressSavedAt": store.normalize_millis(
                book.get("progressSavedAt")
                or (book.get("progress") or {}).get("savedAt")
                or 0
            ),
            "progress": book.get("progress") or {"chapter": 0, "ratio": 0},
            "linkMap": book.get("linkMap") or {},
            "annotationCount": len(store.list_annotations(book_id)),
            "chapters": [
                {
                    "title": chapter.get("title") or "",
                    "headings": chapter.get("headings") or [],
                    "chars": chapter.get("chars") or 0,
                }
                for chapter in book.get("chapters") or []
            ],
        }
        return self._json(payload)

    def _get_chapter(self, book_id: str, index: int):
        book = store.get_book(book_id)
        if not book:
            return self._error("书不存在", 404)
        chapters = book.get("chapters") or []
        if index < 0 or index >= len(chapters):
            return self._error("章节不存在", 404)
        return self._json(
            {
                "index": index,
                "title": chapters[index].get("title") or "",
                "html": store.read_chapter_html(book, index),
                "prev": index - 1 if index > 0 else None,
                "next": index + 1 if index + 1 < len(chapters) else None,
                "chapterCount": len(chapters),
            }
        )

    def _search(self, book_id: str, query: str):
        book = store.get_book(book_id)
        if not book:
            return self._error("书不存在", 404)
        if len(query.strip()) > 100:
            return self._error("搜索词太长", 400)
        return self._json(store.search_book(book, query))

    def _save_progress(self, book_id: str, data):
        if not isinstance(data, dict):
            return self._error("参数不正确", 400)
        try:
            chapter = int(data.get("chapter", 0))
            ratio = float(data.get("ratio", 0))
        except (TypeError, ValueError):
            return self._error("参数不正确", 400)
        try:
            updated_at = int(data.get("updatedAt") or 0)
        except (TypeError, ValueError):
            updated_at = 0
        try:
            saved_at = int(data.get("savedAt") or 0)
        except (TypeError, ValueError):
            saved_at = 0
        if updated_at or saved_at:
            try:
                result = syncmod.apply_progress(
                    book_id,
                    {
                        "chapter": chapter,
                        "ratio": ratio,
                        "block": data.get("block"),
                        "anchor": str(data.get("anchor") or ""),
                        "updatedAt": updated_at,
                        "savedAt": saved_at,
                    },
                )
            except ValueError as exc:
                return self._error(str(exc), 422)
            if result.get("applied"):
                self.server.broadcast("progress", {"bookId": book_id})
            return self._json(
                {
                    "ok": True,
                    "applied": result.get("applied", False),
                    "progress": result.get("progress"),
                    "progressUpdatedAt": result.get("progressUpdatedAt") or 0,
                    "progressSavedAt": result.get("progressSavedAt") or 0,
                }
            )
        summary = store.update_progress(
            book_id,
            chapter,
            ratio,
            block=data.get("block"),
            anchor=str(data.get("anchor") or ""),
            saved_at=int(time.time() * 1000),
        )
        if not summary:
            return self._error("书不存在", 404)
        self.server.broadcast("progress", {"bookId": book_id})
        return self._json(
            {
                "ok": True,
                "applied": True,
                "progress": summary.get("progress"),
                "progressUpdatedAt": summary.get("progressUpdatedAt") or 0,
                "progressSavedAt": summary.get("progressSavedAt") or 0,
            }
        )

    def _duplicate_payload(self, duplicate: dict) -> dict:
        return {
            "id": duplicate.get("id"),
            "title": duplicate.get("title") or "已在书架",
            "author": duplicate.get("author") or "",
            "chapterCount": duplicate.get("chapterCount") or 0,
            "duplicate": True,
        }

    def _book_response(self, book: dict):
        identity = (book.get("source") or {}).get("identity") or ""
        duplicate = store.find_duplicate(identity, book["id"]) if identity else None
        if duplicate:
            store.delete_book(book["id"])
            logger.info("duplicate import skipped: %s", identity)
            return self._json(self._duplicate_payload(duplicate))
        logger.info("book imported: %s (%s chapters)", book.get("title"), len(book.get("chapters") or []))
        self.server.broadcast("library", {})
        return self._json(
            {
                "id": book["id"],
                "title": book["title"],
                "author": book.get("author") or "",
                "chapterCount": len(book["chapters"]),
                "duplicate": False,
            }
        )

    def _add_annotation(self, book_id: str, data):
        book = store.get_book(book_id)
        if not book:
            return self._error("书不存在", 404)
        if not isinstance(data, dict):
            return self._error("参数不正确", 400)
        try:
            chapter = int(data.get("chapter") or 0)
            block = int(data.get("block") or 0)
            start = int(data.get("start") or 0)
            end = int(data.get("end") or 0)
        except (TypeError, ValueError):
            return self._error("标注位置不正确", 400)
        if chapter < 0 or chapter >= len(book.get("chapters") or []):
            return self._error("章节不存在", 400)
        text = str(data.get("text") or "").strip()
        if not text or len(text) > 2000:
            return self._error("摘录文字为空或太长", 400)
        note = str(data.get("note") or "")[:2000]
        color = str(data.get("color") or "yellow")
        if color not in ("yellow", "green", "blue", "pink"):
            color = "yellow"
        try:
            annotation = store.add_annotation(
                book_id,
                {
                    "chapter": chapter,
                    "block": block,
                    "start": start,
                    "end": end,
                    "text": text,
                    "note": note,
                    "color": color,
                },
            )
        except ValueError:
            return self._error("标注保存失败", 400)
        logger.info("annotation added: %s chapter=%s", book_id, chapter)
        return self._json({"annotation": annotation})

    def _import_text(self, data):
        if not isinstance(data, dict):
            return self._error("参数不正确", 400)
        text = str(data.get("text") or "")
        if len(text.strip()) < 20:
            return self._error("正文太短，至少需要 20 个字", 400)
        if len(text) > 5_000_000:
            return self._error("正文太长，请分几次导入", 413)
        title = str(data.get("title") or "").strip()
        url = str(data.get("url") or "").strip()
        try:
            book = text_import.import_text(
                text.encode("utf-8"),
                "pasted.txt",
                title_hint=title,
                source_url=url,
            )
        except bookbuild.ImportFailed as exc:
            return self._error(str(exc), 422)
        return self._book_response(book)

    def _diagnostics(self):
        try:
            book_count = len(store.list_books())
        except Exception:
            book_count = 0
        return self._json(
            {
                "version": VERSION,
                "python": platform.python_version(),
                "port": self.server.server_port,
                "lan": bool(getattr(self.server, "lan_mode", False)),
                "books": book_count,
                "annotations": store.count_annotations(),
                "dataBytes": data_dir_size(),
                "stats": stats.summary(),
                "log": logutil.tail(160),
            }
        )

    def _events(self):
        server = self.server
        stream = queue.Queue(maxsize=64)
        with server.clients_lock:
            server.clients.add(stream)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    data = stream.get(timeout=20)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(data)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with server.clients_lock:
                server.clients.discard(stream)
            self.close_connection = True

    def _lan_info(self):
        server = self.server
        if not getattr(server, "lan_mode", False):
            return self._json({"enabled": False, "port": server.server_port})
        token = getattr(server, "lan_token", "")
        return self._json(
            {
                "enabled": True,
                "port": server.server_port,
                "urls": lan_urls(server.server_port, token),
                "token": token if self._client_is_local() else "",
            }
        )

    def _set_lan(self, data):
        # Only the computer itself may open or close remote access.
        if not self._client_is_local():
            return self._error("只有本机可以切换手机访问", 403)
        if not isinstance(data, dict):
            return self._error("参数不正确", 400)
        enabled = bool(data.get("enabled"))
        server = self.server
        server.lan_mode = enabled
        if enabled:
            server.lan_token = load_lan_token()
        save_lan_enabled(enabled)
        logger.info("phone access %s", "enabled" if enabled else "disabled")
        return self._lan_info()

    def _import_url(self, data):
        if not isinstance(data, dict):
            return self._error("参数不正确", 400)
        url = (data.get("url") or "").strip()
        if not url:
            return self._error("请输入文章网址", 400)
        try:
            book = importer.import_url(url)
        except bookbuild.DuplicateFound as exc:
            logger.info("duplicate url skipped: %s", url)
            return self._json(
                {
                    "id": exc.book_id,
                    "title": exc.title,
                    "chapterCount": exc.chapter_count,
                    "duplicate": True,
                }
            )
        except (bookbuild.ImportFailed, net.FetchError) as exc:
            logger.warning("url import failed: %s -> %s", url, exc)
            return self._error(str(exc), 422)
        except Exception:
            logger.exception("url import crashed: %s", url)
            return self._error("导入失败：抓取或解析这个网址时出错", 500)
        return self._book_response(book)

    def _import_upload(self):
        raw = self._read_body(MAX_UPLOAD_BODY)
        if raw is None:
            return None
        ctype = self.headers.get("Content-Type", "")
        if "multipart/form-data" not in ctype.lower():
            return self._error("请使用文件上传方式导入", 400)
        try:
            files, fields = parse_multipart(raw, ctype)
        except bookbuild.ImportFailed as exc:
            return self._error(str(exc), 400)
        if not files:
            return self._error("没有收到文件", 400)

        raw_paths = fields.get("paths", "")
        if raw_paths:
            try:
                paths = json.loads(raw_paths)
            except ValueError:
                paths = None
            if isinstance(paths, list) and len(paths) == len(files):
                files = [
                    (str(paths[i]) if paths[i] else name, data)
                    for i, (name, data) in enumerate(files)
                ]

        total = sum(len(data) for _, data in files)
        if total > MAX_UPLOAD_BODY:
            return self._error("内容太大，请分批导入", 413)

        names = [name for name, _ in files]
        epubs = [name for name in names if name.lower().endswith(".epub")]
        if len(files) == 1 and epubs:
            identity = "file:" + hashlib.sha1(files[0][1]).hexdigest()
            duplicate = store.find_duplicate(identity)
            if duplicate:
                return self._json(self._duplicate_payload(duplicate))

        try:
            if len(files) == 1:
                book = book_import.import_file(files[0][0], files[0][1])
            else:
                book = book_import.import_files(files)
        except bookbuild.ImportFailed as exc:
            logger.warning("file import failed: %s", exc)
            return self._json({"error": str(exc)}, 422)
        except Exception:
            logger.exception("file import crashed")
            return self._error("导入失败：解析文件时出错", 500)
        return self._book_response(book)

    def _serve_static(self, name: str):
        path = (STATIC_DIR / name).resolve()
        try:
            path.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return self._error("页面不存在", 404)
        if not path.is_file():
            return self._error("页面不存在", 404)
        data = path.read_bytes()
        ctype = MIME.get(path.suffix.lower(), "application/octet-stream")
        extra = {"Content-Security-Policy": CSP_APP} if path.suffix == ".html" else {}
        return self._send_bytes(data, ctype, cache="no-cache", extra=extra)

    def _serve_asset(self, book_id: str, name: str):
        if not IMAGE_NAME_RE.fullmatch(name):
            return self._error("图片不存在", 404)
        try:
            path = store.book_dir(book_id) / "assets" / name
        except ValueError:
            return self._error("图片不存在", 404)
        if not path.is_file():
            return self._error("图片不存在", 404)
        data = path.read_bytes()
        ctype = MIME.get(path.suffix.lower(), "application/octet-stream")
        return self._send_bytes(
            data,
            ctype,
            cache="public, max-age=604800, immutable",
            extra={
                "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
                "Cross-Origin-Resource-Policy": "same-origin",
            },
        )

    def _serve_font(self, filename: str):
        result = fonts.font_file(filename)
        if not result:
            return self._error("字体不存在", 404)
        path, ctype = result
        try:
            data = path.read_bytes()
        except OSError:
            return self._error("字体读取失败", 500)
        return self._send_bytes(
            data,
            ctype,
            cache="public, max-age=31536000, immutable",
            extra={"Cross-Origin-Resource-Policy": "same-origin"},
        )

    def _proxy_image(self, url: str, referer: str):
        url = (url or "").strip()
        if not re.match(r"^https?://", url, re.I):
            return self._error("图片地址无效", 400)
        ref = referer if re.match(r"^https?://", referer or "", re.I) else None
        key = hashlib.sha1(
            (url + "\0" + (ref or "")).encode("utf-8", "ignore")
        ).hexdigest()[:20]
        data_path = CACHE_DIR / key
        type_path = CACHE_DIR / (key + ".ct")
        if data_path.is_file() and type_path.is_file():
            try:
                cached_type = type_path.read_text(encoding="utf-8").strip()
                return self._send_bytes(
                    data_path.read_bytes(),
                    cached_type or "image/jpeg",
                    cache="public, max-age=604800",
                    extra={"Content-Security-Policy": "sandbox; default-src 'none'"},
                )
            except OSError:
                pass
        try:
            _, ctype, data = net.fetch(
                url,
                referer=ref,
                accept="image/avif,image/webp,image/*,*/*;q=0.8",
                timeout=20,
                max_bytes=MAX_PROXY_IMAGE,
            )
        except net.FetchError as exc:
            return self._error(str(exc), 502)
        ctype_l = (ctype or "").split(";")[0].strip().lower()
        if not ctype_l.startswith("image/"):
            return self._error("远程内容不是图片", 415)
        try:
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            data_path.write_bytes(data)
            type_path.write_text(ctype_l, encoding="utf-8")
        except OSError:
            pass
        return self._send_bytes(
            data,
            ctype_l,
            cache="public, max-age=604800",
            extra={"Content-Security-Policy": "sandbox; default-src 'none'"},
        )


class ReaderServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True
    lan_mode = False
    lan_token = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.clients: set[queue.Queue] = set()
        self.clients_lock = threading.Lock()

    def broadcast(self, event: str, payload: dict) -> None:
        data = (
            f"event: {event}\n"
            f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"
        ).encode("utf-8")
        with self.clients_lock:
            streams = list(self.clients)
        for stream in streams:
            try:
                stream.put_nowait(data)
            except queue.Full:
                pass


def local_ip_addresses() -> list[str]:
    ips: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.connect(("8.8.8.8", 80))
        ips.add(probe.getsockname()[0])
        probe.close()
    except OSError:
        pass
    return sorted(ips, key=lambda value: (not value.startswith("192.168."), value))


def lan_urls(port: int, token: str) -> list[str]:
    quoted = urllib.parse.quote(token)
    return [f"http://{ip}:{port}/?t={quoted}" for ip in local_ip_addresses()]


def load_lan_token() -> str:
    path = store.DATA_DIR / "lan_token.txt"
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError:
        token = ""
    if not token:
        token = secrets.token_urlsafe(18)
        path.write_text(token, encoding="utf-8")
    return token


def load_lan_enabled() -> bool:
    """Whether the phone/remote access switch was on at the last exit."""
    path = store.DATA_DIR / "lan_mode.txt"
    try:
        return path.read_text(encoding="utf-8").strip() in ("1", "on", "true", "yes")
    except OSError:
        return False


def save_lan_enabled(enabled: bool) -> None:
    path = store.DATA_DIR / "lan_mode.txt"
    try:
        path.write_text("1" if enabled else "0", encoding="utf-8")
    except OSError:
        pass


def data_dir_size() -> int:
    total = 0
    for path in store.DATA_DIR.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:
                pass
    return total


def _port_open(port: int, timeout: float = 0.05) -> bool:
    """Cheap TCP probe so scanning closed ports does not cost 0.3s each."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        return sock.connect_ex(("127.0.0.1", port)) == 0
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass


def find_existing_reader(start_port: int, span: int = 11) -> tuple[str, dict] | None:
    """Return (url, health payload) of an already-running 拾页 instance."""
    for port in range(start_port, start_port + span):
        if not _port_open(port):
            continue
        url = f"http://127.0.0.1:{port}/api/health"
        try:
            with urllib.request.urlopen(url, timeout=0.3) as resp:
                if resp.status != 200:
                    continue
                payload = json.loads(resp.read(4096).decode("utf-8"))
                if payload.get("app") == "shiye":
                    return f"http://127.0.0.1:{port}/", payload
        except Exception:
            continue
    return None


def open_browser_url(url: str) -> None:
    """Open a URL without webbrowser's osascript helper on macOS.

    macOS `webbrowser.open` spawns osascript, which LaunchServices attributes
    to a .app bundle as its process; when osascript exits ~100ms later the app
    can be marked dead (appDeath) even while the shell/server are still alive.
    /usr/bin/open hands the request to LaunchServices cleanly.
    """
    if platform.system() == "Darwin":
        try:
            subprocess.Popen(
                ["/usr/bin/open", url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def _mac_tailscale_cli() -> str:
    candidates = [
        "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
        "/usr/local/bin/tailscale",
        "/opt/homebrew/bin/tailscale",
        "/usr/bin/tailscale",
    ]
    for path in candidates:
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    try:
        which = subprocess.run(
            ["/bin/sh", "-lc", "command -v tailscale"],
            capture_output=True,
            text=True,
            timeout=2,
        )
        path = (which.stdout or "").strip()
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    except Exception:
        pass
    return ""


def _mac_tailscale_ip(cli: str) -> str:
    if not cli:
        return ""
    try:
        result = subprocess.run(
            [cli, "ip", "-4"], capture_output=True, text=True, timeout=3
        )
    except Exception:
        return ""
    for line in (result.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("100."):
            return line
    return ""


def _mac_tailscale_app_running() -> bool:
    try:
        result = subprocess.run(["pgrep", "-f", "Tailscale.app"], capture_output=True, timeout=2)
        return result.returncode == 0
    except Exception:
        return False


def _mac_handoff_base() -> str:
    raw = (os.environ.get("SHIYE_HANDOFF_URL") or "http://100.104.139.48:8780").strip()
    return raw.rstrip("/")


def _mac_check_handoff(base: str) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/api/state", timeout=2) as response:
            return response.status == 200
    except Exception:
        return False


def _mac_external_services_loop() -> None:
    """On macOS, opening Shiye also brings up Tailscale and checks the
    Windows handoff station. Runs in a daemon thread so server startup and
    the reading UI are never blocked.
    """
    cli = ""
    last_tail = None
    last_handoff = None
    next_up = 0.0
    while True:
        try:
            if not cli:
                cli = _mac_tailscale_cli()
            ip = _mac_tailscale_ip(cli)
            if not ip:
                if not _mac_tailscale_app_running():
                    try:
                        subprocess.Popen(
                            ["/usr/bin/open", "-g", "-a", "Tailscale"],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                        )
                    except OSError:
                        pass
                if cli and time.time() >= next_up:
                    next_up = time.time() + 180
                    try:
                        subprocess.run([cli, "up"], capture_output=True, timeout=6)
                    except Exception:
                        pass
                for _ in range(16):
                    ip = _mac_tailscale_ip(cli)
                    if ip:
                        break
                    time.sleep(0.5)
            if last_tail != ip:
                logger.info("mac external: tailscale ip=%s", ip or "unavailable")
                last_tail = ip
            base = _mac_handoff_base()
            ok = _mac_check_handoff(base)
            if not ok:
                for _ in range(2):
                    time.sleep(0.8)
                    ok = _mac_check_handoff(base)
                    if ok:
                        break
            if last_handoff != ok:
                if ok:
                    logger.info("mac external: handoff reachable at %s", base)
                else:
                    logger.info("mac external: handoff unreachable at %s", base)
                last_handoff = ok
        except Exception:
            logger.debug("mac external services check failed", exc_info=True)
        time.sleep(60)


def main() -> None:
    parser = argparse.ArgumentParser(description="拾页 reader")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--open", action="store_true", help="open the browser (default)")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--lan", action="store_true", help="allow phone reading on the local network")
    args = parser.parse_args()

    logutil.setup()
    store.ensure_dirs()
    store.purge_trash()
    if not STATIC_DIR.is_dir():
        print("static folder is missing:", STATIC_DIR)
        raise SystemExit(1)

    existing = find_existing_reader(args.port)
    if existing:
        url, payload = existing
        if args.lan and not payload.get("lan"):
            print("A local-only reader is already running.")
            print("Please quit it (书架 → 退出阅读器) and start phone reading again.")
            raise SystemExit(2)
        print(f"Reader is already running at {url}")
        if not args.no_browser:
            open_browser_url(url)
        return

    # Always open the LAN-capable listener so the in-app switch can turn
    # remote access on without restarting.  While the switch is off,
    # _check_access rejects every non-local request.
    host = "0.0.0.0"
    server = None
    port = args.port
    for candidate in range(args.port, args.port + 11):
        try:
            server = ReaderServer((host, candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        print(f"Ports {args.port}-{args.port + 10} are all in use.")
        raise SystemExit(1)

    if args.lan:
        save_lan_enabled(True)
    lan_enabled = args.lan or load_lan_enabled()
    if lan_enabled:
        server.lan_mode = True
        server.lan_token = load_lan_token()

    url = f"http://127.0.0.1:{port}/"
    print(f"Shiye reader running at {url}")
    if lan_enabled:
        server.lan_mode = True
        server.lan_token = server.lan_token or load_lan_token()
        for phone_url in lan_urls(port, server.lan_token):
            print(f"Phone reading: {phone_url}")
    logger.info("server started on port %s lan=%s", port, lan_enabled)
    if os.environ.get("SHIYE_DISABLE_AUTO_SYNC") != "1":
        remote_sync.start_auto_sync(lambda: server.broadcast("library", {}))
    if (
        platform.system() == "Darwin"
        and os.environ.get("SHIYE_DISABLE_EXTERNAL_SERVICES") != "1"
    ):
        threading.Thread(
            target=_mac_external_services_loop,
            name="shiye-mac-services",
            daemon=True,
        ).start()
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.7, lambda: open_browser_url(url)).start()
    try:
        server.serve_forever(poll_interval=0.4)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
        logger.info("server stopped")


if __name__ == "__main__":
    main()
