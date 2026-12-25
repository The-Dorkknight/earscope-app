# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Builds the PDFs in docs/ from this repo's own documents and pictures.
  manual        every document, illustrated
  promo-shorts  tall 9:16 picture pages to narrate over
  promo-screen  wide 16:10 picture pages to narrate over
Needs: pip install markdown pillow playwright && python -m playwright install chromium"""
import html
import os
import re
import shutil
import subprocess
import tempfile

import markdown
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = open(os.path.join(ROOT, "src", "earscope", "ne3web.py"), encoding="utf-8").read()
VERSION = re.search(r'^VERSION = "(.+)"', SRC, re.M)[1]
BUILT = re.search(r'^BUILD_DATE = "(.+)"', SRC, re.M)[1]
REPO = "https://github.com/The-Dorkknight/earscope-app"
SITE = "The-Dorkknight.github.io/earscope-app"
DOCS = ["README.md", "HOW_IT_WORKS.md", "DESIGN_NOTES.md", "BUILDING.md", "CHANGELOG.md", "THIRD_PARTY.md", "LICENSE.md"]
NAMES = ["Read me first", "How it works", "Design and research notes", "Building the Android app", "Changelog",
         "Third-party credits", "Licence"]
TMP = tempfile.mkdtemp()


def pic(rel, width):
    """A small JPEG copy (Chromium would embed the original losslessly)."""
    out = os.path.join(TMP, re.sub(r"\W", "_", rel) + f"_{width}.jpg")
    if not os.path.exists(out):
        im = Image.open(os.path.join(ROOT, rel)).convert("RGBA")
        bg = Image.new("RGBA", im.size, "white")
        im = Image.alpha_composite(bg, im).convert("RGB")
        im.thumbnail((width, width * 3))
        im.save(out, quality=74, progressive=True, optimize=True)
    return "file://" + out


CSS = """@page{size:A4;margin:16mm 15mm 18mm}*{box-sizing:border-box}
body{font:10.2pt/1.5 "Liberation Sans",Arial,sans-serif;color:#1c2420;margin:0}
h1,h2,h3{color:#12683a;line-height:1.2;break-after:avoid}h2{font-size:15pt;margin:18pt 0 6pt}h3{font-size:12pt;margin:13pt 0 4pt}
a{color:#0b6b8a;text-decoration:none}img{max-width:100%;max-height:105mm;border-radius:6px}
.ch{break-before:page;background:linear-gradient(100deg,#12683a,#2fbf6a);color:#fff;padding:14pt 16pt;border-radius:8px;font-size:20pt;margin:0 0 12pt}
code{background:#e8f6ee;border-radius:3px;padding:0 3px;font:8.8pt "Liberation Mono",monospace;overflow-wrap:anywhere}
pre{background:#e8f6ee;border-left:4px solid #2fbf6a;padding:8pt;white-space:pre-wrap}pre code{background:none;padding:0}
table{border-collapse:collapse;width:100%;font-size:8.8pt;margin:6pt 0}td,th{border:1px solid #cfe3d7;padding:4pt 6pt;text-align:left;vertical-align:top;overflow-wrap:anywhere}
th{background:#d8f0e2}tr:nth-child(even) td{background:#f5fbf7}tr{break-inside:avoid}li{margin:2pt 0}
.cover{text-align:center;padding-top:14mm}.cover h1{font-size:30pt;margin:10pt 0 4pt}.cover .i{width:46mm;border-radius:24%}
.cover .s{width:150mm;margin-top:8mm}.cover small{display:block;margin-top:8mm;color:#55615a}
.toc a{display:block;padding:7pt 0;border-bottom:1px solid #cfe3d7;font-size:13pt}"""


def manual():
    out = [f"""<div class="cover"><img class="i" src="{pic('docs/images/icon-512.png', 420)}"><h1>Tmu Ear Violator 4000 Streamer</h1>
<p>Use your cheap WiFi ear camera without the vendor app.</p><p><b>Version {VERSION}</b> &middot; {BUILT[:10]}</p>
<img class="s" src="{pic('docs/images/gui-fullscreen.webp', 1000)}"><small>By Matthew Armstrong. Source-available, non-commercial
(PolyForm Noncommercial 1.0.0). No warranty. Not a medical device.<br>Screenshots show a simulated camera with a test pattern.</small></div>
<h1 class="ch">Contents</h1><div class="toc">""" + "".join(f'<a href="#c{i}">{i + 1}. {n}</a>' for i, n in enumerate(NAMES)) + "</div>"]
    for i, (doc, name) in enumerate(zip(DOCS, NAMES)):
        t = open(os.path.join(ROOT, doc), encoding="utf-8").read()
        t = re.sub(r"^# .*\n", "", t, count=1, flags=re.M)
        if doc == "README.md":
            t = re.sub(r'<p align="center"><img src="docs/images/icon-512.png".*?</p>\n', "", t)
        h = markdown.markdown(t, extensions=["tables", "fenced_code", "sane_lists", "toc", "attr_list"])
        h = re.sub(r'(<h\d id=")', rf"\1c{i}-", h)
        h = re.sub(r'src="(docs/images/[^"]+)"', lambda m: f'src="{pic(m[1], 1000)}"', h)

        def link(m, i=i):
            u = m[1]
            if u in DOCS:
                return f'href="#c{DOCS.index(u)}"'
            if u.startswith("#"):
                return f'href="#c{i}-{u[1:]}"'
            if u.startswith("../../"):
                return f'href="{REPO}/{u[6:]}"'
            return m[0] if ":" in u else f'href="{REPO}/blob/main/{u}"'
        out.append(f'<h1 class="ch" id="c{i}">{html.escape(name)}</h1>' + re.sub(r'href="([^"]+)"', link, h))
    return "".join(out)


# caption, text, picture (None = icon page)
PAGES = [
    ("Tmu Ear Violator 4000", "Use your cheap WiFi ear camera without the vendor app.", None),
    ("One screen. Your camera.", "The live picture, with every control on one brushed-aluminium panel. Nothing to sign up for.", "gui-desktop"),
    ("Edge to edge", "New in 1.3: full screen fills the whole display at any tilt, and the controls fade away.", "gui-fullscreen"),
    ("Works on a phone too", "Same picture, same controls. The app asks for network access and nothing else.", "gui-phone"),
    ("See what it is doing", "One button tests the connection and shows a plain log you can copy into a bug report.", "gui-log"),
    ("Try it", SITE, None),
]
PCSS = """@page{size:%(w)dpx %(h)dpx;margin:0}*{box-sizing:border-box}body{margin:0;font-family:"Liberation Sans",Arial,sans-serif}
section{width:%(w)dpx;height:%(h)dpx;overflow:hidden;break-after:page;position:relative;display:flex;background:linear-gradient(160deg,#eafff2,#fff 45%%,#d6f5e2)}
section:last-child{break-after:auto}h1{color:#0f5e34;margin:0;line-height:1.05}p{color:#26332c;line-height:1.35;overflow-wrap:anywhere}
img{border-radius:28px;box-shadow:0 18px 50px #0b3b2255;object-fit:contain}small{color:#5a6b61}"""


def promo(tall):
    w, h = (1080, 1920) if tall else (1920, 1200)
    out = []
    for cap, text, name in PAGES:
        src = pic(f"docs/images/{name}.webp" if name else "docs/images/icon-512.png", 1080 if tall else 1400)
        note = "Simulated camera, test pattern" if name else f"Version {VERSION} · free for non-commercial use"
        if tall:
            size = "max-width:920px;max-height:1010px" if name else "width:620px;border-radius:24%"
            out.append(f'<section style="flex-direction:column;align-items:center;padding:170px 80px 0;text-align:center"><h1 style="font-size:88px">{cap}</h1>'
                       f'<p style="font-size:42px;margin:30px 0 40px">{text}</p><img style="{size}" src="{src}"><small style="font-size:26px;margin-top:26px">{note}</small></section>')
        else:
            size = "max-width:1220px;max-height:1060px" if name else "width:760px;border-radius:24%"
            out.append(f'<section style="align-items:center;gap:60px;padding:60px 70px"><div style="flex:0 0 500px"><h1 style="font-size:76px">{cap}</h1>'
                       f'<p style="font-size:36px">{text}</p><small style="font-size:22px">{note}</small></div>'
                       f'<div style="flex:1;text-align:center"><img style="{size}" src="{src}"></div></section>')
    return "".join(out), PCSS % {"w": w, "h": h}, w, h


def main():
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--no-proxy-server", "--allow-file-access-from-files"])

        def write(name, body, css, **kw):
            print("making", name, flush=True)
            src = os.path.join(TMP, name + ".html")
            open(src, "w", encoding="utf-8").write(f'<!doctype html><html lang="en"><meta charset="utf-8"><title>Tmu Ear Violator 4000 {VERSION}</title><style>{css}</style>{body}')
            g = b.new_page()
            g.goto("file://" + src)
            raw, out = os.path.join(TMP, name), os.path.join(ROOT, "docs", name)
            g.pdf(path=raw, print_background=True, **kw)
            if shutil.which("qpdf"):
                subprocess.run(["qpdf", "--object-streams=generate", "--recompress-flate", raw, out], check=True)
            else:
                shutil.copy(raw, out)
            print(f"  {os.path.getsize(out) / 1e6:.2f} MB")
        foot = ('<div style="font:7pt Arial;color:#55615a;width:100%;padding:0 15mm;display:flex;justify-content:space-between">'
                f'<span>Tmu Ear Violator 4000 {VERSION} · PolyForm Noncommercial</span><span>page <span class="pageNumber"></span> / <span class="totalPages"></span></span></div>')
        write("EarViolator4000-manual.pdf", manual(), CSS, format="A4", display_header_footer=True, header_template="<span></span>",
              footer_template=foot, margin={"top": "16mm", "bottom": "18mm", "left": "15mm", "right": "15mm"})
        for tall, name in ((True, "shorts"), (False, "screen")):
            body, css, w, h = promo(tall)
            write(f"EarViolator4000-promo-{name}.pdf", body, css, width=f"{w}px", height=f"{h}px")
        b.close()


if __name__ == "__main__":
    main()
