# Required Notice: Copyright Matthew Armstrong (https://github.com/The-Dorkknight)
# Licensed under the PolyForm Noncommercial License 1.0.0 (see LICENSE.md). No warranty.
"""Simulated NE7 ear scope for testing without hardware.

Answers the discovery broadcast, then streams tests/testpattern.jpg as numbered
UDP chunks (with 5 junk bytes after the JPEG end marker, like the real scope)
and fake tilt readings. Based on the protocol notes in HOW_IT_WORKS.md.
Run:  python3 tests/fake_ne7.py
"""
import json
import os
import select
import socket
import struct
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def udp(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))
    return s


def main():
    jpeg = open(os.path.join(HERE, "testpattern.jpg"), "rb").read()
    chunks = [jpeg[i:i + 1400] for i in range(0, len(jpeg), 1400)]
    disc = [udp(58090), udp(46526)]
    vid, sen = udp(44506), udp(52219)
    vpeer = speer = None
    n = 0
    last = 0.0
    while True:
        ready, _, _ = select.select(disc + [vid, sen], [], [], 0.01)
        for s in ready:
            data, addr = s.recvfrom(2048)
            if s in disc and data == b"\x66\x39\x01\x01":
                s.sendto(json.dumps({"uuid": "3F0FFFFF0F0F", "model": "FAKE-NE7", "ver": "1.0"}).encode(), addr)
            elif s is vid and data == b"\x20\x36":
                vpeer = addr
            elif s is sen and data == b"\x86\x06\x01":
                speer = addr
        now = time.time()
        if vpeer and now - last > 0.05:
            n += 1
            last = now
            for k, c in enumerate(chunks, 1):
                final = k == len(chunks)
                pkt = bytes([n & 255, 1 if final else 0, k, 0]) + c + (b"\x01\x02\x03\x04\x05" if final else b"")
                vid.sendto(pkt, vpeer)
            if speer:
                sen.sendto(struct.pack(">BxBxBxxxxxxxxxxxxxHxxxx", 10, 20, 30, (n * 3) % 360), speer)


if __name__ == "__main__":
    main()
