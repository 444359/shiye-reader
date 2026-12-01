"""Generate local test fixtures (article page, HTML folder, EPUB).

Run: python tests/make_fixtures.py
Nothing outside tests/fixtures is touched.
"""

from __future__ import annotations

import binascii
import math
import struct
import zipfile
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIX = HERE / "fixtures"


def png_chunk(tag: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + tag
        + data
        + struct.pack(">I", binascii.crc32(tag + data) & 0xFFFFFFFF)
    )


def make_png(width: int, height: int, top: tuple, bottom: tuple) -> bytes:
    rows = bytearray()
    for y in range(height):
        t = y / max(1, height - 1)
        base = tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3))
        rows.append(0)
        row = bytearray()
        for x in range(width):
            edge = x < 4 or x >= width - 4 or y < 4 or y >= height - 4
            if edge:
                color = (244, 236, 221)
            else:
                v = int(16 * math.sin(x / 41.0) * math.cos(y / 57.0))
                color = tuple(max(0, min(255, base[i] + v)) for i in range(3))
            row += bytes(color)
        rows += row
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", header)
        + png_chunk(b"IDAT", zlib.compress(bytes(rows), 6))
        + png_chunk(b"IEND", b"")
    )


PARAGRAPHS = [
    "清晨六点，雾从河面漫上来，先淹没石阶，再淹没整条老街。书店的木门半开着，像一本读到一半、被人轻轻扣下的书。",
    "店主姓周，六十多岁，总在开门之前把临街的窗推开一条缝。他说书怕闷，和人一样，需要一点风。柜台上那只旧收音机常年停在同一个频率，偶尔串进几句天气预报。",
    "我是在一个雨天第一次走进这家店的。屋檐滴水，门楣上的招牌被雨洗得发亮，只看得清“旧书”两个字。屋里没有别的客人，周先生正低头给一本脱线的诗集重新穿线。",
    "他说，书和人一样，有的只陪你走一段路，有的会在某个转角等你很多年。那天我带走了一本边角磨白的散文集，扉页上有一行陌生人的字：愿你在冬天之前学会生火。",
    "后来我成了常客。有时买书，有时只是坐一会儿。周先生从不催人，也不多问。他会在你翻到某一页停住的时候，往桌上添一杯温水，然后回到柜台后面，继续修补那些散了架的故事。",
]

MORE_PARAGRAPHS = [
    "阁楼上堆着没有编号的旧杂志，纸页发黄，翻动时会落下细小的灰。窗边有一只藤箱，里面全是读者寄存在这里的信，有些没有署名，有些没有收件人。",
    "周先生说，信是书店最私密的部分。有人把没来得及说出口的话写给一位已故的人，有人写下十年后的自己。它们被留在这里，像被按下的暂停键，不急着抵达。",
    "我在藤箱最底下找到一封很薄的信，信封上只写着“留给下一位读到这里的人”。信纸里夹着一片干枯的银杏叶，字迹端正：如果你也在犹豫，就先走路，再想方向。",
    "离开书店时雨停了。屋檐下积着的水映出整条街的灯，风一吹就碎，过一会儿又慢慢合拢。我忽然明白，这家店真正收着的不是书，而是很多人不小心掉在纸页之间的时间。",
]


def article_html() -> str:
    body = "\n".join(f"      <p>{text}</p>" for text in PARAGRAPHS)
    more = "\n".join(f"      <p>{text}</p>" for text in MORE_PARAGRAPHS[1:2])
    more_after = "\n".join(f"      <p>{text}</p>" for text in MORE_PARAGRAPHS[2:])
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>晨雾里的旧书店 - 山间札记</title>
  <meta property="og:title" content="晨雾里的旧书店">
  <meta property="article:author" content="林小满">
  <meta name="description" content="测试文章：一间旧书店与一藤箱没有寄出的信。">
  <style>body {{ font-family: sans-serif; }} .hidden {{ display: none; }}</style>
</head>
<body class="post-template">
  <header class="site-header">
    <nav class="navbar">
      <a href="/">首页</a>
      <a href="/archive">归档</a>
      <a href="/about">关于</a>
      <a href="/feed">订阅</a>
    </nav>
  </header>

  <div id="js_content" class="article-content">
    <h1>晨雾里的旧书店</h1>
    <p class="byline">文 / 林小满 · 摄影 / 阿禾</p>
{body}
    <figure>
      <img src="images/fig1.png" alt="旧书店的木门，雨后的招牌">
      <figcaption>雨后的招牌只剩“旧书”两个字还看得清。</figcaption>
    </figure>
    <h2>一、雨天的招牌</h2>
    <p>{MORE_PARAGRAPHS[0]}</p>
    <p onclick="alert('xss')" style="color:red">周先生把修补好的书压在窗台下面，说潮气散一散，纸就不容易再翘起来。<script>window.__bad = 1;</script></p>
    <h2>二、阁楼上的信</h2>
    <blockquote>
      <p>“如果你也在犹豫，就先走路，再想方向。”</p>
    </blockquote>
{more}
    <img data-src="images/fig2.png" src="data:image/gif;base64,R0lGODlhAQABAAAAACw=" alt="阁楼窗边的光">
    <ul>
      <li>旧书要晒太阳，但不能暴晒。</li>
      <li>脱线的书脊，用棉线重新缝一遍。</li>
      <li>信不属于书店，只是暂时放在这里。</li>
    </ul>
    <h2>三、把书留下来</h2>
{more_after}
    <p>相关阅读：<a href="https://example.com/another-story">另一间不打烊的书店</a></p>
  </div>

  <aside class="comments" id="comments">
    <h3>评论</h3>
    <p>读者甲：写得很安静。</p>
    <p>读者乙：想去看看这家店。</p>
  </aside>

  <footer class="site-footer">
    <p>© 山间札记 · 本页仅用于本地阅读器测试</p>
  </footer>
  <script>window.dataLayer = window.dataLayer || [];</script>
</body>
</html>
"""


def folder_chapter(title: str, heading: str, image: str, paragraphs: list[str]) -> str:
    body = "\n".join(f"      <p>{text}</p>" for text in paragraphs)
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>{title} - 山中来信</title>
</head>
<body>
  <div class="chapter">
    <h1>{heading}</h1>
{body}
    <figure>
      <img src="images/{image}" alt="{heading}插图">
      <figcaption>{heading} · 插图</figcaption>
    </figure>
  </div>
</body>
</html>
"""


def build_folder(images: dict[str, bytes]) -> None:
    root = FIX / "folder" / "山中来信"
    (root / "images").mkdir(parents=True, exist_ok=True)
    for name, data in images.items():
        (root / "images" / name).write_bytes(data)

    (root / "index.html").write_text(
        """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>山中来信 · 目录</title></head>
<body><h1>山中来信</h1>
<ol>
  <li><a href="chapter1.html">第一章 雾起</a></li>
  <li><a href="chapter2.html">第二章 灯下</a></li>
</ol>
</body></html>""",
        encoding="utf-8",
    )
    (root / "chapter1.html").write_text(
        folder_chapter(
            "第一章 雾起",
            "第一章 雾起",
            "pic1.png",
            PARAGRAPHS[:3] + [MORE_PARAGRAPHS[0]],
        ),
        encoding="utf-8",
    )
    (root / "chapter2.html").write_text(
        folder_chapter(
            "第二章 灯下",
            "第二章 灯下",
            "pic2.png",
            PARAGRAPHS[3:] + MORE_PARAGRAPHS[1:3],
        ),
        encoding="utf-8",
    )

    zip_path = FIX / "山中来信.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(root.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(root).as_posix())


def build_epub(images: dict[str, bytes]) -> None:
    out = FIX / "sample.epub"

    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    opf = """<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="bookid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>雾岭来信</dc:title>
    <dc:creator>沈青</dc:creator>
    <dc:language>zh-CN</dc:language>
    <dc:identifier id="bookid">urn:uuid:test-reader-fixture-0001</dc:identifier>
    <meta property="dcterms:modified">2026-01-01T00:00:00Z</meta>
  </metadata>
  <manifest>
    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    <item id="ch2" href="ch2.xhtml" media-type="application/xhtml+xml"/>
    <item id="cover" href="images/cover.png" media-type="image/png" properties="cover-image"/>
    <item id="scene" href="images/scene.png" media-type="image/png"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
    <itemref idref="ch2"/>
  </spine>
</package>"""

    nav = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">
<head><meta charset="utf-8"/><title>目录</title></head>
<body>
  <nav epub:type="toc">
    <h1>目录</h1>
    <ol>
      <li><a href="ch1.xhtml">第一章 山雨</a></li>
      <li><a href="ch2.xhtml">第二章 灯下</a></li>
    </ol>
  </nav>
</body>
</html>"""

    ch1 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><meta charset="utf-8"/><title>第一章 山雨</title>
<style>p { color: #333; }</style></head>
<body>
  <h1>第一章 山雨</h1>
  <p>山路被雨洗得发亮，石阶一层一层往云里伸。沈青背着一只旧帆布包，包里只有一封信和半块干粮。</p>
  <p>她要在天黑之前赶到岭上的邮所。信是祖母留下的，收件人一栏空着，只写了一个地名。</p>
  <p><a href="#fn1" id="ref1">①</a> 山路在雨后最容易塌方，她走得格外慢。</p>
  <img src="images/scene.png" alt="雨中的山路"/>
  <p>走到半山腰，雨忽然停了。云从谷底翻上来，把整座山包成一只安静的碗。</p>
  <p><a href="ch2.xhtml">继续读第二章</a></p>
  <p id="fn1">① 山路塌方：山区雨后常见的地质现象。</p>
</body>
</html>"""

    ch2 = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml">
<head><meta charset="utf-8"/><title>第二章 灯下</title></head>
<body>
  <h1>第二章 灯下</h1>
  <p>邮所只有一盏灯，灯下坐着一位头发花白的老人。他接过信，看了看空着的收件人，什么也没有问。</p>
  <blockquote><p>“寄不出去的信，也要好好收着。”</p></blockquote>
  <p>老人从抽屉里取出一本厚厚的册子，翻到最后一页，把信轻轻夹了进去。册子上已经有很多这样的信。</p>
  <img src="images/cover.png" alt="灯下的邮册"/>
  <p>沈青走出邮所时，山里的灯一盏一盏亮了起来。</p>
  <p><a href="ch1.xhtml#fn1">回到第一章的注①</a></p>
</body>
</html>"""

    with zipfile.ZipFile(out, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/nav.xhtml", nav)
        zf.writestr("OEBPS/ch1.xhtml", ch1)
        zf.writestr("OEBPS/ch2.xhtml", ch2)
        for name, data in images.items():
            zf.writestr(f"OEBPS/images/{name}", data)


def main() -> None:
    FIX.mkdir(parents=True, exist_ok=True)
    site = FIX / "site"
    (site / "images").mkdir(parents=True, exist_ok=True)
    (site / "index.html").write_text(article_html(), encoding="utf-8")
    (site / "empty.html").write_text(
        """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>需要脚本的页面</title></head>
<body>
  <nav><a href="/">首页</a><a href="/archive">归档</a></nav>
  <div id="app"></div>
  <script>document.getElementById('app').textContent = '这段内容由脚本生成';</script>
</body></html>""",
        encoding="utf-8",
    )

    fig1 = make_png(720, 460, (190, 150, 112), (86, 60, 48))
    fig2 = make_png(720, 420, (104, 122, 120), (40, 48, 52))
    (site / "images" / "fig1.png").write_bytes(fig1)
    (site / "images" / "fig2.png").write_bytes(fig2)

    pic1 = make_png(640, 420, (150, 170, 140), (56, 74, 58))
    pic2 = make_png(640, 420, (196, 160, 120), (88, 58, 44))
    build_folder({"pic1.png": pic1, "pic2.png": pic2})

    cover = make_png(600, 800, (90, 110, 130), (32, 38, 48))
    scene = make_png(720, 420, (120, 140, 120), (44, 56, 48))
    build_epub({"cover.png": cover, "scene.png": scene})

    txt = """山中纪事

第一章 入山

清晨的雾还没散，石板路上只有挑担人的脚步声。阿禾把行李往肩上提了提，沿着溪水往山里走。
他在山脚遇见一位卖茶的老妇人，老妇人说，山里最近雨多，走夜路要当心。

第二章 茶棚

茶棚搭在两棵老松之间，檐下挂着一只旧铜铃。风一吹，铃声很轻，像有人在很远的地方说话。
阿禾在茶棚里坐到傍晚，听路过的猎人讲山里的狐狸和野蜂。

第三章 夜火

天完全黑下来时，阿禾在废弃的猎屋里生了一堆火。火光把木墙照得发红，也把窗外的雨照成一条条细线。
他想起祖母说过的话：山里没有真正的黑夜，只有还没点起来的灯。
"""
    (FIX / "sample.txt").write_text(txt, encoding="utf-8")

    print("fixtures ready:")
    print(" ", site / "index.html")
    print(" ", FIX / "山中来信.zip")
    print(" ", FIX / "sample.epub")
    print(" ", FIX / "sample.txt")


if __name__ == "__main__":
    main()
