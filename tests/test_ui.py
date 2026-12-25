# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Views and full screen, checked in a real browser against the simulated NE7 scope.
Needs `pip install playwright` and its Chromium; prints SKIP without them.
`--shots` also re-takes the pictures in docs/images."""
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG = os.path.join(ROOT, "docs", "images")
PORT = 8303
BLACK = """()=>{draw();const d=c.getContext('2d').getImageData(0,0,c.width,c.height).data;let n=0,m=0;
for(let y=0;y<c.height;y+=4)for(let x=0;x<c.width;x+=4){const i=(y*c.width+x)*4;m++;if(!(d[i]+d[i+1]+d[i+2]))n++}
return 100*n/m}"""


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("SKIP playwright is not installed")
        return 0
    bad = []

    def check(name, ok):
        print(("PASS " if ok else "FAIL ") + name)
        if not ok:
            bad.append(name)
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    procs = [subprocess.Popen([sys.executable, os.path.join(ROOT, "tests", "fake_ne7.py")], **quiet),
             subprocess.Popen([sys.executable, os.path.join(ROOT, "src", "earscope", "ne3web.py"), "--no-browser",
                               "--port", str(PORT), "--camera-ip", "127.0.0.1", "--protocol", "ne7"], **quiet)]
    try:
        time.sleep(4)
        with sync_playwright() as p:
            b = p.chromium.launch()
            for w, h, name in ((1366, 768, "desktop"), (390, 844, "phone"), (844, 390, "phone on its side")):
                g = b.new_page(viewport={"width": w, "height": h})
                errors, posts = [], []
                g.on("pageerror", lambda e: errors.append(str(e)))
                g.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
                g.add_init_script("localStorage.setItem('ack1','1')")
                g.goto(f"http://127.0.0.1:{PORT}/")
                g.wait_for_function("S.img")
                g.click("#bFs")
                g.mouse.move(100, 100)
                g.mouse.move(150, 150)
                time.sleep(0.5)
                check(f"{name}: full screen does not open the log or start a Bluetooth wake",
                      not g.evaluate("logOpen") and not posts)
                check(f"{name}: full screen starts in Fill and uses the whole screen",
                      g.evaluate("curView()==='fill'&&c.clientWidth===innerWidth&&c.clientHeight===innerHeight"))
                g.evaluate("window.A=0;S.auto=true;smoothAngle=()=>window.A")
                worst = 0
                for a in (0, 30, 45, 90, 171, 250):
                    g.evaluate("a=>{window.A=a}", a)
                    worst = max(worst, g.evaluate(BLACK))
                check(f"{name}: no black at any tilt ({worst:.1f}%)", worst == 0)
                check(f"{name}: the button bar fits", g.evaluate(
                    "(()=>{const r=$('fsbar').getBoundingClientRect();return r.left>=0&&r.right<=innerWidth&&r.bottom<=innerHeight})()"))
                g.click("#fsView")
                check(f"{name}: View button changes the full-screen view only",
                      g.evaluate("S.fsView==='square'&&S.view==='full'"))
                g.keyboard.press("f")
                time.sleep(0.3)
                check(f"{name}: F leaves full screen, window view kept", g.evaluate("!isFs()&&curView()==='full'"))
                check(f"{name}: no script errors {errors or ''}", not errors)
                g.close()
            if "--shots" in sys.argv:
                shots(b)
            b.close()
    finally:
        for q in procs:
            q.terminate()
    print("RESULT:", "FAIL" if bad else "PASS")
    return 1 if bad else 0


def shots(b):
    import io
    from PIL import Image

    def take(name, w, h, scale, js):
        g = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=scale)
        g.add_init_script("localStorage.setItem('ack1','1')")
        g.goto(f"http://127.0.0.1:{PORT}/")
        g.wait_for_function("S.img")
        g.evaluate("smoothAngle=()=>-20")
        g.evaluate(js)
        time.sleep(4 if "diag" in js else 1.2)
        Image.open(io.BytesIO(g.screenshot())).convert("RGB").save(os.path.join(IMG, name), quality=86, method=6)
        g.close()
    take("gui-desktop.webp", 1280, 800, 1, "0")
    take("gui-phone.webp", 400, 840, 2, "0")
    take("gui-log.webp", 400, 840, 2, "diag()")
    take("gui-fullscreen.webp", 1280, 720, 1, "enterFs()")


if __name__ == "__main__":
    sys.exit(main())
