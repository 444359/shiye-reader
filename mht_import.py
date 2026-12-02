"""MHT / MHTML import: unpack the single-file web archive and reuse HTML import."""

from __future__ import annotations

import email
import email.policy
import html
import posixpath
import re

import assets_local
import bookbuild
import html_import
import net


def _safe_name(value: str, fallback: str) -> str:
    value = (value or "").strip().split("?")[0].split("#")[0]
    value = posixpath.basename(value.replace("\\", "/"))
    value = re.sub(r"[^\w.\-\u4e00-\u9fff]+", "_", value).strip("._")
    return value or fallback


def import_mht(data: bytes, filename: str = "") -> dict:
    try:
        message = email.message_from_bytes(data, policy=email.policy.default)
    except Exception as exc:
        raise bookbuild.ImportFailed("这个 MHT 文件无法解析") from exc

    html_part = None
    files: list[tuple[str, bytes]] = []
    cid_map: dict[str, str] = {}
    location_map: dict[str, str] = {}

    for part in message.walk():
        ctype = (part.get_content_type() or "").lower()
        payload = part.get_payload(decode=True)
        if not payload:
            continue
        if ctype in ("text/html", "application/xhtml+xml") and html_part is None:
            html_part = part
            continue
        if not ctype.startswith("image/"):
            continue
        ext = assets_local.detect_ext(payload, ctype) or "png"
        name = _safe_name(part.get("Content-Location", ""), f"mht-image-{len(files) + 1}.{ext}")
        if not posixpath.splitext(name)[1]:
            name += "." + ext
        while any(existing == name for existing, _ in files):
            name = f"mht-image-{len(files) + 1}.{ext}"
        files.append((name, payload))
        content_id = (part.get("Content-ID") or "").strip().strip("<>")
        if content_id:
            cid_map[content_id] = name
        location = (part.get("Content-Location") or "").strip()
        if location:
            location_map[location] = name

    if html_part is None:
        raise bookbuild.ImportFailed("这个 MHT 里没有找到网页正文")

    raw_html = html_part.get_payload(decode=True) or b""
    text = net.decode_html(raw_html)

    for content_id, name in cid_map.items():
        text = re.sub(r"cid:" + re.escape(content_id), name, text, flags=re.I)
    for location, name in location_map.items():
        if location and location != name:
            text = text.replace(location, name)

    entries: list[tuple[str, bytes]] = [("index.html", text.encode("utf-8"))]
    entries.extend(files)
    title = posixpath.splitext(posixpath.basename(filename or ""))[0]
    match = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    page_title = ""
    if match:
        page_title = " ".join(html.unescape(match.group(1)).split())
    return html_import.import_folder(
        entries,
        fallback_title=title,
        hint="MHT",
        book_title=page_title or title,
    )
