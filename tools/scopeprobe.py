#!/usr/bin/env python3
"""
scopeprobe.py - find out which protocol your WiFi ear scope speaks.

Close the Ear Scope viewer first (Ctrl+C), stay on the scope's HNDEC WiFi,
then run:   python3 scopeprobe.py
Send the whole output back.
"""
import os
import socket
import struct
import subprocess
import sys
import time


def line(t=""):
    print(t, flush=True)


def hexs(b, n=24):
    return b[:n].hex(" ") + (" ..." if len(b) > n else "")


def my_ip_towards(ip):
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect((ip, 9))
        a = s.getsockname()[0]
        s.close()
        return a
    except OSError as e:
        return f"(none: {e})"


def default_gateways():
    gws = []
    try:  # Linux
        with open("/proc/net/route") as f:
            for row in f.readlines()[1:]:
                p = row.split()
                if p[1] == "00000000" and int(p[3], 16) & 2:
                    gws.append((p[0], socket.inet_ntoa(struct.pack("<L", int(p[2], 16)))))
    except OSError:
        pass
    return gws


def listen(sock, seconds, label):
    """Print everything that arrives for a few seconds."""
    sock.settimeout(0.2)
    end, got, shown = time.time() + seconds, 0, 0
    sources = {}
    while time.time() < end:
        try:
            d, a = sock.recvfrom(4096)
        except socket.timeout:
            continue
        except OSError as e:
            line(f"   recv error: {e}")
            break
        got += 1
        sources[a] = sources.get(a, 0) + 1
        if shown < 6:
            line(f"   <- {a[0]}:{a[1]}  {len(d)} bytes  {hexs(d)}")
            shown += 1
    if got:
        line(f"   {label}: RECEIVED {got} packets from {dict(sources)}")
    else:
        line(f"   {label}: nothing received")
    return got


def udp(port=0, broadcast=False):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if broadcast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("0.0.0.0", port))
    return s


def main():
    line(f"Python {sys.version.split()[0]} on {sys.platform}")
    line()
    line("== Network ==")
    gws = default_gateways()
    for dev, gw in gws:
        line(f"   default route via {gw} on {dev}")
    if not gws:
        line("   (couldn't read routes)")
    if sys.platform.startswith("linux"):
        try:
            out = subprocess.run(["ip", "-4", "-brief", "addr"], capture_output=True,
                                 text=True, timeout=3).stdout
            for l in out.strip().splitlines():
                line("   " + l)
        except Exception:
            pass
    for ip in ("192.168.169.1", "192.168.1.1", "192.168.10.123"):
        line(f"   my address towards {ip}: {my_ip_towards(ip)}")

    # Candidate camera addresses: known defaults + whatever the gateway is
    targets = ["192.168.169.1"]
    for _, gw in gws:
        if gw not in targets:
            targets.append(gw)

    line()
    line("== Test 1: NE3 protocol (what the viewer uses) ==")
    for port in (36000, 0):
        try:
            s = udp(port)
            break
        except OSError as e:
            line(f"   can't use UDP port {port}: {e}  (is the viewer still running?)")
    line(f"   listening on UDP port {s.getsockname()[1]}")
    for ip in targets:
        line(f"   -> init to {ip}:8800")
        try:
            s.sendto(b"", (ip, 1234))
            s.sendto(b"\xef\x00\x04\x00", (ip, 8800))
        except OSError as e:
            line(f"   send error: {e}")
            continue
        if listen(s, 2.5, f"NE3 @ {ip}"):
            break
    s.close()

    line()
    line("== Test 2: NE7 protocol (broadcast discovery) ==")
    s = udp(0, broadcast=True)
    for bc in ("192.168.1.255", "255.255.255.255", "192.168.169.255"):
        for port in (58090, 46526):
            try:
                s.sendto(b"\x66\x39\x01\x01", (bc, port))
            except OSError as e:
                line(f"   send to {bc}:{port} failed: {e}")
    listen(s, 2.5, "NE7 discovery")
    s.close()

    line()
    line("== Test 3: other families (microscopes, borescopes, endoscopes, other ear cameras) ==")
    more = list(targets)
    for ip in ("192.168.1.1", "192.168.10.123", "192.168.29.1", "192.168.1.254", "192.168.0.10", "192.168.4.1"):
        if ip not in more:
            more.append(ip)
    import socket as _s
    for ip in more:
        open_ports = []
        for port in (80, 81, 554, 5000, 7060, 7070, 8080, 8081, 8192):
            c = _s.socket(_s.AF_INET, _s.SOCK_STREAM)
            c.settimeout(0.4)
            if c.connect_ex((ip, port)) == 0:
                open_ports.append(port)
            c.close()
        line(f"   {ip}: open TCP ports {open_ports or 'none'}")
    hellos = [(b"JHCMD\x20\x00", 20000, "JHCMD"), (b"\x99\x99\x01\x00" + bytes(20), 8030, "Depstech UDP"),
              (b"\x99\x99\x01\x00" + bytes(20), 8032, "Wifiview"), (b"\x99\x99\x01\x00" + bytes(20), 8031, "iTiMO"),
              (b"\xee\xff\xee\xff\x01\x00\x01\x00\x01\x00\x00\x00", 10005, "Soulear/i4season"),
              (b"\x20\x01", 61501, "EarVision"), (b"\x01\x01", 7099, "EarFairy")]
    for port0 in (20000, 0):                     # JHCMD answers on our own port 20000
        try:
            s = udp(port0)
            break
        except OSError:
            continue
    for ip in more:
        for data, port, label in hellos:
            try:
                s.sendto(data, (ip, port))
            except OSError:
                pass
    listen(s, 3.0, "UDP hellos")
    s.close()

    line()
    line("== Test 4: ping ==")
    for ip in targets:
        cmd = ["ping", "-n" if os.name == "nt" else "-c", "2", ip]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            ok = r.returncode == 0
            line(f"   {ip}: {'replies' if ok else 'NO reply'}")
        except Exception as e:
            line(f"   {ip}: ping unavailable ({e})")

    line()
    line("== Firewall (Linux) ==")
    try:
        r = subprocess.run(["ufw", "status"], capture_output=True, text=True, timeout=3)
        line("   " + (r.stdout.strip().splitlines() or [r.stderr.strip() or "?"])[0])
    except Exception:
        line("   ufw not found")
    line()
    line("Done - please send all of the above.")


if __name__ == "__main__":
    main()
