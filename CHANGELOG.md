# Changelog

## 1.2.3 – light probe, direct Bluetooth read (Linux)
- **EarVision scopes: "Probe light" (experimental).** Nobody has published the light command for these scopes. The log panel's **Probe light** button sends likely two-byte commands to the control port (UDP 61500), one every ~1.2 s, numbered in the log; press **Light changed!** when the LED reacts and the log lists the last commands. A **Send** box sends any hex bytes (e.g. `30 01 01`). It is guesswork on unknown firmware and can in principle do anything the firmware accepts; it never sends anything longer than two command bytes plus one argument byte.
- The scope's full telemetry JSON is logged once and any changed field afterwards (a light field may show up there).
- Linux wake: reads the knock with one direct ATT request over an L2CAP socket (no service discovery, nothing to install), before bleak, gatttool and bluetoothctl. Simulator-tested only. The bluetoothctl fallback no longer logs its own help text.
- Auto-level starts off for EarVision scopes (their tilt sensor swung the picture about); the button turns it on.

## 1.2.2 – one-click wake, copyable WiFi password
- First real-hardware success: on a `softish-` scope, a Bluetooth read of characteristic 0x0099 (done from a phone with nRF Connect) made the scope's WiFi appear. So the knock is confirmed; the Linux laptop's Bluetooth stack (BlueZ + bleak) was what failed, returning an empty service list.
- **Wake scope (Bluetooth)** now installs its one dependency (bleak) by itself into `~/.earscope/venv` the first time, so no pip/apt steps (works with Mint's "externally managed" Python).
- If bleak sees no services it reads the characteristic by UUID, then falls back to `gatttool` and a scripted `bluetoothctl` read. Hidden-network WiFi join on Linux. Logs what BlueZ knows about the scope.
- The scope's WiFi name and password are always written to the log and a **Copy WiFi password** button appears in the log panel after a wake, for joining by hand.

## 1.2.1 – Bluetooth wake fix (first real EarVision test)
- On a real `softish-` scope under Linux the wake connected but bleak said characteristic 0x0099 "could not be found". The wake now writes the camera's whole Bluetooth table to the log, also tries any other 0x0099 or readable characteristic in service 0x9900, retries three times, and on Linux clears BlueZ's cached copy of the table between tries.

## 1.2.0 – WiFi microscopes and borescopes
- New families, all from other people's published reverse engineering and simulator-tested only: **MaxSee / MAX-VIEW / JoyHonest** microscopes (JHCMD, UDP 20000/10900), **Depstech-style borescopes** (older firmware over TCP 7060, newer WF070 firmware over UDP 8030, both with the one-inverted-byte quirk undone), **Appotech AX3268 endoscopes** (YPC99 / Kerui, RTSP on 7070), **MJPEG or single-JPEG over HTTP** (ESP32-CAM, mjpg-streamer and similar) and **Novatek-chip cameras** (192.168.1.254). The Soulear family already covers the MS5 microscope.
- Auto-detection now also scans TCP and HTTP ports, in parallel, so a silent address costs a fraction of a second.
- RTSP and HTTP connections are pinned to the scope's WiFi on Android like the UDP ones.
- Tests: 7 more simulated cameras, each run by name and by auto-detection (CI runs them).

## 1.1.0 – more cameras
- New protocol families (from published reverse engineering, simulator-tested only): Wifiview ("Xylla", iTiMO, Y38), Soulear (i4season / Beken), EarVision (JEGOAT / `softish-`), EarFairy (RTSP).
- **Wake scope (Bluetooth)** button and `--wake`: makes EarVision scopes show their hidden WiFi, derives the WPA2 password and joins it (desktop; needs `pip install bleak`).
- Auto-detection now tries every family; `--protocol` accepts them by name.
- Tests for every family (`tests/test_families.py`) with simulated cameras; CI runs them.
- Double-click launchers, version and build date in the window title and `--version`.
- Release workflow creates the GitHub release itself from the version in `pyproject.toml`; no manual tagging.
- Fixed the bug-report form, which GitHub could not parse.
- Docs: BUILDING.md, DESIGN_NOTES.md.

## 1.0.0 – first public release
- Licence: PolyForm Noncommercial 1.0.0; first-start disclaimer added.
- Fix: video shown as a small box / white bar on some NE7 scopes (frames trimmed at the real JPEG end, canvas fills its area).

## 0.6
- Brushed-aluminium instrument-panel look with HUD overlays, phone portrait and landscape layouts.
- Fullscreen mode, new icon, project page.

## 0.5
- NE7 protocol support and automatic protocol detection.
- Log panel, diagnostics, Reconnect and Restart service; takeover of old copies.

## 0.1–0.4
- NE3 viewer, desktop web UI, Android app via Briefcase, GitHub Actions build.
