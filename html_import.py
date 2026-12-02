"""Import local HTML files, whole folders, or ZIPs of them."""

from __future__ import annotations

import io
import hashlib
import posixpath
import re
import zipfile
from urllib.parse import unquote, urlparse

import assets_local
import bookbuild
import htmlutil
import net
import store

HTML_EXTS = {"html", "htm", "xhtml"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "gif", "webp", "svg", "bmp", "avif"}
GENERIC_DIRS = {
    "download", "downloads", "html", "novel", "book", "new folder", "新建文件夹",
    "桌面", "desktop", "documents", "文档", "故事", "小说",
}
MAX_ZIP_TOTAL = 400 * 1024 * 1024
MAX_ZIP_FILES = 3000


def norm_path(name: str) -> str:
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


def natural_key(path: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", path)]


def _ext(name: str) -> str:
    base = posixpath.basename(name).lower()
    return posixpath.splitext(base)[1].lstrip(".")


def _stem(name: str) -> str:
    return posixpath.splitext(posixpath.basename(name))[0]


def _decode(data: bytes) -> str:
    return net.decode_html(data)


class FileSet:
    def __init__(self, files: list[tuple[str, bytes]]):
        self.files: dict[str, bytes] = {}
        for name, data in files:
            path = norm_path(name)
            if not path or path.endswith("/"):
                continue
            self.files[path] = data
        self.lower = {p.casefold(): p for p in self.files}

    def find(self, path: str) -> str | None:
        path = norm_path(path)
        if path in self.files:
            return path
        return self.lower.get(path.casefold())

    def get(self, path: str) -> bytes | None:
        real = self.find(path)
        return self.files[real] if real else None

    def html_paths(self) -> list[str]:
        return sorted(
            [p for p in self.files if _ext(p) in HTML_EXTS],
            key=natural_key,
        )


def _local_links(root: htmlutil.Node, entry: str) -> list[str]:
    links = []
    for el in htmlutil.iter_elements(root):
        if el.tag != "a":
            continue
        href = (el.attrs.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "javascript:", "data:")):
            continue
        if re.match(r"^[a-zA-Z][\w+.-]*:", href):
            continue
        if _ext(href.split("?")[0].split("#")[0]) not in HTML_EXTS:
            continue
        raw = unquote(href.split("#")[0].split("?")[0])
        links.append(norm_path(posixpath.join(posixpath.dirname(entry), raw)))
    return links


def _pick_entry(fs: FileSet) -> str:
    paths = fs.html_paths()
    if not paths:
        raise bookbuild.ImportFailed("没有找到 HTML 文件")
    for name in ("index.html", "index.htm", "index.xhtml"):
        for path in paths:
            if posixpath.basename(path).lower() == name:
                return path
    return max(paths, key=lambda p: len(fs.files[p]))


def _order_chapters(fs: FileSet, entry: str) -> list[str]:
    paths = fs.html_paths()
    if len(paths) <= 1:
        return paths
    ordered: list[str] = []
    seen: set[str] = set()

    def add(path: str) -> None:
        real = fs.find(path)
        if real and real not in seen:
            seen.add(real)
            ordered.append(real)

    add(entry)
    try:
        parsed = htmlutil.parse_html(_decode(fs.files[fs.find(entry) or entry]))
        for link in _local_links(parsed, entry):
            add(link)
    except Exception:
        pass
    for path in sorted(paths, key=natural_key):
        add(path)
    return ordered


def _chapter_from_html(
    fs: FileSet, path: str, book_id: str, *, allow_linkdump: bool = False
) -> tuple[dict, str, str] | None:
    """Return (chapter, title_hint, html_title) or None if the page is a TOC."""
    data = fs.files[path]
    text = _decode(data)
    root = htmlutil.parse_html(text)
    doc_title = htmlutil.extract_title(root)
    content = htmlutil.find_content(root)
    htmlutil.strip_noise(content)

    base_ref = path

    def resolve_image(src: str, _ref: str) -> str | None:
        if src.startswith("data:"):
            return None
        if src.startswith("//"):
            return "https:" + src
        if re.match(r"^https?://", src, re.I):
            return src
        raw = unquote(src.split("#")[0].split("?")[0])
        base_dir = posixpath.dirname(base_ref)
        candidates = [
            norm_path(posixpath.join(base_dir, raw)),
            norm_path(raw),
        ]
        top = base_ref.split("/")[0]
        if raw.startswith("/") and "/" in base_ref:
            candidates.append(norm_path(posixpath.join(top, raw.lstrip("/"))))
        for cand in candidates:
            real = fs.find(cand)
            if not real:
                continue
            ext = _ext(real)
            if ext not in IMAGE_EXTS:
                continue
            data_bytes = fs.files[real]
            detected = assets_local.detect_ext(data_bytes, "", real)
            fixed_ext = detected or ("jpg" if ext == "jpeg" else ext)
            return assets_local.save_asset(
                book_id, data_bytes, fixed_ext, "local:" + real
            )
        return None

    def resolve_link(href: str, _ref: str) -> str | None:
        if re.match(r"^https?:", href, re.I):
            return href
        if href.startswith("mailto:"):
            return href
        return None

    result = htmlutil.sanitize(
        content,
        base_ref=base_ref,
        image_resolver=resolve_image,
        link_resolver=resolve_link,
        heading_prefix="sec",
    )
    chapter_html = htmlutil.serialize_children(content)
    plain = htmlutil.to_plain_text(content)
    chars = htmlutil.count_chars(plain)
    if chars < 20 and not result.images and not htmlutil.image_count(content):
        return None

    # Link-dump pages (TOC / nav) are not chapters when other files exist.
    link_len = sum(
        len(htmlutil.text_content(el)) for el in htmlutil.iter_elements(content) if el.tag == "a"
    )
    link_ratio = link_len / max(len(plain.replace("\n", "")), 1)
    if link_ratio > 0.6 and chars < 800 and not allow_linkdump:
        return None

    h1 = next(
        (
            htmlutil._norm_text(htmlutil.text_content(el))
            for el in htmlutil.iter_elements(content)
            if el.tag == "h1" and htmlutil.text_len(el) >= 1
        ),
        "",
    )
    chapter_title = h1 or doc_title or _stem(path)
    return (
        {
            "title": chapter_title,
            "html": chapter_html,
            "text": plain,
            "headings": result.headings,
        },
        chapter_title,
        doc_title,
    )


def import_folder(
    files: list[tuple[str, bytes]],
    *,
    fallback_title: str = "",
    hint: str = "",
    book_title: str = "",
) -> dict:
    fs = FileSet(files)
    paths = fs.html_paths()
    if not paths:
        raise bookbuild.ImportFailed("没有找到 HTML 文件（.html/.htm）")

    entry = _pick_entry(fs)
    order = _order_chapters(fs, entry)
    single = len(paths) == 1
    book_id = store.new_book_id()

    chapters: list[dict] = []
    titles: list[str] = []
    entry_title = ""
    for path in order:
        try:
            built = _chapter_from_html(
                fs, path, book_id, allow_linkdump=single
            )
        except Exception:
            continue
        if not built:
            continue
        chapter, title_hint, doc_title = built
        if not entry_title and path == entry:
            entry_title = title_hint or doc_title
        chapters.append(chapter)
        titles.append(title_hint)

    if not chapters:
        try:
            built = _chapter_from_html(fs, entry, book_id, allow_linkdump=True)
        except Exception:
            built = None
        if built:
            chapters.append(built[0])
            titles.append(built[1])
    if not chapters:
        raise bookbuild.ImportFailed("没有提取到可读的正文内容")

    multi = len(chapters) > 1
    top_dir = ""
    if "/" in entry:
        top_dir = entry.split("/")[0]
    if not book_title and multi and top_dir and top_dir.casefold() not in GENERIC_DIRS:
        book_title = top_dir
    if not book_title:
        book_title = entry_title or fallback_title or (top_dir if top_dir else "") or "本地文章"
    if not book_title:
        book_title = _stem(entry)

    digest = hashlib.sha256()
    names = [name for name, _ in files]
    first_segments = {name.split("/", 1)[0] for name in names if "/" in name}
    single_root = bool(names) and all("/" in name for name in names) and len(first_segments) == 1

    def identity_name(name: str) -> str:
        return name.split("/", 1)[1] if single_root and "/" in name else name

    for name, data in sorted(files, key=lambda item: identity_name(item[0])):
        digest.update(identity_name(name).encode("utf-8", "ignore"))
        digest.update(b"\0")
        digest.update(data)
        digest.update(b"\0")

    book = bookbuild.create_book(
        title=book_title,
        author="",
        source={
            "type": "html",
            "label": hint or ("本地 HTML" if multi else "本地网页"),
            "filename": _stem(entry) + ".html",
            "identity": "file:" + digest.hexdigest(),
        },
        chapters=chapters,
        book_id=book_id,
    )
    for chapter in chapters:
        match = re.search(r'<img[^>]+src="(/assets/[^"]+)"', chapter["html"])
        if match:
            book["cover"] = match.group(1)
            store.save_book(book)
            break
    return book


def import_zip(data: bytes, filename: str = "") -> dict:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise bookbuild.ImportFailed("这个压缩包无法打开") from exc

    files: list[tuple[str, bytes]] = []
    total = 0
    count = 0
    with zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            count += 1
            if count > MAX_ZIP_FILES:
                break
            name = norm_path(info.filename)
            if not name or name.startswith("__MACOSX/"):
                continue
            if info.file_size > MAX_ZIP_TOTAL:
                continue
            total += info.file_size
            if total > MAX_ZIP_TOTAL:
                break
            try:
                files.append((name, zf.read(info)))
            except (RuntimeError, zipfile.BadZipFile):
                continue
    if not files:
        raise bookbuild.ImportFailed("压缩包里没有可读取的文件")
    stem = _stem(filename) if filename else ""
    return import_folder(files, fallback_title=stem, hint="本地压缩包")
