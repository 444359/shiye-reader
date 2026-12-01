"""Small HTTP helpers (stdlib only): gzip/deflate, size caps, readable errors."""

from __future__ import annotations

import gzip
import http.client
import re
import urllib.error
import urllib.parse
import urllib.request
import zlib

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,image/apng,*/*;q=0.8"
)

META_CHARSET_RE = re.compile(
    rb"""<meta[^>]+charset\s*=\s*["']?\s*([a-zA-Z0-9_\-]+)""", re.I
)


class FetchError(Exception):
    pass


def _decompress(data: bytes, encoding: str) -> bytes:
    encoding = (encoding or "").lower().strip()
    if encoding == "gzip":
        try:
            return gzip.decompress(data)
        except OSError:
            return data
    if encoding == "deflate":
        try:
            return zlib.decompress(data)
        except zlib.error:
            try:
                return zlib.decompress(data, -zlib.MAX_WBITS)
            except zlib.error:
                return data
    return data


def _iri_to_uri(value: str) -> str:
    """Percent-encode non-ASCII path/query/fragment and IDNA-encode the host."""
    parts = urllib.parse.urlsplit(value)
    host = parts.hostname or ""
    try:
        if any(ord(ch) > 127 for ch in host):
            host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += ":" + parts.password
        userinfo += "@"
    netloc = userinfo + host
    if parts.port:
        netloc += f":{parts.port}"
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe="=&?/%:@!$'()*+,;.-_~")
    fragment = urllib.parse.quote(parts.fragment, safe="=&?/%:@!$'()*+,;.-_~")
    return urllib.parse.urlunsplit((parts.scheme, netloc, path, query, fragment))


def fetch(
    url: str,
    *,
    referer: str | None = None,
    accept: str = DEFAULT_ACCEPT,
    timeout: float = 25.0,
    max_bytes: int = 25 * 1024 * 1024,
) -> tuple[str, str, bytes]:
    """Return (final_url, content_type, body)."""
    try:
        url = _iri_to_uri(url)
        if referer:
            referer = _iri_to_uri(referer)
    except ValueError as exc:
        raise FetchError(f"网址格式不正确：{exc}") from exc
    headers = {
        "User-Agent": UA,
        "Accept": accept,
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        "Accept-Encoding": "gzip, deflate",
        "Connection": "close",
    }
    if referer:
        headers["Referer"] = referer
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = resp.headers.get("Content-Type", "")
            encoding = resp.headers.get("Content-Encoding", "")
            data = resp.read(max_bytes + 1)
            if len(data) > max_bytes:
                raise FetchError("内容太大，已停止下载")
            data = _decompress(data, encoding)
            return resp.geturl(), ctype, data
    except FetchError:
        raise
    except urllib.error.HTTPError as exc:
        hint = ""
        if exc.code in (401, 403):
            hint = "（网站可能禁止抓取）"
        elif exc.code == 404:
            hint = "（页面不存在）"
        raise FetchError(f"网站返回 HTTP {exc.code}{hint}") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise FetchError(f"网络连接失败：{reason}") from exc
    except http.client.InvalidURL as exc:
        raise FetchError("网址格式不正确") from exc
    except http.client.HTTPException as exc:
        raise FetchError(f"网站连接异常：{exc}") from exc
    except TimeoutError as exc:
        raise FetchError("连接超时") from exc
    except ValueError as exc:
        raise FetchError(f"网址格式不正确：{exc}") from exc


def decode_html(data: bytes, content_type: str = "") -> str:
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")

    declared = ""
    match = re.search(r"charset\s*=\s*[\"']?([\w\-]+)", content_type or "", re.I)
    if match:
        declared = match.group(1).lower()
    if not declared:
        match = META_CHARSET_RE.search(data[:8192])
        if match:
            try:
                declared = match.group(1).decode("ascii").lower()
            except UnicodeDecodeError:
                declared = ""

    candidates = [declared, "utf-8", "gb18030", "big5", "utf-16"]
    seen = set()
    for enc in candidates:
        if not enc or enc in seen:
            continue
        seen.add(enc)
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace")


def normalize_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        raise FetchError("请输入文章网址")
    if any(ch.isspace() for ch in value):
        raise FetchError("网址里不能有空格，请检查后重试")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        value = "https://" + value
    if not re.match(r"^https?://", value, re.I):
        raise FetchError("只支持 http/https 网址")
    if len(value) > 4000:
        raise FetchError("网址太长")
    try:
        value = _iri_to_uri(value)
    except ValueError as exc:
        raise FetchError(f"网址格式不正确：{exc}") from exc
    parsed = urllib.parse.urlparse(value)
    if not parsed.netloc or not parsed.hostname:
        raise FetchError("网址格式不正确，请粘贴完整链接")
    return value
