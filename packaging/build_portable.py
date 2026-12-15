"""Build a beginner-friendly portable ZIP with an embedded Python runtime.

Run: python packaging/build_portable.py
Output: dist/拾页-便携版.zip
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
STAGE = DIST / "拾页-便携版"
CACHE = ROOT / "build_cache"
PY_VERSION = "3.12.10"
PY_ZIP = f"python-{PY_VERSION}-embed-amd64.zip"
PY_URL = f"https://www.python.org/ftp/python/{PY_VERSION}/{PY_ZIP}"
APP_FILES = [
    "server.py",
    "store.py",
    "sync.py",
    "stats.py",
    "logutil.py",
    "net.py",
    "htmlutil.py",
    "importer.py",
    "html_import.py",
    "book_import.py",
    "epub_import.py",
    "text_import.py",
    "docx_import.py",
    "fb2_import.py",
    "rtf_import.py",
    "mht_import.py",
    "fonts.py",
    "assets_local.py",
    "bookbuild.py",
    "backup.py",
    "inbox.py",
    "pdf_import.py",
    "mobi_import.py",
    "cbz_import.py",
    "epub_export.py",
    "remote_sync.py",
]


def download(url: str, dest: Path) -> None:
    if dest.exists() and dest.stat().st_size > 5_000_000:
        print(f"using cached {dest.name} ({dest.stat().st_size / 1048576:.1f} MB)")
        return
    print(f"downloading {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "ShiyePortableBuilder/1.0"})
    with urllib.request.urlopen(request, timeout=120) as response:
        data = response.read()
    if len(data) < 5_000_000:
        raise RuntimeError("download looks too small")
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    print(f"downloaded {len(data) / 1048576:.1f} MB")


def extract_python(py_zip: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(py_zip) as archive:
        for info in archive.infolist():
            name = info.filename.replace("\\", "/")
            if name.startswith("/") or ".." in name.split("/"):
                raise RuntimeError(f"unsafe path in runtime zip: {name}")
            archive.extract(info, target)
    pth = next(target.glob("python*._pth"), None)
    if not pth:
        raise RuntimeError("python._pth not found; unexpected embeddable layout")
    text = pth.read_text(encoding="utf-8")
    if "..\\app" not in text:
        text = text.rstrip() + "\n..\\app\n"
        pth.write_text(text, encoding="utf-8")
    print(f"runtime ready: {target}")


def find_csc() -> Path:
    candidates = [
        Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
        Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise RuntimeError("csc.exe not found (.NET Framework 4.x is required to build the launchers)")


def compile_launchers() -> None:
    csc = find_csc()
    source = ROOT / "packaging" / "launcher.cs"
    if not source.exists():
        raise RuntimeError("packaging/launcher.cs missing")
    bom_source = CACHE / "launcher_bom.cs"
    bom_source.write_text(source.read_text(encoding="utf-8"), encoding="utf-8-sig")
    webview = ROOT / "packaging" / "webview2"
    icon = ROOT / "packaging" / "shiye.ico"
    base_cmd = [
        str(csc),
        "/nologo",
        "/target:winexe",
        "/platform:anycpu",
        "/r:System.Windows.Forms.dll",
        "/r:System.Drawing.dll",
        f"/r:{webview / 'Microsoft.Web.WebView2.Core.dll'}",
        f"/r:{webview / 'Microsoft.Web.WebView2.WinForms.dll'}",
        f"/win32icon:{icon}",
        f"/win32manifest:{ROOT / 'packaging' / 'app.manifest'}",
    ]
    targets = [
        (STAGE / "拾页.exe", []),
    ]
    for output, defines in targets:
        cmd = base_cmd + defines + [f"/out:{output}", str(bom_source)]
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode != 0:
            raise RuntimeError(
                "launcher compile failed:\n"
                + result.stdout.decode("utf-8", "replace")
                + result.stderr.decode("utf-8", "replace")
            )
        print(f"built {output.name}")


def write_readme() -> None:
    text = r"""拾页 · 免安装便携版 v2.5.0
==========================

一、怎么开始
-----------
1. 把整个「拾页-便携版」文件夹解压到任意位置（桌面、D 盘都行）。
2. 双击「拾页.exe」。
3. 浏览器会自动打开书架。之后把文章网址粘进去，或导入本地书即可。

不需要安装 Python，不需要管理员权限，也不会写注册表。
请不要只把「拾页.exe」单独复制出去：它需要旁边的 app\ 和 python\ 文件夹。

二、手机 / 远程阅读
-------------------
1. 打开任意一本书，点底部或顶部的「Aa 设置」。
2. 找到「手机 / 远程阅读」，打开「允许手机访问这台电脑的书架」开关。
3. 复制下面带 ?t= 的链接，用手机浏览器打开；
   手机和电脑在同一 Wi-Fi，或者都登录同一个 Tailscale 网络。
4. 链接里的令牌相当于密码，不要发给别人；关闭开关后手机立即无法访问。

三、书和笔记放在哪
-----------------
全部在程序旁边的 data\ 文件夹：
  data\books\        书、图片、摘录
  data\stats.json    阅读时长
  data\lan_mode.txt  手机访问开关状态
  data\reader.log    运行日志
备份就复制整个 data\；卸载就删掉整个「拾页-便携版」文件夹。

四、退出
-------
书架右下角「退出阅读器」。直接关浏览器标签不会结束后台服务。

五、常见问题
-----------
* 双击后没有浏览器：
  看 data\reader.log；如果端口被占用，程序会自动换端口，但浏览器仍应自动打开。
* 手机打不开：
  确认「Aa 设置 → 手机 / 远程阅读」的开关是打开的；在外面还要确认手机 Tailscale 已连接。
* Windows 提示「已保护你的电脑」：
  这是未签名程序的 SmartScreen 提示，可以点「更多信息 → 仍要运行」。
* 想抓需要登录/脚本渲染的网页：
  抓取失败时选择「粘贴正文」，把正文复制进去保存。
* 书里图片不显示：
  网页图片会先下载到本地，失败会走本地代理；代理也失败时需要联网。

拾页只把内容保存在本机，不上传任何服务器。
"""
    (STAGE / "使用说明.txt").write_text(text, encoding="utf-8-sig")


def build() -> None:
    CACHE.mkdir(parents=True, exist_ok=True)
    py_zip = CACHE / PY_ZIP
    download(PY_URL, py_zip)

    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)

    app_dir = STAGE / "app"
    app_dir.mkdir()
    for name in APP_FILES:
        shutil.copy2(ROOT / name, app_dir / name)
    shutil.copytree(ROOT / "static", app_dir / "static")
    if (ROOT / "vendor").is_dir():
        shutil.copytree(ROOT / "vendor", app_dir / "vendor")
    shutil.copy2(ROOT / "README.md", STAGE / "README-详细说明.md")
    shutil.copytree(ROOT / "packaging" / "webview2", STAGE / "webview2")
    shutil.copy2(ROOT / "packaging" / "shiye.ico", STAGE / "shiye.ico")

    extract_python(py_zip, STAGE / "python")
    compile_launchers()
    write_readme()

    data_dir = STAGE / "data"
    data_dir.mkdir()
    (data_dir / "把书放进来.txt").write_text(
        "书架数据会自动保存在这个文件夹里，不需要手动放东西。\n",
        encoding="utf-8-sig",
    )

    archive = DIST / "拾页-便携版.zip"
    if archive.exists():
        archive.unlink()
    shutil.make_archive(str(DIST / "拾页-便携版"), "zip", root_dir=str(DIST), base_dir=STAGE.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (DIST / "拾页-便携版.sha256.txt").write_text(
        f"{digest}  拾页-便携版.zip\n", encoding="utf-8"
    )
    print()
    print(f"portable ready: {archive}  ({archive.stat().st_size / 1048576:.1f} MB)")
    print(f"sha256: {digest}")


if __name__ == "__main__":
    try:
        build()
    except Exception as exc:
        print("BUILD FAILED:", exc, file=sys.stderr)
        raise SystemExit(1)

