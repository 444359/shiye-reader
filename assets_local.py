"""Image localization: download remote images or store local ones."""

from __future__ import annotations

import hashlib
import re
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import net
import store

MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_TOTAL_BYTES = 60 * 1024 * 1024
MAX_IMAGES = 120

_EXT_BY_CTYPE = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "image/bmp": "bmp",
    "image/avif": "avif",
}


def detect_ext(data: bytes, content_type: str = "", url: str = "") -> str | None:
    head = data[:1024]
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head.startswith(b"BM"):
        return "bmp"
    if head[4:12] in (b"ftypavif", b"ftypavis"):
        return "avif"
    if b"<svg" in head.lower():
        return "svg"
    ctype = (content_type or "").split(";")[0].strip().lower()
    if ctype in _EXT_BY_CTYPE:
        return _EXT_BY_CTYPE[ctype]
    path = urlparse(url or "").path.lower()
    for ext in ("jpg", "jpeg", "png", "gif", "webp", "svg", "bmp", "avif"):
        if path.endswith("." + ext):
            return "jpg" if ext == "jpeg" else ext
    return None


def save_asset(book_id: str, data: bytes, ext: str, key: str) -> str:
    name = hashlib.sha1(key.encode("utf-8", "ignore")).hexdigest()[:12] + "." + ext
    path = store.book_dir(book_id) / "assets" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_bytes(data)
    return f"/assets/{book_id}/{name}"


def download_one(book_id: str, url: str, referer: str = "") -> str:
    """Download a single image (cover) and return its local URL, or ''."""
    if not re.match(r"^https?://", url or "", re.I):
        return ""
    try:
        final, ctype, data = net.fetch(
            url,
            referer=referer or None,
            accept="image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            timeout=20,
            max_bytes=MAX_IMAGE_BYTES,
        )
    except net.FetchError:
        return ""
    if not data or (ctype or "").lower().startswith("text/"):
        return ""
    ext = detect_ext(data, ctype, final or url)
    if not ext:
        return ""
    return save_asset(book_id, data, ext, url)


def localize_images(book_id: str, pairs: list[tuple], referer: str = "") -> int:
    """pairs: [(node, url)]. Download unique urls and rewrite node src.

    Failed downloads fall back to the local image proxy (with Referer) so
    anti-hotlinking sites still have a chance to show the image.
    """
    unique: dict[str, str] = {}
    for node, url in pairs:
        if url and url not in unique:
            unique[url] = url
    if not unique:
        return 0

    saved: dict[str, str] = {}
    budget = [MAX_TOTAL_BYTES]
    budget_lock = threading.Lock()
    count = 0

    def work(url: str) -> tuple[str, str | None]:
        nonlocal count
        with budget_lock:
            if count >= MAX_IMAGES:
                return url, None
            count += 1
        try:
            final, ctype, data = net.fetch(
                url,
                referer=referer or None,
                accept="image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
                timeout=20,
                max_bytes=MAX_IMAGE_BYTES,
            )
        except net.FetchError:
            return url, None
        if not data or (ctype or "").lower().startswith("text/"):
            return url, None
        ext = detect_ext(data, ctype, final or url)
        if not ext:
            return url, None
        with budget_lock:
            if len(data) > budget[0]:
                return url, None
            budget[0] -= len(data)
        return url, save_asset(book_id, data, ext, url)

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(work, url) for url in unique]
        for fut in as_completed(futures):
            try:
                url, local = fut.result()
            except Exception:
                continue
            if local:
                saved[url] = local

    for node, url in pairs:
        local = saved.get(url)
        if local:
            node.attrs["src"] = local
        elif url:
            query = urllib.parse.urlencode({"u": url, "r": referer or ""})
            node.attrs["src"] = "/api/img?" + query
    return len(saved)
