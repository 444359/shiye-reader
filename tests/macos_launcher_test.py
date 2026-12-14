"""macOS launcher packaging gate.

This catches the v2.5.4 failure: a .command file that was UTF-8 but then
re-encoded through GBK, swallowing newlines and breaking bash syntax.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "packaging" / "macos" / "启动拾页.command"
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def main() -> None:
    check("launcher exists", SCRIPT.is_file())
    if not SCRIPT.is_file():
        raise SystemExit(1)
    data = SCRIPT.read_bytes()
    check("no BOM", not data.startswith(b"\xef\xbb\xbf"))
    check("no CRLF", b"\r\n" not in data)
    check("ASCII only", all(byte < 128 for byte in data))
    text = data.decode("ascii")
    check("no replacement char", "\ufffd" not in text)
    check("shebang", text.startswith("#!/bin/bash\n"))
    check("has set -e", "\nset -e\n" in text or text.startswith("#!/bin/bash\nset -e"))
    lines = text.splitlines()
    check("do/done balanced",
          text.count(" do\n") == sum(1 for line in lines if line.strip() == "done"),
          str((text.count(" do\n"),
               sum(1 for line in lines if line.strip() == "done"))))
    check("if/fi present", text.count("\nfi\n") >= 5, str(text.count("\nfi\n")))

    bash = shutil.which("bash")
    if bash:
        result = subprocess.run([bash, "-n", str(SCRIPT)], capture_output=True, text=True)
        check("bash -n", result.returncode == 0,
              (result.stderr or result.stdout).strip()[:200])
    else:
        print("SKIP bash -n (bash not on PATH)")

    shellcheck = shutil.which("shellcheck")
    if shellcheck:
        result = subprocess.run([shellcheck, "-s", "bash", str(SCRIPT)],
                                capture_output=True, text=True)
        check("shellcheck", result.returncode == 0,
              (result.stdout or result.stderr).strip()[:300])
    else:
        print("SKIP shellcheck (not on PATH)")

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("ALL MACOS LAUNCHER CHECKS PASSED")


if __name__ == "__main__":
    main()
