"""Static checks for the macOS .app bundle template and built zip.

    python tests/macos_app_test.py
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
APP = ROOT / "packaging" / "macos" / "app"
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def main() -> None:
    version = re.search(
        r'VERSION\s*=\s*"([^"]+)"', (ROOT / "server.py").read_text(encoding="utf-8")
    ).group(1)
    launcher = APP / "shiye"
    check("app launcher exists", launcher.is_file())
    data = launcher.read_bytes()
    check("app launcher ASCII", all(b < 128 for b in data))
    check("app launcher LF", b"\r\n" not in data)
    check("app launcher no BOM", not data.startswith(b"\xef\xbb\xbf"))
    check("app launcher shebang", data.startswith(b"#!/bin/bash\n"))
    text = data.decode("ascii")
    check("app launcher bundled runtime path", "Resources/python-runtime.tar.gz" in text or "RES/python-runtime.tar.gz" in text)
    check("app launcher app support data", "Library/Application Support/Shiye" in text)
    # Finder-launched bash scripts have no TCC access to ~/Documents; migration
    # from the old terminal package is documented as a manual one-time step.
    check("app launcher avoids Documents TCC", "Documents" not in text)
    check("app launcher do/done balanced", text.count("do\n") + text.count("do ") == text.count("done"))
    if shutil.which("shellcheck"):
        result = subprocess.run(
            ["shellcheck", "-s", "bash", str(launcher)], capture_output=True
        )
        check(
            "app launcher shellcheck",
            result.returncode == 0,
            result.stderr.decode("utf-8", "replace")[:200],
        )
    else:
        print("SKIP shellcheck")

    plist = (APP / "Info.plist").read_text(encoding="utf-8")
    check("plist executable", "<key>CFBundleExecutable</key>\n  <string>shiye</string>" in plist)
    check("plist bundle id", "<string>com.shiye.reader</string>" in plist)
    check("plist icon", "<string>icon.icns</string>" in plist)
    short = re.search(
        r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>", plist
    )
    check("plist version matches server", bool(short) and short.group(1) == version, version)
    check("plist is XML plist", "<!DOCTYPE plist" in plist and "</plist>" in plist)
    check("app readme exists", (APP / "使用说明.txt").is_file())
    check("build script exists", (ROOT / "packaging" / "macos" / "build_app.py").is_file())

    zip_path = ROOT / "dist" / f"shiye-macos-app-v{version}.zip"
    if zip_path.is_file():
        with zipfile.ZipFile(zip_path) as zf:
            infos = zf.infolist()
            names = {i.filename for i in infos}
            check("zip unix metadata", {i.create_system for i in infos} == {3})
            mode = zf.getinfo("拾页.app/Contents/MacOS/shiye").external_attr >> 16
            check("zip launcher 755", mode & 0o777 == 0o755, oct(mode))
            check("zip has plist", "拾页.app/Contents/Info.plist" in names)
            check("zip has icon", "拾页.app/Contents/Resources/icon.icns" in names)
            check(
                "zip has runtime",
                "拾页.app/Contents/Resources/python-runtime.tar.gz" in names,
            )
            check("zip has server", "拾页.app/Contents/Resources/app/server.py" in names)
            check("zip has readme", "使用说明.txt" in names)
            check("zip excludes user data", not any("/data/" in n for n in names))
            sha_file = zip_path.with_name(f"shiye-macos-app-v{version}.sha256.txt")
            if sha_file.is_file():
                digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
                check("zip sha256 file matches", digest in sha_file.read_text(encoding="utf-8"))
    else:
        print(f"SKIP built zip check ({zip_path.name} not built)")

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("ALL MACOS APP CHECKS PASSED")


if __name__ == "__main__":
    main()
