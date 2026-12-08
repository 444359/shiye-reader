"""Shelf metadata / global search / custom cover API checks.

Starts its own temp-data server so the real library is untouched:
    python tests/shelf_meta_test.py
"""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(base: str, path: str, method: str = "GET", payload=None, headers=None):
    data = None
    hdrs = dict(headers or {})
    if payload is not None:
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        else:
            data = payload
    req = urllib.request.Request(base + path, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, dict(resp.headers), resp.read()


def json_request(base: str, path: str, method: str = "GET", payload=None, headers=None):
    status, _, body = request(base, path, method, payload, headers)
    return status, json.loads(body.decode("utf-8"))


def wait_health(base: str, proc: subprocess.Popen, seconds: float = 20.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited early: {proc.returncode}")
        try:
            status, data = json_request(base, "/api/health")
            if status == 200 and data.get("ok"):
                return
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.25)
    raise RuntimeError("server did not become ready")


PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8"
    "z8BQDwAFgwJ/lY3Z7wAAAABJRU5ErkJggg=="
)


def main() -> None:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-shelf-")
    env = dict(os.environ)
    env["SHIYE_DATA_DIR"] = str(Path(tmp.name) / "data")
    env.pop("SHIYE_STATIC_DIR", None)
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "server.py"), "--port", str(port), "--no-browser"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_health(base, proc)

        marker = "书架增强测试关键词"
        text = (
            f"{marker}\n\n"
            "这是第一段正文，用来验证全书搜索、阅读状态、标签和自定义封面。\n\n"
            "第二段里再出现一次书架增强测试关键词，应该得到两处匹配。\n"
        )
        status, book = json_request(
            base,
            "/api/import/text",
            "POST",
            {"title": "增强测试书", "text": text},
        )
        check("seed book", status == 200 and book.get("id"), str(book)[:100])
        book_id = book.get("id") or ""

        status, found = json_request(
            base, "/api/search?q=" + urllib.parse.quote(marker)
        )
        check("global search total", status == 200 and found.get("total") >= 2,
              str(found.get("total")))
        check("global search hit book", any(
            hit.get("bookId") == book_id for hit in found.get("hits", [])
        ))
        check("global search snippet", any(
            marker in ((hit.get("before") or "") + (hit.get("match") or "") + (hit.get("after") or ""))
            for hit in found.get("hits", [])
        ))
        status, empty = json_request(base, "/api/search?q=")
        check("global search empty", status == 200 and empty.get("total") == 0)

        status, meta = json_request(
            base,
            f"/api/book/{book_id}/meta",
            "PUT",
            {"status": "reading", "tags": ["测试", "小说", "测试"]},
        )
        check("meta update", status == 200 and meta.get("book", {}).get("status") == "reading",
              str(meta)[:120])
        check("meta tags dedupe", meta.get("book", {}).get("tags") == ["测试", "小说"],
              str(meta.get("book", {}).get("tags")))

        status, library = json_request(base, "/api/library")
        summary = next((b for b in library.get("books", []) if b.get("id") == book_id), {})
        check("meta in library", summary.get("status") == "reading" and
              summary.get("tags") == ["测试", "小说"], str(summary)[:160])

        status = None
        try:
            json_request(
                base,
                f"/api/book/{book_id}/meta",
                "PUT",
                {"status": "finished"},
            )
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("meta rejects bad status", status == 400, str(status))

        status, cover = json_request(
            base,
            f"/api/book/{book_id}/cover",
            "PUT",
            PNG_1PX,
            {"Content-Type": "image/png"},
        )
        check("cover upload", status == 200 and cover.get("cover"), str(cover)[:100])
        cover_url = cover.get("cover") or ""
        if cover_url:
            status, headers, body = request(base, cover_url)
            check("cover served", status == 200 and headers.get("Content-Type", "").startswith("image/"),
                  headers.get("Content-Type", ""))
        status, library = json_request(base, "/api/library")
        summary = next((b for b in library.get("books", []) if b.get("id") == book_id), {})
        check("cover in library", summary.get("cover") == cover_url)

        status = None
        try:
            json_request(
                base,
                f"/api/book/{book_id}/cover",
                "PUT",
                b"not an image",
                {"Content-Type": "image/png"},
            )
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("cover rejects non-image", status == 422, str(status))

        status, _, html = request(base, "/")
        page = html.decode("utf-8")
        check("shelf ui present", "bookInfoModal" in page and "globalSearchModal" in page and
              "shelfStatus" in page)

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL SHELF META CHECKS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp.cleanup()


if __name__ == "__main__":
    main()
