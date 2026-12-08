"""EPUB import: OPF spine, nav/NCX table of contents, image extraction."""

from __future__ import annotations

import io
import hashlib
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

import assets_local
import bookbuild
import htmlutil
import net
import store

HTML_TYPES = {"application/xhtml+xml", "text/html", "application/xml", "text/xml"}
HTML_EXTS = {".xhtml", ".html", ".htm"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "avif"}
MAX_IMAGE_TOTAL = 120 * 1024 * 1024
MAX_IMAGES = 300


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _norm(name: str) -> str:
    name = (name or "").replace("\\", "/")
    out: list[str] = []
    for part in name.split("/"):
        if not part or part == ".":
            continue
        if part == "..":
            if out:
                out.pop()
            continue
        out.append(part)
    return "/".join(out)


def _xml_encoding(data: bytes) -> str:
    match = re.search(rb"""<\?xml[^>]+encoding\s*=\s*["']([\w\-]+)""", data[:512], re.I)
    if match:
        try:
            return match.group(1).decode("ascii")
        except UnicodeDecodeError:
            pass
    return ""


def _decode(data: bytes) -> str:
    enc = _xml_encoding(data)
    candidates = [enc, "utf-8", "gb18030", "utf-16"]
    seen = set()
    for candidate in candidates:
        if not candidate or candidate.lower() in seen:
            continue
        seen.add(candidate.lower())
        try:
            return data.decode(candidate)
        except (UnicodeDecodeError, LookupError):
            continue
    return net.decode_html(data)


def _find_toc(zf: zipfile.ZipFile, manifest: dict, opf_dir: str) -> dict[str, str]:
    """Map normalized zip path -> nav title."""
    toc: dict[str, str] = {}
    nav_item = next(
        (item for item in manifest.values() if "nav" in (item.get("properties") or "").split()),
        None,
    )
    if nav_item:
        try:
            data = zf.read(nav_item["path"])
            root = htmlutil.parse_html(_decode(data))
            navs = [el for el in htmlutil.iter_elements(root) if el.tag == "nav"]
            chosen = None
            for nav in navs:
                if "toc" in (nav.attrs.get("epub:type") or "").lower():
                    chosen = nav
                    break
            chosen = chosen or (navs[0] if navs else None)
            if chosen is not None:
                base = posixpath.dirname(nav_item["path"])
                for el in htmlutil.iter_elements(chosen):
                    if el.tag != "a":
                        continue
                    href = unquote((el.attrs.get("href") or "").split("#")[0])
                    if not href or re.match(r"^[a-zA-Z][\w+.-]*:", href):
                        continue
                    path = _norm(posixpath.join(base, href))
                    title = htmlutil._norm_text(htmlutil.text_content(el))
                    if title and path and path not in toc:
                        toc[path] = title[:200]
        except (KeyError, OSError, zipfile.BadZipFile):
            pass

    if toc:
        return toc

    ncx_item = next(
        (item for item in manifest.values() if item.get("media_type") == "application/x-dtbncx+xml"),
        None,
    )
    if not ncx_item:
        return toc
    try:
        root = ET.fromstring(zf.read(ncx_item["path"]))
    except (KeyError, OSError, ET.ParseError, zipfile.BadZipFile):
        return toc
    base = posixpath.dirname(ncx_item["path"])
    for nav_point in root.iter():
        if _local(nav_point.tag) != "navpoint":
            continue
        label = ""
        src = ""
        for child in nav_point.iter():
            if _local(child.tag) == "text" and not label:
                label = (child.text or "").strip()
            elif _local(child.tag) == "content" and not src:
                src = child.attrib.get("src", "")
        if not src:
            continue
        path = _norm(posixpath.join(base, unquote(src.split("#")[0])))
        if path and label and path not in toc:
            toc[path] = label[:200]
    return toc


def import_epub(data: bytes, filename: str = "") -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise bookbuild.ImportFailed("这个 EPUB 文件已损坏或不是标准格式") from exc

    with zf:
        names = [n for n in zf.namelist() if not n.endswith("/")]
        name_map = {n.casefold(): n for n in names}

        def zread(path: str) -> bytes | None:
            real = path if path in zf.namelist() else name_map.get(path.casefold())
            if not real:
                return None
            try:
                return zf.read(real)
            except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
                return None

        container = zread("META-INF/container.xml")
        if not container:
            raise bookbuild.ImportFailed("EPUB 缺少 container.xml，无法解析")
        try:
            container_root = ET.fromstring(container)
        except ET.ParseError as exc:
            raise bookbuild.ImportFailed("EPUB 的 container.xml 无法解析") from exc

        opf_path = ""
        for el in container_root.iter():
            if _local(el.tag) == "rootfile":
                opf_path = _norm(el.attrib.get("full-path", ""))
                if opf_path:
                    break
        if not opf_path:
            raise bookbuild.ImportFailed("EPUB 里找不到内容清单（OPF）")
        opf_data = zread(opf_path)
        if not opf_data:
            raise bookbuild.ImportFailed("EPUB 的内容清单读取失败")
        try:
            opf = ET.fromstring(opf_data)
        except ET.ParseError as exc:
            raise bookbuild.ImportFailed("EPUB 的内容清单格式有误") from exc

        opf_dir = posixpath.dirname(opf_path)
        manifest: dict[str, dict] = {}
        spine_ids: list[str] = []
        meta_title = ""
        meta_author = ""
        for el in opf.iter():
            tag = _local(el.tag)
            if tag == "item":
                item_id = el.attrib.get("id", "")
                href = unquote(el.attrib.get("href", ""))
                if not item_id or not href:
                    continue
                path = _norm(posixpath.join(opf_dir, href.split("#")[0]))
                manifest[item_id] = {
                    "path": path,
                    "media_type": (el.attrib.get("media-type") or "").lower(),
                    "properties": (el.attrib.get("properties") or "").lower(),
                }
            elif tag == "itemref":
                if (el.attrib.get("linear") or "yes").lower() != "no":
                    spine_ids.append(el.attrib.get("idref", ""))
            elif tag == "title" and not meta_title:
                meta_title = (el.text or "").strip()
            elif tag == "creator" and not meta_author:
                meta_author = (el.text or "").strip()

        toc_map = _find_toc(zf, manifest, opf_dir)

        html_paths: list[str] = []
        for item_id in spine_ids:
            item = manifest.get(item_id)
            if not item:
                continue
            ext = posixpath.splitext(item["path"])[1].lower()
            if item.get("media_type") in HTML_TYPES or ext in HTML_EXTS:
                html_paths.append(item["path"])
        html_path_set = set(html_paths)
        link_map: dict[str, str] = {}
        chapter_paths: list[str] = []

        book_id = store.new_book_id()
        asset_urls: dict[str, str] = {}
        asset_budget = [MAX_IMAGE_TOTAL]
        asset_count = [0]

        def save_zip_image(path: str) -> str | None:
            if path in asset_urls:
                return asset_urls[path]
            real = path if path in zf.namelist() else name_map.get(path.casefold())
            if not real:
                return None
            ext = posixpath.splitext(real)[1].lstrip(".").lower()
            if ext == "jpeg":
                ext = "jpg"
            if ext not in IMAGE_EXTS:
                return None
            if asset_count[0] >= MAX_IMAGES or asset_budget[0] <= 0:
                return None
            try:
                raw = zf.read(real)
            except (KeyError, OSError, RuntimeError, zipfile.BadZipFile):
                return None
            if not raw or len(raw) > asset_budget[0]:
                return None
            asset_budget[0] -= len(raw)
            asset_count[0] += 1
            detected = assets_local.detect_ext(raw, "", real) or ext
            url = assets_local.save_asset(book_id, raw, detected, "epub:" + real)
            asset_urls[path] = url
            return url

        # Cover image (best effort)
        cover_url = ""
        for item in manifest.values():
            if "cover-image" in item.get("properties", "").split():
                cover_url = save_zip_image(item["path"]) or ""
                if cover_url:
                    break
        if not cover_url:
            for item_id, item in manifest.items():
                if item.get("media_type", "").startswith("image/") and (
                    "cover" in item_id.lower() or "cover" in item["path"].lower()
                ):
                    cover_url = save_zip_image(item["path"]) or ""
                    if cover_url:
                        break

        chapters: list[dict] = []
        for order, item_id in enumerate(spine_ids):
            item = manifest.get(item_id)
            if not item:
                continue
            path = item["path"]
            ext = posixpath.splitext(path)[1].lower()
            if item.get("media_type") not in HTML_TYPES and ext not in HTML_EXTS:
                continue
            raw = zread(path)
            if not raw:
                continue
            try:
                root = htmlutil.parse_html(_decode(raw))
            except Exception:
                continue
            content = htmlutil.find_content(root)
            htmlutil.strip_noise(content)
            base_dir = posixpath.dirname(path)

            def resolve_image(src: str, _base: str, base_dir=base_dir) -> str | None:
                if src.startswith("data:"):
                    return None
                if src.startswith("//"):
                    return "https:" + src
                if re.match(r"^https?://", src, re.I):
                    return src
                raw_src = unquote(src.split("#")[0].split("?")[0])
                target = _norm(posixpath.join(base_dir, raw_src))
                return save_zip_image(target)

            def resolve_link(href: str, _base: str, base_dir=base_dir) -> str | None:
                if re.match(r"^https?:", href, re.I):
                    return href
                if href.startswith("mailto:") or href.startswith("#"):
                    return href
                raw_target, _, fragment = href.partition("#")
                raw_target = unquote(raw_target.split("?")[0])
                target = _norm(posixpath.join(base_dir, raw_target))
                if target not in html_path_set:
                    return None
                token = hashlib.sha1(target.encode("utf-8")).hexdigest()[:10]
                link_map[token] = target
                return f"#epub-{token}" + (f"::{fragment}" if fragment else "")

            result = htmlutil.sanitize(
                content,
                base_ref=path,
                image_resolver=resolve_image,
                link_resolver=resolve_link,
                heading_prefix="sec",
                allow_fragments=True,
                keep_ids=True,
            )
            chapter_html = htmlutil.serialize_children(content)
            plain = htmlutil.to_plain_text(content)
            has_image = "<img" in chapter_html.lower()
            if htmlutil.count_chars(plain) < 5 and not has_image:
                continue

            title = toc_map.get(path, "")
            if not title:
                h1 = next(
                    (
                        htmlutil._norm_text(htmlutil.text_content(el))
                        for el in htmlutil.iter_elements(content)
                        if el.tag in ("h1", "h2") and htmlutil.text_len(el) >= 1
                    ),
                    "",
                )
                title = h1 or f"第 {len(chapters) + 1} 章"
            chapters.append(
                {
                    "title": title,
                    "html": chapter_html,
                    "text": plain,
                    "headings": result.headings,
                    "image_only": not plain.strip() and has_image,
                }
            )
            chapter_paths.append(path)

    if not chapters:
        raise bookbuild.ImportFailed("这本 EPUB 里没有找到可读的章节")

    index_by_path = {path: index for index, path in enumerate(chapter_paths)}
    final_link_map = {
        token: index_by_path[path]
        for token, path in link_map.items()
        if path in index_by_path
    }

    book = bookbuild.create_book(
        title=meta_title or posixpath.splitext(posixpath.basename(filename))[0] or "未命名电子书",
        author=meta_author,
        source={"type": "epub", "label": "EPUB", "filename": filename,
                "identity": "file:" + hashlib.sha1(data).hexdigest()},
        chapters=chapters,
        book_id=book_id,
    )
    if cover_url or final_link_map:
        if cover_url:
            book["cover"] = cover_url
        if final_link_map:
            book["linkMap"] = final_link_map
        store.save_book(book)
    return book
