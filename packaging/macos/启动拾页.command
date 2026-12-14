#!/bin/bash
# Shiye macOS launcher.
# Keep this file ASCII-only: it avoids UTF-8/GBK conversion damage.
set -e
cd "$(dirname "$0")"

export PYTHONUTF8=1
export SHIYE_DATA_DIR="$PWD/data"
PY=""

is_py310() {
    "$1" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}

try_candidate() {
    local candidate="$1"
    local path=""
    [ -n "$candidate" ] || return 1
    if [ "${candidate#/}" != "$candidate" ]; then
        [ -x "$candidate" ] || return 1
        path="$candidate"
    else
        path="$(command -v "$candidate" 2>/dev/null || true)"
        [ -n "$path" ] || return 1
    fi
    is_py310 "$path" || return 1
    PY="$path"
    return 0
}

# 1) Versioned commands in PATH (terminal launch).
for candidate in python3.14 python3.13 python3.12 python3.11 python3.10; do
    if try_candidate "$candidate"; then
        break
    fi
done

# 2) Absolute Homebrew paths. Finder double-click often has no Homebrew in PATH.
if [ -z "$PY" ]; then
    for ver in 3.14 3.13 3.12 3.11 3.10; do
        for prefix in /opt/homebrew /usr/local; do
            for candidate in \
                "$prefix/bin/python$ver" \
                "$prefix/opt/python@$ver/bin/python$ver" \
                "$prefix/opt/python@$ver/libexec/bin/python3"; do
                if try_candidate "$candidate"; then
                    break
                fi
            done
            if [ -n "$PY" ]; then
                break
            fi
        done
        if [ -n "$PY" ]; then
            break
        fi
    done
fi

# 3) Ask Homebrew for its prefix (Intel and Apple Silicon layouts).
if [ -z "$PY" ]; then
    for brew in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        if [ ! -x "$brew" ]; then
            continue
        fi
        for ver in 3.14 3.13 3.12 3.11 3.10; do
            prefix="$("$brew" --prefix "python@$ver" 2>/dev/null || true)"
            if [ -n "$prefix" ]; then
                for candidate in \
                    "$prefix/bin/python$ver" \
                    "$prefix/libexec/bin/python3"; do
                    if try_candidate "$candidate"; then
                        break
                    fi
                done
            fi
            if [ -n "$PY" ]; then
                break
            fi
        done
        if [ -n "$PY" ]; then
            break
        fi
    done
fi

# 4) python.org Framework installs.
if [ -z "$PY" ]; then
    for ver in 3.14 3.13 3.12 3.11 3.10; do
        for candidate in \
            "/Library/Frameworks/Python.framework/Versions/$ver/bin/python3" \
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"; do
            if try_candidate "$candidate"; then
                break
            fi
        done
        if [ -n "$PY" ]; then
            break
        fi
    done
fi

# 5) Last resort: system python3 (3.9 is rejected by is_py310).
if [ -z "$PY" ]; then
    try_candidate python3 || true
fi

if [ -z "$PY" ]; then
    choice=$(osascript -e 'button returned of (display dialog "Shiye needs Python 3.10 or newer. Install Python 3.12 from python.org, or run: brew install python@3.12" buttons {"Cancel", "Open download page"} default button "Open download page" with title "Shiye")' 2>/dev/null || true)
    if [ "$choice" = "Open download page" ]; then
        open "https://www.python.org/downloads/macos/"
    fi
    exit 1
fi

mkdir -p "$PWD/data"
printf '%s python=%s version=%s\n' \
    "$(date '+%Y-%m-%d %H:%M:%S')" \
    "$PY" \
    "$("$PY" --version 2>&1)" >> "$PWD/data/launcher-mac.log"

exec "$PY" "$PWD/app/server.py" --open
