"""Two-computer remote sync checks.

Starts two temp readers A/B, syncs A -> B, then B progress/book -> A.
    python tests/remote_sync_test.py
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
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


def request(base: str, path: str, method: str = "GET", payload=None, raw=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    elif raw is not None:
        data = raw
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=180) as resp:
        body = resp.read()
        return resp.status, json.loads(body.decode("utf-8")) if body else {}


def wait_health(base: str, proc: subprocess.Popen, seconds: float = 20.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"server exited early: {proc.returncode}")
        try:
            status, data = request(base, "/api/health")
            if status == 200 and data.get("ok"):
                return
        except (urllib.error.URLError, ConnectionError):
            pass
        time.sleep(0.2)
    raise RuntimeError("server did not become ready")


def start_server(port: int, data_dir: Path) -> subprocess.Popen:
    env = dict(os.environ)
    env["SHIYE_DATA_DIR"] = str(data_dir)
    env["SHIYE_DISABLE_AUTO_SYNC"] = "1"
    env.pop("SHIYE_STATIC_DIR", None)
    return subprocess.Popen(
        [sys.executable, str(ROOT / "server.py"), "--port", str(port), "--no-browser"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def import_text(base: str, title: str, body: str) -> dict:
    _, book = request(
        base, "/api/import/text", "POST", {"title": title, "text": body}
    )
    return book


def main() -> None:
    port_a, port_b = free_port(), free_port()
    base_a, base_b = f"http://127.0.0.1:{port_a}", f"http://127.0.0.1:{port_b}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-remote-")
    proc_a = start_server(port_a, Path(tmp.name) / "a")
    proc_b = start_server(port_b, Path(tmp.name) / "b")
    try:
        wait_health(base_a, proc_a)
        wait_health(base_b, proc_b)

        book = import_text(
            base_a,
            "远程同步甲",
            "第一章 开始\n这是甲电脑上的正文，需要足够长才能导入。\n\n"
            "第二章 继续\n这是第二章的正文，也需要足够长。",
        )
        book_id = book["id"]
        now = int(time.time()) + 10
        request(
            base_a,
            f"/api/book/{book_id}/progress",
            "PUT",
            {
                "chapter": 1,
                "ratio": 0.4,
                "savedAt": now * 1000,
                "updatedAt": now,
            },
        )

        status, result = request(
            base_b, "/api/remote/sync", "POST", {"url": base_a}
        )
        check("sync A to B", status == 200 and result.get("pulled") == 1, str(result))
        _, library_b = request(base_b, "/api/library")
        found = next((b for b in library_b.get("books", []) if b["id"] == book_id), {})
        check("B has book", bool(found), str(found)[:100])
        check("B has progress", (found.get("progress") or {}).get("chapter") == 1,
              str(found.get("progress")))

        # Read ahead on B and push progress back to A.
        later = now + 20
        request(
            base_b,
            f"/api/book/{book_id}/progress",
            "PUT",
            {
                "chapter": 0,
                "ratio": 0.9,
                "savedAt": later * 1000,
                "updatedAt": later,
            },
        )
        status, pushed = request(base_b, "/api/remote/push", "POST")
        check("push progress", status == 200 and pushed.get("pushed") == 1, str(pushed))
        _, book_a = request(base_a, f"/api/book/{book_id}")
        check("A got B progress", (book_a.get("progress") or {}).get("ratio") == 0.9,
              str(book_a.get("progress")))

        # A new book on B should upload to A during a full sync.
        second = import_text(
            base_b,
            "乙电脑新书",
            "第一章 新书\n这是乙电脑上新导入的书，需要足够长。\n\n"
            "第二章 继续\n新书第二章的正文，也需要足够长。",
        )
        status, result = request(base_b, "/api/remote/sync", "POST", {"url": base_a})
        check("sync uploads local book", status == 200 and result.get("pushedBooks") == 1,
              str(result))
        _, library_a = request(base_a, "/api/library")
        check("A has B book", any(b["id"] == second["id"] for b in library_a.get("books", [])))

        _, config = request(base_b, "/api/remote")
        check("config saved", config.get("link") == base_a, str(config))

        status = None
        try:
            request(base_b, "/api/remote/sync", "POST", {"url": "not a url"})
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("bad link rejected", status == 422, str(status))

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL REMOTE SYNC CHECKS PASSED")
    finally:
        for proc in (proc_a, proc_b):
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
        tmp.cleanup()


if __name__ == "__main__":
    main()
