# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""
microscopes.py - WiFi microscopes, borescopes and endoscopes.

The cheap WiFi microscopes and "borescope" cameras mostly speak a handful of
protocols that other people have already worked out. This module adds them to
the families in families.py (credits in THIRD_PARTY.md, details in
DESIGN_NOTES.md). Everything here is written from those published descriptions
and tested against the simulators in tests/, NOT against real cameras.

  jhcmd      MaxSee / MAX-VIEW / JoyHonest microscopes   192.168.29.1, UDP 20000 + 10900
  borescope  Depstech-style borescopes, older firmware   192.168.10.123, TCP 7060
  depstech   the same cameras, newer firmware (WF070)    192.168.10.123, UDP 8030
  appotech   Appotech AX3268 endoscopes (YPC99, Kerui,   192.168.1.1, RTSP :7070
             GoSky/"YCamera" apps)
  mjpeg      anything that serves MJPEG over HTTP        ESP32-CAM, mjpg-streamer, ...
  novatek    Novatek-chip WiFi cameras                   192.168.1.254, HTTP + MJPEG :8192

Pure standard library.
"""
import os
import re
import select
import socket
import struct
import time

try:                                  # as part of the package ...
    from . import families as F
except ImportError:                   # ... or as plain scripts next to each other
    import families as F

NAMES = ("jhcmd", "borescope", "depstech", "appotech", "mjpeg", "novatek")

JH_IP, JH_CMD_PORT, JH_VIDEO_PORT, JH_STATUS_PORT = "192.168.29.1", 20000, 10900, 20001
DEPSTECH_PORT = 8030
BORESCOPE_PORT = 7060
APPOTECH_PORT = 7070
NOVATEK_IP, NOVATEK_STREAM_PORT = "192.168.1.254", 8192
# The web API of Novatek cameras is on port 80; the tests move it with this variable.
NOVATEK_API_PORT = int(os.environ.get("EARSCOPE_NOVATEK_API_PORT", "80"))

# Where cheap cameras tend to serve an MJPEG stream, per HTTP port.
MJPEG_PORTS = {
    81: ("/stream",),                                            # ESP32-CAM "CameraWebServer"
    80: ("/?action=stream", "/stream", "/video", "/mjpeg"),      # mjpg-streamer and friends
    8080: ("/?action=stream", "/video", "/stream", "/mjpeg"),
    8081: ("/?action=stream", "/video", "/stream"),
}
# ... and where it serves single JPEGs (polled instead of streamed).
SNAPSHOT_PORTS = {
    80: ("/capture", "/snapshot.jpg", "/shot.jpg", "/?action=snapshot", "/jpg"),   # ESP32-CAM, IP-webcam apps
    8080: ("/?action=snapshot", "/shot.jpg", "/snapshot.jpg"),
    8081: ("/?action=snapshot", "/snapshot.jpg"),
}


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------
class JpegStream:
    """Cut JPEG frames out of a byte stream (multipart/x-mixed-replace or just
    JPEGs back to back). Uses `Content-Length:` when it is there, otherwise the
    next start-of-image marker."""

    SOI = b"\xff\xd8\xff"
    LIMIT = 8_000_000

    def __init__(self):
        self.buf = bytearray()
        self.length = None

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            s = self.buf.find(self.SOI)
            if s < 0:
                del self.buf[:max(0, len(self.buf) - 2)]
                break
            if s:
                m = re.findall(rb"(?i)content-length:\s*(\d+)", bytes(self.buf[:s]))
                if m:
                    self.length = int(m[-1])
                del self.buf[:s]
            if self.length:
                if len(self.buf) < self.length:
                    break
                frame, rest = bytes(self.buf[:self.length]), self.length
                self.length = None
            else:
                nxt = self.buf.find(self.SOI, 3)
                if nxt < 0:
                    break
                end = self.buf.rfind(b"\xff\xd9", 0, nxt)
                frame, rest = (bytes(self.buf[:end + 2]), nxt) if end >= 0 else (b"", nxt)
            del self.buf[:rest]
            if frame[:2] == b"\xff\xd8" and frame.endswith(b"\xff\xd9"):
                out.append(frame)
        if len(self.buf) > self.LIMIT:
            self.buf.clear()
        return out


def _recv_until(sock, marker, limit=65536, timeout=1.5):
    """Read until `marker` shows up (or the time / size runs out)."""
    end, data = time.time() + timeout, b""
    while marker not in data and len(data) < limit and time.time() < end:
        sock.settimeout(max(0.05, end - time.time()))
        try:
            d = sock.recv(4096)
        except OSError:
            break
        if not d:
            break
        data += d
    return data


def http_open(cam, ip, port, path, timeout=2.0):
    """GET `path` and read the response headers -> (status, headers, body_so_far, socket).
    The caller closes the socket."""
    s = cam.new_tcp(ip, port, timeout)
    try:
        s.sendall(f"GET {path} HTTP/1.0\r\nHost: {ip}\r\nUser-Agent: earscope\r\nConnection: close\r\n\r\n".encode())
        data = _recv_until(s, b"\r\n\r\n", timeout=timeout)
        head, sep, rest = data.partition(b"\r\n\r\n")
        if not sep:
            raise OSError("no HTTP response")
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split()[1])
        hdr = {}
        for ln in lines[1:]:
            k, _, v = ln.partition(":")
            hdr[k.strip().lower()] = v.strip()
        return status, hdr, rest, s
    except Exception:
        s.close()
        raise


def read_body(sock, hdr, rest, limit=6_000_000, timeout=3.0):
    """The rest of an HTTP response body (Content-Length, or until the server closes)."""
    want = int(hdr["content-length"]) if hdr.get("content-length", "").isdigit() else None
    end, body = time.time() + timeout, bytearray(rest)
    while (want is None or len(body) < want) and len(body) < limit and time.time() < end:
        sock.settimeout(max(0.05, end - time.time()))
        try:
            d = sock.recv(65536)
        except OSError:
            break
        if not d:
            break
        body += d
    return bytes(body[:want] if want is not None else body)


def open_ports(cam, targets, timeout=0.4):
    """Which of the (ip, port) targets accept a TCP connection? All are tried at
    once with non-blocking connects, so a dead address costs `timeout`, not
    `timeout` per port."""
    socks = {}
    for ip, port in targets:
        try:
            s = cam.new_tcp()
            s.setblocking(False)
            s.connect_ex((ip, port))
            socks[s] = (ip, port)
        except OSError:
            continue
    hits, pending, end = [], set(socks), time.time() + timeout
    while pending and time.time() < end:
        try:
            _, w, x = select.select([], list(pending), list(pending), max(0.0, end - time.time()))
        except (OSError, ValueError):
            break
        for s in set(w) | set(x):
            pending.discard(s)
            if s in w and s not in x and s.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR) == 0:
                hits.append(socks[s])
    for s in socks:
        try:
            s.close()
        except OSError:
            pass
    return hits


# ---------------------------------------------------------------------------
# JHCMD: MaxSee / MAX-VIEW / JoyHonest microscopes
# ---------------------------------------------------------------------------
JH_INIT1, JH_INIT2 = b"JHCMD\x10\x00", b"JHCMD\x20\x00"
JH_START, JH_STOP = b"JHCMD\xd0\x01", b"JHCMD\xd0\x02"     # START doubles as the heartbeat
JH_HEADER = 8


class JhAssembler:
    """Video packets: 8-byte header (bytes 0-1 frame number, byte 2 packets in
    the frame, byte 3 packet number, 0 = first), then JPEG data. Packets can
    arrive out of order, so each goes to its place by number. The first packet
    may have a few bytes of its own in front of the JPEG: skip to FF D8 FF."""

    def __init__(self):
        self.reset()

    def reset(self, fno=None):
        self.fno, self.parts, self.end, self.bad = fno, {}, None, False

    def feed(self, pkt):
        if len(pkt) <= JH_HEADER:
            return None
        fno, idx = pkt[0] | (pkt[1] << 8), pkt[3]
        if self.parts and (fno != self.fno or idx in self.parts):
            self.reset()                       # the next frame started: drop the rest of this one
        if self.fno is None:
            self.fno = fno
        payload = bytes(pkt[JH_HEADER:])
        if idx == 0:
            s = payload.find(b"\xff\xd8\xff", 0, 64)
            if s < 0:
                self.bad = True
                return None
            payload = payload[s:]
        stripped = payload.rstrip(b"\x00")
        if stripped.endswith(b"\xff\xd9"):
            self.end, payload = idx, stripped
        self.parts[idx] = payload
        if self.end is not None and 0 in self.parts and all(i in self.parts for i in range(self.end + 1)) and not self.bad:
            jpeg = b"".join(self.parts[i] for i in range(self.end + 1))
            self.reset()
            return jpeg
        return None


class Jhcmd(F.Family):
    name = "jhcmd"

    def open(self):
        self.vid = self.udp(JH_VIDEO_PORT)                 # the camera always sends here
        self.cmd = self.cam.new_udp(JH_CMD_PORT, quiet=True)   # and answers here
        if self.cmd is None:
            self.cmd = self.cam.new_udp(0)
        self.socks.append(self.cmd)
        self.asm, self.logged = JhAssembler(), False
        self.dst = (self.ip, JH_CMD_PORT)
        self._init()
        self.next_beat = time.time() + 3.0

    def _init(self):
        for pkt in (JH_INIT1, JH_INIT2, JH_START, JH_START):
            self.cmd.sendto(pkt, self.dst)
        self.last_init = time.time()

    def tick(self, now):
        quiet = now - self.last_video
        if quiet > 3.0 and now - self.last_init >= 3.0:      # still nothing: the whole hello again
            self._init()
            self.next_beat = now + 3.0
        elif now >= self.next_beat:                          # START is the heartbeat
            self.cmd.sendto(JH_START, self.dst)
            self.next_beat = now + (1.0 if quiet > 1.0 else 3.0)

    def feed(self, sock, data, src):
        if src[0] != self.ip:
            return None
        if sock is self.cmd:
            if data[:5] == b"JHCMD" and data[5:7] == b"\x20\x00" and len(data) >= 40 and not self.logged:
                name = data[24:40].split(b"\x00")[0].decode("ascii", "replace")
                F.log_to(self.cam, f"[cam] jhcmd: microscope reports itself as {name!r}")
                self.logged = True
            return None
        jpeg = self.asm.feed(data)
        if not jpeg:
            return None
        self.last_video = time.time()
        w, h = F.jpeg_dims(jpeg)
        return jpeg, w, h, None, ""

    def close(self):
        try:
            self.cmd.sendto(JH_STOP, self.dst)
        except (OSError, AttributeError):
            pass
        super().close()


# ---------------------------------------------------------------------------
# Depstech-style borescopes: "BoundaryS" frames with one byte inverted
# ---------------------------------------------------------------------------
BS_TAG_S, BS_TAG_E, BS_HEADER = b"BoundaryS", b"BoundaryE", 41


def flip_middle(jpeg):
    """Older firmware inverts one byte in the middle of every frame."""
    if jpeg:
        jpeg[len(jpeg) // 2] ^= 0xFF
    return jpeg


def depstech_flip_index(frame, size):
    """Newer firmware picks the inverted byte from the frame number."""
    if not size:
        return 0
    return ((((frame ^ size) + (size | 1)) & 0xFFFFFFFF) ^ size) % size


class BoundaryParser:
    """TCP stream: 'BoundaryS', 32 header bytes (JPEG size as u32 at offset 13),
    the JPEG, 'BoundaryE'."""

    def __init__(self):
        self.buf = bytearray()

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(BS_TAG_S)
            if i < 0:
                del self.buf[:max(0, len(self.buf) - len(BS_TAG_S))]
                break
            del self.buf[:i]
            if len(self.buf) < BS_HEADER:
                break
            size = struct.unpack_from("<I", self.buf, 13)[0]
            if not 100 <= size <= 6_000_000:
                del self.buf[:len(BS_TAG_S)]
                continue
            if len(self.buf) < BS_HEADER + size + len(BS_TAG_E):
                break
            if bytes(self.buf[BS_HEADER + size:BS_HEADER + size + 9]) != BS_TAG_E:
                del self.buf[:len(BS_TAG_S)]               # lost sync: look for the next frame
                continue
            jpeg = flip_middle(bytearray(self.buf[BS_HEADER:BS_HEADER + size]))
            del self.buf[:BS_HEADER + size + 9]
            if jpeg[:2] == b"\xff\xd8" and jpeg.endswith(b"\xff\xd9"):
                out.append(bytes(jpeg))
        return out


class Borescope(F.Family):
    name = "borescope"

    def open(self):
        self.sock = self.cam.new_tcp(self.ip, BORESCOPE_PORT, 3.0)
        self.socks.append(self.sock)
        self.stream_socks.add(self.sock)
        self.parser = BoundaryParser()

    def feed(self, sock, data, src):
        frames = self.parser.feed(data)
        if not frames:
            return None
        self.last_video = time.time()
        w, h = F.jpeg_dims(frames[-1])
        return frames[-1], w, h, None, ""


class Depstech(F.Family):
    """UDP version (WF070 firmware): packets with a 51-byte header; every
    packet whose byte 2 is 3 carries up to 1390 bytes of one frame."""
    name = "depstech"
    HEADER, CHUNK = 0x33, 0x56E

    def open(self):
        self.sock = self.udp()
        self.dst = (self.ip, self.port or DEPSTECH_PORT)
        self.frame, self.size, self.parts = None, 0, {}
        self.sock.sendto(F.wifiview_start_packet(), self.dst)
        self.next_ka = time.time() + 1.0

    def tick(self, now):
        if now >= self.next_ka:                # "please give me video", once a second
            self.sock.sendto(F.wifiview_start_packet(), self.dst)
            self.next_ka = now + 1.0

    def feed(self, sock, data, src):
        if src[0] != self.ip or len(data) <= self.HEADER or data[2] != 3:
            return None
        size, chunk, frame = struct.unpack_from("<I", data, 0x1D)[0], struct.unpack_from("<H", data, 0x21)[0], \
            struct.unpack_from("<I", data, 0x27)[0]
        if frame != self.frame:
            self.frame, self.size, self.parts = frame, size, {}
        self.parts[chunk] = data[self.HEADER:]
        if sum(len(p) for p in self.parts.values()) < self.size:
            return None
        n = -(-self.size // self.CHUNK)
        if any(i not in self.parts for i in range(1, n + 1)):
            return None
        jpeg = bytearray(b"".join(self.parts[i] for i in range(1, n + 1))[:self.size])
        self.parts = {}
        jpeg[depstech_flip_index(frame, self.size)] ^= 0xFF
        if jpeg[:2] != b"\xff\xd8" or not jpeg.endswith(b"\xff\xd9"):
            return None
        self.last_video = time.time()
        w, h = F.jpeg_dims(jpeg)
        return bytes(jpeg), w, h, None, ""


# ---------------------------------------------------------------------------
# Appotech AX3268 endoscopes: the EarFairy RTSP stream without the UDP telemetry
# ---------------------------------------------------------------------------
class Appotech(F.EarFairy):
    name = "appotech"


# ---------------------------------------------------------------------------
# MJPEG over HTTP (and Novatek cameras, which serve it from port 8192)
# ---------------------------------------------------------------------------
class MjpegHttp(F.Family):
    """A stream (multipart/x-mixed-replace) or, if the camera only offers
    single pictures, a snapshot URL polled about ten times a second."""
    name = "mjpeg"
    stall = 12.0

    def target(self):
        port, path, kind = self.extra if self.extra and len(self.extra) == 3 else (self.port, "/", "stream")
        return port, path, kind

    def open(self):
        port, path, self.kind = self.target()
        self.opened, self.got_video, self.next_poll = time.time(), False, 0.0
        if self.kind == "snapshot":
            return
        status, hdr, rest, s = http_open(self.cam, self.ip, port, path, 3.0)
        if status != 200:
            s.close()
            raise OSError(f"HTTP {status} from {self.ip}:{port}{path}")
        self.sock = s
        self.socks.append(s)
        self.stream_socks.add(s)
        self.js = JpegStream()
        self.js.buf += rest

    def poll(self, now):
        if self.kind != "snapshot" or now < self.next_poll:
            return None
        self.next_poll = now + 0.1
        port, path, _ = self.target()
        try:
            status, hdr, rest, s = http_open(self.cam, self.ip, port, path, 2.0)
        except (OSError, ValueError):
            return None
        try:
            body = read_body(s, hdr, rest) if status == 200 else b""
        finally:
            s.close()
        if body[:2] != b"\xff\xd8" or not body.rstrip(b"\x00").endswith(b"\xff\xd9"):
            return None
        body = F.trim_after_eoi(body)
        self.last_video, self.got_video = time.time(), True
        w, h = F.jpeg_dims(body)
        return body, w, h, None, ""

    def feed(self, sock, data, src):
        frames = self.js.feed(data)
        if not frames:
            return None
        self.last_video, self.got_video = time.time(), True
        w, h = F.jpeg_dims(frames[-1])
        return frames[-1], w, h, None, ""


class Novatek(MjpegHttp):
    """Novatek cameras: `?custom=1&cmd=3001&par=N` switches between the MJPEG and
    the RTSP server, and which N is which is not documented, so if nothing
    arrives we try both."""
    name = "novatek"

    def target(self):
        return NOVATEK_STREAM_PORT, "/", "stream"

    def open(self):
        self.tries = 0
        super().open()

    def tick(self, now):
        if not self.got_video and now - self.opened > 4.0 and self.tries < 4:
            self.tries += 1
            par = self.tries % 2
            try:
                http_open(self.cam, self.ip, NOVATEK_API_PORT, f"/?custom=1&cmd=3001&par={par}", 2.0)[3].close()
            except OSError:
                pass
            F.log_to(self.cam, f"[cam] novatek: no video yet - asked the camera for mode {par}")
            super().close()
            self.socks, self.stream_socks = [], set()
            try:
                super().open()
            except OSError:
                pass


# ---------------------------------------------------------------------------
# Detection of the families that are not plain UDP "say hello, get a reply"
# ---------------------------------------------------------------------------
def udp_probes(ips, only=None):
    out = []
    if only in (None, "depstech"):
        for ip in ips:
            out.append((F.wifiview_start_packet(), (ip, DEPSTECH_PORT)))
    return out


def udp_identify(data, src):
    ip, port = src
    if port == DEPSTECH_PORT and len(data) > Depstech.HEADER and data[2] == 3:
        return "depstech", ip, port
    return None


def confirm_borescope(cam, ip):
    try:
        s = cam.new_tcp(ip, BORESCOPE_PORT, 1.0)
    except OSError:
        return False
    try:
        return BS_TAG_S in _recv_until(s, BS_TAG_S, 65536, 2.0)
    finally:
        s.close()


def confirm_appotech(cam, ip):
    try:
        s = cam.new_tcp(ip, APPOTECH_PORT, 1.0)
    except OSError:
        return False
    try:
        s.sendall(f"OPTIONS rtsp://{ip}:{APPOTECH_PORT}/webcam RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        return _recv_until(s, b"\r\n", 256, 1.5).startswith(b"RTSP/1.0")
    except OSError:
        return False
    finally:
        s.close()


def confirm_novatek(cam, ip):
    try:
        status, hdr, rest, s = http_open(cam, ip, NOVATEK_API_PORT, "/?custom=1&cmd=3016", 1.5)
    except (OSError, ValueError):
        return False
    try:
        return status == 200 and b"<Function>" in (rest + _recv_until(s, b"</Function>", 2048, 1.0))
    finally:
        s.close()


def confirm_mjpeg(cam, ip, port):
    """-> (port, path, "stream" | "snapshot") for the first URL that works, or None."""
    for path in MJPEG_PORTS.get(port, ()):
        try:
            status, hdr, rest, s = http_open(cam, ip, port, path, 1.5)
        except (OSError, ValueError):
            continue
        try:
            if status == 200 and "multipart/x-mixed-replace" in hdr.get("content-type", "").lower():
                return port, path, "stream"
        finally:
            s.close()
    for path in SNAPSHOT_PORTS.get(port, ()):
        try:
            status, hdr, rest, s = http_open(cam, ip, port, path, 1.5)
        except (OSError, ValueError):
            continue
        try:
            if status == 200 and (hdr.get("content-type", "").lower().startswith("image/jpeg") or rest.startswith(b"\xff\xd8")):
                return port, path, "snapshot"
        finally:
            s.close()
    return None


class Detector:
    """What `Camera._detect` needs on top of families.probe_packets: the JHCMD
    hello (answered on our own port 20000, so it needs a socket of its own)
    and the TCP / HTTP scan."""

    TCP_EVERY = 3.0
    RECHECK = 30.0

    def __init__(self, cam):
        self.cam = cam
        self.jsock = None
        self.last_scan = 0.0
        self.warned = False
        self.missed = {}                  # (ip, port) -> when a confirmation last failed

    def sockets(self):
        return [self.jsock] if self.jsock else []

    def send(self, cands, want):
        if want not in ("auto", "jhcmd"):
            return
        if self.jsock is None:
            self.jsock = self.cam.new_udp(JH_CMD_PORT, quiet=True)
        if self.jsock is None:
            if want == "jhcmd" and not self.warned:
                F.log_to(self.cam, f"[cam] jhcmd: UDP port {JH_CMD_PORT} is busy - close other microscope software")
                self.warned = True
            return
        ips = [JH_IP] if want == "auto" else list(cands)
        if self.cam.forced_ip and self.cam.forced_ip not in ips:
            ips.append(self.cam.forced_ip)
        for ip in ips:
            try:
                self.jsock.sendto(JH_INIT2, (ip, JH_CMD_PORT))
            except OSError:
                pass

    def identify(self, sock, data, src, want):
        if src[0] == "127.0.0.1":
            return None                    # our own hello, heard when testing on one computer
        if sock is self.jsock and src[1] == JH_CMD_PORT and data[:5] == b"JHCMD" and data[5:7] == b"\x20\x00":
            return "jhcmd", src[0], JH_VIDEO_PORT, None
        return None

    def scan(self, cands, want, now=None):
        """One TCP round -> (family, ip, port, extra) or None."""
        now = time.time() if now is None else now
        if now - self.last_scan < self.TCP_EVERY:
            return None
        self.last_scan = now
        wants = lambda n: want in ("auto", n)
        targets = []
        for ip in cands:
            if wants("borescope"):
                targets.append((ip, BORESCOPE_PORT))
            if wants("appotech"):
                targets.append((ip, APPOTECH_PORT))
            if wants("mjpeg"):
                targets += [(ip, p) for p in dict.fromkeys(list(MJPEG_PORTS) + list(SNAPSHOT_PORTS))]
        if wants("novatek"):
            for ip in dict.fromkeys([NOVATEK_IP] + ([self.cam.forced_ip] if self.cam.forced_ip else [])):
                targets.append((ip, NOVATEK_API_PORT))
        targets = [t for t in dict.fromkeys(targets) if now - self.missed.get(t, -1e9) > self.RECHECK]
        if not targets:
            return None
        for ip, port in open_ports(self.cam, targets):
            hit = None
            if port == BORESCOPE_PORT and wants("borescope") and confirm_borescope(self.cam, ip):
                hit = ("borescope", ip, port, None)
            elif port == APPOTECH_PORT and wants("appotech") and confirm_appotech(self.cam, ip):
                hit = ("appotech", ip, port, None)
            elif port == NOVATEK_API_PORT and wants("novatek") and confirm_novatek(self.cam, ip):
                hit = ("novatek", ip, NOVATEK_STREAM_PORT, None)
            elif (port in MJPEG_PORTS or port in SNAPSHOT_PORTS) and wants("mjpeg"):
                found = confirm_mjpeg(self.cam, ip, port)
                if found:
                    hit = ("mjpeg", ip, port, found)
            if hit:
                return hit
            self.missed[(ip, port)] = now
        return None

    def close(self):
        if self.jsock:
            try:
                self.jsock.close()
            except OSError:
                pass
            self.jsock = None


def install():
    """Called by families.py once it is fully loaded."""
    F.FAMILIES = tuple(F.FAMILIES) + NAMES
    F.CLASSES.update({"jhcmd": Jhcmd, "borescope": Borescope, "depstech": Depstech,
                      "appotech": Appotech, "mjpeg": MjpegHttp, "novatek": Novatek})
    F.Detector = Detector
