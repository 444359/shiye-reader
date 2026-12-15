"""Reading-days / reading-time stats two-computer sync checks.

Starts two temp readers A/B with pre-existing legacy stats.json files, syncs
B <- A, verifies per-day merge, idempotency, and close/push propagation.
    python tests/stats_sync_test.py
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
from datetime import date, timedelta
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


def day_key(offset: int) -> str:
    return str(date.today() - timedelta(days=offset))


def day_seconds(summary: dict, key: str) -> int:
    for item in summary.get("month") or []:
        if item.get("date") == key:
            return int(item.get("seconds") or 0)
    return 0


def wait_job(base: str, timeout: float = 30.0) -> dict:
    job = {}
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, job = request(base, "/api/remote/sync/status")
        if job.get("state") != "running":
            return job
        time.sleep(0.2)
    return job


def main() -> None:
    port_a, port_b = free_port(), free_port()
    base_a, base_b = f"http://127.0.0.1:{port_a}", f"http://127.0.0.1:{port_b}"
    tmp = tempfile.TemporaryDirectory(prefix="shiye-stats-")
    data_a = Path(tmp.name) / "a"
    data_b = Path(tmp.name) / "b"
    data_a.mkdir(parents=True)
    data_b.mkdir(parents=True)
    # Legacy stats.json files without deviceId/devices.
    json.dump(
        {
            "days": {
                day_key(0): {"seconds": 60, "books": {"bookA": 60}},
                day_key(1): {"seconds": 120, "books": {"bookA": 120}},
                day_key(2): {"seconds": 180, "books": {"bookA": 180}},
            },
            "totalSeconds": 360,
        },
        (data_a / "stats.json").open("w", encoding="utf-8"),
    )
    json.dump(
        {
            "days": {
                day_key(0): {"seconds": 30, "books": {}},
                day_key(1): {"seconds": 30, "books": {}},
                day_key(3): {"seconds": 240, "books": {}},
            },
            "totalSeconds": 300,
        },
        (data_b / "stats.json").open("w", encoding="utf-8"),
    )
    proc_a = start_server(port_a, data_a)
    proc_b = start_server(port_b, data_b)
    try:
        wait_health(base_a, proc_a)
        wait_health(base_b, proc_b)

        # Legacy stats migrated on first read.
        _, sum_a0 = request(base_a, "/api/stats")
        check("legacy A total", sum_a0.get("totalSeconds") == 360, str(sum_a0.get("totalSeconds")))
        check("legacy A today", sum_a0.get("todaySeconds") == 60)
        stats_a = json.loads((data_a / "stats.json").read_text(encoding="utf-8"))
        check("A migrated per-device", bool(stats_a.get("deviceId")) and bool(
            stats_a["days"][day_key(0)].get("devices")
        ))

        # Import one book on A so manifest/sync behaves realistically.
        _, book = request(
            base_a,
            "/api/import/text",
            "POST",
            {"title": "统计同步测试书", "text": "第一章 开始\n正文内容足够长一些。\n\n第二章 结束\n更多正文内容。"},
        )

        # Full sync B <- A.
        _, started = request(base_b, "/api/remote/sync/start", "POST", {"url": base_a})
        check("sync start accepted", started.get("ok") is True, str(started)[:120])
        job = wait_job(base_b)
        check("sync job done", job.get("state") == "done", str(job)[:200])

        _, sum_a = request(base_a, "/api/stats")
        _, sum_b = request(base_b, "/api/stats")
        expected_total = 60 + 30 + 120 + 30 + 180 + 240
        check("A total merged", sum_a.get("totalSeconds") == expected_total, str(sum_a.get("totalSeconds")))
        check("B total merged", sum_b.get("totalSeconds") == expected_total, str(sum_b.get("totalSeconds")))
        for key, expected in [
            (day_key(0), 90),
            (day_key(1), 150),
            (day_key(2), 180),
            (day_key(3), 240),
        ]:
            check(
                f"both merged day {key}",
                day_seconds(sum_a, key) == expected and day_seconds(sum_b, key) == expected,
                f"A={day_seconds(sum_a, key)} B={day_seconds(sum_b, key)} expected={expected}",
            )
        check("streak combined on both", sum_a.get("streak") == 4 and sum_b.get("streak") == 4,
              f"A={sum_a.get('streak')} B={sum_b.get('streak')}")

        # Second sync must not double count (per-device max merge).
        request(base_b, "/api/remote/sync/start", "POST", {"url": base_a})
        job2 = wait_job(base_b)
        check("second sync done", job2.get("state") == "done", str(job2)[:160])
        _, sum_a2 = request(base_a, "/api/stats")
        _, sum_b2 = request(base_b, "/api/stats")
        check("idempotent A", sum_a2.get("totalSeconds") == expected_total, str(sum_a2.get("totalSeconds")))
        check("idempotent B", sum_b2.get("totalSeconds") == expected_total, str(sum_b2.get("totalSeconds")))

        # Reading on B + /api/remote/push propagates to A immediately.
        request(base_b, "/api/stats/heartbeat", "POST", {"bookId": book["id"], "seconds": 30})
        _, pushed = request(base_b, "/api/remote/push", "POST")
        check("push succeeded", pushed.get("ok") is True and pushed.get("configured") is True, str(pushed))
        _, sum_a3 = request(base_a, "/api/stats")
        _, sum_b3 = request(base_b, "/api/stats")
        check("A got B heartbeat total", sum_a3.get("totalSeconds") == expected_total + 30,
              str(sum_a3.get("totalSeconds")))
        check("both today increased", sum_a3.get("todaySeconds") == 120 and sum_b3.get("todaySeconds") == 120,
              f"A={sum_a3.get('todaySeconds')} B={sum_b3.get('todaySeconds')}")
        # Push again must not double count.
        request(base_b, "/api/remote/push", "POST")
        _, sum_a4 = request(base_a, "/api/stats")
        check("push idempotent", sum_a4.get("totalSeconds") == expected_total + 30,
              str(sum_a4.get("totalSeconds")))

        # Malformed stats payload rejected cleanly.
        status = None
        try:
            request(base_a, "/api/sync/stats", "POST", ["not", "a", "dict"])
        except urllib.error.HTTPError as exc:
            status = exc.code
        check("bad stats payload rejected", status == 400, str(status))

        print()
        if failures:
            print("FAILED:", ", ".join(failures))
            raise SystemExit(1)
        print("ALL STATS SYNC CHECKS PASSED")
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
