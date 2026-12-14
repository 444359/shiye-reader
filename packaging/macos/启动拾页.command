#!/bin/bash
# 拾页 macOS 启动脚本
set -e
cd "$(dirname "$0")"

export PYTHONUTF8=1
export SHIYE_DATA_DIR="$PWD/data"

PY=""
for candidate in python3 /usr/local/bin/python3 /opt/homebrew/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3; do
    if command -v "$candidate" >/dev/null 2>&1; then
        if "$candidate" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1; then
            PY="$candidate"
            break
        fi
    fi
done

if [ -z "$PY" ]; then
    choice=$(osascript -e 'button returned of (display dialog "拾页需要 Python 3.10 或更新版本。请点「打开下载页」安装 Python 3.12，安装完成后再双击本文件。" buttons {"取消", "打开下载页"} default button "打开下载页" with title "拾页")' 2>/dev/null || true)
    if [ "$choice" = "打开下载页" ]; then
        open "https://www.python.org/downloads/macos/"
    fi
    exit 1
fi

mkdir -p "$PWD/data"
exec "$PY" "$PWD/app/server.py" --open
