"""Build 拾页.app (macOS application bundle) + zip.

Usage:
    python packaging/macos/build_app.py [--runtime PATH_TO_PYTHON_TAR_GZ]

Without --runtime, looks in build_cache/ for a python-build-standalone
aarch64-apple-darwin install_only tarball (3.12.x). The bundle embeds that
runtime; on first launch the app extracts it to
~/Library/Application Support/Shiye/runtime/.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import re
import shutil
import struct
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "dist"
VERSION = re.search(
    r'VERSION\s*=\s*"([^"]+)"', (ROOT / "server.py").read_text(encoding="utf-8")
).group(1)
STAGE_PARENT = DIST / f"build_mac_app_{VERSION.replace('.', '')}"
APP_NAME = "拾页.app"
ZIP_NAME = f"shiye-macos-app-v{VERSION}.zip"


def render_icon(size: int):
    from PIL import Image, ImageDraw

    scale = 4
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    accent = (169, 78, 57, 255)
    cream = (251, 243, 228, 255)
    cream_dark = (243, 227, 200, 255)
    spine = (216, 190, 157, 255)
    ink_line = (169, 78, 57, 255)
    muted_line = (185, 161, 131, 255)
    draw.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=accent)

    def p(x: float, y: float) -> tuple[int, int]:
        return int(x * s), int(y * s)

    draw.polygon([p(0.27, 0.30), p(0.47, 0.36), p(0.47, 0.75), p(0.27, 0.69)], fill=cream)
    draw.polygon(
        [p(0.53, 0.36), p(0.73, 0.30), p(0.73, 0.69), p(0.53, 0.75)], fill=cream_dark
    )
    draw.line(
        [p(0.50, 0.35), p(0.50, 0.76)], fill=spine, width=max(2, int(s * 0.012))
    )
    line_width = max(2, int(s * 0.018))
    for y in (0.44, 0.51, 0.58):
        draw.line([p(0.31, y), p(0.44, y + 0.006)], fill=ink_line, width=line_width)
    for y in (0.44, 0.51, 0.58):
        draw.line([p(0.56, y + 0.006), p(0.69, y)], fill=muted_line, width=line_width)
    return image.resize((size, size), Image.LANCZOS)


def make_icns() -> bytes:
    sizes = [
        (b"icp4", 16),
        (b"icp5", 32),
        (b"icp6", 64),
        (b"ic07", 128),
        (b"ic08", 256),
        (b"ic09", 512),
        (b"ic10", 1024),
    ]
    chunks = []
    for kind, size in sizes:
        buf = io.BytesIO()
        render_icon(size).save(buf, format="PNG")
        data = buf.getvalue()
        chunks.append(kind + struct.pack(">I", 8 + len(data)) + data)
    body = b"".join(chunks)
    return b"icns" + struct.pack(">I", 8 + len(body)) + body


def copy_app(dest_app: Path) -> None:
    dest_app.mkdir(parents=True, exist_ok=True)
    for py in sorted(ROOT.glob("*.py")):
        shutil.copy2(py, dest_app / py.name)
    for name in ("static", "vendor"):
        src = ROOT / name
        if src.is_dir():
            shutil.copytree(
                src,
                dest_app / name,
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )


def find_runtime(explicit: str | None) -> Path:
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.environ.get("SHIYE_MAC_PY_RUNTIME")
    if env:
        candidates.append(Path(env))
    cache = ROOT / "build_cache"
    if cache.is_dir():
        candidates.extend(sorted(cache.glob("*aarch64-apple-darwin-install_only.tar.gz")))
    candidates.extend(sorted(Path(os.environ.get("TEMP", ".")).glob("*python-runtime*.tar.gz")))
    for path in candidates:
        if path.is_file() and path.stat().st_size > 5_000_000:
            return path
    raise SystemExit(
        "macOS Python runtime tarball not found; pass --runtime PATH "
        "(python-build-standalone cpython-3.12.x-aarch64-apple-darwin-install_only.tar.gz)"
    )


def zip_bundle(stage_parent: Path, archive_path: Path) -> None:
    if archive_path.exists():
        archive_path.unlink()
    entries: list[tuple[Path, str, bool]] = []
    for dirpath, dirnames, filenames in os.walk(stage_parent):
        dirnames[:] = sorted(d for d in dirnames if d not in {"__pycache__"})
        dir_path = Path(dirpath)
        for name in dirnames:
            full = dir_path / name
            rel = full.relative_to(stage_parent).as_posix() + "/"
            entries.append((full, rel, True))
        for name in sorted(filenames):
            full = dir_path / name
            if full.suffix in {".pyc", ".pyo"}:
                continue
            rel = full.relative_to(stage_parent).as_posix()
            entries.append((full, rel, False))
    entries.sort(key=lambda item: item[1])
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for full, rel, is_dir in entries:
            name = rel
            if is_dir:
                info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o40755 << 16) | 0x10
                zf.writestr(info, b"")
                continue
            info = zipfile.ZipInfo.from_file(full, name)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o100755 if rel.endswith("/Contents/MacOS/shiye") else 0o100644
            info.external_attr = mode << 16
            zf.writestr(info, full.read_bytes())


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runtime", default="")
    args = parser.parse_args()
    runtime_tar = find_runtime(args.runtime or None)

    if STAGE_PARENT.exists():
        shutil.rmtree(STAGE_PARENT)
    STAGE_PARENT.mkdir(parents=True)
    app = STAGE_PARENT / APP_NAME
    contents = app / "Contents"
    macos = contents / "MacOS"
    resources = contents / "Resources"
    macos.mkdir(parents=True)
    resources.mkdir(parents=True)

    template = ROOT / "packaging" / "macos" / "app"
    plist = (template / "Info.plist").read_text(encoding="utf-8")
    plist = re.sub(
        r"(<key>CFBundle(?:Short)?VersionString</key>\s*<string>)[^<]+(</string>)",
        lambda m: m.group(1) + VERSION + m.group(2),
        plist,
    )
    (contents / "Info.plist").write_text(plist, encoding="utf-8")
    (contents / "PkgInfo").write_text("APPL????", encoding="ascii")

    # Native Cocoa + WKWebView universal binary (x86_64 + arm64). It replaces
    # the old bash launcher so Finder/open gets a real NSApplication lifecycle
    # (stable Dock reopen, no appDeath/-600, no browser tabs).
    launcher_bytes = (template / "shiye").read_bytes()
    if launcher_bytes.startswith(b"#!"):
        launcher_bytes = launcher_bytes.replace(b"\r\n", b"\n")
        if not all(b < 128 for b in launcher_bytes):
            raise SystemExit("shell launcher must be ASCII")
    (macos / "shiye").write_bytes(launcher_bytes)
    os.chmod(macos / "shiye", 0o755)
    shutil.copy2(template / "shiye.swift", resources / "shiye-shell.swift")

    copy_app(resources / "app")
    shutil.copy2(ROOT / "README.md", resources / "README-详细说明.md")
    shutil.copy2(runtime_tar, resources / "python-runtime.tar.gz")
    (resources / "icon.icns").write_bytes(make_icns())
    shutil.copy2(template / "使用说明.txt", STAGE_PARENT / "使用说明.txt")

    archive = DIST / ZIP_NAME
    zip_bundle(STAGE_PARENT, archive)
    digest = sha256(archive)
    (DIST / f"shiye-macos-app-v{VERSION}.sha256.txt").write_text(
        f"{digest}  {archive.name}\n", encoding="utf-8"
    )
    print(f"macOS app ready: {archive} ({archive.stat().st_size / 1048576:.1f} MB)")
    print(f"sha256: {digest}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print("BUILD FAILED:", exc, file=sys.stderr)
        raise SystemExit(1)
