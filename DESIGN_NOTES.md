# Design notes

Why the project looks the way it does, what was tried, and what is still
unverified. Facts here come from the code and from testing; where something is
a guess it says so.

## Goal

Watch the picture from a cheap WiFi ear camera on a phone or computer without
installing the vendor app ("SL ylz"), which the author did not want on his
devices. No accounts, no analytics, no internet access, and small enough code
to read in an evening.

## Findings

- The scope makes its own open WiFi (`HNDEC-xxxx`) and streams JPEG frames over
  UDP. Two protocols exist in the wild; the author's scope uses **NE7**. NE3 is
  implemented from the haxko reverse-engineering notes and was only tested
  against a simulator. Details: [HOW_IT_WORKS.md](HOW_IT_WORKS.md).
- Some NE7 frames carry a few padding bytes after the real JPEG end marker
  (`FF D9`). The first versions displayed these frames as a small box in a black
  screen on the real scope (shown in the author's photos); trimming each frame
  at the last `FF D9` and letting the canvas fill its area fixed it in the
  simulator. Confirmation on the real scope is still pending.
- The scope has a tilt sensor. NE3 sends it as text after the first chunk; NE7
  sends it on a separate UDP port. Auto-level uses it.
- The light ring is dim for about a second at power-on, then jumps to full
  brightness. Whether that is PWM or a brown-out is **unknown**; no brightness
  command has been found, so the app has no brightness control.

## Added in 1.1.0: more camera families

All taken from other people's published reverse engineering (facts only; the
GPL-3.0 project rbeilvert/otoscope was read for protocol details, no code copied).
Implemented in `src/earscope/families.py`, pure standard library.

| Family | SSID | Transport | Notes |
|---|---|---|---|
| Wifiview (Xylla, iTiMO, Y38) | `Enjoy-`, `JesHome-`, `iTiMO-`, `AIR-ES` | UDP 8032 (iTiMO 8031) | start packet `99 99 01 00` + 20 zeros; 24-byte chunk header with packed 3x10-bit accelerometer |
| i4season / Soulear / Beken | `Soulear-`, SUEAR, inskam | UDP 10005/10006 to 192.168.1.1 | open-video command announces our local port; camera pushes 16-byte-header chunks |
| EarVision / JEGOAT | `softish-xxxxxx` | UDP 61500 control, 61501 video | WiFi hidden until a BLE GATT read; password is the BSSID as 12 lowercase hex |
| EarFairy | `Cooleer_xxxxxx` | RTSP TCP 7070 `/webcam`, RTP/JPEG, UDP 7099 telemetry | RFC 2435 JPEG headers rebuilt in `families.py` |

Bluetooth wake: optional `bleak` reads the GATT characteristic, the advert's
manufacturer data (company 0x270F) gives the BSSID, then the OS tool joins the
WiFi (`nmcli`, `networksetup`, `netsh`).

**Untested on real hardware:** all four families (simulators only), the BLE wake,
the macOS and Windows WiFi join commands, and auto-level direction for the new
families. The Android app cannot do the BLE wake yet.

**Found but not implemented:** JHCMD microscopes (MaxSee/JoyHonest, 192.168.29.1,
UDP 20000/10900); a TCP 7060 MJPEG endoscope (n8henrie). Ideas: LED control,
Android BLE wake.

## Added in 1.2.0: microscopes, borescopes, endoscopes

Researched by following the links that the published projects themselves cite.
Implemented in `src/earscope/microscopes.py` (standard library only).

| Family | What the sources say | Source quality |
|---|---|---|
| JHCMD (MaxSee, MAX-VIEW, JoyHonest) | `192.168.29.1`; `JHCMD` commands on UDP 20000, video to our UDP 10900; 8-byte packet header; MAX-VIEW keeps the frame number constant, reorders packets and puts 16 odd bytes before the JPEG in packet 0 | czietz (code, 2020), HeikoGr (observed on a MAX-VIEW), several viewers |
| Borescope TCP 7060 | `BoundaryS` + 32 header bytes + JPEG + `BoundaryE`; one byte in the middle of the JPEG inverted | n8henrie, mplough, mkarr (firmware analysis) |
| Depstech WF070 (UDP 8030) | newer firmware: UDP, needs a "send me video" packet every second, the inverted byte's index comes from the frame number and size | jagheterfredrik (a small script, no licence) and mkarr's formula; both agree |
| Appotech AX3268 | RTSP 7070 `/webcam`, RTP/JPEG; plain-text `GETINFO` etc. on the same port | CameraCID; same hardware as the Kerui endoscope security write-up |
| MJPEG / snapshot over HTTP | not one camera but a common pattern (ESP32-CAM `:81/stream` and `/capture`, mjpg-streamer `/?action=stream`) | generic; the URL list is a guess at what is common |
| Novatek | MJPEG on `:8192`, web API `?custom=1&cmd=N&par=M`; which `cmd=3001` parameter selects MJPEG is not documented, so both are tried | forum threads about dashcams; **lowest confidence**, and the i4season library only mentions it |

Decisions:
- Detection of TCP / HTTP families is a parallel non-blocking connect scan every 3 s followed by a content check, so a router's login page is not taken for a camera.
- The borescope byte inversion is applied unconditionally. If a firmware does not do it, the picture will show one corrupt byte near the middle (a stripe); there is no way to tell without decoding the JPEG, which would need a library.
- Snapshot polling uses a new connection per picture (about ten a second); simple and works on every server.

Found but **not** implemented:
- i4season sub-family C (`23 36 …` to UDP 6080, `66 00 01 …` to 6090): only the hello is documented, not the video.
- The borescopes' `SETCMD` UDP 50000 commands (change SSID/password, reboot) and JHCMD's LED command (`JHCMD 20 02 <0-100>`), battery (`FDWN` status on UDP 20001) and button messages: possible, but the viewer has no controls for them yet, and writing settings to a camera I can't test is risky.
- Cameras that only offer H.264 over RTSP: no decoder without a third-party library.

## First real-hardware report: EarVision `softish-985f02` (Linux Mint, 2026-10-13)

- The Bluetooth scan found it and decoded the advert (BSSID and password as expected).
- Connecting worked, but bleak reported characteristic `00000099-…` "could not be found", so no knock, and the WiFi never appeared.
- Possible causes: BlueZ handing over a stale or half-read table, or this firmware putting the knock somewhere else. 1.2.1 logs the full table so the next attempt tells us which.

## Decisions

| Decision | Instead of | Why |
|---|---|---|
| One Python file with only the standard library for the viewer | A framework or native app | Easy to read and audit; runs anywhere Python runs |
| Browser UI served from `127.0.0.1` | A native GUI toolkit | Same UI on desktop and Android; one code path |
| Android app = Toga `WebView` around the same server (Briefcase) | A Termux backend | Single APK, no extra apps, builds locally or on GitHub |
| Auto-detect the protocol | Asking the user | Users don't know which protocol they have |
| Full-resolution picture by default | Always cropping to a square | Don't throw away pixels; Square and Circle are optional views |
| Pin sockets to WiFi on Android (`Network.bindSocket`) | Relying on Android's routing | Android prefers mobile data when the scope's WiFi has no internet |
| Gallery saving through MediaStore | Storage permission | The app asks for network permissions only |
| Texture from an embedded WebP grain | Stripe gradients | Repeating gradients looked like parallel lines, not brushed metal |

## Not done / ideas

- Brightness control (see above).
- A hardware test of NE3, and of the Android app on a real phone.

## What is untested

- The Android APK and the GitHub workflows have never been run.
- Nothing from 1.1.0 or 1.2.0 (see above) has touched real hardware. The 1.2.0 simulators were written from the same descriptions as the code, so they cannot catch a misreading shared by both.
- The Novatek stream mode, the borescope inversion on newer firmware variants and the HTTP URL list are the most likely to need fixing on real cameras.
- Everything else was tested against the simulators in `tests/` plus the
  author's real NE7 scope for the basic stream, diagnostics and fullscreen.

## Testing a change

```sh
python3 tests/test_families.py     # unit checks + one e2e per family (new ones also via auto-detection)
python3 tests/test_smoke.py        # starts the simulated scope and the viewer
python3 tests/fake_ne7.py          # or run the simulator alone and open the viewer
python3 src/earscope/ne3web.py --camera-ip 127.0.0.1 --protocol ne7 -v
```

`tools/scopeprobe.py` is a stand-alone script that helps work out which
protocol an unknown scope speaks.


## 1.2.2: first real confirmation of the EarVision knock
- nRF Connect on a phone shows the scope's table exactly as published: service 0x9900, characteristic 0x0099 (READ, value 0xAD), plus 0x1800/0x1801; not bonded. Pressing the read arrow made `softish-985f02` appear in the laptop's WiFi list (WPA2). It is an ordinary BLE read, not a Bluetooth PAN.
- The laptop failure (BlueZ/bleak: connect OK, no services, link dropped after ~5 s) is the host stack, not the scope. Workarounds added: read by UUID without the service list, gatttool, scripted bluetoothctl, hidden-network `nmcli` join.
- Password scheme (BSSID from the advert, 12 lowercase hex) is from the published project; confirmed afterwards: this unit accepted it.


## 1.2.3: light probe
- Known JEGOAT control-port messages: 10 01 heartbeat (reply: JSON telemetry), 20 01 / 20 02 video start/stop. The first byte looks like a group (1 = control, 2 = video), the second a sub-command. rbeilvert/otoscope has an LED control only for EarFairy; no public source covers the EarVision light.
- The probe sweeps groups 0x30-0x70 first (sub 0-3, argument 01/00/none), then neighbouring sub-groups, then the rest, skipping the three known commands. The user watches the LED and marks the hit; the log keeps the last twelve commands.
- Status at writing: unverified on hardware. If the light turns out to be a pure hardware/button feature, the probe will find nothing.
- The scope's tilt sensor drives the picture angle (like the other families); Auto-level is off by default for this family.


## 1.3.0: full screen, and two scopes later
- **Why the picture looked tiny.** Full fits the whole tilted frame inside the screen. Measured on a 1366x768 window in full screen with a 1280x720 frame: 0% of the canvas is black when level, 74% at 45 degrees, 68% at 90. Ear scopes are nearly always held tilted, so the worst case is the normal case.
- **Fill** scales the frame until it covers the screen. Measured 0% black at 0, 30, 45, 90, 171 and 250 degrees, on 1366x768, 390x844 and 844x390.
- **The cost:** at 45 or 90 degrees on a 16:9 screen the picture is enlarged about 2x and 1.8x, so the edges are lost, and the size changes a little as the scope turns. Rejected: a fixed 2x enlargement (steady, but throws the edges away even when level) and a fixed fit-to-height (steady, but black sides come back at 90 degrees).
- **The full screen bug.** The page is one plain script. `function wake()` (show the full-screen bar) and `async function wake()` (Bluetooth) had the same name; the later one silently replaces the first. The helper is now `showBar()` and `tests/test_smoke.py` checks every function name is unique.
- **EarVision `softish-` scope, given up on:** picture worked, the light never did. No light command was found. The Bluetooth read from a phone (nRF Connect) was reliable; the Linux laptop's own was not.
- **Second scope** ("full HD", about 6 dollars, WiFi name like `imto...`, exact name and family not recorded yet): one read with nRF Connect made its WiFi appear and its light come on. Since then it does both by itself at power-on. Identified in 1.3.1, below.


## 1.3.1: the second scope is an iTiMO
- **Evidence:** the viewer's log says `found wifiview scope at 192.168.10.123:8031`. [Endoscope-Hacking](https://github.com/raunak51299/Endoscope-Hacking) (captures of a real `iTiMO-0877`) and [rbeilvert/otoscope](https://github.com/rbeilvert/otoscope) both give that address and port for iTiMO. The owner remembers the WiFi name as "imto...".
- **Is it a `softish-` (EarVision / JEGOAT) scope?** No. Those use UDP 61501/61500 with a different header and a WPA2 password. This one answered the iTiMO start command on 8031.
- **Already reverse engineered?** Yes, by the two projects above. What we have not found written down anywhere is the Bluetooth part: this unit's WiFi was hidden until one read with nRF Connect, and has come up by itself at every power-on since. The otoscope project treats the iTiMO's Bluetooth advert as a way to find it, not as a lock. A one-time unlock that is remembered fits what was seen, on one unit; which characteristic was read was not recorded.
- **The two sources disagree on bytes 2-3 of the header:** picture format and flag, or a frame counter. The code now relies on neither: the pair only separates one picture from another, and JPEG is recognised by its first bytes.
- **The stall:** the log shows a picture, silence after about a second, a new search after 10 s, a picture 6 s later, silence again. WiFi loss, packet order and the camera forgetting us all fit. The new counters in the log should tell them apart: no packets means the camera stopped sending, many incomplete pictures means loss.
- **Light:** the camera reports a `cam_brightness` setting. The vendor app can change settings, but no safe command is published, so the viewer only reads it.
- **Fill on real hardware:** confirmed working by the owner on this scope.


## 1.3.2: one viewer at a time?
- **Report (iTiMO, Linux Mint):** second connection, WiFi up, no picture for 2 minutes. The owner switched the scope off and the picture appeared at that moment, so he switched it on again.
- **Suspect:** detection sent the start command from one UDP port and the viewer then opened another. If the camera serves one address and port until that viewer goes quiet, the second port gets nothing. It would also explain the 6 seconds between "found" and "streaming" in the 1.3.0 log. The picture at switch-off is not explained by this.
- **Test:** `tests/fake_cams.py itimo-hold` serves one viewer and holds it for 60 s. 1.3.1 gets no picture from it on first start; 1.3.2 does in under a second.
- **Decision:** one socket for this family for the life of the program, bound to UDP 36031 when that is free, so a restarted viewer looks like the same one. The stop command (`99 99 02 00`, from the otoscope project) is sent when a session ends or the program quits.
- **If it happens again,** the log separates the causes. "Still looking" with no 192.168.10.x address: the computer has no address on the scope's network. "Found" and then "0 packets": the camera is not sending. Many incomplete pictures: a weak signal.
