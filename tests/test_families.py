# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Unit tests and end-to-end tests (against tests/fake_cams.py) for families.py.

    python3 tests/test_families.py          # everything
    python3 tests/test_families.py unit     # just the fast unit tests

No hardware needed. This shows the code agrees with the published protocol
descriptions; it does not prove it works on a real camera.
"""
import asyncio
import json
import socket
import math
import os
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src", "earscope"))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import families as F          # noqa: E402
import microscopes as M      # noqa: E402
import fake_cams as FC        # noqa: E402

JPEG = FC.JPEG
results = []


def check(name, cond):
    results.append((name, bool(cond)))
    print(("PASS " if cond else "FAIL ") + name)


# ------------------------------------------------------------------ unit tests
def unit():
    # shared helpers
    check("jpeg_dims", F.jpeg_dims(JPEG) == (1280, 720))
    check("trim_after_eoi", F.trim_after_eoi(JPEG + bytes(9)) == JPEG)

    # wifiview
    a, frames = F.WifiviewAssembler(), []
    for k, c in enumerate(FC.chunks(JPEG)):
        out = a.feed(struct.pack("<BBBBIHHHHII", 0x66, 1, 1, 0, len(JPEG), 1280, 720, k, len(c), 0, 0) + c)
        if out:
            frames.append(out)
    check("wifiview: whole frame reassembled", len(frames) == 1 and frames[0][0] == JPEG and frames[0][1] == (1280, 720))
    a, got = F.WifiviewAssembler(), []
    for k, c in enumerate(FC.chunks(JPEG)):
        if k == 3:
            continue                                          # lost packet
        got.append(a.feed(struct.pack("<BBBBIHHHHII", 0x66, 1, 1, 0, len(JPEG), 1280, 720, k, len(c), 0, 0) + c))
    check("wifiview: frame with a lost chunk is dropped", not any(got))
    def wv(k, c, n):
        return struct.pack("<BBBBIHHHHII", 0x66, 1, n, 0, len(JPEG), 0, 0, k, len(c), 0, 0) + c
    ch = list(enumerate(FC.chunks(JPEG)))
    a = F.WifiviewAssembler()
    got = [o for k, c in reversed(ch) for o in (a.feed(wv(k, c, 7)), a.feed(wv(k, c, 7))) if o]
    check("wifiview: backwards and doubled packets still make the picture", len(got) == 1 and got[0][0] == JPEG)
    a = F.WifiviewAssembler()
    got = [o for n in range(1, 40) for k, c in ch if not (n % 2 and k == 3) for o in [a.feed(wv(k, c, n))] if o]
    check("wifiview: every second picture damaged, the others all arrive", len(got) == 19 and len(a.open) <= a.KEEP)
    a = F.WifiviewAssembler()
    other = JPEG[:200] + bytes(b ^ 1 for b in JPEG[200:])
    for k, c in ch[:-1]:
        a.feed(wv(k, c, 1))
    got = [o for k, c in enumerate(FC.chunks(other)) for o in [a.feed(wv(k, c, 1))] if o]
    check("wifiview: two pictures are never mixed", len(got) == 1 and got[0][0] == other)
    check("wifiview: tilt sent as a plain angle", F.WifiviewFilter().update((1 << 31) | 123456) == 123.456)
    f = F.WifiviewFilter()
    check("wifiview: filter holds angle while still", all(f.update((512 << 20) | (100 << 10) | 300) == 0.0 for _ in range(30)))

    # i4season
    req = F.i4_request(7, F.I4_OPEN_VIDEO, F.i4_open_video_payload(40000, 5))
    check("i4season: request layout", req[:4] == b"\xee\xff\xee\xff" and F.i4_parse_reply(req)[:2] == (7, 4))
    check("i4season: roll 45 degrees", abs(F.i4_roll((100 << 10) | 100) - 45) < 1e-6)
    check("i4season: roll undefined straight up", F.i4_roll(0) is None)
    check("i4season: negative axes use the sign bits", abs(F.i4_roll((1 << 19) | (100 << 10) | (1 << 9) | 100) - 225) < 1e-6)
    info = bytearray(0x80)
    info[0x21:0x28] = b"FBPRO-1"
    info[0x77:0x79] = struct.pack("<H", 55 << 9)
    check("i4season: devinfo battery + product", F.i4_parse_devinfo(bytes(info))["battery"] == 55
          and F.i4_parse_devinfo(bytes(info))["product"] == "FBPRO-1")
    a, out = F.I4Assembler(), []
    parts = FC.chunks(JPEG)
    for k, c in enumerate(parts):
        last = k == len(parts) - 1
        out.append(a.feed(struct.pack("<BBBBBBIHhh", 1, k, 9, 1 if last else 0, len(parts), 1, 5, 0, 1280, 720) + c + (bytes(4) if last else b"")))
    check("i4season: frame reassembled and padding trimmed", out[-1] and out[-1][0] == JPEG and out[-1][1] == 5)
    a, out = F.I4Assembler(), []
    for k, c in enumerate(parts):
        if k == 2:
            continue
        last = k == len(parts) - 1
        out.append(a.feed(struct.pack("<BBBBBBIHhh", 1, k, 9, 1 if last else 0, len(parts), 1, 5, 0, 1280, 720) + c))
    check("i4season: sequence gap drops the frame", not any(out))

    # jegoat
    a, out = F.JegoatAssembler(), []
    parts = FC.chunks(JPEG, 1000)
    for k in (0, 2, 1, *range(3, len(parts))):                # out of order after the first chunk
        out.append(a.feed(struct.pack("<BBBf", 3, k, len(parts), 30.0) + bytes(17) + parts[k]))
    got = [o for o in out if o]
    check("jegoat: chunks arriving out of order are reassembled", len(got) == 1 and got[0][0] == JPEG and got[0][1] == 30.0)
    a, out = F.JegoatAssembler(), []
    for k in range(len(parts)):
        if k != 4:
            out.append(a.feed(struct.pack("<BBBf", 3, k, len(parts), 30.0) + bytes(17) + parts[k]))
    check("jegoat: frame with a missing chunk is dropped", not any(out))
    mfr = {0x270F: bytes(6) + bytes.fromhex("a1b2c3d4e5f6")}
    adv = F.jegoat_from_advert("softish-4c5061", mfr)
    check("jegoat: password is the BSSID as 12 lowercase hex", adv["password"] == "a1b2c3d4e5f6" and adv["bssid"] == "A1:B2:C3:D4:E5:F6")
    check("probe: hex parsing", F.parse_hex("30 01 01") == b"\x30\x01\x01" and F.parse_hex("0x30,0x01") == b"\x30\x01"
          and F.parse_hex("zz") is None and F.parse_hex("301") is None)
    cmds = list(F.probe_commands())
    check("probe: no repeats, never the known commands, most likely first, covers 30 01 01",
          len(cmds) == len(set(cmds)) and not set(cmds) & F.PROBE_KNOWN and cmds[0] == b"\x30\x00\x01"
          and b"\x30\x01\x01" in cmds[:12] and len(cmds) > 1500)
    check("jegoat: other adverts ignored", F.jegoat_from_advert("x", {0x1234: bytes(12)}) is None and F.jegoat_from_advert(None, mfr) is None)

    # earfairy / RTP-JPEG
    q50 = F.rtp_quant_tables(50)
    check("rtp: Q50 tables are the standard ones in zigzag order", q50[0][:7] == bytes([16, 11, 12, 14, 12, 10, 16]) and q50[1][:3] == bytes([17, 18, 18]))
    check("rtp: Q scaling (Q75 = 8, 6, 6, 7; Q25 starts 32)", F.rtp_quant_tables(75)[0][:4] == bytes([8, 6, 6, 7]) and F.rtp_quant_tables(25)[0][0] == 32)
    d, got = F.RtpJpeg(), None
    for p in FC.rtp_packets(100, 0):
        got = d.feed(p) or got
    check("rtp: JPEG rebuilt from packets (header + scan)", got is not None and got[-2:] == b"\xff\xd9" and F.jpeg_dims(got) == (1280, 720))
    check("rtp: scan data identical to the original", got is not None and got[got.index(b"\xff\xda"):] == JPEG[JPEG.index(b"\xff\xda"):])
    d, got = F.RtpJpeg(), None
    for k, p in enumerate(FC.rtp_packets(100, 0)):
        if k != 5:
            got = d.feed(p) or got
    check("rtp: frame with a lost fragment is dropped", got is None)
    check("earfairy: rotation telemetry", F.earfairy_rotation(bytes([0, 45, 80])) == (45, 80)
          and F.earfairy_rotation(bytes([1, 10, 90])) == (265, 90) and F.earfairy_rotation(bytes([0, 246, 90]))[0] == 245)

    # detection
    check("identify wifiview", F.identify(bytes([0x66]) + bytes(30), ("10.0.0.1", 8031)) == ("wifiview", "10.0.0.1", 8031))
    check("identify i4season", F.identify(F.i4_request(1, 1), ("10.0.0.1", 10005))[0] == "i4season")
    check("identify jegoat / earfairy", F.identify(bytes(30), ("10.0.0.1", 61501))[0] == "jegoat"
          and F.identify(bytes(8), ("10.0.0.1", 7099))[0] == "earfairy")
    check("identify ignores everything else", F.identify(bytes(30), ("10.0.0.1", 4444)) is None)

    # wake + wifi join
    logs = []
    class Dev:
        address, name = "AA:BB", "softish-4c5061"
    class Adv:
        local_name, manufacturer_data = "softish-4c5061", mfr
    class Scanner:
        def __init__(self, detection_callback): self.cb = detection_callback
        async def start(self): self.cb(Dev, Adv)
        async def stop(self): pass
    reads = []
    class Ch:
        def __init__(self, uuid, props): self.uuid, self.properties = uuid, props
    class Svc:
        def __init__(self, uuid, chars): self.uuid, self.characteristics = uuid, chars
    TABLE = [Svc("00001800-0000-1000-8000-00805f9b34fb", [Ch("00002a00-0000-1000-8000-00805f9b34fb", ["read"])]),
             Svc(F.JG_KNOCK_SERVICE, [Ch("00009901-0000-1000-8000-00805f9b34fb", ["write"]), Ch(F.JG_KNOCK_CHAR, ["read"])])]
    class Client:
        services = TABLE
        def __init__(self, dev): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *a): pass
        async def read_gatt_char(self, ch): reads.append(str(ch.uuid)); return b"x"
    class FakeBleak:
        BleakScanner, BleakClient = Scanner, Client
    joined = []
    info = F.wake_scope(logs.append, timeout=2, bleak=FakeBleak, join=lambda s, p, lg: joined.append((s, p)))
    check("wake: finds the scope, reads the knock characteristic, joins with the derived password",
          info and reads == [F.JG_KNOCK_CHAR] and joined == [("softish-4c5061", "a1b2c3d4e5f6")])
    check("wake: SSID and password kept for the UI's copy button, and logged",
          F.LAST_WAKE.get("password") == "a1b2c3d4e5f6" and any("password: a1b2c3d4e5f6" in m for m in logs))
    check("wake: the camera's Bluetooth table is written to the log", any("service 9900" in m and "0099(read)" in m for m in logs))
    best, other = F.knock_candidates([Svc(F.JG_KNOCK_SERVICE, [Ch("0000aa01-0000-1000-8000-00805f9b34fb", ["read"])]),
                                      Svc("0000ffe0-0000-1000-8000-00805f9b34fb", [Ch("0000ffe1-0000-1000-8000-00805f9b34fb", ["read"])])])
    check("wake: without 0x0099, readable characteristics in service 0x9900 come first",
          [str(c.uuid)[4:8] for c in best] == ["aa01"] and [str(c.uuid)[4:8] for c in other] == ["ffe1"])
    req = F.att_read_by_type_request(F.JG_KNOCK_CHAR)
    check("raw ATT request: Read By Type, whole table, UUID little-endian",
          req[:5] == b"\x08\x01\x00\xff\xff" and req[5:] == bytes.fromhex("fb349b5f800000800010000099000000"))
    class AttSock:
        def __init__(self, reply, fail_connect=False): self.reply, self.fail, self.sent, self.to = reply, fail_connect, [], None
        def settimeout(self, t): self.to = t
        def connect(self, a):
            if self.fail: raise OSError("Host is down")
            self.addr = a
        def send(self, d): self.sent.append(d)
        def recv(self, n): return self.reply
        def close(self): pass
    good, tries = [], []
    def mk_good():
        sk = AttSock(b"\x09\x03\x05\x00\xad"); good.append(sk); return sk
    lg = []
    check("raw ATT knock: a Read By Type response counts as sent",
          F.raw_att_knock("98:5F:02:91:37:48", lg.append, make_socket=mk_good) and good[0].addr == ("98:5F:02:91:37:48", 0, 4, 1)
          and good[0].sent == [req] and any("value" in m for m in lg))
    socks = [AttSock(b"", True), AttSock(b"\x09\x03\x05\x00\xad")]
    check("raw ATT knock: retries as an LE random address",
          F.raw_att_knock("aa", lambda m: None, make_socket=lambda: socks.pop(0)))
    check("raw ATT knock: an error reply or no connection means False",
          not F.raw_att_knock("aa", lambda m: None, make_socket=lambda: AttSock(b"\x01\x08\x01\x00\x00\x0a"))
          and not F.raw_att_knock("aa", lambda m: None, make_socket=lambda: AttSock(b"", True)))
    check("join command (Linux)", F.wifi_join_command("linux", "s", "p")[0][:2] == ["nmcli", "--wait"])
    calls = []
    class R:
        def __init__(self, rc): self.returncode, self.stderr, self.stdout = rc, "no network", ""
    def fake_run(cmd, **kw):
        calls.append(cmd)
        return R(0 if len(calls) >= 2 else 1)
    real_sleep, time.sleep = time.sleep, lambda s: None
    ok = F.join_wifi("s", "p", logs.append, platform="linux", run=fake_run)
    time.sleep = real_sleep
    check("join_wifi retries until the network appears", ok and len(calls) == 2)


def unit_microscopes():
    # JpegStream: multipart with Content-Length, split anywhere; and bare JPEGs back to back
    js, got = M.JpegStream(), []
    blob = b"".join(b"--b\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(JPEG) + JPEG + b"\r\n" for _ in range(3))
    for i in range(0, len(blob), 997):
        got += js.feed(blob[i:i + 997])
    check("mjpeg: three multipart frames, split every 997 bytes", len(got) == 3)
    check("mjpeg: frames are byte-identical", all(g == JPEG for g in got))
    js = M.JpegStream()
    got = js.feed(JPEG + JPEG + JPEG)
    check("mjpeg: back-to-back JPEGs without headers", len(got) == 2 and got[0] == JPEG)
    check("mjpeg: garbage in front is skipped", M.JpegStream().feed(b"junk" * 10 + JPEG + JPEG)[0] == JPEG)

    # borescope (TCP "BoundaryS")
    def bs(jpeg=JPEG, trailer=b"BoundaryE"):
        h = bytearray(32)
        struct.pack_into("<I", h, 4, len(jpeg))
        return b"BoundaryS" + bytes(h) + FC.flip_mid(jpeg) + trailer
    p, got = M.BoundaryParser(), []
    stream = bs() + bs() + bs()
    for i in range(0, len(stream), 1460):
        got += p.feed(stream[i:i + 1460])
    check("borescope: frames un-flipped and byte-identical", len(got) >= 2 and all(g == JPEG for g in got))
    p = M.BoundaryParser()
    got = p.feed(b"\x01\x02junk" + bs(trailer=b"BoundaryX") + bs())
    check("borescope: resyncs after a bad trailer", len(got) == 1 and got[0] == JPEG)
    check("borescope: flip is its own inverse", bytes(M.flip_middle(bytearray(M.flip_middle(bytearray(JPEG))))) == JPEG)

    # depstech (UDP, flip position from the frame number)
    check("depstech: flip index is inside the frame", all(0 <= M.depstech_flip_index(f, 25000) < 25000 for f in range(1, 500)))
    check("depstech: flip index matches the published formula", M.depstech_flip_index(3, 1000) == ((((3 ^ 1000) + 1001) ^ 1000) % 1000))
    check("depstech: simulator and viewer agree on the index", all(FC.depstech_index(f, len(JPEG)) == M.depstech_flip_index(f, len(JPEG)) for f in range(1, 50)))

    class Cam:
        def new_udp(self, *a, **k):
            return socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

        def log(self, m):
            pass
    d = M.Depstech(Cam(), "10.0.0.1")
    d.open()

    def dpk(frame, k, c, size):
        h = bytearray(0x33)
        h[2] = 3
        struct.pack_into("<I", h, 0x1D, size)
        struct.pack_into("<H", h, 0x21, k + 1)
        struct.pack_into("<I", h, 0x27, frame)
        return bytes(h) + c
    b = bytearray(JPEG)
    b[FC.depstech_index(5, len(b))] ^= 0xFF
    out = None
    for k, c in enumerate(FC.chunks(bytes(b), 0x56E)):
        out = d.feed(None, dpk(5, k, c, len(JPEG)), ("10.0.0.1", 8030)) or out
    check("depstech: frame rebuilt and un-flipped", out is not None and out[0] == JPEG)
    out = None
    for k, c in enumerate(FC.chunks(bytes(b), 0x56E)):
        if k != 2:
            out = d.feed(None, dpk(6, k, c, len(JPEG)), ("10.0.0.1", 8030)) or out
    check("depstech: frame with a lost chunk is dropped", out is None)
    d.close()
    check("identify depstech", F.identify(dpk(1, 0, b"x" * 10, 99), ("10.0.0.1", 8030))[0] == "depstech"
          and F.identify(bytes(80), ("10.0.0.1", 8030)) is None)

    # JHCMD
    def jp(fno, total, idx, payload):
        return struct.pack("<HBBI", fno, total, idx, 0x1402) + payload
    body = b"\x00" * 16 + JPEG + b"\x00" * 7
    parts = FC.chunks(body, 1442)
    a, out = M.JhAssembler(), None
    order = list(range(len(parts)))
    order[2], order[3] = order[3], order[2]
    for i in order:
        out = a.feed(jp(1, len(parts), i, parts[i])) or out
    check("jhcmd: out-of-order packets, 16-byte block and padding handled", out == JPEG)
    out = None
    for i in range(len(parts)):
        if i != 4:
            out = a.feed(jp(1, len(parts), i, parts[i])) or out
    check("jhcmd: frame with a lost packet is dropped", out is None)
    out = None
    for i in range(len(parts)):
        out = a.feed(jp(1, len(parts), i, parts[i])) or out
    check("jhcmd: next frame with the same frame number still works", out == JPEG)

    # TCP port scan on loopback
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    class C2:
        socket_hook = None

        def new_tcp(self, ip=None, port=None, timeout=3.0):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if ip is not None:
                s.settimeout(timeout)
                s.connect((ip, port))
            return s
    free = socket.socket()
    free.bind(("127.0.0.1", 0))
    fport = free.getsockname()[1]
    free.close()
    hits = M.open_ports(C2(), [("127.0.0.1", port), ("127.0.0.1", fport)])
    srv.close()
    check("open_ports: finds the listening port, not the closed one", hits == [("127.0.0.1", port)])
    check("microscope families registered", all(n in F.FAMILIES and n in F.CLASSES for n in M.NAMES))


# ------------------------------------------------------------ end-to-end tests
def get(port, path):
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
        return r.read()


# (protocol name, simulator, simulator arguments, camera address, extra environment)
NEW_CASES = [
    ("wifiview", "itimo", (), "127.0.0.1", {}),
    ("jhcmd", "jhcmd", (), "127.0.0.2", {"EARSCOPE_REUSE_ADDR": "1"}),
    ("borescope", "borescope", (), "127.0.0.1", {}),
    ("depstech", "depstech", (), "127.0.0.1", {}),
    ("appotech", "appotech", (), "127.0.0.1", {}),
    ("mjpeg", "mjpeg", ("8081",), "127.0.0.1", {}),
    ("mjpeg", "snapshot", ("8080",), "127.0.0.1", {}),
    ("novatek", "novatek", ("18080", "8192"), "127.0.0.1", {"EARSCOPE_NOVATEK_API_PORT": "18080"}),
]


def e2e(fam, port, sim_name=None, sim_args=(), cam_ip="127.0.0.1", env=None, proto=None):
    """Simulator + real viewer. proto="auto" tests detection too; the label says which."""
    sim_name, proto = sim_name or fam, proto or fam
    label = f"{sim_name}" + (" (auto-detected)" if proto == "auto" else "")
    sim = subprocess.Popen([sys.executable, os.path.join(ROOT, "tests", "fake_cams.py"), sim_name, *sim_args])
    logf = tempfile.TemporaryFile()
    viewer = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "src", "earscope", "ne3web.py"), "--no-browser",
                               "--port", str(port), "--camera-ip", cam_ip, "--protocol", proto],
                              stdout=logf, stderr=subprocess.STDOUT, env={**os.environ, **(env or {})})
    try:
        st = {}
        for _ in range(40):
            time.sleep(0.5)
            try:
                st = json.loads(get(port, "/status"))
                if st.get("state") == "streaming" and st.get("width"):
                    break
            except OSError:
                pass
        ok = st.get("state") == "streaming" and st.get("protocol") == fam
        check(f"{label}: streaming through the viewer", ok)
        if not ok:
            logf.seek(0)
            print("   viewer log:\n   " + logf.read().decode("utf-8", "replace")[-1500:].replace("\n", "\n   "))
        jpg = get(port, "/snapshot.jpg") if st.get("state") == "streaming" else b""
        if fam in ("earfairy", "appotech"):
            check(f"{label}: snapshot is a 1280x720 JPEG", jpg[:2] == b"\xff\xd8" and F.jpeg_dims(jpg) == (1280, 720))
            try:
                import io
                from PIL import Image, ImageChops
                a, b = Image.open(io.BytesIO(jpg)).convert("RGB"), Image.open(io.BytesIO(JPEG)).convert("RGB")
                check(f"{label}: decoded picture identical to the original", ImageChops.difference(a, b).getbbox() is None)
            except ImportError:
                pass
        else:
            check(f"{label}: snapshot is byte-identical to what the simulator sent", jpg == JPEG)
        if sim_name == "itimo":
            time.sleep(1.5)
            logf.seek(0)
            t = logf.read().decode("utf-8", "replace")
            check(f"{label}: picture size read from the JPEG", (st.get("width"), st.get("height")) == (1280, 720))
            check(f"{label}: says what camera it is, without its WiFi password", "FAKE-iTiMO" in t and "secret" not in t)
        check(f"{label}: tilt angle is a number", isinstance(st.get("angle"), (int, float)) and math.isfinite(st["angle"]))
    finally:
        viewer.terminate()
        sim.terminate()
        viewer.wait()
        sim.wait()


def probe_e2e(port):
    """Light-command probe against the simulator (which echoes unknown commands)."""
    sim = subprocess.Popen([sys.executable, os.path.join(ROOT, "tests", "fake_cams.py"), "jegoat"])
    logf = tempfile.TemporaryFile()
    viewer = subprocess.Popen([sys.executable, "-u", os.path.join(ROOT, "src", "earscope", "ne3web.py"), "--no-browser",
                               "--port", str(port), "--camera-ip", "127.0.0.1", "--protocol", "jegoat"],
                              stdout=logf, stderr=subprocess.STDOUT)
    def post(q):
        rq = urllib.request.Request(f"http://127.0.0.1:{port}{q}", method="POST", headers={"X-EarScope": "1"})
        try:
            return urllib.request.urlopen(rq, timeout=5).status
        except urllib.error.HTTPError as e:
            return e.code
    def log_text():
        return "\n".join(str(x[-1] if isinstance(x, list) else x) for x in json.loads(get(port, "/log?after=0"))["lines"])
    try:
        for _ in range(40):
            time.sleep(0.5)
            try:
                if json.loads(get(port, "/status")).get("state") == "streaming":
                    break
            except OSError:
                pass
        post("/probe?a=raw&hex=" + urllib.parse.quote("30 01 01"))
        time.sleep(1)
        t = log_text()
        check("probe: raw command sent and the camera's reply logged", "[probe] raw 30 01 01" in t and "camera replied: ee 30 01 01" in t)
        post("/probe?a=start")
        time.sleep(3.5)
        st = json.loads(get(port, "/status"))
        t = log_text()
        check("probe: sweep running, one numbered command at a time", st.get("probing") is True and "#1 30 00 01" in t and "#2 30 00 00" in t)
        post("/probe?a=mark")
        time.sleep(0.5)
        t = log_text()
        check("probe: 'Light changed!' stops the sweep and lists the last commands",
              json.loads(get(port, "/status")).get("probing") is False and "LIGHT CHANGED" in t)
        check("probe: all telemetry fields logged", "every field" in t and "BK7231U" in t)
    finally:
        viewer.terminate(); sim.terminate(); viewer.wait(); sim.wait()


def one_viewer_e2e(port):
    """A camera that serves one viewer at a time, and holds on to it: scope off and on, viewer closed,
    crashed, restarted. Each must give a picture again within a few seconds."""
    args = [sys.executable, "-u", os.path.join(ROOT, "src", "earscope", "ne3web.py"), "--no-browser", "--port", str(port),
            "--camera-ip", "127.0.0.1"]
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}

    def start(what):
        return subprocess.Popen(what, **quiet)

    def picture(label, limit=8):
        t = time.time()
        while time.time() - t < limit:
            try:
                if json.loads(get(port, "/status"))["connected"]:
                    return check(f"one-viewer camera: {label} ({time.time() - t:.1f} s)", True)
            except OSError:
                pass
            time.sleep(0.2)
        check(f"one-viewer camera: {label}", False)
    cam = [sys.executable, os.path.join(ROOT, "tests", "fake_cams.py"), "itimo-hold"]
    sim, viewer = start(cam), start(args)
    try:
        picture("first start")
        sim.terminate()
        sim.wait()
        time.sleep(12)
        sim = start(cam)
        picture("scope switched off and on")
        viewer.terminate()
        viewer.wait()
        viewer = start(args)
        picture("viewer closed and reopened")
        time.sleep(1)
        viewer.kill()
        viewer.wait()
        viewer = start(args)
        picture("viewer crashed and reopened")
        rq = urllib.request.Request(f"http://127.0.0.1:{port}/restart", method="POST", headers={"X-EarScope": "1"})
        urllib.request.urlopen(rq, timeout=5)
        time.sleep(2)
        picture("Restart service")
    finally:
        viewer.terminate(); sim.terminate(); viewer.wait(); sim.wait()


def main():
    only_unit = len(sys.argv) > 1 and sys.argv[1] == "unit"
    unit()
    unit_microscopes()
    if not only_unit:
        for i, fam in enumerate(F.FAMILIES[:4]):
            e2e(fam, 8210 + i)
        port = 8230
        for proto in ("fixed", "auto"):                      # named protocol, then full auto-detection
            for fam, sim, args, ip, env in NEW_CASES:
                port += 1
                e2e(fam, port, sim, args, ip, env, "auto" if proto == "auto" else fam)
        probe_e2e(8290)
        one_viewer_e2e(8295)
    bad = [n for n, ok in results if not ok]
    print("RESULT:", "PASS" if not bad else "FAIL: " + ", ".join(bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
