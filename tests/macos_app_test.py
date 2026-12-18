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
    check("app launcher is Mach-O binary", data[:4] in (b"\xca\xfe\xba\xbe", b"\xcf\xfa\xed\xfe"), data[:4].hex())
    if data[:4] == b"\xca\xfe\xba\xbe":
        import struct

        arches = struct.unpack(">I", data[4:8])[0]
        cpu_types = [struct.unpack(">I", data[8 + i * 20 : 12 + i * 20])[0] for i in range(arches)]
        check("app launcher universal x86_64+arm64", set(cpu_types) == {0x01000007, 0x0100000C}, str([hex(c) for c in cpu_types]))
    swift_src = APP / "shiye.swift"
    check("app swift source exists", swift_src.is_file())
    source = swift_src.read_text(encoding="utf-8") if swift_src.is_file() else ""
    check("swift uses WKWebView", "WKWebView" in source)
    check("swift handles reopen", "applicationShouldHandleReopen" in source)
    check("swift shuts down server", "api/shutdown" in source)
    check("swift passes --no-browser", "--no-browser" in source)
    check(
        "swift scans dynamic port range",
        "portMin = 8765" in source and "portMax = 8775" in source and "findExistingShiye" in source,
    )
    check("swift extracts bundled runtime", "python-runtime.tar.gz" in source)
    check("swift uses app support data", "Application Support/Shiye" in source)
    check("swift avoids Documents TCC", "Documents" not in source)
    check("swift ensures Tailscale on launch", "ensureTailscale" in source and "Tailscale.app/Contents/MacOS/Tailscale" in source)
    check("swift opens Tailscale app", "open\", [\"-g\", \"-a\", \"Tailscale\"]" in source)
    check("swift checks Windows handoff station", "100.104.139.48:8780" in source and "/api/state" in source)
    check("swift handoff URL override", "SHIYE_HANDOFF_URL" in source)
    check("swift external services on reopen", "ensureExternalServices()" in source and source.count("ensureExternalServices()") >= 3)

    plist = (APP / "Info.plist").read_text(encoding="utf-8")
    check("plist executable", "<key>CFBundleExecutable</key>\n  <string>shiye</string>" in plist)
    check("plist bundle id", "<string>com.shiye.reader</string>" in plist)
    check("plist icon", "<string>icon.icns</string>" in plist)
    check("plist local networking ATS", "NSAllowsLocalNetworking" in plist)
    short = re.search(
        r"<key>CFBundleShortVersionString</key>\s*<string>([^<]+)</string>", plist
    )
    check("plist version matches server", bool(short) and short.group(1) == version, version)
    check("plist is XML plist", "<!DOCTYPE plist" in plist and "</plist>" in plist)
    check("app readme exists", (APP / "使用说明.txt").is_file())
    check("build script exists", (ROOT / "packaging" / "macos" / "build_app.py").is_file())
    server_src = (ROOT / "server.py").read_text(encoding="utf-8")
    check(
        "server has macOS external services loop",
        "_mac_external_services_loop" in server_src
        and "SHIYE_HANDOFF_URL" in server_src
        and "Tailscale.app/Contents/MacOS/Tailscale" in server_src
        and 'platform.system() == "Darwin"' in server_src,
    )

    zip_path = ROOT / "dist" / f"shiye-macos-app-v{version}.zip"
    if zip_path.is_file():
        with zipfile.ZipFile(zip_path) as zf:
            infos = zf.infolist()
            names = {i.filename for i in infos}
            check("zip unix metadata", {i.create_system for i in infos} == {3})
            launcher_info = zf.getinfo("拾页.app/Contents/MacOS/shiye")
            mode = launcher_info.external_attr >> 16
            check("zip launcher 755", mode & 0o777 == 0o755, oct(mode))
            check("zip launcher is binary", zf.read("拾页.app/Contents/MacOS/shiye")[:4] == b"\xca\xfe\xba\xbe")
            check("zip has plist", "拾页.app/Contents/Info.plist" in names)
            check("zip has shell source", "拾页.app/Contents/Resources/shiye-shell.swift" in names)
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
