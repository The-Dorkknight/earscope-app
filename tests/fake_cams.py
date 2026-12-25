# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Simulated ear cameras for the families in src/earscope/families.py.

Each simulator answers the way the published protocol descriptions say the real
camera does and streams tests/testpattern.jpg. They are written from the same
descriptions as the viewer code, so they prove the code is self-consistent, NOT
that it matches real hardware.

    python3 tests/fake_cams.py wifiview|itimo|i4season|jegoat|earfairy
    python3 tests/fake_cams.py jhcmd|borescope|depstech|appotech|mjpeg|snapshot|novatek
"""
import json
import os
import select
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
JPEG = open(os.path.join(HERE, "testpattern.jpg"), "rb").read()


def dims(jpeg=JPEG):
    i = 2
    while i < len(jpeg):
        m = jpeg[i + 1]
        if m == 0xC0:
            h, w = struct.unpack_from(">HH", jpeg, i + 5)
            return w, h
        i += 2 + struct.unpack_from(">H", jpeg, i + 2)[0]


W, H = dims()


def udp(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    return s


def chunks(data, n=1400):
    return [data[i:i + n] for i in range(0, len(data), n)]


# --- Wifiview ("Xylla" 8032, iTiMO 8031) ------------------------------------
def wifiview(port=8032, itimo=False, hold=0):
    """itimo: like the real iTiMO - no picture size in the header, a frame counter in byte 2,
    and here also packets out of order and sent twice.
    hold: serves one viewer (address + port) at a time, and lets go only after `hold` seconds
    of silence from it or a stop command. Prints STREAM when it starts serving a viewer."""
    s = udp(port)
    ctl = udp(50000) if itimo else None
    peer, n, last, heard = None, 0, 0.0, 0.0
    while True:
        while select.select([s], [], [], 0.01)[0]:
            d, a = s.recvfrom(2048)
            if d[:4] == b"\x99\x99\x02\x00" and a == peer:
                peer = None
            if d[:4] == b"\x99\x99\x01\x00":
                if not hold or peer is None or time.time() - heard > hold:
                    if a != peer:
                        print("STREAM to", a[1], flush=True)
                    peer = a
                if a == peer:
                    heard = time.time()
            if peer and time.time() - last > 0.05:
                break
        if ctl and select.select([ctl], [], [], 0)[0]:
            d, a = ctl.recvfrom(2048)
            if d[:4] == b"\x99\x99\x60\x10":
                j = b'{"model":"FAKE-iTiMO","cam_brightness":50,"wifi_pwd":"secret"}'
                ctl.sendto(d[:12] + struct.pack("<IQ", len(j), 0) + j, a)
        if peer and time.time() - last > 0.05:
            last, n = time.time(), n + 1
            acc = ((512 + n % 50) << 20) | (100 << 10) | 300       # packed 3 x 10 bits
            w, h, count = (0, 0, n % 256) if itimo else (W, H, 1)
            pk = [struct.pack("<BBBBIHHHHII", 0x66, 1, count, 0, len(JPEG), w, h, k, len(c), acc, 0) + c
                  for k, c in enumerate(chunks(JPEG))]
            if itimo:
                pk[4], pk[5] = pk[5], pk[4]
                pk.insert(9, pk[8])
            for x in pk:
                s.sendto(x, peer)


# --- i4season ("Soulear") ----------------------------------------------------
I4_MAGIC = 0xFFEEFFEE


def i4_reply(seq, cmd, payload=b""):
    return struct.pack("<IHHBBH", I4_MAGIC, seq, cmd, 1, 0, len(payload)) + payload


def i4season():
    ctl, vctl = udp(10005), udp(10006)
    vid = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer, pkt_seq, fid, last = None, 0, 0, 0.0
    info = bytearray(0x80)
    for off, text in ((1, "YPC"), (0x21, "BK7231U-XRH-FBPRO"), (0x41, "HKV41B"), (0x51, "Soulear-12345")):
        info[off:off + len(text)] = text.encode()
    info[0x77:0x79] = struct.pack("<H", 80 << 9)                  # battery 80 %
    while True:
        for s in select.select([ctl, vctl], [], [], 0.01)[0]:
            d, a = s.recvfrom(2048)
            magic, seq, cmd = struct.unpack_from("<IHH", d, 0)
            if magic != I4_MAGIC:
                continue
            if cmd == 1:
                s.sendto(i4_reply(seq, 1, bytes(info)), a)
            elif cmd == 4:
                pic_port, _, _ = struct.unpack_from("<HHI", d, 12)
                peer = (a[0], pic_port)
                s.sendto(i4_reply(seq, 4), a)
        if peer and time.time() - last > 0.05:
            last, fid = time.time(), (fid + 1) & 0xFF
            parts = chunks(JPEG)
            for k, c in enumerate(parts):
                final = k == len(parts) - 1
                g = (100 << 10) | 100                                 # y = z = 100: roll 45 degrees
                hdr = struct.pack("<BBBBBBIHhh", 1, pkt_seq & 0xFF, fid, 1 if final else 0, len(parts), 1, g, 0xABCD, W, H)
                vid.sendto(hdr + c + (bytes(8) if final else b""), peer)
                pkt_seq += 1


# --- JEGOAT ("softish-xxxxxx") -------------------------------------------------
def jegoat():
    v, c = udp(61501), udp(61500)
    peer, fid, last = None, 0, 0.0
    while True:
        for s in select.select([v, c], [], [], 0.01)[0]:
            d, a = s.recvfrom(2048)
            if s is v and d == b"\x20\x01":
                peer = a
            elif s is v and d == b"\x20\x02":
                peer = None
            elif s is c and d[:2] != b"\x10\x01":
                c.sendto(b"\xee" + d, a)                      # unknown command: echo it so the probe test can see it
            elif s is c and d == b"\x10\x01":
                c.sendto(b"\x10\x01" + json.dumps({"battery_percentage": 77, "battery_charging": False,
                                                    "device_chip": "BK7231U", "device_version": 41}).encode(), a)
        if peer and time.time() - last > 0.05:
            last, fid = time.time(), (fid + 1) & 0xFF
            parts = chunks(JPEG, 1000)
            for k, p in enumerate(parts):
                hdr = struct.pack("<BBBf", fid, k, len(parts), 30.0) + bytes(17)
                v.sendto(hdr + p, peer)


# --- EarFairy ("Cooleer_xxxxxx"): RTSP + RTP/JPEG + UDP 7099 -----------------------
def jpeg_parts(jpeg=JPEG):
    """(type, [qtable0, qtable1], scan data) of a baseline JPEG."""
    qt, typ, i = [], 1, 2
    while True:
        m, ln = jpeg[i + 1], struct.unpack_from(">H", jpeg, i + 2)[0]
        if m == 0xDB:
            qt.append(jpeg[i + 5:i + 4 + ln - 1 + 1][:64])
        elif m == 0xC0:
            typ = 0 if jpeg[i + 11] == 0x21 else 1                # component 1 sampling
        elif m == 0xDA:
            return typ, qt, jpeg[i + 2 + ln:jpeg.rindex(b"\xff\xd9")]
        i += 2 + ln


def rtp_packets(seq, ts, jpeg=JPEG, mtu=1300):
    """RFC 2435 packets for one frame, Q = 255 with the tables in the first one."""
    typ, qt, scan = jpeg_parts(jpeg)
    out, off = [], 0
    while off < len(scan):
        first = off == 0
        body = scan[off:off + mtu - (132 if first else 0)]
        head = bytes([0]) + off.to_bytes(3, "big") + bytes([typ, 255, W // 8, H // 8])
        if first:
            head += bytes([0, 0]) + struct.pack(">H", 128) + b"".join(qt)
        last = off + len(body) >= len(scan)
        rtp = struct.pack(">BBHII", 0x80, 26 | (0x80 if last else 0), (seq + len(out)) & 0xFFFF, ts, 0x1234)
        out.append(rtp + head + body)
        off += len(body)
    return out


def earfairy(with_control=True):
    ctl = udp(7099) if with_control else None
    tcp = socket.socket()
    tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    tcp.bind(("0.0.0.0", 7070))
    tcp.listen(2)

    def stream(dst):
        out, seq, ts = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), 0, 0
        while True:
            for p in rtp_packets(seq, ts):
                out.sendto(p, dst)
            seq, ts = seq + 40, ts + 6000
            time.sleep(0.07)

    def session(conn, ip):
        buf, dst = b"", None
        while True:
            try:
                d = conn.recv(4096)
            except OSError:
                return
            if not d:
                return
            buf += d
            while b"\r\n\r\n" in buf:
                head, _, buf = buf.partition(b"\r\n\r\n")
                lines = head.decode().split("\r\n")
                method = lines[0].split()[0]
                hdr = {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
                extra, body = "", ""
                if method == "DESCRIBE":
                    body = ("v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=cam\r\nt=0 0\r\n"
                            "m=video 0 RTP/AVP 26\r\na=control:track0\r\n")
                    extra = "Content-Type: application/sdp\r\n"
                elif method == "SETUP":
                    port = int(hdr["transport"].split("client_port=")[1].split("-")[0])
                    dst = (ip, port)
                    extra = f"Session: 12345678;timeout=60\r\nTransport: {hdr['transport']}\r\n"
                elif method == "PLAY" and dst:
                    threading.Thread(target=stream, args=(dst,), daemon=True).start()
                resp = (f"RTSP/1.0 200 OK\r\nCSeq: {hdr.get('cseq', 0)}\r\n{extra}"
                        f"Content-Length: {len(body)}\r\n\r\n{body}")
                conn.sendall(resp.encode())

    def control():
        while True:
            d, a = ctl.recvfrom(64)
            if d == b"\x01\x01":
                ctl.sendto(bytes([0, 45, 80, 0x5A, 0, 0, 0, 0]), a)

    if ctl:
        threading.Thread(target=control, daemon=True).start()
    while True:
        conn, a = tcp.accept()
        threading.Thread(target=session, args=(conn, a[0]), daemon=True).start()


# --- JHCMD (MaxSee / MAX-VIEW microscopes) -----------------------------------
# The real camera is 192.168.29.1 and answers on the client's port 20000. On one
# machine the simulator takes 127.0.0.2 and the viewer (bound to all addresses)
# is 127.0.0.1, so the test starts the viewer with --camera-ip 127.0.0.2.
def jhcmd(ip="127.0.0.2", client="127.0.0.1"):
    cmd = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    cmd.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    cmd.bind((ip, 20000))
    vid = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    vid.bind((ip, 0))
    streaming, last, fno = False, 0.0, 0
    while True:
        if select.select([cmd], [], [], 0.01)[0]:
            d, a = cmd.recvfrom(256)
            if d[:5] == b"JHCMD":
                if d[5:7] == b"\x20\x00":
                    info = bytearray(105)
                    info[:7] = b"JHCMD\x20\x00"
                    info[7] = 0x61
                    info[24:30] = b"YPC320"
                    cmd.sendto(bytes(info), (client, 20000))
                elif d[5:7] == b"\xd0\x01":
                    streaming = True
                elif d[5:7] == b"\xd0\x02":
                    streaming = False
        if streaming and time.time() - last > 0.06:
            last, fno = time.time(), fno + 1
            body = b"\x00" * 16 + JPEG                      # the 16-byte block of its own in packet 0
            body += b"\x00" * 7                             # zero padding after the end of the JPEG
            parts = chunks(body, 1442)
            pkts = [struct.pack("<HBBI", 1, len(parts), i, 0x1402) + c for i, c in enumerate(parts)]
            if len(pkts) > 4:
                pkts[2], pkts[3] = pkts[3], pkts[2]          # the real one reorders packets
            for p in pkts:
                vid.sendto(p, (client, 10900))


# --- Borescopes (Depstech and friends) ----------------------------------------
def flip_mid(jpeg):
    b = bytearray(jpeg)
    b[len(b) // 2] ^= 0xFF
    return bytes(b)


def borescope(port=7060, host="0.0.0.0"):
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(2)

    def serve(conn):
        n = 0
        try:
            while True:
                n += 1
                hdr = bytearray(32)
                struct.pack_into("<I", hdr, 4, len(JPEG))        # size at 13 = 9 (tag) + 4
                struct.pack_into("<II", hdr, 24, 1920, 1080)     # the dimensions it claims (wrong)
                data = b"BoundaryS" + bytes(hdr) + flip_mid(JPEG) + b"BoundaryE"
                for i in range(0, len(data), 1460):
                    conn.sendall(data[i:i + 1460])
                time.sleep(0.07)
        except OSError:
            pass

    while True:
        conn, _ = srv.accept()
        threading.Thread(target=serve, args=(conn,), daemon=True).start()


def depstech_index(frame, size):
    return ((((frame ^ size) + (size | 1)) & 0xFFFFFFFF) ^ size) % size


def depstech(port=8030):
    s = udp(port)
    peer, frame, last = None, 0, 0.0
    while True:
        if select.select([s], [], [], 0.01)[0]:
            d, a = s.recvfrom(256)
            if d[:3] == b"\x99\x99\x01":
                peer = a
        if peer and time.time() - last > 0.07:
            last, frame = time.time(), frame + 1
            b = bytearray(JPEG)
            b[depstech_index(frame, len(b))] ^= 0xFF
            for k, c in enumerate(chunks(bytes(b), 0x56E)):
                hdr = bytearray(0x33)
                hdr[0], hdr[2] = 0x66, 3
                struct.pack_into("<I", hdr, 0x1D, len(JPEG))
                struct.pack_into("<H", hdr, 0x21, k + 1)
                struct.pack_into("<I", hdr, 0x27, frame)
                s.sendto(bytes(hdr) + c, peer)


# --- MJPEG over HTTP (ESP32-CAM / mjpg-streamer style) and Novatek -------------
def mjpeg_server(port, path_ok, ready=lambda: True, on_request=None, host="0.0.0.0"):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if on_request and on_request(self.path):
                return
            if not path_ok(self.path):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace;boundary=frame123")
            self.end_headers()
            try:
                while not ready():
                    time.sleep(0.1)
                while True:
                    self.wfile.write(b"--frame123\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(JPEG)
                                     + JPEG + b"\r\n")
                    self.wfile.flush()
                    time.sleep(0.07)
            except OSError:
                pass

    ThreadingHTTPServer((host, port), H).serve_forever()


def mjpeg(port=8081):
    mjpeg_server(port, lambda p: p.startswith("/?action=stream"))


def snapshot(port=8080):
    """A camera that only serves single pictures (mjpg-streamer's ?action=snapshot)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if not self.path.startswith("/?action=snapshot"):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg")
            self.send_header("Content-Length", str(len(JPEG)))
            self.end_headers()
            self.wfile.write(JPEG)

    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


def novatek(api_port=18080, stream_port=8192):
    """Novatek-style: a web API on one port, MJPEG on 8192. This one only serves
    video after being told mode 1 (a guess at the real behaviour, so the viewer's
    try-both logic gets exercised)."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    state = {"mode": None}

    class Api(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if not self.path.startswith("/?custom=1&cmd="):
                self.send_error(404)
                return
            cmd = self.path.split("cmd=")[1].split("&")[0]
            if cmd == "3001":
                state["mode"] = self.path.split("par=")[1]
            body = f'<?xml version="1.0" ?><Function><Cmd>{cmd}</Cmd><Status>0</Status></Function>'.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/xml")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    threading.Thread(target=lambda: ThreadingHTTPServer(("0.0.0.0", api_port), Api).serve_forever(), daemon=True).start()
    mjpeg_server(stream_port, lambda p: p == "/", ready=lambda: state["mode"] == "1")


SIMS = {"wifiview": wifiview, "itimo": lambda: wifiview(8031, True), "itimo-hold": lambda: wifiview(8031, True, 60), "i4season": i4season, "jegoat": jegoat, "earfairy": earfairy,
        "jhcmd": jhcmd, "borescope": borescope, "depstech": depstech, "appotech": lambda: earfairy(False),
        "mjpeg": mjpeg, "snapshot": snapshot, "novatek": novatek}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in SIMS:
        sys.exit(__doc__)
    args = sys.argv[2:]
    SIMS[sys.argv[1]](*[int(x) if x.isdigit() else x for x in args])
