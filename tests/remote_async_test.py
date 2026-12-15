"""Background remote-sync job and config-permission checks.

Starts two temp readers A/B, starts an async sync on B and polls its status.
    python tests/remote_async_test.py
"""

from __future__ import annotations

import json
import os
import socket
import stat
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


def request(base: str, path: str, method: str = "GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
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


def main() -> None:
    port_a, port_b = free_port(), free_port()
    base_a, base_b = f"http://127.0.0.1:{port_a}", f"http://127.0.0.1:{port_b}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-async-")
    data_b = Path(tmp.name) / "b"
    proc_a = start_server(port_a, Path(tmp.name) / "a")
    proc_b = start_server(port_b, data_b)
    try:
        wait_health(base_a, proc_a)
        wait_health(base_b, proc_b)

        _, status = request(base_b, "/api/remote/sync/status")
        check("initial status idle", status.get("state") == "idle", str(status))

        _, book = request(
            base_a,
            "/api/import/text",
            "POST",
            {
                "title": "异步同步测试书",
                "text": "第一章 开始\n这是异步同步测试的正文，需要足够长才能导入。\n\n"
                "第二章 继续\n这是第二章的正文，也需要足够长。\n"
                + ("填充正文内容。" * 500),
            },
        )
        book_id = book["id"]
        now = int(time.time()) + 10
        request(
            base_a,
            f"/api/book/{book_id}/progress",
            "PUT",
            {"chapter": 1, "ratio": 0.35, "savedAt": now * 1000, "updatedAt": now},
        )

        # Invalid link is rejected before a job starts.
        bad_status = None
        try:
            request(base_b, "/api/remote/sync/start", "POST", {"url": "not a url"})
        except urllib.error.HTTPError as exc:
            bad_status = exc.code
        check("bad link rejected by start", bad_status == 422, str(bad_status))

        started_at = time.time()
        _, started = request(
            base_b, "/api/remote/sync/start", "POST", {"url": base_a}
        )
        check(
            "start returns immediately with job",
            started.get("ok") is True
            and (started.get("job") or {}).get("state") in ("running", "done"),
            str(started)[:160],
        )
        check(
            "start does not block on full transfer",
            time.time() - started_at < 5.0,
            f"{time.time() - started_at:.2f}s",
        )

        job = started.get("job") or {}
        deadline = time.time() + 40
        while time.time() < deadline and job.get("state") == "running":
            time.sleep(0.2)
            _, job = request(base_b, "/api/remote/sync/status")
        check("job finished", job.get("state") == "done", str(job)[:200])
        result = job.get("result") or {}
        check(
            "job pulled book",
            result.get("pulled") == 1 and result.get("skipped") == 0,
            str(result),
        )
        _, library_b = request(base_b, "/api/library")
        found = next((b for b in library_b.get("books", []) if b["id"] == book_id), {})
        check("B has book and progress", (found.get("progress") or {}).get("ratio") == 0.35,
              str(found.get("progress")))

        _, config = request(base_b, "/api/remote")
        check("config saved after job", config.get("link") == base_a, str(config)[:120])

        # A completed job is reported as done until a new one starts.
        _, again = request(base_b, "/api/remote/sync/status")
        check("done status persists", again.get("state") == "done", str(again)[:120])

        # Immediately starting again must not hit the old transient 422 window.
        restart_status = None
        try:
            restart_status, restarted = request(
                base_b, "/api/remote/sync/start", "POST", {"url": base_a}
            )
            restart_job = restarted.get("job") or {}
            deadline = time.time() + 20
            while time.time() < deadline and restart_job.get("state") == "running":
                time.sleep(0.2)
                _, restart_job = request(base_b, "/api/remote/sync/status")
            check(
                "immediate restart works",
                restart_status == 200 and restart_job.get("state") == "done",
                str(restart_job)[:160],
            )
        except urllib.error.HTTPError as exc:
            check("immediate restart works", False, f"HTTP {exc.code}")

        # Non-loopback requests must render the 403 HTML page, not crash in
        # _send_bytes (str vs bytes). Skip if no usable non-loopback address.
        try:
            host = socket.gethostbyname(socket.gethostname())
        except OSError:
            host = ""
        if host and not host.startswith("127."):
            import http.client

            conn = http.client.HTTPConnection(host, port_b, timeout=8)
            try:
                conn.request("GET", "/api/health")
                resp = conn.getresponse()
                body = resp.read().decode("utf-8", "replace")
                check(
                    "non-loopback 403 page renders",
                    resp.status == 403 and "手机访问未开启" in body,
                    f"{resp.status} {len(body)} bytes",
                )
            except Exception as exc:
                check("non-loopback 403 page renders", False, repr(exc))
            finally:
                conn.close()
        else:
            print("SKIP non-loopback 403 page (no non-loopback address)")

        if os.name == "posix":
            config_path = data_b / "remote.json"
            os.chmod(config_path, 0o644)
            request(base_b, "/api/remote")
            mode = stat.S_IMODE(config_path.stat().st_mode)
            check("remote.json tightened to 600", mode == 0o600, oct(mode))

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL ASYNC SYNC CHECKS PASSED")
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
