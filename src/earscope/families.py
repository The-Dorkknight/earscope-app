# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""
families.py - the other WiFi ear-camera families, plus the Bluetooth "wake".

ne3web.py speaks the two protocols the author could test on real hardware
(NE3 and NE7). This module adds the families whose protocols other people have
published (see THIRD_PARTY.md and DESIGN_NOTES.md for credits):

  wifiview   "Xylla" / iTiMO / Y38 scopes   UDP 8032 (iTiMO: 8031), open WiFi
  i4season   "Soulear" / Beken BK7231U      UDP 10005 + 10006, open WiFi
  jegoat     "softish-xxxxxx" / EarVision   UDP 61501 + 61500, WPA2 WiFi that
                                            stays hidden until a Bluetooth read
  earfairy   "Cooleer_xxxxxx"               RTSP :7070 (MJPEG over RTP) + UDP 7099

microscopes.py adds the microscope / borescope / endoscope families (JHCMD,
Depstech, Appotech, MJPEG over HTTP, Novatek) and registers them here.

Everything here is written from the published protocol descriptions only and
has been tested against the simulators in tests/, NOT against real cameras.
Pure standard library, except the optional Bluetooth step, which needs `bleak`.
"""
import asyncio
import collections
import json
import math
import os
import random
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time

FAMILIES = ("wifiview", "i4season", "jegoat", "earfairy")

# Candidate scope addresses to probe in addition to the gateway / forced one.
DEFAULT_IPS = ("192.168.0.10", "192.168.10.123", "192.168.1.1")


def ui_angle(roll):
    """The page adds 90 degrees (NE3 convention); NE7-style sources give roll
    directly, so hand over roll - 90."""
    return roll - 90.0


def jpeg_dims(jpeg):
    """(width, height) from the first SOFn marker, or (0, 0)."""
    i = 2
    while i + 9 < len(jpeg):
        if jpeg[i] != 0xFF:
            i += 1
            continue
        m = jpeg[i + 1]
        if m in (0xC0, 0xC1, 0xC2):
            h, w = struct.unpack_from(">HH", jpeg, i + 5)
            return w, h
        if m in (0xD8, 0x01) or 0xD0 <= m <= 0xD7:
            i += 2
            continue
        i += 2 + struct.unpack_from(">H", jpeg, i + 2)[0]
    return 0, 0


def trim_after_eoi(data):
    """Cut zero padding after the last end-of-image marker."""
    e = data.rfind(b"\xff\xd9")
    return data if e < 0 or e + 2 == len(data) else data[:e + 2]


# ---------------------------------------------------------------------------
# Wifiview family ("Xylla", iTiMO, Y38): UDP, open WiFi
# ---------------------------------------------------------------------------
WV_PORTS = (8032, 8031)          # 8032 = Xylla / Y38, 8031 = iTiMO
WV_INFO_PORT = 50000
WV_HEADER = 24


def wifiview_start_packet():
    """24 bytes: 99 99, command u16 LE (1 = start preview), zero padding."""
    return b"\x99\x99\x01\x00" + bytes(20)


def wifiview_stop_packet():
    return b"\x99\x99\x02\x00" + bytes(20)


class WifiviewFilter:
    """Packed 3x10-bit accelerometer word -> roll angle in degrees, held while
    the probe is still (std-dev <= 3 over the last 20 samples)."""

    WINDOW = 20

    def __init__(self):
        self.s = [[], [], []]
        self.last = 0.0

    def update(self, acc):
        if acc >> 31:                      # some units send the angle itself, in 1/1000 degree
            self.last = (acc & 0x3FFFFFFF) / 1000.0 % 360.0
            return self.last
        regs = ((acc >> 20) & 0x3FF, (acc >> 10) & 0x3FF, acc & 0x3FF)
        mags = [1024 - r if r >= 512 else r for r in regs]
        for buf, v in zip(self.s, mags):
            buf.append(v)
            del buf[:-self.WINDOW]
        if len(self.s[0]) < self.WINDOW:
            return self.last
        def sd(b):
            m = sum(b) / len(b)
            return math.sqrt(sum((x - m) ** 2 for x in b) / len(b))
        if not any(sd(b) > 3 for b in self.s) or mags[2] == 0:
            return self.last
        theta = math.atan(mags[1] / mags[2])
        if regs[2] > 512:
            theta = math.pi - theta
        if regs[1] > 512:
            theta = 2 * math.pi - theta
        theta = (theta + math.pi) % (2 * math.pi)
        self.last = math.degrees(theta)
        return self.last


class WifiviewAssembler:
    """24-byte header: 66, position (1 first, 3 middle, 2 last), two bytes that
    one source calls format + flag and the other a frame counter, total size
    u32, width u16, height u16 (both 0 on iTiMO), chunk no u16, chunk length
    u16, packed tilt u32, reserved u32; then the payload.

    Chunks may arrive late, twice or not at all: each frame collects its own
    until it is whole, and a few unfinished ones are kept at a time."""

    MAX = 4 * 1024 * 1024
    KEEP = 4

    def __init__(self):
        self.open = {}                     # (bytes 2-3, total size) -> {chunk no: payload}
        self.packets = self.frames = self.lost = 0

    def feed(self, pkt):
        """-> (data, (w, h), tilt) when a frame is complete."""
        if len(pkt) < WV_HEADER or pkt[0] != 0x66:
            return None
        total, = struct.unpack_from("<I", pkt, 4)
        w, h, seq, clen, acc = struct.unpack_from("<HHHHI", pkt, 8)
        if clen <= 0 or clen + WV_HEADER > len(pkt) or not 0 < total <= self.MAX:
            return None
        self.packets += 1
        body, key = bytes(pkt[WV_HEADER:WV_HEADER + clen]), (bytes(pkt[2:4]), total)
        got = self.open.get(key)
        if got is not None and seq in got:
            if got[seq] == body:
                return None                # the same packet again
            del self.open[key]             # same key, new picture: the old one lost a chunk
            self.lost += 1
            got = None
        if got is None:
            got = self.open[key] = {}
            while len(self.open) > self.KEEP:
                del self.open[next(iter(self.open))]
                self.lost += 1
        got[seq] = body
        have = sum(map(len, got.values()))
        if have < total:
            return None
        del self.open[key]
        if have != total or sorted(got) != list(range(len(got))):
            self.lost += 1
            return None
        self.frames += 1
        return b"".join(got[k] for k in sorted(got)), (w, h), acc


# ---------------------------------------------------------------------------
# i4season family ("Soulear", Beken BK7231U): UDP control + pushed video
# ---------------------------------------------------------------------------
I4_MAGIC = 0xFFEEFFEE
I4_CMD_PORT, I4_VIDEO_CMD_PORT = 10005, 10006
I4_DEVINFO, I4_OPEN_VIDEO = 0x0001, 0x0004


def i4_request(seq, cmd, payload=b""):
    """12-byte LE header: magic u32, seq u16, command u16, 1, 0, length u16."""
    return struct.pack("<IHHBBH", I4_MAGIC, seq & 0xFFFF, cmd, 1, 0, len(payload)) + payload


def i4_parse_reply(buf):
    """-> (seq, cmd, status, payload) or None."""
    if len(buf) < 12 or struct.unpack_from("<I", buf, 0)[0] != I4_MAGIC:
        return None
    seq, cmd = struct.unpack_from("<HH", buf, 4)
    return seq, cmd, buf[9], buf[12:]


def i4_open_video_payload(pic_port, client_id):
    return struct.pack("<HHI", pic_port, 0, client_id & 0xFFFFFFFF)


def _cstr(b, off, n):
    return b[off:off + n].split(b"\0", 1)[0].decode("latin-1").strip()


def i4_parse_devinfo(p):
    """0x80-byte payload: vendor @1 (32), product @0x21 (32), firmware @0x41
    (16), ssid @0x51 (32), status word @0x77 whose bits 9..15 are the battery %."""
    if len(p) < 0x80:
        return None
    status = p[0x77] | (p[0x78] << 8)
    return {"vendor": _cstr(p, 0x01, 32), "product": _cstr(p, 0x21, 32),
            "firmware": _cstr(p, 0x41, 16), "ssid": _cstr(p, 0x51, 32),
            "battery": min(100, status >> 9)}


def _i4_axis(g, shift, sign_bit):
    mag = (g >> shift) & 0x1FF
    return -mag if (g >> sign_bit) & 1 else mag


def i4_roll(g):
    """Roll in degrees [0, 360) from the packed sample, or None if undefined."""
    y, z = _i4_axis(g, 10, 19), _i4_axis(g, 0, 9)
    if y == 0 and z == 0:
        return None
    return (math.degrees(math.atan2(y, z)) + 360.0) % 360.0


class I4Assembler:
    """Chunks have no index, only a global sequence number; a gap or a chunk
    count that doesn't match drops the frame. 16-byte header (type 1) or
    28-byte header (type 6): type, seq, frame id, last flag, chunk count, flags
    (bit 0 = accelerometer present), g-sensor u32, mac(2), width i16, height i16."""

    def __init__(self):
        self.frame_id, self.last_seq, self.broken, self.chunks = -1, -1, False, []

    def feed(self, pkt):
        """-> (jpeg, gsensor|None, (w, h)) when a frame is complete."""
        hs = {1: 16, 6: 28}.get(pkt[0] if pkt else None)
        if hs is None or len(pkt) < hs:
            return None
        seq, fid, last, count, flags = pkt[1], pkt[2], pkt[3] != 0, pkt[4], pkt[5]
        if fid != self.frame_id:
            self.frame_id, self.chunks, self.broken = fid, [], False
        elif seq != (self.last_seq + 1) & 0xFF:
            self.broken = True
        self.last_seq = seq
        self.chunks.append(bytes(pkt[hs:]))
        if not last:
            return None
        data = b"".join(self.chunks) if (not self.broken and len(self.chunks) == count) else None
        self.frame_id, self.chunks = -1, []
        if not data or data[:2] != b"\xff\xd8":
            return None
        g = struct.unpack_from("<I", pkt, 6)[0] if flags & 1 else None
        return trim_after_eoi(data), g, struct.unpack_from("<hh", pkt, 12)


# ---------------------------------------------------------------------------
# JEGOAT family ("softish-xxxxxx", EarVision): UDP, WPA2, hidden until BLE read
# ---------------------------------------------------------------------------
JG_VIDEO_PORT, JG_CONTROL_PORT = 61501, 61500
JG_HEADER = 24


class JegoatAssembler:
    """24-byte header: frame id, chunk no (0-based), chunk count, angle f32 LE
    (bytes 3-6), 16 unused bytes; then raw JPEG data. A frame is emitted once
    every chunk is present; incomplete frames are dropped."""

    MIN_FRAME = 1000

    def __init__(self):
        self.fid, self.expected, self.chunks, self.angle = -1, 0, {}, 0.0

    def _flush(self):
        if not self.chunks or self.expected <= 0 or len(self.chunks) != self.expected:
            self.chunks, self.fid = {}, -1
            return None
        data = b"".join(self.chunks[k] for k in sorted(self.chunks))
        angle = self.angle
        self.chunks, self.fid = {}, -1
        if not data.endswith(b"\xff\xd9"):
            data += b"\xff\xd9"
        return (data, angle) if len(data) >= self.MIN_FRAME else None

    def feed(self, pkt):
        """-> (jpeg, angle_degrees) when a frame is complete."""
        if len(pkt) < JG_HEADER:
            return None
        fid, seq, total = pkt[0], pkt[1], pkt[2]
        angle, = struct.unpack_from("<f", pkt, 3)
        payload = bytes(pkt[JG_HEADER:])
        if seq == 0:
            prev = self._flush()
            self.fid, self.expected, self.angle = fid, total, angle
            self.chunks = {0: payload}
            return prev or (self._flush() if total <= 1 else None)
        if fid != self.fid or self.fid < 0:
            prev = self._flush()
            self.fid, self.chunks = -1, {}
            return prev
        self.chunks[seq] = payload
        if len(self.chunks) >= self.expected > 0:
            return self._flush()
        return None


JG_COMPANY_ID = 0x270F
JG_KNOCK_SERVICE = "00009900-0000-1000-8000-00805f9b34fb"
JG_KNOCK_CHAR = "00000099-0000-1000-8000-00805f9b34fb"


def jegoat_from_advert(name, manufacturer_data):
    """Parse a BLE advertisement. manufacturer_data maps company id -> bytes
    (the payload after the id), as `bleak` delivers it. The payload is a 6-byte
    build time then the 6-byte WiFi BSSID; the WPA2 password is the BSSID as 12
    lowercase hex characters. -> dict or None."""
    p = (manufacturer_data or {}).get(JG_COMPANY_ID)
    if not name or p is None or len(p) < 12:
        return None
    b = bytes(p[6:12])
    return {"ssid": name, "bssid": ":".join(f"{x:02X}" for x in b), "password": b.hex()}


# ---------------------------------------------------------------------------
# EarFairy family ("Cooleer_xxxxxx"): RTSP + RTP/JPEG (RFC 2435) + UDP 7099
# ---------------------------------------------------------------------------
EF_RTSP_PORT, EF_CONTROL_PORT, EF_PATH = 7070, 7099, "/webcam"

# Annex K Huffman tables as four DHT segments (copied from ne3web.py)
HUFFMAN = bytes.fromhex(
    "ffc4001f0000010501010101010100000000000000000102030405060708090a0bffc400b51000020103030204030505"
    "04040000017d01020300041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718"
    "191a25262728292a3435363738393a434445464748494a535455565758595a636465666768696a737475767778797a83"
    "8485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6"
    "d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9faffc4001f0100030101010101010101010000000000000102"
    "030405060708090a0bffc400b51100020102040403040705040400010277000102031104052131061241510761711322"
    "328108144291a1b1c109233352f0156272d10a162434e125f11718191a262728292a35363738393a434445464748494a"
    "535455565758595a636465666768696a737475767778797a82838485868788898a92939495969798999aa2a3a4a5a6a7"
    "a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae2e3e4e5e6e7e8e9eaf2f3f4f5f6f7f8f9fa"
)
_LUMA = [16, 11, 10, 16, 24, 40, 51, 61, 12, 12, 14, 19, 26, 58, 60, 55,
         14, 13, 16, 24, 40, 57, 69, 56, 14, 17, 22, 29, 51, 87, 80, 62,
         18, 22, 37, 56, 68, 109, 103, 77, 24, 35, 55, 64, 81, 104, 113, 92,
         49, 64, 78, 87, 103, 121, 120, 101, 72, 92, 95, 98, 112, 100, 103, 99]
_CHROMA = [17, 18, 24, 47, 99, 99, 99, 99, 18, 21, 26, 66, 99, 99, 99, 99,
           24, 26, 56, 99, 99, 99, 99, 99, 47, 66, 99, 99, 99, 99, 99, 99] + [99] * 32


def _zigzag():
    order = sorted(((r, c) for r in range(8) for c in range(8)),
                   key=lambda rc: (rc[0] + rc[1], rc[1] if (rc[0] + rc[1]) % 2 == 0 else rc[0]))
    return [r * 8 + c for r, c in order]


_ZZ = _zigzag()


def rtp_quant_tables(q):
    """RFC 2435 appendix A: standard tables scaled by Q (1..99), zigzag order."""
    q = max(1, min(99, q))
    f = 5000 // q if q < 50 else 200 - 2 * q
    def scale(t):
        return bytes(max(1, min(255, (t[i] * f + 50) // 100)) for i in _ZZ)
    return [scale(_LUMA), scale(_CHROMA)]


def rtp_jpeg_header(typ, w, h, tables, dri=0):
    out = bytearray(b"\xff\xd8")
    for i, t in enumerate(tables):
        out += b"\xff\xdb\x00\x43" + bytes([i]) + t
    samp = 0x21 if typ == 0 else 0x22          # type 0 = 4:2:2, type 1 = 4:2:0
    out += b"\xff\xc0\x00\x11\x08" + struct.pack(">HH", h, w)
    out += bytes([3, 1, samp, 0, 2, 0x11, 1, 3, 0x11, 1])
    out += HUFFMAN
    if dri:
        out += b"\xff\xdd\x00\x04" + struct.pack(">H", dri)
    out += bytes.fromhex("ffda000c03010002110311003f00")
    return bytes(out)


class RtpJpeg:
    """RFC 2435 depacketizer. feed() takes one whole RTP packet and returns a
    complete JPEG on the marker packet; frames with a missing fragment are
    dropped."""

    def __init__(self):
        self.reset()
        self.qcache = {}

    def reset(self):
        self.scan, self.expect, self.started = bytearray(), 0, False
        self.meta = None

    def feed(self, pkt):
        if len(pkt) < 12 or pkt[0] >> 6 != 2 or (pkt[1] & 0x7F) != 26:
            return None
        marker = bool(pkt[1] & 0x80)
        pos = 12 + 4 * (pkt[0] & 0x0F)
        if pkt[0] & 0x10 and len(pkt) >= pos + 4:
            pos += 4 + 4 * struct.unpack_from(">H", pkt, pos + 2)[0]
        end = len(pkt) - (pkt[-1] if pkt[0] & 0x20 else 0)
        pl = pkt[pos:end]
        if len(pl) < 8:
            return None
        off = int.from_bytes(pl[1:4], "big")
        typ, q, w, h = pl[4], pl[5], pl[6] * 8, pl[7] * 8
        cur, dri = 8, 0
        if 64 <= typ <= 127:
            if len(pl) < cur + 4:
                return None
            dri = struct.unpack_from(">H", pl, cur)[0]
            cur += 4
        tables = None
        if q >= 128 and off == 0:
            if len(pl) < cur + 4:
                return None
            qlen = struct.unpack_from(">H", pl, cur + 2)[0]
            cur += 4
            if qlen:
                raw = pl[cur:cur + qlen]
                if len(raw) < 128:
                    return None
                tables = [bytes(raw[:64]), bytes(raw[64:128])]
                self.qcache[q] = tables
                cur += qlen
            else:
                tables = self.qcache.get(q)
        if off == 0:
            self.reset()
            self.started = True
            self.meta = (typ & 0x3F, w, h, tables or (rtp_quant_tables(q) if q < 128 else None), dri)
        elif not self.started or off != self.expect:
            self.reset()
            return None
        self.scan += pl[cur:]
        self.expect = off + len(pl) - cur
        if not marker:
            return None
        typ, w, h, tables, dri = self.meta
        scan = bytes(self.scan)
        self.reset()
        if tables is None:
            return None
        if not scan.endswith(b"\xff\xd9"):
            scan += b"\xff\xd9"
        return rtp_jpeg_header(typ, w, h, tables, dri) + scan


class RtspError(Exception):
    pass


class RtspClient:
    """Just enough RTSP to PLAY a UDP-unicast JPEG stream: OPTIONS, DESCRIBE,
    SETUP, PLAY (then OPTIONS as a keepalive, TEARDOWN at the end)."""

    def __init__(self, ip, port, path, timeout=3.0, sock=None):
        self.url = f"rtsp://{ip}:{port}{path}"
        self.sock = sock or socket.create_connection((ip, port), timeout)
        self.sock.settimeout(timeout)
        self.cseq, self.session, self.buf = 0, None, b""

    def _read(self):
        while b"\r\n\r\n" not in self.buf:
            d = self.sock.recv(4096)
            if not d:
                raise RtspError("connection closed")
            self.buf += d
        head, _, rest = self.buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split()[1])
        hdr = {}
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            hdr[k.strip().lower()] = v.strip()
        n = int(hdr.get("content-length", 0))
        while len(rest) < n:
            d = self.sock.recv(4096)
            if not d:
                raise RtspError("connection closed")
            rest += d
        self.buf = rest[n:]
        return status, hdr, rest[:n].decode("latin-1")

    def request(self, method, url=None, headers=()):
        self.cseq += 1
        extra = "".join(f"{h}\r\n" for h in headers)
        if self.session and method != "SETUP":
            extra += f"Session: {self.session}\r\n"
        self.sock.sendall(f"{method} {url or self.url} RTSP/1.0\r\nCSeq: {self.cseq}\r\n"
                          f"User-Agent: earscope\r\n{extra}\r\n".encode())
        status, hdr, body = self._read()
        if status != 200:
            raise RtspError(f"{method} -> {status}")
        return hdr, body

    def handshake(self, rtp_port):
        self.request("OPTIONS")
        hdr, sdp = self.request("DESCRIBE", headers=["Accept: application/sdp"])
        control, in_video = self.url, False
        for ln in sdp.splitlines():
            if ln.startswith("m="):
                in_video = ln.startswith("m=video")
            elif in_video and ln.startswith("a=control:"):
                c = ln.split(":", 1)[1].strip()
                control = c if c.startswith("rtsp://") else (self.url if c == "*" else self.url.rstrip("/") + "/" + c)
        hdr, _ = self.request("SETUP", control, [f"Transport: RTP/AVP;unicast;client_port={rtp_port}-{rtp_port + 1}"])
        self.session = hdr.get("session", "").split(";")[0] or None
        if not self.session:
            raise RtspError("SETUP gave no session")
        self.request("PLAY", headers=["Range: npt=0.000-"])

    def close(self):
        try:
            if self.session:
                self.cseq += 1
                self.sock.sendall(f"TEARDOWN {self.url} RTSP/1.0\r\nCSeq: {self.cseq}\r\nSession: {self.session}\r\n\r\n".encode())
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def earfairy_rotation(t):
    """Telemetry byte 0 = high bit, byte 1 = signed low byte; add 255 when the
    high bit is set or the low byte is negative. Byte 2: battery 1..100, 101 =
    charging. -> (degrees, battery)."""
    if len(t) < 3:
        return None
    lo = t[1] - 256 if t[1] > 127 else t[1]
    deg = lo + 255 if ((t[0] & 1) or lo < 0) else lo
    return deg % 360, t[2]


# ---------------------------------------------------------------------------
# Runtime: one class per family, one shared loop
# ---------------------------------------------------------------------------
def probe_packets(ips, only=None):
    """(payload, (ip, port)) pairs the detector sends once a second; `only`
    limits them to one family."""
    out = []
    for ip in ips:
        if only in (None, "wifiview"):
            for p in WV_PORTS:
                out.append((wifiview_start_packet(), (ip, p)))
        if only in (None, "i4season"):
            out.append((i4_request(1, I4_DEVINFO), (ip, I4_CMD_PORT)))
        if only in (None, "jegoat"):
            out.append((b"\x20\x01", (ip, JG_VIDEO_PORT)))
        if only in (None, "earfairy"):
            out.append((b"\x01\x01", (ip, EF_CONTROL_PORT)))
    return out + microscopes.udp_probes(ips, only)


def identify(data, src):
    """Recognise a reply to probe_packets -> (family, ip, port) or None."""
    ip, port = src
    if port in WV_PORTS and len(data) >= WV_HEADER and data[0] == 0x66:
        return "wifiview", ip, port
    if port == I4_CMD_PORT and i4_parse_reply(data):
        return "i4season", ip, port
    if port == JG_VIDEO_PORT and len(data) >= JG_HEADER:
        return "jegoat", ip, port
    if port == EF_CONTROL_PORT and len(data) >= 3:
        return "earfairy", ip, port
    return microscopes.udp_identify(data, src)


class Family:
    name = "?"
    stall = 10.0               # seconds without video before searching again

    def __init__(self, cam, ip, port=None, extra=None):
        self.cam, self.ip, self.port, self.extra = cam, ip, port, extra
        self.socks = []
        self.stream_socks = set()      # the TCP ones among them: read with recv, EOF = closed
        self.last_video = time.time()

    def udp(self, bind_port=0):
        s = self.cam.new_udp(bind_port)
        self.socks.append(s)
        return s

    def open(self):
        raise NotImplementedError

    def tick(self, now):
        pass

    def feed(self, sock, data, src):
        """-> (jpeg, w, h, angle|None, note) or None."""
        return None

    def poll(self, now):
        """For families that fetch pictures themselves instead of listening: same return as feed."""
        return None

    def why_quiet(self):
        """What to add to the log when the video stops."""
        return ""

    def close(self):
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass
        self.socks = []


class Wifiview(Family):
    name = "wifiview"
    INFO_FIELDS = ("brand", "model", "hardware", "firmware", "fw_date", "manufacturer", "cam_brightness", "stream_type")

    def open(self):
        self.sock, self.info = self.cam.wv_socket(), self.udp()      # the port that found it also watches it
        self.socks.append(self.sock)
        self.asm, self.filt, self.warned = WifiviewAssembler(), WifiviewFilter(), False
        self.dst = self.cam._wv_peer = (self.ip, self.port or WV_PORTS[0])
        self._burst()                            # the camera ignores the first few
        self.info_left, self.next_info, self.said = 3, time.time() + 1.0, False

    def _burst(self):
        for _ in range(11):
            self.sock.sendto(wifiview_start_packet(), self.dst)
        now = time.time()
        self.next_ka, self.next_burst = now + 0.5, now + 2.0

    def tick(self, now):
        if now - self.last_video > 1.5 and now >= self.next_burst:
            self._burst()                        # gone quiet: ask again now, not after a new search
        elif now >= self.next_ka:
            self.sock.sendto(wifiview_start_packet(), self.dst)
            self.next_ka = now + 0.5             # as often as the vendor app
        if self.info_left and now >= self.next_info:
            self.info_left, self.next_info = self.info_left - 1, now + 2.0
            self.info.sendto(b"\x99\x99\x60\x10" + bytes(20), (self.ip, WV_INFO_PORT))   # "what are you?", read-only

    def close(self):
        self.cam.wv_release()
        if self.sock in self.socks:
            self.socks.remove(self.sock)         # the camera thread keeps it for the next search
        super().close()

    def why_quiet(self):
        a = self.asm
        return f"{a.packets} packets, {a.frames} pictures, {a.lost} incomplete so far"

    def feed(self, sock, data, src):
        if src[0] != self.ip:
            return None
        if sock is self.info:
            self._device_info(data)
            return None
        out = self.asm.feed(data)
        if not out:
            return None
        frame, (w, h), acc = out
        if frame[:2] != b"\xff\xd8":
            if not self.warned:
                log_to(self.cam, f"[cam] wifiview: the pictures are not JPEG (they start {frame[:4].hex(' ')}), not supported")
                self.warned = True
            return None
        self.last_video = time.time()
        if not (w and h):                        # iTiMO leaves the size out of its header
            w, h = jpeg_dims(frame)
        return trim_after_eoi(frame), w, h, ui_angle(self.filt.update(acc)), ""

    def _device_info(self, data):
        """Log what the camera says it is. Its reply also holds WiFi details, so only named fields are shown."""
        i, e = data.find(b"{"), data.rfind(b"}")
        if data[:4] != b"\x99\x99\x60\x10" or i < 0:
            return
        try:
            j = json.loads(data[i:e + 1].decode("utf-8", "replace"))
        except ValueError:
            return
        if isinstance(j, dict) and not self.said:
            self.info_left, self.said = 0, True
            log_to(self.cam, "[cam] camera says: " + ", ".join(f"{k}={j[k]}" for k in self.INFO_FIELDS if k in j))


class I4season(Family):
    name = "i4season"

    def open(self):
        self.ctl, self.vid = self.udp(), self.udp()
        self.pic_port = self.vid.getsockname()[1]
        self.client_id = int(time.time())
        self.asm, self.seq, self.mount, self.logged = I4Assembler(), 1, 0.0, False
        self.dst, self.dst_v = (self.ip, I4_CMD_PORT), (self.ip, I4_VIDEO_CMD_PORT)
        self._devinfo()
        self._open_video()
        self.next_info = time.time() + 10

    def _send(self, dst, cmd, payload=b""):
        self.seq += 1
        self.ctl.sendto(i4_request(self.seq, cmd, payload), dst)

    def _devinfo(self):
        self._send(self.dst, I4_DEVINFO)

    def _open_video(self):
        self._send(self.dst_v, I4_OPEN_VIDEO, i4_open_video_payload(self.pic_port, self.client_id))
        self.next_open = time.time() + 1.0

    def tick(self, now):
        if now - self.last_video > 1.0 and now >= self.next_open:
            self._open_video()           # also the keepalive, like the vendor app
        if now >= self.next_info:
            self._devinfo()
            self.next_info = now + 10

    def feed(self, sock, data, src):
        if sock is self.ctl:
            r = i4_parse_reply(data)
            if r and r[1] == I4_DEVINFO and r[2] == 0:
                info = i4_parse_devinfo(r[3])
                if info:
                    self.mount = 180.0 if ("FBPRO" in info["product"] or "R1" in info["product"]) else 0.0
                    if not self.logged:
                        log_to(self.cam, f"[cam] soulear: {info['vendor']} {info['product']} fw {info['firmware']}, battery {info['battery']}%")
                        self.logged = True
            return None
        out = self.asm.feed(data)
        if not out:
            return None
        jpeg, g, (w, h) = out
        self.last_video = time.time()
        roll = i4_roll(g) if g is not None else None
        angle = ui_angle((roll + self.mount) % 360) if roll is not None else None
        return jpeg, w or jpeg_dims(jpeg)[0], h or jpeg_dims(jpeg)[1], angle, ""


PROBE_KNOWN = {b"\x10\x01", b"\x20\x01", b"\x20\x02"}      # heartbeat, video start/stop
TELEMETRY_NOISE = {"debug_rssi", "rssi", "time", "timestamp", "uptime"}


def parse_hex(text):
    """'30 01 01', '300101' or '0x30,0x01' -> bytes (None if not hex)."""
    t = re.sub(r"0x|[\s,:;-]", "", text or "")
    try:
        return bytes.fromhex(t) if t and len(t) % 2 == 0 else None
    except ValueError:
        return None


def probe_commands():
    """Candidate 'light' commands for the control port, most likely first. The
    known ones are two bytes - a group nibble (0x10 control, 0x20 video) and a
    sub-command - so the sweep tries the next groups and sub-commands, each bare
    and with a one-byte argument (01 = on, 00 = off). Experimental guesswork."""
    seen = set(PROBE_KNOWN)

    def go(b0s, b1s, args):
        for b0 in b0s:
            for b1 in b1s:
                for a in args:
                    c = bytes([b0, b1]) + a
                    if c not in seen:
                        seen.add(c)
                        yield c
    one, off, bare = b"\x01", b"\x00", b""
    yield from go(range(0x30, 0x80, 0x10), range(0x00, 0x04), (one, off, bare))     # next groups
    yield from go(list(range(0x11, 0x20)) + list(range(0x21, 0x30)), range(0x00, 0x04), (one, bare))
    yield from go(list(range(0x31, 0x40)) + list(range(0x41, 0x50)), range(0x00, 0x03), (one, bare))
    yield from go(range(0x00, 0x10), range(0x00, 0x04), (one, bare))
    yield from go(range(0x50, 0x100), range(0x00, 0x03), (one, bare))


def light_probe(action, arg=None):
    """Drive the experimental light-command probe on the running JEGOAT session.
    action: start | stop | mark | raw (arg = hex text). -> (ok, message)."""
    fam = Jegoat.current
    if fam is None:
        return False, "the probe needs the EarVision (softish-) scope connected and streaming"
    if action == "raw":
        data = parse_hex(arg)
        if not data or len(data) > 32:
            return False, "type the command as hex bytes, e.g. 30 01 01"
        fam.send_control(data, "[probe] raw")
        return True, ""
    if action == "start":
        fam.probe_iter, fam.probe_n, fam.next_probe = probe_commands(), 0, 0.0
        log_to(fam.cam, "[probe] starting: one command about every 1.2 s on the control port. Watch the scope's light; "
                        "the moment it changes press 'Light changed!' (or Stop).")
    elif action == "stop":
        fam.probe_iter = None
        log_to(fam.cam, "[probe] stopped")
    elif action == "mark":
        fam.probe_iter = None
        last = list(fam.probe_hist)[-4:]
        log_to(fam.cam, "[probe] LIGHT CHANGED. Most likely one of the last commands: "
               + " | ".join(f"#{n} {c.hex(' ')}" for n, c in last) + "   (try them with the Send box, newest first)")
    return True, ""


class Jegoat(Family):
    name = "jegoat"
    current = None

    def open(self):
        self.vid, self.ctl = self.udp(), self.udp()
        self.asm, self.telemetry_logged = JegoatAssembler(), False
        self.dst, self.dst_c = (self.ip, JG_VIDEO_PORT), (self.ip, JG_CONTROL_PORT)
        for _ in range(10):
            self.vid.sendto(b"\x20\x01", self.dst)
        now = time.time()
        self.next_ka, self.next_ctl = now + 1.0, now
        self.probe_iter, self.probe_n, self.next_probe, self.probe_hist = None, 0, 0.0, collections.deque(maxlen=12)
        self.tele = {}
        Jegoat.current = self

    def send_control(self, data, tag):
        try:
            self.ctl.sendto(data, self.dst_c)
            log_to(self.cam, f"{tag} {data.hex(' ')}")
        except OSError as e:
            log_to(self.cam, f"{tag} failed: {e}")

    def tick(self, now):
        if self.probe_iter is not None and now >= self.next_probe:
            try:
                cmd = next(self.probe_iter)
            except StopIteration:
                self.probe_iter = None
                log_to(self.cam, "[probe] sweep finished: nothing left to try")
            else:
                self.probe_n += 1
                self.probe_hist.append((self.probe_n, cmd))
                self.send_control(cmd, f"[probe] #{self.probe_n}")
                self.next_probe = now + 1.2
        if now >= self.next_ka:
            self.vid.sendto(b"\x20\x01", self.dst)
            self.next_ka = now + 1.0
        if now >= self.next_ctl:
            self.ctl.sendto(b"\x10\x01", self.dst_c)
            self.next_ctl = now + 5.0

    def feed(self, sock, data, src):
        if src[0] != self.ip:
            return None
        if sock is self.ctl:
            i = data.find(b"{")
            j = None
            if i >= 0:
                try:
                    j = json.loads(data[i:].decode("utf-8", "replace"))
                except ValueError:
                    j = None
            if isinstance(j, dict):
                if not self.telemetry_logged:
                    keys = ("battery_percentage", "battery_charging", "device_chip", "device_version", "width", "height", "fps")
                    log_to(self.cam, "[cam] jegoat telemetry: " + ", ".join(f"{k}={j[k]}" for k in keys if k in j))
                    log_to(self.cam, "[cam] jegoat telemetry, every field: " + json.dumps(j)[:500])
                    self.telemetry_logged = True
                else:
                    ch = {k: v for k, v in j.items() if k not in TELEMETRY_NOISE and self.tele.get(k) != v}
                    if ch:
                        log_to(self.cam, "[cam] jegoat telemetry changed: " + json.dumps(ch)[:300])
                self.tele = j
            elif data[:2] != b"\x10\x01" or self.probe_iter is not None or len(data) > 2:
                log_to(self.cam, f"[probe]   camera replied: {data[:48].hex(' ')}")
            return None
        out = self.asm.feed(data)
        if not out:
            return None
        jpeg, angle = out
        self.last_video = time.time()
        w, h = jpeg_dims(jpeg)
        return jpeg, w, h, ui_angle(angle) if math.isfinite(angle) else None, ""

    def close(self):
        if Jegoat.current is self:
            Jegoat.current = None
        try:
            for _ in range(3):
                self.vid.sendto(b"\x20\x02", self.dst)
        except (OSError, AttributeError):
            pass
        super().close()


class EarFairy(Family):
    name = "earfairy"

    def open(self):
        self.ctl = self.udp()
        self.rtp = None
        for _ in range(50):                      # RTP on an even port, RTCP on the next
            port = random.randrange(20000, 60000, 2)
            a = self.cam.new_udp(port, quiet=True)
            if a is not None:
                self.rtp = a
                break
        if self.rtp is None:
            raise RtspError("no free UDP port pair")
        self.socks.append(self.rtp)
        self.rtcp = self.cam.new_udp(self.rtp.getsockname()[1] + 1, quiet=True)
        if self.rtcp is not None:
            self.socks.append(self.rtcp)
        self.rtsp = RtspClient(self.ip, EF_RTSP_PORT, EF_PATH, sock=self.cam.new_tcp(self.ip, EF_RTSP_PORT, 3.0))
        try:
            self.rtsp.handshake(self.rtp.getsockname()[1])
        except Exception:
            self.rtsp.close()
            raise
        self.depack, self.logged = RtpJpeg(), False
        self.dst = (self.ip, EF_CONTROL_PORT)
        now = time.time()
        self.next_hb, self.next_opt, self.angle = now, now + 20, None

    def tick(self, now):
        if now >= self.next_hb:
            self.ctl.sendto(b"\x01\x01", self.dst)
            self.next_hb = now + 1.0
        if now >= self.next_opt:
            try:
                self.rtsp.cseq += 1
                self.rtsp.sock.sendall(f"OPTIONS {self.rtsp.url} RTSP/1.0\r\nCSeq: {self.rtsp.cseq}\r\n"
                                       f"Session: {self.rtsp.session}\r\n\r\n".encode())
                self.rtsp.sock.settimeout(0.05)
                self.rtsp.sock.recv(4096)
            except OSError:
                pass
            self.next_opt = now + 20

    def feed(self, sock, data, src):
        if src[0] != self.ip:
            return None
        if sock is self.ctl:
            r = earfairy_rotation(data)
            if r:
                self.angle = ui_angle(r[0])
            return None
        if sock is not self.rtp:
            return None
        jpeg = self.depack.feed(data)
        if not jpeg:
            return None
        self.last_video = time.time()
        w, h = jpeg_dims(jpeg)
        return jpeg, w, h, self.angle, ""

    def close(self):
        try:
            self.rtsp.close()
        except AttributeError:
            pass
        super().close()


CLASSES = {"wifiview": Wifiview, "i4season": I4season, "jegoat": Jegoat, "earfairy": EarFairy}


def log_to(cam, msg):
    cam.log(msg)


def run_family(cam, name, ip, port=None, extra=None):
    """Stream from one camera until interrupted or the video stops."""
    fam = CLASSES[name](cam, ip, port, extra)
    cam.state = "waiting"
    fam.open()
    try:
        while True:
            if cam._pause_point():
                fam.close()
                fam.open()
                fam.last_video = time.time()
            if cam._interrupted():
                return
            now = time.time()
            quiet = now - fam.last_video
            if quiet > fam.stall:
                why = fam.why_quiet()
                cam.log(f"[cam] no {name} video for {int(fam.stall)} s - searching again" + (f" ({why})" if why else ""))
                return
            if quiet > 3 and cam.connected:
                why = fam.why_quiet()
                cam.log(f"[cam] {name} stream stopped - retrying" + (f" ({why})" if why else ""))
                cam.connected, cam.state = False, "waiting"
            fam.tick(now)
            out = fam.poll(now)
            if out:
                jpeg, w, h, angle, note = out
                cam.state = "streaming"
                cam._publish_jpeg(jpeg, w, h, note, angle)
            if fam.socks:
                ready, _, _ = select.select(fam.socks, [], [], 0.05)
            else:
                time.sleep(0.03)             # (select() refuses empty lists on Windows)
                ready = []
            for sk in ready:
                try:
                    if sk in fam.stream_socks:
                        data, src = sk.recv(65535), (ip, 0)
                        if not data:
                            cam.log(f"[cam] {name} camera closed the connection")
                            return
                    else:
                        data, src = sk.recvfrom(65535)
                except OSError as e:
                    if sk in fam.stream_socks:
                        cam.log(f"[cam] {name} connection lost: {e.strerror or e}")
                        return
                    continue
                out = fam.feed(sk, data, src)
                if out:
                    jpeg, w, h, angle, note = out
                    cam.state = "streaming"
                    cam._publish_jpeg(jpeg, w, h, note, angle)
    finally:
        fam.close()


# ---------------------------------------------------------------------------
# Bluetooth wake + WiFi join (JEGOAT "softish-xxxxxx" scopes)
# ---------------------------------------------------------------------------
def wifi_join_command(platform, ssid, password, hidden=False):
    """The shell command(s) that join the scope's WiFi, or None if this OS
    isn't handled. Returns a list of argv lists. `hidden` joins a network that
    doesn't broadcast its name (Linux)."""
    if platform.startswith("linux"):
        cmd = ["nmcli", "--wait", "25", "device", "wifi", "connect", ssid, "password", password]
        return [cmd + ["hidden", "yes"] if hidden else cmd]
    if platform == "darwin":
        return [["networksetup", "-setairportnetwork", "en0", ssid, password]]
    return None


def _win_profile(ssid, password):
    from xml.sax.saxutils import escape
    s, p = escape(ssid), escape(password)
    return ('<?xml version="1.0"?><WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">'
            f'<name>{s}</name><SSIDConfig><SSID><name>{s}</name></SSID></SSIDConfig>'
            '<connectionType>ESS</connectionType><connectionMode>manual</connectionMode>'
            '<MSM><security><authEncryption><authentication>WPA2PSK</authentication><encryption>AES</encryption>'
            '<useOneX>false</useOneX></authEncryption><sharedKey><keyType>passPhrase</keyType><protected>false</protected>'
            f'<keyMaterial>{p}</keyMaterial></sharedKey></security></MSM></WLANProfile>')


def join_wifi(ssid, password, log, platform=None, run=subprocess.run, tries=6):
    """Join the scope's WiFi with the OS's own tools. -> True on success."""
    platform = platform or sys.platform
    if platform.startswith("win"):
        path = os.path.join(tempfile.gettempdir(), "earscope-wifi.xml")
        with open(path, "w") as f:
            f.write(_win_profile(ssid, password))
        cmds = [["netsh", "wlan", "add", "profile", f"filename={path}"], ["netsh", "wlan", "connect", f"name={ssid}"]]
    else:
        cmds = wifi_join_command(platform, ssid, password)
    if not cmds:
        log(f"[wake] can't join WiFi automatically on {platform}: join {ssid} yourself, password {password}")
        return False
    last = ""
    for attempt in range(tries):                 # the network takes a few seconds to appear
        ok = True
        if attempt % 2 and platform.startswith("linux"):
            cmds = wifi_join_command(platform, ssid, password, hidden=True)   # maybe it just doesn't broadcast its name
        elif platform.startswith("linux"):
            cmds = wifi_join_command(platform, ssid, password)
        for c in cmds:
            try:
                r = run(c, capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.SubprocessError) as e:
                log(f"[wake] couldn't run {c[0]}: {e}. Join {ssid} yourself, password {password}")
                return False
            if r.returncode != 0:
                ok = False
                last = (r.stderr or r.stdout or "").strip()[:200]
                break
        if ok:
            log(f"[wake] joined {ssid}")
            return True
        time.sleep(2)
    log(f"[wake] couldn't join {ssid} ({last}). Join it yourself, password {password}")
    return False


async def _ble_wake(bleak, log, timeout):
    found = {}

    def on_adv(device, adv):
        info = jegoat_from_advert(getattr(adv, "local_name", None) or device.name, getattr(adv, "manufacturer_data", {}))
        if info and device.address not in found:
            found[device.address] = (device, info)
            log(f"[wake] found {info['ssid']} (BSSID {info['bssid']})")

    scanner = bleak.BleakScanner(detection_callback=on_adv)
    await scanner.start()
    try:
        t0 = time.time()
        while not found and time.time() - t0 < timeout:
            await asyncio.sleep(0.25)
    finally:
        await scanner.stop()
    if not found:
        return None
    device, info = next(iter(found.values()))
    if sys.platform.startswith("linux"):
        log("[wake] Linux: reading the knock directly (one request, no service list)...")
        if raw_att_knock(device.address, log):
            return info
    for attempt in range(3):
        if attempt:
            await asyncio.sleep(2)
            if attempt == 1 and sys.platform.startswith("linux") and shutil.which("bluetoothctl"):
                # BlueZ keeps a copy of the camera's Bluetooth table and may hand
                # bleak an old or half-read one; forgetting the device clears it.
                log("[wake] clearing Linux's cached copy of the camera's Bluetooth table and trying again")
                subprocess.run(["bluetoothctl", "remove", device.address], capture_output=True, timeout=10)
            again = await bleak.BleakScanner.find_device_by_address(device.address, timeout=10) \
                if hasattr(bleak.BleakScanner, "find_device_by_address") else device
            device = again or device
        log(f"[wake] knocking (attempt {attempt + 1} of 3: reading the camera's Bluetooth setting)...")
        try:
            if await _knock(bleak, device, log, show_table=attempt < 2):
                return info
        except Exception as e:
            log(f"[wake] Bluetooth connection ended with: {e!r}")
    if sys.platform.startswith("linux"):
        log("[wake] trying Linux's own Bluetooth tools (gatttool / bluetoothctl)...")
        if cli_knock(device.address, log):
            return info
    log("[wake] the knock didn't get through; trying the WiFi anyway (as a hidden network too)")
    _bluez_info(device.address, log)
    return info


def _bluez_info(address, log):
    """Linux: what BlueZ itself knows about the camera (profiles show up here
    even if it is not a Bluetooth-LE GATT device)."""
    if not (sys.platform.startswith("linux") and shutil.which("bluetoothctl")):
        return
    try:
        out = subprocess.run(["bluetoothctl", "info", address], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return
    for ln in out.splitlines():
        if ln.strip().split(":")[0] in ("Name", "Alias", "Paired", "Bonded", "Trusted", "Connected", "UUID", "Class", "Icon", "Modalias"):
            log("[wake]   bluez: " + ln.strip())


def att_read_by_type_request(uuid128):
    """ATT 'Read By Type' for one 128-bit UUID over the whole table (0x0001-0xFFFF):
    reads the value without listing the camera's services first."""
    return struct.pack("<BHH", 0x08, 0x0001, 0xFFFF) + bytes.fromhex(uuid128.replace("-", ""))[::-1]


def raw_att_knock(address, log, make_socket=None, kinds=(1, 2), timeout=8.0):
    """Linux, no helper programs: open the Bluetooth-LE attribute channel
    ourselves and read the knock characteristic with one ATT request. BlueZ's
    normal route lists every service first, which this scope cuts short (it
    drops the link after about 5 s); one request is over in a fraction of a
    second. -> True if the camera answered with a value."""
    if make_socket is None:
        if not (sys.platform.startswith("linux") and hasattr(socket, "AF_BLUETOOTH")):
            return False
        def make_socket():
            return socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    for kind in kinds:                              # 1 = LE public address, 2 = LE random
        try:
            sock = make_socket()
        except OSError as e:
            log(f"[wake] raw Bluetooth: can't open a socket here: {e}")
            return False
        try:
            sock.settimeout(timeout)
            sock.connect((address, 0, 4, kind))     # CID 4 = the LE attribute protocol
            sock.send(att_read_by_type_request(JG_KNOCK_CHAR))
            for _ in range(4):                      # skip stray notifications
                reply = sock.recv(64)
                if reply[:1] == b"\x09":
                    log(f"[wake] raw read of 0099 worked (address type {'public' if kind == 1 else 'random'}): "
                        f"value {reply[4:].hex() or '-'} - knock sent")
                    return True
                if reply[:1] == b"\x01":
                    log(f"[wake] raw read refused by the camera: {reply.hex()}")
                    break
        except (OSError, struct.error, ValueError, TypeError) as e:
            log(f"[wake] raw read ({'public' if kind == 1 else 'random'}): {e}")
        finally:
            try:
                sock.close()
            except OSError:
                pass
    return False


def cli_knock(address, log, run=subprocess.run, which=shutil.which):
    """Linux fallback when bleak sees no services: let BlueZ's own tools do the
    connect and read. -> True if a tool reported a value."""
    if not sys.platform.startswith("linux") and run is subprocess.run:
        return False
    if which("gatttool"):
        for kind in ("public", "random"):
            try:
                r = run(["gatttool", "-b", address, "-t", kind, "--char-read", "--uuid", JG_KNOCK_CHAR],
                        capture_output=True, text=True, timeout=20)
            except (OSError, subprocess.SubprocessError) as e:
                log(f"[wake] gatttool: {e}")
                break
            out = (r.stdout or "") + (r.stderr or "")
            if "value:" in out.lower() or "handle" in out.lower() and r.returncode == 0:
                log(f"[wake] gatttool ({kind}) read the knock: {out.strip()[:80]}")
                return True
            log(f"[wake] gatttool ({kind}): {out.strip()[:100] or 'no answer'}")
    if which("bluetoothctl"):
        script = (f"connect {address}\n", "SLEEP6", "menu gatt\n", f"list-attributes {address}\n", "SLEEP2",
                  f"select-attribute {JG_KNOCK_CHAR}\n", "read\n", "SLEEP3", "back\n", f"disconnect {address}\n", "quit\n")
        try:
            pr = subprocess.Popen(["bluetoothctl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True) if run is subprocess.run else None
            if pr is None:
                return False
            for step in script:
                if step.startswith("SLEEP"):
                    time.sleep(int(step[5:]))
                else:
                    pr.stdin.write(step)
                    pr.stdin.flush()
            out = pr.communicate(timeout=20)[0] or ""
        except (OSError, subprocess.SubprocessError) as e:
            log(f"[wake] bluetoothctl: {e}")
            return False
        clean = [re.sub(r"\x1b\[[0-9;]*m", "", ln).strip() for ln in out.splitlines()]
        for ln in [x for x in clean if x and not x.startswith(("read [", "write <", "notify <", "discoverable-"))][-8:]:
            log(f"[wake] bluetoothctl: {ln[:100]}")
        if "attempting to read" in out.lower() or "value:" in out.lower():
            return True
        log("[wake] bluetoothctl could not read it either")
    return False


def _short_uuid(u):
    u = str(u).lower()
    return u[4:8] if u.endswith("-0000-1000-8000-00805f9b34fb") else u


def knock_candidates(services):
    """Characteristics to read, best first: the documented one, then anything
    else called 0x0099, then readable ones in service 0x9900, then any
    readable one (on firmware that moved it, a read anywhere may do)."""
    exact, short, in_svc, other = [], [], [], []
    for svc in services:
        for ch in getattr(svc, "characteristics", []):
            u = str(ch.uuid).lower()
            readable = "read" in [p.lower() for p in getattr(ch, "properties", ["read"])]
            if u == JG_KNOCK_CHAR:
                exact.append(ch)
            elif _short_uuid(u) == "0099":
                short.append(ch)
            elif str(svc.uuid).lower() == JG_KNOCK_SERVICE and readable:
                in_svc.append(ch)
            elif readable:
                other.append(ch)
    return exact + short + in_svc, other


async def _knock(bleak, device, log, show_table=True):
    """Connect, list the camera's Bluetooth table in the log, read the knock
    characteristic. -> True if a read went through."""
    async with bleak.BleakClient(device) as client:
        services = getattr(client, "services", None)
        if not services and hasattr(client, "get_services"):
            services = await client.get_services()
        services = list(services or [])
        if show_table:
            for svc in services:
                chars = ", ".join(f"{_short_uuid(c.uuid)}({'/'.join(getattr(c, 'properties', []))})"
                                  for c in getattr(svc, "characteristics", []))
                log(f"[wake]   service {_short_uuid(svc.uuid)}: {chars or '-'}")
            if not services:
                log("[wake]   the camera showed no Bluetooth services")
        best, other = knock_candidates(services)
        if not best:
            # Some Linux stacks hand back an empty table although the camera has
            # one (a phone sees it). Ask for the characteristic by its number.
            try:
                await client.read_gatt_char(JG_KNOCK_CHAR)
                log("[wake] read 0099 by number - knock sent")
                return True
            except Exception as e:
                log(f"[wake] read 0099 by number failed: {e!r}")
        for ch in best + other[:6]:
            try:
                await client.read_gatt_char(ch)
                log(f"[wake] read {_short_uuid(ch.uuid)} - knock sent")
                return True
            except Exception as e:
                log(f"[wake] read {_short_uuid(ch.uuid)} failed: {e!r}")
        return False


LAST_WAKE = {}          # {"ssid", "password", "joined"} after a wake, for the UI's copy button


def ensure_bleak(log, run=subprocess.run):
    """Import bleak; if it is missing, install it into a private folder of ours
    (a venv, so Mint's 'externally managed' Python doesn't object) and use it."""
    try:
        import bleak
        return bleak
    except ImportError:
        pass
    home = os.path.join(os.path.expanduser("~"), ".earscope", "venv")
    log("[wake] installing the Bluetooth helper (bleak) once - needs internet, about 20 s...")
    try:
        if not os.path.isdir(home):
            run([sys.executable, "-m", "venv", home], capture_output=True, text=True, timeout=120, check=True)
        py = os.path.join(home, "Scripts" if os.name == "nt" else "bin", "python")
        run([py, "-m", "pip", "install", "--quiet", "bleak"], capture_output=True, text=True, timeout=240, check=True)
        for root, dirs, _files in os.walk(home):
            if os.path.basename(root) == "site-packages":
                sys.path.insert(0, root)
                break
        import bleak
        return bleak
    except Exception as e:
        log(f"[wake] couldn't install bleak automatically ({str(e)[:120]}). "
            "Linux Mint: sudo apt install python3-venv, then try again; or run:  python3 -m pip install --user --break-system-packages bleak")
        return None


def wake_scope(log, timeout=20, bleak=None, join=join_wifi):
    """Find a hidden JEGOAT scope over Bluetooth, make it show its WiFi, join
    it. -> info dict or None. The SSID and password are always logged and kept
    in LAST_WAKE so they can be copied if the automatic join fails."""
    LAST_WAKE.clear()
    if bleak is None:
        bleak = ensure_bleak(log)
        if bleak is None:
            return None
    log(f"[wake] scanning Bluetooth for {timeout} s - is the scope switched on?")
    try:
        info = asyncio.run(_ble_wake(bleak, log, timeout))
    except Exception as e:
        log(f"[wake] Bluetooth failed: {e!r}")
        return None
    if not info:
        log("[wake] no 'softish-' scope found. Switch it on (hold the button 3 s) and keep it close.")
        return None
    LAST_WAKE.update(ssid=info["ssid"], password=info["password"], joined=False)
    log(f"[wake] WiFi name: {info['ssid']}   password: {info['password']}   (the 'Copy WiFi password' button copies it)")
    time.sleep(3)
    ok = join(info["ssid"], info["password"], log)
    LAST_WAKE["joined"] = ok is not False and bool(ok)
    return info


# The microscope / borescope / endoscope families live in their own module and
# register themselves here (imported last: it needs everything above).
try:
    from . import microscopes
except ImportError:
    import microscopes
microscopes.install()
