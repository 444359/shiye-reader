"""HTTP API smoke test (stdlib only).

Run while the reader server is up: python tests/api_test.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8765"
HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"
failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(("PASS " if condition else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    if not condition:
        failures.append(name)


def request(path: str, method: str = "GET", payload=None, headers=None):
    data = None
    hdrs = dict(headers or {})
    if payload is not None:
        if isinstance(payload, (dict, list)):
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        else:
            data = payload
    req = urllib.request.Request(BASE + path, data=data, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.status, dict(resp.headers), resp.read()


def get_json(path: str):
    status, _, body = request(path)
    return status, json.loads(body.decode("utf-8"))


def multipart_upload(files: list[tuple[str, bytes]], paths: list[str]):
    boundary = "----shiye-test-boundary-42"
    chunks: list[bytes] = []
    chunks.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="paths"\r\n\r\n'
            + json.dumps(paths, ensure_ascii=False)
            + "\r\n"
        ).encode("utf-8")
    )
    for name, data in files:
        chunks.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="files"; '
                f'filename="{name}"\r\nContent-Type: application/octet-stream\r\n\r\n'
            ).encode("utf-8")
        )
        chunks.append(data)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(chunks)
    return body, {"Content-Type": f"multipart/form-data; boundary={boundary}"}


def main() -> None:
    status, data = get_json("/api/health")
    check("health", status == 200 and data.get("ok"))

    status, headers, body = request("/")
    text = body.decode("utf-8")
    check("index served", status == 200 and "拾页" in text and "app.js" in text)
    check("CSP header", "default-src 'self'" in headers.get("Content-Security-Policy", ""))

    _, library = get_json("/api/library")
    books = library.get("books", [])
    check("library loaded", len(books) >= 3, f"{len(books)} books")

    web = next((b for b in books if b.get("source", {}).get("type") == "web"), None)
    epub = next((b for b in books if b.get("source", {}).get("type") == "epub"), None)
    check("web book present", web is not None)
    check("epub book present", epub is not None)

    if web:
        status, book = get_json(f"/api/book/{web['id']}")
        check("book meta", status == 200 and len(book["chapters"]) == 1)
        status, chapter = get_json(f"/api/book/{web['id']}/chapter/0")
        check("chapter html", status == 200 and "/assets/" in chapter["html"])
        status, search = get_json(
            f"/api/book/{web['id']}/search?q=" + urllib.parse.quote("旧书店")
        )
        check("search endpoint", status == 200 and search["total"] > 0, str(search["total"]))
        status, _, body = request(
            f"/api/book/{web['id']}/progress",
            method="PUT",
            payload={"chapter": 0, "ratio": 0.66},
        )
        updated = json.loads(body.decode("utf-8"))
        check("progress updated", updated.get("ok") and
              abs(updated["progress"]["ratio"] - 0.66) < 1e-6)
        status, _, body = request(
            f"/api/book/{web['id']}/category",
            method="PUT",
            payload={"category": "接口测试分类"},
        )
        categorized = json.loads(body.decode("utf-8"))
        check("category updated", status == 200 and categorized.get("category") == "接口测试分类",
              str(categorized)[:80])
        status, library_after = get_json("/api/library")
        book_summary = next((b for b in library_after.get("books", []) if b["id"] == web["id"]), {})
        check("category in library", book_summary.get("category") == "接口测试分类")
        status, _, body = request(
            f"/api/book/{web['id']}/category",
            method="PUT",
            payload={"category": ""},
        )
        check("category cleared", status == 200 and json.loads(body).get("category") == "")

    if epub:
        status, book = get_json(f"/api/book/{epub['id']}")
        check("epub toc", [c["title"] for c in book["chapters"]] ==
              ["第一章 山雨", "第二章 灯下"])
        check("epub cover exposed", bool(book.get("cover")))
        status, _, _ = request(book["cover"])
        check("cover downloadable", status == 200)
        check("epub link map exposed", bool(book.get("linkMap")), str(book.get("linkMap")))

    status, diag = get_json("/api/diagnostics")
    check("diagnostics", status == 200 and diag.get("version") == "2.0")
    check("diagnostics log", isinstance(diag.get("log"), list))
    status, lan = get_json("/api/lan")
    check("lan info", status == 200 and "enabled" in lan)
    status, stats_data = get_json("/api/stats")
    check("stats endpoint", status == 200 and "todaySeconds" in stats_data)
    if web:
        status, _, body = request(
            "/api/stats/heartbeat",
            method="POST",
            payload={"bookId": web["id"], "seconds": 5},
        )
        check("stats heartbeat", status == 200 and json.loads(body).get("ok"))

        status, _, body = request(
            f"/api/book/{web['id']}/annotations",
            method="POST",
            payload={"chapter": 0, "block": 1, "start": 0, "end": 4,
                     "text": "清晨六点", "note": "接口测试", "color": "green"},
        )
        annotation = json.loads(body).get("annotation") or {}
        check("annotation create", status == 200 and annotation.get("id"), str(annotation)[:80])
        status, listing = get_json(f"/api/book/{web['id']}/annotations")
        check("annotation list", any(a.get("id") == annotation.get("id")
                                     for a in listing.get("annotations", [])))
        status, all_notes = get_json("/api/annotations")
        check("annotation cross-book", any(a.get("bookId") == web["id"]
                                           for a in all_notes.get("annotations", [])))
        if annotation.get("id"):
            status, _, body = request(
                f"/api/book/{web['id']}/annotations/{annotation['id']}",
                method="DELETE",
            )
            check("annotation delete", status == 200 and json.loads(body).get("ok"))

    # TXT upload
    txt_path = FIX / "sample.txt"
    body, headers = multipart_upload(
        [("sample.txt", txt_path.read_bytes())], ["sample.txt"]
    )
    status, _, response = request("/api/import/upload", method="POST", payload=body, headers=headers)
    txt_book = json.loads(response.decode("utf-8"))
    check("api upload txt", status == 200 and txt_book.get("chapterCount") == 3,
          str(txt_book)[:100])

    # Direct pasted-text import + duplicate detection
    marker = f"粘贴接口测试 {time.time():.0f}"
    pasted = marker + "\n\n这是通过接口保存的正文，用来验证粘贴兜底和重复检测。\n\n第二段内容。"
    status, _, body = request(
        "/api/import/text",
        method="POST",
        payload={"title": marker, "text": pasted},
    )
    pasted_book = json.loads(body.decode("utf-8"))
    check("api import text", status == 200 and pasted_book.get("title") == marker,
          str(pasted_book)[:100])
    status, _, body = request(
        "/api/import/text",
        method="POST",
        payload={"title": marker, "text": pasted},
    )
    duplicate_text = json.loads(body.decode("utf-8"))
    check("api text dedupe", status == 200 and duplicate_text.get("duplicate") is True)

    # Image proxy + disk cache
    proxy_url = (
        "/api/img?u=" + urllib.parse.quote("http://127.0.0.1:8899/images/fig1.png", safe="")
        + "&r=" + urllib.parse.quote("http://127.0.0.1:8899/index.html", safe="")
    )
    status, headers, data = request(proxy_url)
    check("image proxy", status == 200 and headers.get("Content-Type", "").startswith("image/"),
          headers.get("Content-Type", ""))
    status, headers, data = request(proxy_url)
    check("image proxy cached", status == 200 and len(data) > 100)

    # URL import through the server
    status, _, body = request(
        "/api/import/url",
        method="POST",
        payload={"url": "http://127.0.0.1:8899/index.html"},
    )
    imported = json.loads(body.decode("utf-8"))
    check("api import url", status == 200 and imported.get("title") == "晨雾里的旧书店",
          str(imported)[:120])
    status, _, body = request(
        "/api/import/url",
        method="POST",
        payload={"url": "http://127.0.0.1:8899/index.html"},
    )
    again = json.loads(body.decode("utf-8"))
    check("api url dedupe", status == 200 and again.get("duplicate") is True,
          str(again)[:100])

    # ZIP upload through the server
    zip_path = FIX / "山中来信.zip"
    body, headers = multipart_upload(
        [("山中来信.zip", zip_path.read_bytes())],
        ["山中来信.zip"],
    )
    status, _, response = request("/api/import/upload", method="POST", payload=body, headers=headers)
    uploaded = json.loads(response.decode("utf-8"))
    check("api upload zip", status == 200 and uploaded.get("chapterCount") == 2,
          str(uploaded)[:120])

    # Folder upload with explicit paths (simulates webkitdirectory)
    files = []
    paths = []
    root = FIX / "folder" / "山中来信"
    for path in sorted(root.rglob("*")):
        if path.is_file():
            files.append((path.name, path.read_bytes()))
            paths.append(path.relative_to(root.parent).as_posix())
    body, headers = multipart_upload(files, paths)
    status, _, response = request("/api/import/upload", method="POST", payload=body, headers=headers)
    folder_book = json.loads(response.decode("utf-8"))
    check("api upload folder", status == 200 and folder_book.get("chapterCount") == 2,
          str(folder_book)[:120])

    # Invalid URL should fail cleanly, not crash the server
    status = None
    try:
        request("/api/import/url", method="POST", payload={"url": "not a url"})
    except urllib.error.HTTPError as exc:
        status = exc.code
    check("bad url rejected", status == 422, str(status))

    print()
    if failures:
        print("FAILED:", ", ".join(failures))
        raise SystemExit(1)
    print("ALL API CHECKS PASSED")


if __name__ == "__main__":
    main()
