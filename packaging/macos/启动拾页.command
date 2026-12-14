#!/bin/bash
# 鎷鹃〉 macOS 鍚姩鑴氭湰
# 浼樺厛鎵剧増鏈寲鐨?Python锛岄伩鍏嶅湪 Finder 鍙屽嚮鏃惰鐢ㄧ郴缁熻嚜甯︾殑 3.9銆?set -e
cd "$(dirname "$0")"

export PYTHONUTF8=1
export SHIYE_DATA_DIR="$PWD/data"
PY=""

try_candidate() {
    local candidate="$1"
    local path=""
    [ -n "$candidate" ] || return 1
    case "$candidate" in
        /*)
            [ -x "$candidate" ] || return 1
            path="$candidate"
            ;;
        *)
            path="$(command -v "$candidate" 2>/dev/null || true)"
            [ -n "$path" ] || return 1
            ;;
    esac
    "$path" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1 || return 1
    PY="$path"
    return 0
}

# 1) PATH 閲岀殑鐗堟湰鍖栧懡浠わ紙缁堢鍚姩鏃朵細鍛戒腑 Homebrew / python.org锛?for candidate in python3.14 python3.13 python3.12 python3.11 python3.10; do
    if try_candidate "$candidate"; then break; fi
done

# 2) Homebrew 鐨勭粷瀵硅矾寰勩€侳inder 鍙屽嚮鏃?PATH 閫氬父娌℃湁 /opt/homebrew/bin锛?#    鎵€浠ヤ笉鑳藉彧渚濊禆瑁?python3锛沺ython@3.12 鐨勬湭鐗堟湰鍖?python3 鍦?libexec/bin銆?if [ -z "$PY" ]; then
    for ver in 3.14 3.13 3.12 3.11 3.10; do
        for prefix in /opt/homebrew /usr/local; do
            for candidate in \
                "$prefix/bin/python$ver" \
                "$prefix/opt/python@$ver/bin/python$ver" \
                "$prefix/opt/python@$ver/libexec/bin/python3"; do
                if try_candidate "$candidate"; then break; fi
            done
            [ -n "$PY" ] && break
        done
        [ -n "$PY" ] && break
    done
fi

# 3) 鍔ㄦ€侀棶 Homebrew锛堣矾寰勯殢 Intel / Apple Silicon 鍙樺寲锛?if [ -z "$PY" ]; then
    for brew in /opt/homebrew/bin/brew /usr/local/bin/brew; do
        [ -x "$brew" ] || continue
        for ver in 3.14 3.13 3.12 3.11 3.10; do
            prefix="$("$brew" --prefix "python@$ver" 2>/dev/null || true)"
            if [ -n "$prefix" ]; then
                for candidate in \
                    "$prefix/bin/python$ver" \
                    "$prefix/libexec/bin/python3"; do
                    if try_candidate "$candidate"; then break; fi
                done
            fi
            [ -n "$PY" ] && break
        done
        [ -n "$PY" ] && break
    done
fi

# 4) python.org 鐨?Framework 瀹夎
if [ -z "$PY" ]; then
    for ver in 3.14 3.13 3.12 3.11 3.10; do
        for candidate in \
            "/Library/Frameworks/Python.framework/Versions/$ver/bin/python3" \
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3"; do
            if try_candidate "$candidate"; then break; fi
        done
        [ -n "$PY" ] && break
    done
fi

# 5) 鏈€鍚庣殑鍏滃簳锛氱郴缁?python3锛堜綆浜?3.10 浼氳 try_candidate 鎷掔粷锛?if [ -z "$PY" ]; then
    try_candidate python3 || true
fi

if [ -z "$PY" ]; then
    choice=$(osascript -e 'button returned of (display dialog ("鎷鹃〉闇€瑕?Python 3.10 鎴栨洿鏂扮増鏈€? & return & return & "宸茶 Homebrew锛氳鍦ㄧ粓绔墽琛?brew install python@3.12銆? & return & "鏈锛氱偣銆屾墦寮€涓嬭浇椤点€嶅畨瑁?Python 3.12銆?) buttons {"鍙栨秷", "鎵撳紑涓嬭浇椤?} default button "鎵撳紑涓嬭浇椤? with title "鎷鹃〉")' 2>/dev/null || true)
    if [ "$choice" = "鎵撳紑涓嬭浇椤? ]; then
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

