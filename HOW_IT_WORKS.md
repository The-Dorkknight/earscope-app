# How it works

## Overview

The scope makes its own WiFi network and sends JPEG frames as UDP packets. The
program joins that network, reassembles the frames, and serves them to a web
page on your own device. Only the Python standard library is used.

```
scope ──UDP──▶ Camera thread ──▶ latest JPEG ──▶ HTTP server (127.0.0.1:8080) ──▶ browser / Android WebView
```

- `src/earscope/ne3web.py`: the camera thread, NE3/NE7 protocols, web server and the web UI as one embedded page.
- `src/earscope/families.py`: the other four ear-camera families, the shared stream loop and the Bluetooth wake (below).
- `src/earscope/microscopes.py`: the microscope / borescope / endoscope families and the TCP/HTTP detector (below).
- `src/earscope/app.py`: Android/desktop wrapper (BeeWare Toga) that starts the
  server and shows it in a WebView. Adds WiFi pinning, gallery saving and fullscreen.

## Protocols

Once a second the program says hello to the usual addresses in every protocol and keeps the family that answers.
Both were reverse-engineered by the [haxko hackerspace](https://github.com/haxko/NE3-Scope).

### NE3

- Scope at `192.168.169.1`, UDP port 8800. Start with `ef 00 04 00`.
- Messages start `ef 02`. Each frame has a 56-byte little-endian header,
  followed by 1024-byte chunks.
- The JPEG header is stripped by the scope, so the program rebuilds it from
  fixed quantisation and Huffman tables.
- The tilt angle is text after the first chunk. Each frame is acknowledged;
  a keepalive goes to port 1234.

### NE7

- Scope at `192.168.1.1`, found by a broadcast `66 39 01 01` to ports 58090 and
  46526, which answers with JSON.
- Send `20 36` and video arrives on UDP 44506; send `86 06 01` and tilt data
  arrives on 52219.
- Video chunks have a 4-byte header (frame number, flags, chunk number from 1,
  unused). Flag bit 0 marks the last chunk. Frames are whole JPEGs, trimmed at
  the real `FF D9` end marker because the scope pads them.

### Other families (`families.py`)

Written from other people's published reverse engineering (credits in
[THIRD_PARTY.md](THIRD_PARTY.md)); tested only against the simulators in `tests/`.

| Family | Addresses | Handshake | Frames |
|---|---|---|---|
| Wifiview | `192.168.0.10:8032` (iTiMO `192.168.10.123:8031`) | send `99 99 01 00` + 20 zero bytes (11 times, then every 0.5 s; `99 99 02 00` to stop; always from one port, 36031 if free) | 24-byte header (`66`, position, 2 bytes of format or frame counter, total size, width and height (0 on iTiMO), chunk no, chunk length, packed 3x10-bit accelerometer) then JPEG data |
| Soulear | `192.168.1.1`, UDP 10005 and 10006 | requests start `EE FF EE FF`, sequence, command; ask for device info (command 1), then "open video" (command 4) naming a local UDP port; repeat it as a keepalive | the camera pushes 16-byte-header chunks to that port; accelerometer sample in the header gives the roll angle |
| EarVision (JEGOAT) | `192.168.1.1`, UDP 61501 (video) and 61500 (telemetry) | send `20 01` (every second); `10 01` every 5 s returns JSON with battery and firmware | 24-byte header (frame id, chunk no, chunk count, tilt as a 32-bit float) then JPEG data |
| EarFairy | `192.168.1.1`, RTSP on TCP 7070 `/webcam`, control on UDP 7099 | RTSP `OPTIONS`, `DESCRIBE`, `SETUP` (UDP), `PLAY`; heartbeat `01 01` each second on 7099 | RTP payload type 26 (JPEG, RFC 2435); the JPEG headers are rebuilt from the Q value or the in-band tables; tilt and battery come back on 7099 |

### Microscopes, borescopes and endoscopes (`microscopes.py`)

Same rules: other people's published work, simulator-tested only.

| Family | Addresses | Handshake | Frames |
|---|---|---|---|
| JHCMD (MaxSee, MAX-VIEW, JoyHonest microscopes) | `192.168.29.1`; commands to UDP 20000, video arrives on our own UDP 10900 | `JHCMD` + `10 00`, `20 00`, then `D0 01` twice; `D0 01` again as a heartbeat; `D0 02` to stop. The camera answers on our port 20000 | 8-byte header (frame number, packets in the frame, packet number) then JPEG data; packets can be out of order; the first packet may have 16 odd bytes in front of the JPEG |
| Borescope, older firmware | `192.168.10.123`, TCP 7060 | none: connect and read | `BoundaryS`, 32 header bytes (JPEG size at offset 13 of the whole record), the JPEG, `BoundaryE`. The camera inverts the byte in the middle of every JPEG; the viewer inverts it back |
| Borescope, newer (WF070) firmware | `192.168.10.123`, UDP 8030 | `99 99 01 00` + 20 zero bytes, repeated every second | 51-byte header (JPEG size, 1-based chunk number, frame number), 1390 bytes of JPEG per chunk; the inverted byte's position is calculated from the frame number and size |
| Appotech AX3268 (YPC99, Kerui; GoSky/YCamera app) | `192.168.1.1`, RTSP on TCP 7070 `/webcam` | RTSP over UDP, as EarFairy but without the UDP 7099 telemetry | RTP/JPEG (RFC 2435), same code as EarFairy |
| MJPEG over HTTP | ports 81 (`/stream`), 80, 8080, 8081 (`/?action=stream` and a few more) | plain `GET` | `multipart/x-mixed-replace` JPEGs; if only a snapshot URL exists (`/capture`, `/?action=snapshot`, `/shot.jpg`), it is polled about ten times a second |
| Novatek | `192.168.1.254`: web API on port 80, MJPEG on 8192 | `?custom=1&cmd=3016` (ping); `cmd=3001&par=0/1` switches stream mode, and the viewer tries both if nothing arrives | MJPEG |

Detection: UDP families answer a hello (as above). JHCMD needs a socket bound to
UDP 20000, so the `Detector` class in `microscopes.py` owns one. The TCP and HTTP
families have no hello: every three seconds the detector opens non-blocking
connections to all the candidate ports at once, then confirms each open port
(`BoundaryS` seen, an RTSP reply, an image content type) so a router's web page
is not mistaken for a camera.

### Bluetooth wake (EarVision / `softish-`)

The scope advertises over Bluetooth Low Energy with manufacturer data under
company ID `0x270F`: six bytes of build time, then the six-byte WiFi BSSID.
Its WiFi stays hidden until a client **reads** characteristic `0x0099` of
service `0x9900` (the value doesn't matter). The WPA2 password is the BSSID as
12 lowercase hex characters. `families.wake_scope()` uses the optional `bleak`
package for the read, then the operating system's own tools (`nmcli`,
`networksetup`, `netsh`) to join the network.

## Web server

Plain `ThreadingHTTPServer`. Endpoints:

| Path | Purpose |
|---|---|
| `/` | viewer UI |
| `/frame` | long-poll for the next frame |
| `/snapshot.jpg`, `/stream.mjpg` | latest frame, MJPEG stream |
| `/status`, `/log` | JSON status, log text |
| `POST /save`, `/reconnect`, `/diagnose`, `/wake`, `/restart`, `/shutdown`, `/immersive` | actions |

`POST` requests must carry the header `X-EarScope: 1`, which stops other web
pages from triggering them. The server listens on `127.0.0.1` unless you pass
`--host`. Starting a second copy replaces the first (checked through `/status`).

## Android specifics

- WiFi sockets are pinned to the scope's network with `Network.bindSocket`, so
  the camera works even with mobile data on.
- Gallery saving uses MediaStore, so no storage permission is needed.
- Cleartext HTTP is allowed because the page is served from `127.0.0.1` inside the app.
- Built with Briefcase; see `pyproject.toml` and `.github/workflows/build-android.yml`.

## UI

One canvas, scaled with CSS `object-fit`. In Full, Square and Circle it has the frame's native
resolution. In Fill it takes the shape of the screen area (at most 1920 px on the long side, so old
laptops keep up) and the frame is scaled until it covers every corner:
`s = max((W·cos a + H·sin a)/w, (W·sin a + H·cos a)/h)` for a W×H screen, a w×h frame and tilt a.
Full screen has its own saved view and starts in Fill.
Overlays are HTML, not canvas. The brushed-aluminium panel uses an embedded
WebP grain texture. Fullscreen uses the native API where available and a CSS
fallback elsewhere.
