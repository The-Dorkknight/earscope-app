# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""End-to-end smoke test using the simulated NE7 scope. No hardware needed.

    python3 tests/test_smoke.py
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = 8191
URL = f"http://127.0.0.1:{PORT}"


def get(path):
    with urllib.request.urlopen(URL + path, timeout=5) as r:
        return r.read()


def main():
    fake = subprocess.Popen([sys.executable, os.path.join(ROOT, "tests", "fake_ne7.py")])
    viewer = subprocess.Popen([sys.executable, os.path.join(ROOT, "src", "earscope", "ne3web.py"),
                               "--no-browser", "--port", str(PORT), "--camera-ip", "127.0.0.1",
                               "--protocol", "ne7"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ok = True
    try:
        st = {}
        for _ in range(40):
            time.sleep(0.5)
            try:
                st = json.loads(get("/status"))
                if st.get("state") == "streaming" and st.get("width"):
                    break
            except OSError:
                pass
        checks = {
            "streaming": st.get("state") == "streaming",
            "protocol is ne7": st.get("protocol") == "ne7",
            "has a version": bool(st.get("version")),
        }
        jpg = get("/snapshot.jpg") if checks["streaming"] else b""
        checks["snapshot is a JPEG ending at FFD9"] = jpg[:2] == b"\xff\xd8" and jpg[-2:] == b"\xff\xd9"
        page = get("/").decode("utf-8", "replace")
        names = re.findall(r"^\s*(?:async )?function (\w+)\(", page, re.M)
        twice = sorted({n for n in names if names.count(n) > 1})
        checks["every page function name is used once" + (f" (twice: {twice})" if twice else "")] = len(names) > 20 and not twice
        checks["disclaimer present"] = 'id="disc"' in page
        for name, passed in checks.items():
            print(("PASS " if passed else "FAIL ") + name)
            ok &= passed
    finally:
        viewer.terminate()
        fake.terminate()
    print("RESULT:", "PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
