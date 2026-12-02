"""RTF import: a tolerant plain-text extractor built on the RTF token syntax."""

from __future__ import annotations

import re

import bookbuild
import text_import

SKIP_DESTINATIONS = {
    "fonttbl", "colortbl", "stylesheet", "info", "pict", "object", "objdata",
    "header", "headerl", "headerr", "headerf", "footer", "footerl", "footerr",
    "footerf", "footnote", "field", "fldinst", "listtable", "listoverridetable",
    "listtext", "generator", "themedata", "datastore", "latentstyles",
    "rsidtbl", "xmlnstbl", "filetbl", "revtbl", "bkmkstart", "bkmkend",
    "pnseclvl", "wgrffmtfilter", "mmathPr", "shppict", "nonshppict",
    "template", "private", "colorschememapping",
}
CONTROL_RE = re.compile(r"([a-zA-Z]+)(-?\d+)? ?")
CODEPAGES = {
    "936": "gb18030",
    "54936": "gb18030",
    "950": "big5",
    "1252": "cp1252",
    "437": "cp437",
    "850": "cp850",
    "65001": "utf-8",
}


def _codepage(value: str) -> str:
    return CODEPAGES.get((value or "").strip(), "cp1252")


def to_text(data: bytes) -> str:
    source = data.decode("latin-1")
    out: list[str] = []
    stack: list[tuple[bool, str, int]] = []
    skip = False
    uc = 1
    pending_skip = 0
    ansicpg = "cp1252"
    byte_buffer = bytearray()

    def flush_bytes() -> None:
        nonlocal byte_buffer
        if byte_buffer:
            out.append(bytes(byte_buffer).decode(_codepage(ansicpg), "replace"))
            byte_buffer = bytearray()

    i = 0
    length = len(source)
    while i < length:
        ch = source[i]
        if ch == "{":
            stack.append((skip, ansicpg, uc))
            i += 1
            continue
        if ch == "}":
            flush_bytes()
            if stack:
                skip, ansicpg, uc = stack.pop()
            i += 1
            continue
        if ch == "\\":
            if i + 1 >= length:
                break
            nxt = source[i + 1]
            if nxt in "\\{}":
                if not skip:
                    flush_bytes()
                    out.append(nxt)
                i += 2
                continue
            if nxt == "'":
                raw = source[i + 2:i + 4]
                try:
                    value = int(raw, 16)
                except ValueError:
                    i += 2
                    continue
                if not skip:
                    if pending_skip:
                        pending_skip -= 1
                    else:
                        byte_buffer.append(value)
                i += 4
                continue
            if nxt == "*":
                skip = True
                i += 2
                continue
            if nxt in "\r\n":
                i += 2
                continue
            match = CONTROL_RE.match(source, i + 1)
            if not match:
                i += 1
                continue
            word = match.group(1)
            param = match.group(2)
            i = match.end()
            flush_bytes()
            if word in SKIP_DESTINATIONS:
                skip = True
                continue
            if skip:
                continue
            if word in ("par", "line", "sect", "page"):
                out.append("\n")
            elif word == "tab":
                out.append("\t")
            elif word == "uc":
                try:
                    uc = max(0, int(param or "1"))
                except ValueError:
                    uc = 1
            elif word == "u":
                try:
                    code = int(param or "0")
                except ValueError:
                    code = 0
                if code < 0:
                    code += 65536
                if 0 <= code <= 0x10FFFF:
                    out.append(chr(code))
                pending_skip = uc
            elif word == "ansicpg":
                ansicpg = param or "1252"
            elif word in ("emdash", "endash"):
                out.append("—" if word == "emdash" else "–")
            elif word == "bullet":
                out.append("•")
            elif word in ("lquote", "rquote"):
                out.append("‘" if word == "lquote" else "’")
            continue
        if ch in "\r\n":
            i += 1
            continue
        flush_bytes()
        if not skip:
            if pending_skip:
                pending_skip -= 1
            else:
                out.append(ch)
        i += 1

    flush_bytes()
    text = "".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def parse(data: bytes) -> tuple[list[tuple[str, str]], dict[str, str]]:
    text = to_text(data)
    if not text.strip():
        raise bookbuild.ImportFailed("这个 RTF 里没有可读的文字")
    return text_import.split_sections(text), {"title": "", "author": ""}
