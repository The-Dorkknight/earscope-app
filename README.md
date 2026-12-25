<p align="center"><img src="docs/images/icon-512.png" alt="Tmu Ear Violator 4000" width="160"></p>

# Tmu Ear Violator 4000 Streamer

Use your cheap WiFi ear camera without the vendor app.

A viewer for cheap WiFi ear cameras (otoscopes), microscopes, borescopes and
endoscopes that normally need a vendor app ("SL ylz", "EarVision", "Soulear",
"Cooleer", "MAX-VIEW", "Depstech" and friends). It speaks the protocols of
twelve camera families, so one program covers most of that market, and it
never touches the internet.

**[Project page](https://The-Dorkknight.github.io/earscope-app/)** ·
**[Download for Android](../../releases/latest)** ·
**[📘 Manual and research notes as one PDF](docs/EarViolator4000-manual.pdf)** ·
🎬 Promo pictures: [tall](docs/EarViolator4000-promo-shorts.pdf), [wide](docs/EarViolator4000-promo-screen.pdf) ·
by Matthew Armstrong

<p align="center">
  <img src="docs/images/gui-desktop.webp" alt="The viewer in a desktop browser, shown with a test pattern" width="720">
</p>
<p align="center">
  <img src="docs/images/gui-fullscreen.webp" alt="Full screen: the picture fills the display edge to edge" width="720"><br>
  <sub>Full screen, edge to edge. Screenshots show a simulated camera with a test pattern.</sub>
</p>

- **No trackers, no ads, no analytics, no accounts.** The app never contacts the internet.
- **Android app** that asks for network access only.
- **Desktop version**: one Python file with no dependencies, for Windows, macOS and Linux.
- Works with **twelve camera families** (table below) and detects which one your scope is.
- Wakes scopes that hide their WiFi until a Bluetooth knock (EarVision / `softish-`), on desktop.
- **Edge-to-edge full screen** (button, F key or double-click): the picture fills the whole display at any tilt, and the controls fade away.
- Four views: Full (whole frame), Fill (no borders), Square and Circle. Auto-level from the scope's tilt sensor, mirror, rotate, zoom.
- Snapshots (PNG) and video recording.
- Log panel with one-click diagnostics, plus Reconnect and Restart buttons.

## Licence and disclaimer

Source-available under the **[PolyForm Noncommercial License 1.0.0](LICENSE.md)**:
free for personal, hobby, educational and other non-commercial use. It is not
an OSI "open source" licence, because commercial use is not permitted.

**No warranty. Use at your own risk.** The author accepts no liability for any
injury, damage or loss. The app shows this notice on first start.

This is a hobby project, **not a medical device**. Don't push the scope further
in than is comfortable, and see a doctor or nurse for pain, discharge, hearing
changes, or wax you can't shift safely.

## Which cameras work?

| Family | Look for this WiFi name | Companion app it replaces | Tested |
|---|---|---|---|
| **NE7** | `HNDEC-xxxx` | SL ylz | real scope (the author's) |
| **NE3** | `HNDEC-xxxx` (older) | SL ylz | simulator only |
| **Wifiview** ("Xylla", iTiMO, Y38) | `Enjoy-`, `JesHome-`, `iTiMO-`, `jetion_`, `AIR-ES` | AIR-Look, iTiMO | real iTiMO scope (picture, light, full screen); the others simulator only |
| **Soulear** (i4season / Beken, sold under dozens of brand names) | `Soulear-`, `SUEAR`, `i4season`, `inskam` | Soulear / Suear | simulator only |
| **EarVision** ("JEGOAT") | `softish-xxxxxx` (hidden until woken, see below) | EarVision | real scope: picture works, light does not |
| **EarFairy** | `Cooleer_xxxxxx` | Cooleer | simulator only |
| **MaxSee / MAX-VIEW / JoyHonest** microscopes | `Maxsee_xxxx`, `MAXVIEW-xxxx`, `JH-` (camera at `192.168.29.1`) | MAX-VIEW, Max-see | simulator only (others have used it on real ones) |
| **Depstech-style borescopes**, older firmware | camera at `192.168.10.123`, TCP 7060 | "WiFi endoscope" apps | simulator only |
| **Depstech WF070 borescopes**, newer firmware | camera at `192.168.10.123`, UDP 8030 | Depstech View | simulator only |
| **Appotech AX3268 endoscopes** (YPC99, Kerui, GoSky/YCamera) | camera at `192.168.1.1`, RTSP on 7070 | YCamera | simulator only |
| **Anything serving MJPEG or JPEG over HTTP** (ESP32-CAM, mjpg-streamer) | camera answers on port 80, 81, 8080 or 8081 | whatever it came with | simulator only |
| **Novatek-chip cameras** | camera at `192.168.1.254` | various | simulator only, lowest confidence |

The Soulear row also covers the **MS5** WiFi microscope (`192.168.1.1`). Many
microscopes and borescopes have no recognisable WiFi name, so they are found by
their address and port instead; the viewer checks all of them for you.

**The iTiMO scope** is a "full HD" one that cost about 6 dollars. Its WiFi stayed hidden and its light
off until one Bluetooth read with the nRF Connect phone app. It has worked by itself since then.

"Simulator only" means the code follows other people's published reverse
engineering of those cameras and passes its tests against a simulated camera,
but nobody has tried it on the real thing yet. If yours works, or doesn't,
please [open an issue](../../issues/new/choose) with the log.

### Scopes that hide their WiFi (EarVision / `softish-`)

These scopes don't show up in your WiFi list until a phone app sends a hidden
Bluetooth message. The viewer can do that for you on Windows, macOS and Linux:

Switch the scope on, start the viewer, and press **Wake scope (Bluetooth)**
(or start it with `--wake`). The first time, it installs its one extra
Bluetooth helper (bleak) by itself, needing internet for a few seconds. It finds
the scope, wakes it, and joins its WiFi for you. The WiFi password is derived
from the scope's own Bluetooth broadcast, so there is nothing to type.

If it can't join the WiFi by itself, the log shows the name and password, and
the **Copy WiFi password** button in the log panel copies it for you.
If the wake itself fails (it did on the author's Linux laptop), a phone works: in the free nRF Connect
app connect to `SOFTISH-xxxxxx` and read the characteristic `0x0099` (service
`0x9900`); the scope's WiFi then appears.
The Android app can't do the Bluetooth step yet.

**Scope light (experimental).** The EarVision scope's light has no known command. In the log panel,
**Probe light** tries likely commands one at a time while you watch the LED; press **Light changed!**
when it reacts, and the log shows which commands were just sent. You can also type bytes into the
**Send** box (hex, e.g. `30 01 01`). Guesswork on unknown firmware, at your own risk.

## Quick start: double-click

1. Turn the scope on (hold the button for 3 seconds) and join its `HNDEC-xxxx` WiFi (no password).
2. Double-click the launcher for your system. You need Python 3.8+, nothing else.

| System | Double-click |
|---|---|
| Linux | `TmuEarViolator4000-Linux.sh` (if asked, choose *Run*) |
| Windows | `TmuEarViolator4000-Windows.bat` |
| macOS | `TmuEarViolator4000-Mac.command` (first time: right-click, *Open*) |

A browser tab opens with the picture. If the scope is on its WiFi it is found automatically. A plain MJPEG stream for VLC or OBS is at
`http://localhost:8080/stream.mjpg`. From a terminal:
`python3 src/earscope/ne3web.py --help` lists the options (`--port`,
`--camera-ip`, `--protocol auto|ne3|ne7|wifiview|i4season|jegoat|earfairy|jhcmd|borescope|depstech|appotech|mjpeg|novatek`, `--wake`, `--no-browser`, `--version`, `-v`).

## Android (10+)

Get the latest `EarViolator4000-x.y.z.apk` from the
[Releases](../../releases/latest) page. Open it on your phone and allow
installing from your browser or file manager when Android asks. Each release
includes `SHA256SUMS.txt`, so you can check the file is the one GitHub built
from this source. Then join the scope's WiFi (if Android warns there's no
internet, choose **Stay connected**) and open **Tmu Ear Violator 4000
Streamer**; it finds the scope by itself.

Snapshots go to *Pictures/EarViolator4000* and recordings to
*Movies/EarViolator4000*. See [BUILDING.md](BUILDING.md) to build the APK yourself.

## Troubleshooting

| Symptom | Try |
|---|---|
| "Awaiting signal" forever | Check you're on the scope's WiFi, then press **Run diagnostics** in the Log panel. No WiFi visible at all? Try **Wake scope (Bluetooth)**. |
| WiFi keeps dropping (Android) | Choose **Stay connected** when Android says the network has no internet. |
| Address already in use | Just run it again: a newer copy replaces the old one. **Restart service** does the same from the UI. |
| Picture is small with black around it | Press **Full screen** (it fills the display), or press **Full** until it says **Fill**. The Full view shows the whole frame, so it shrinks when the scope is tilted; turning **Auto-level** off also stops that. |
| WiFi is connected but no picture (iTiMO) | Update to 1.3.2. If it still happens, copy the log into an issue: it shows whether the camera is sending. |
| Full screen opens the log | Fixed in 1.3.0; update. |
| Picture is a small box in black at every angle | Update to 1.0.0 or later (fixed against the simulator; not yet confirmed on every real scope). If it persists, include the log lines `NE7 frame ends:` and `streaming (NE7):` in your bug report. |
| Light ring is dim for a second at power-on | Normal for these scopes; the brightness is not controllable from the app. |

Still stuck? [Open an issue](../../issues/new/choose) and paste the log.

## Privacy and security

| | |
|---|---|
| Permissions | `INTERNET` and `ACCESS_NETWORK_STATE` only |
| Talks to | the scope on its own WiFi, and itself on `127.0.0.1` (desktop only, for the optional wake: your Bluetooth adapter) |
| Code | two Python files: [`app.py`](src/earscope/app.py) and [`ne3web.py`](src/earscope/ne3web.py) |

The scope's own WiFi has no password: anyone in range can connect while it's
switched on. See [SECURITY.md](SECURITY.md) to report a problem.

## More documentation

- [HOW_IT_WORKS.md](HOW_IT_WORKS.md): protocols, architecture, endpoints
- [CHANGELOG.md](CHANGELOG.md) · [every build, with code changes](docs/HISTORY.md) · [CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md)
- [THIRD_PARTY.md](THIRD_PARTY.md): credits and bundled components
- [BUILDING.md](BUILDING.md): build the APK, signing, releasing
- [DESIGN_NOTES.md](DESIGN_NOTES.md): findings, decisions, what is untested

## Tests

`python3 tests/test_smoke.py` and `python3 tests/test_families.py` run the viewer against
simulated scopes (one per family, and every new family is also run through auto-detection); no hardware needed. `python3 tests/test_ui.py` checks
the views and full screen in a real browser (needs Playwright; skipped without it). The real-camera behaviour of
everything except NE7, iTiMO and EarVision (picture only), the Android app, the Bluetooth wake and the GitHub workflows is untested.

## Credits

Written by Matthew Armstrong. Camera protocols reverse-engineered by others: NE3 and NE7 by the
[haxko hackerspace](https://github.com/haxko/NE3-Scope) (WTFPL); the other families by the
authors of [rbeilvert/otoscope](https://github.com/rbeilvert/otoscope),
[HeikoGr/wifi-cam-proxy](https://github.com/HeikoGr/wifi-cam-proxy), [czietz/wifimicroscope](https://github.com/czietz/wifimicroscope),
[mkarr/boroscope_stream_fixer](https://github.com/mkarr/boroscope_stream_fixer) and others (see [THIRD_PARTY.md](THIRD_PARTY.md)). Android app
built with [BeeWare](https://beeware.org). Not affiliated with any camera
maker, seller or app developer; product names are used only to describe
compatibility.
