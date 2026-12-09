"""Progress save concurrency / ordering regression test.

Starts a temp server and hammers one book with overlapping progress writes:
    python tests/progress_concurrency_test.py
"""

from __future__ import annotations

import concurrent.futures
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


def request(base: str, path: str, method: str = "GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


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


def main() -> None:
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-progress-")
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
        status, book = request(
            base,
            "/api/import/text",
            "POST",
            {"title": "并发保存测试",
             "text": "第一章 开始\n这是用于并发保存测试的第一段正文，需要足够长。\n\n第二章 继续\n这是用于并发保存测试的第二段正文，也需要足够长。"},
        )
        book_id = book["id"]
        path = f"/api/book/{book_id}/progress"

        def plain(index):
            try:
                status, _ = request(
                    base,
                    path,
                    "PUT",
                    {"chapter": 0, "ratio": index / 100, "block": index},
                )
                return status
            except Exception as exc:
                return f"{type(exc).__name__}: {exc}"

        with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
            results = list(pool.map(plain, range(400)))
        check("400 overlapping saves", all(item == 200 for item in results),
              str([item for item in results if item != 200][:3]))

        _, library_after = request(base, "/api/library")
        check("library still valid", isinstance(library_after.get("books"), list))
        _, current = request(base, f"/api/book/{book_id}")
        check("book still valid", bool(current.get("chapters")))

        base_ts = int(time.time()) + 100
        def stamped(index):
            try:
                status, data = request(
                    base,
                    path,
                    "PUT",
                    {
                        "chapter": 1,
                        "ratio": index / 100,
                        "savedAt": (base_ts + index) * 1000,
                        "updatedAt": base_ts + index,
                    },
                )
                return status, data
            except Exception as exc:
                return f"{type(exc).__name__}: {exc}", {}

        with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
            stamped_results = list(pool.map(stamped, range(1, 101)))
        bad = [item for item in stamped_results if item[0] != 200]
        check("100 stamped saves", not bad, str(bad[:2]))

        deadline = time.time() + 3
        while time.time() < deadline:
            _, current = request(base, f"/api/book/{book_id}")
            progress = current.get("progress") or {}
            if progress.get("savedAt") == (base_ts + 100) * 1000:
                break
            time.sleep(0.05)
        progress = current.get("progress") or {}
        check("highest savedAt wins", progress.get("savedAt") == (base_ts + 100) * 1000,
              str(progress))
        check("highest ratio wins", progress.get("ratio") == 1.0, str(progress.get("ratio")))

        status, legacy_units = request(
            base,
            path,
            "PUT",
            {
                "chapter": 1,
                "ratio": 0.8,
                "savedAt": (base_ts + 200) * 1_000_000,
                "updatedAt": (base_ts + 200) * 1000,
            },
        )
        check(
            "legacy units normalized",
            status == 200
            and legacy_units.get("applied") is True
            and legacy_units.get("progressSavedAt") == (base_ts + 200) * 1000,
            str(legacy_units),
        )

        status, stale = request(
            base,
            path,
            "PUT",
            {
                "chapter": 0,
                "ratio": 0.01,
                "savedAt": (base_ts + 50) * 1000,
                "updatedAt": base_ts + 50,
            },
        )
        check("older savedAt refused", status == 200 and stale.get("applied") is False,
              str(stale))

        # Old clients (seconds only) still work; an equal second is refused
        # once a millisecond sequence exists, so it cannot roll back a newer
        # browser save.
        equal = base_ts + 100
        status, same = request(
            base,
            path,
            "PUT",
            {"chapter": 1, "ratio": 0.9, "updatedAt": equal},
        )
        check("legacy equal second refused", status == 200 and same.get("applied") is False,
              str(same))

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL PROGRESS CONCURRENCY CHECKS PASSED")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except subprocess.TimeoutExpired:
            proc.kill()
        tmp.cleanup()


if __name__ == "__main__":
    main()
