"""Read-later inbox and RSS subscription checks.

Starts a temp reader plus a local feed/article server:
    python tests/inbox_test.py
"""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SITE = HERE / "fixtures" / "site"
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


def json_request(base: str, path: str, method: str = "GET", payload=None):
    status, _, body = request(base, path, method, payload)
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


RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
<title>晨雾副刊</title>
<link>{base}/index.html</link>
<description>test feed</description>
<item>
  <title>旧书店的下午</title>
  <link>{base}/index.html</link>
  <pubDate>Mon, 07 Dec 2026 08:00:00 GMT</pubDate>
  <description><![CDATA[<p>屋檐滴水，招牌被雨洗得发亮。</p>]]></description>
</item>
</channel></rss>
"""


class FeedHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(SITE), **kwargs)

    def do_GET(self):
        if self.path.split("?")[0] == "/feed.xml":
            body = RSS.format(base=f"http://127.0.0.1:{self.server.server_port}").encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/rss+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, *args):
        pass


def main() -> None:
    feed_port = free_port()
    feed_server = ThreadingHTTPServer(("127.0.0.1", feed_port), FeedHandler)
    threading.Thread(target=feed_server.serve_forever, daemon=True).start()
    feed_base = f"http://127.0.0.1:{feed_port}"

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-inbox-")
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
        article = f"{feed_base}/index.html"

        status, added = json_request(base, "/api/inbox", "POST", {"url": article, "note": "测试"})
        item = added.get("item") or {}
        check("inbox add", status == 200 and item.get("id"), str(added)[:100])
        status, again = json_request(base, "/api/inbox", "POST", {"url": article})
        check("inbox dedupe", again.get("item", {}).get("duplicate") is True)
        status, listing = json_request(base, "/api/inbox")
        check("inbox list", len(listing.get("items", [])) == 1)

        status, imported = json_request(base, f"/api/inbox/{item['id']}/import", "POST")
        check("inbox import", status == 200 and imported.get("title") == "晨雾里的旧书店",
              str(imported)[:100])
        status, listing = json_request(base, "/api/inbox")
        check("inbox import removes item", len(listing.get("items", [])) == 0)

        status, feed_added = json_request(
            base, "/api/feeds", "POST", {"url": f"{feed_base}/feed.xml"}
        )
        feed = feed_added.get("feed") or {}
        check("feed add", status == 200 and feed.get("id"), str(feed_added)[:100])
        status, refreshed = json_request(base, f"/api/feeds/{feed['id']}/refresh", "POST")
        check("feed refresh", status == 200 and refreshed.get("title") == "晨雾副刊",
              str(refreshed)[:100])
        entries = refreshed.get("entries") or []
        check("feed entries", len(entries) == 1 and entries[0].get("url") == article,
              str(entries)[:120])
        status, listing = json_request(base, "/api/inbox")
        stored_feed = next((f for f in listing.get("feeds", []) if f.get("id") == feed.get("id")), {})
        check("feed saved title", stored_feed.get("title") == "晨雾副刊")

        status = None
        try:
            json_request(base, "/api/inbox", "POST", {"url": "javascript:alert(1)"})
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("inbox rejects non-http", status == 422, str(status))

        status, _, body = request(base, "/api/backup")
        with zipfile.ZipFile(io.BytesIO(body)) as zf:
            names = zf.namelist()
        check("backup includes inbox", "inbox.json" in names, str([n for n in names if n.endswith(".json")]))

        status, _, html = request(base, "/")
        page = html.decode("utf-8")
        check("inbox ui present", "inboxModal" in page and "bookmarkletLink" in page)

        status, deleted = json_request(base, f"/api/feeds/{feed['id']}", "DELETE")
        check("feed delete", status == 200 and deleted.get("ok") is True)

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL INBOX CHECKS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        feed_server.shutdown()
        tmp.cleanup()


if __name__ == "__main__":
    main()
