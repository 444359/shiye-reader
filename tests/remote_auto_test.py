"""Automatic remote sync check: configure before launch, no manual click."""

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


def request(base: str, path: str, method: str = "GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=60) as resp:
        body = resp.read()
        return resp.status, json.loads(body.decode("utf-8")) if body else {}


def start(port: int, data: Path, *, auto: bool) -> subprocess.Popen:
    env = dict(os.environ)
    env["SHIYE_DATA_DIR"] = str(data)
    if not auto:
        env["SHIYE_DISABLE_AUTO_SYNC"] = "1"
    else:
        env.pop("SHIYE_DISABLE_AUTO_SYNC", None)
    return subprocess.Popen(
        [sys.executable, str(ROOT / "server.py"), "--port", str(port), "--no-browser"],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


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
    port_a, port_b = free_port(), free_port()
    base_a, base_b = f"http://127.0.0.1:{port_a}", f"http://127.0.0.1:{port_b}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-auto-")
    data_a = Path(tmp.name) / "a"
    data_b = Path(tmp.name) / "b"
    data_b.mkdir(parents=True)
    (data_b / "remote.json").write_text(
        json.dumps({"url": base_a, "token": "", "lastSync": 0}), encoding="utf-8"
    )
    proc_a = start(port_a, data_a, auto=False)
    proc_b = start(port_b, data_b, auto=True)
    try:
        wait_health(base_a, proc_a)
        wait_health(base_b, proc_b)
        _, book = request(
            base_a,
            "/api/import/text",
            "POST",
            {
                "title": "自动同步测试",
                "text": "第一章 开始\n这是自动同步测试的正文，需要足够长。\n\n"
                        "第二章 继续\n这是自动同步测试第二章，也需要足够长。",
            },
        )
        book_id = book["id"]
        deadline = time.time() + 30
        found = None
        while time.time() < deadline:
            _, library = request(base_b, "/api/library")
            found = next((item for item in library.get("books", []) if item["id"] == book_id), None)
            if found:
                break
            time.sleep(0.5)
        check("auto pull without clicking", bool(found), str(found)[:120] if found else "not found")

        _, config = request(base_b, "/api/remote")
        check("auto sync updates config", config.get("lastSync", 0) > 0, str(config))

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL AUTO SYNC CHECKS PASSED")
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
