"""Read-later inbox and RSS / Atom subscriptions.

Storage: data/inbox.json
    {"items": [...], "feeds": [...]}

The inbox only stores links. Importing a link still goes through the normal
article importer, so the reader keeps its own copy of text and images.
"""

from __future__ import annotations

import html
import re
import secrets
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import store

INBOX_FILE = Path(store.DATA_DIR) / "inbox.json"
_lock = store._lock
MAX_ITEMS = 1000
MAX_FEEDS = 100
MAX_BYTES = 2 * 1024 * 1024
USER_AGENT = "ShiyeReader/2.5 (+local read-later)"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S%z")


def _load() -> dict:
    data = store.read_json(INBOX_FILE, {})
    if not isinstance(data, dict):
        data = {}
    items = data.get("items")
    feeds = data.get("feeds")
    return {
        "items": [item for item in items if isinstance(item, dict)] if isinstance(items, list) else [],
        "feeds": [feed for feed in feeds if isinstance(feed, dict)] if isinstance(feeds, list) else [],
    }


def _save(data: dict) -> None:
    store.write_json(INBOX_FILE, data)


def _clean_url(raw: str) -> str:
    url = str(raw or "").strip()
    if len(url) > 2000:
        raise ValueError("网址太长")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("请填写 http(s) 开头的网址")
    return url


def _host(url: str) -> str:
    try:
        host = urllib.parse.urlparse(url).netloc
    except ValueError:
        host = ""
    return host[4:] if host.startswith("www.") else host


def list_data() -> dict:
    with _lock:
        data = _load()
    items = sorted(data["items"], key=lambda item: item.get("addedAt") or "", reverse=True)
    feeds = sorted(data["feeds"], key=lambda feed: feed.get("addedAt") or "", reverse=True)
    return {"items": items, "feeds": feeds}


def add_item(url: str, title: str = "", note: str = "", source: str = "manual") -> dict:
    url = _clean_url(url)
    with _lock:
        data = _load()
        for item in data["items"]:
            if item.get("url") == url:
                return {**item, "duplicate": True}
        if len(data["items"]) >= MAX_ITEMS:
            raise ValueError("稍后读已经满了，请先清理一些")
        item = {
            "id": secrets.token_hex(6),
            "url": url,
            "title": str(title or "").strip()[:200],
            "note": str(note or "").strip()[:500],
            "source": str(source or "manual")[:20],
            "addedAt": _now(),
        }
        data["items"].insert(0, item)
        _save(data)
    return {**item, "duplicate": False}


def get_item(item_id: str) -> dict | None:
    with _lock:
        for item in _load()["items"]:
            if item.get("id") == item_id:
                return item
    return None


def remove_item(item_id: str) -> bool:
    with _lock:
        data = _load()
        kept = [item for item in data["items"] if item.get("id") != item_id]
        if len(kept) == len(data["items"]):
            return False
        data["items"] = kept
        _save(data)
    return True


def add_feed(url: str, title: str = "") -> dict:
    url = _clean_url(url)
    with _lock:
        data = _load()
        for feed in data["feeds"]:
            if feed.get("url") == url:
                return {**feed, "duplicate": True}
        if len(data["feeds"]) >= MAX_FEEDS:
            raise ValueError("订阅太多了，请先退订一些")
        feed = {
            "id": secrets.token_hex(6),
            "url": url,
            "title": str(title or "").strip()[:200] or _host(url),
            "addedAt": _now(),
            "lastFetched": "",
            "lastError": "",
        }
        data["feeds"].insert(0, feed)
        _save(data)
    return {**feed, "duplicate": False}


def get_feed(feed_id: str) -> dict | None:
    with _lock:
        for feed in _load()["feeds"]:
            if feed.get("id") == feed_id:
                return feed
    return None


def remove_feed(feed_id: str) -> bool:
    with _lock:
        data = _load()
        kept = [feed for feed in data["feeds"] if feed.get("id") != feed_id]
        if len(kept) == len(data["feeds"]):
            return False
        data["feeds"] = kept
        _save(data)
    return True


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _children(element, names: set[str]):
    for child in list(element):
        if _local(child.tag) in names:
            yield child


def _child_text(element, names: set[str]) -> str:
    for child in _children(element, names):
        text = "".join(child.itertext()).strip()
        if text:
            return text
    return ""


def _child_link(element, base: str) -> str:
    fallback = ""
    for child in _children(element, {"link"}):
        href = (child.get("href") or "").strip()
        rel = (child.get("rel") or "alternate").lower()
        if href:
            if rel in ("alternate", ""):
                return urllib.parse.urljoin(base, href)
            fallback = fallback or href
        text = "".join(child.itertext()).strip()
        if text:
            fallback = fallback or text
    if fallback:
        return urllib.parse.urljoin(base, fallback)
    for child in _children(element, {"guid", "id"}):
        text = "".join(child.itertext()).strip()
        if text.startswith(("http://", "https://")):
            return text
    return ""


def _plain(text: str, limit: int = 220) -> str:
    value = re.sub(r"<[^>]+>", " ", text or "")
    value = html.unescape(re.sub(r"\s+", " ", value)).strip()
    return value[:limit]


def fetch_feed(url: str) -> dict:
    """Fetch and parse one RSS 2.0 / Atom / RSS 1.0 feed."""
    url = _clean_url(url)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml, */*",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as response:
            data = response.read(MAX_BYTES + 1)
    except Exception as exc:  # network errors are reported to the caller
        raise ValueError(f"订阅抓取失败：{exc}") from exc
    if len(data) > MAX_BYTES:
        raise ValueError("订阅内容太大")
    text = data.decode("utf-8", errors="replace")
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError("这个地址不是有效的 RSS / Atom") from exc

    channel = next(iter(_children(root, {"channel"})), root)
    feed_title = _child_text(channel, {"title"}) or _host(url)
    entries = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        title = _child_text(node, {"title"}) or "无标题"
        link = _child_link(node, url)
        if not link or urllib.parse.urlparse(link).scheme not in ("http", "https"):
            continue
        published = _child_text(node, {"pubdate", "published", "updated", "date"})
        summary = _plain(_child_text(node, {"description", "summary", "content"}))
        entries.append(
            {
                "title": _plain(title, 200) or "无标题",
                "url": link,
                "published": published,
                "summary": summary,
            }
        )
        if len(entries) >= 60:
            break
    if not entries:
        raise ValueError("订阅里没有找到文章")
    return {"title": _plain(feed_title, 200), "url": url, "entries": entries}


def refresh_feed(feed_id: str) -> dict:
    feed = get_feed(feed_id)
    if not feed:
        raise LookupError("订阅不存在")
    try:
        result = fetch_feed(feed.get("url") or "")
    except ValueError as exc:
        with _lock:
            data = _load()
            for item in data["feeds"]:
                if item.get("id") == feed_id:
                    item["lastError"] = str(exc)[:300]
                    item["lastFetched"] = _now()
            _save(data)
        raise
    with _lock:
        data = _load()
        for item in data["feeds"]:
            if item.get("id") == feed_id:
                item["title"] = result["title"] or item.get("title") or ""
                item["lastError"] = ""
                item["lastFetched"] = _now()
        _save(data)
    return result
