# Displays over the LAN, pairing and the web display on a phone: design

- **Date:** 2026-11-19
- **Issues:** epic #75 (Mobile display): #76 (research: approach for mobile displays, decided here); epic #79 (LAN access): #80 (pairing and secure LAN connection). The Android app (#77) has its own spec, `2026-11-19-android-display-design.md`, built on this one.
- **Status:** accepted in brainstorming, 2026-11-19.

## 1. Goal

A phone or tablet on the same network as the computer becomes a Zerknij display. The user pairs it from the settings panel with a QR code (or a link and a code), the phone's browser shows the same screens as the board, full screen and without the screen going off, over an encrypted connection, and the user can revoke the device at any time.

## 2. User decisions (2026-11-19)

1. Two tracks, both specified now: the web display in the phone's browser with pairing (this spec, built first), and a native Android app (the second spec).
2. The connection is HTTPS with a certificate the daemon generates itself (self-signed). The browser shows its warning once; the Android app pins the certificate's fingerprint from the QR code and shows no warning.
3. A paired device can do what the board can: the same topics and the same actions, under the same privacy rules.
4. The picture stays 800×480, scaled to the device's screen in landscape with black bars where the proportions differ.
5. The Android app is a WebView running the web build (second spec).
6. Live checks run in the Android emulator on pc30.

Issue #76 is answered by decisions 2, 4 and 5: the web build in a browser now, a thin native app around it next.

## 3. LAN listener

- **New core key `remote`** (next to `api`, `privacy`, `logging`, `ui`, `display_usb`, `layout`):
  - `enabled: bool`, default `false`;
  - `listen: "host:port"`, default `0.0.0.0:8766`.
- The main API keeps listening where `api.listen` says (default `127.0.0.1:8765`), unchanged.
- With `remote.enabled` the daemon starts a second aiohttp site on `remote.listen`, HTTPS only, serving exactly:
  - `GET /display/` and its files: the built web display, the same files as `/ui/` (from `ui.dir`);
  - `GET /display/ws`: the WebSocket protocol of `ClientHub`, authorized by a device token (§5);
  - `GET /pair`: a static pairing page; `POST /pair`: exchanges a pairing code for a device token.
- Every other path on the LAN listener is 404. The REST API (`/api/v1/state`, `/api/v1/actions/…`), the settings panel, the hooks and the extension hubs are never reachable there.
- A missing or unreadable `ui.dir` makes `/display/` answer with the same message as `/ui/` does today.
- `POST /pair` accepts no `Origin` other than the listener's own (or none).

## 4. Certificate

- On the first start with `remote.enabled` the daemon generates a self-signed certificate (EC P-256, valid 10 years, subject `Zerknij <hostname>`) with `cryptography` (already in the lock file; added as a direct dependency) and writes the certificate and its key to the state directory, owner-only (`platform/private_files.py`).
- Later starts reuse it. A certificate file that is missing, unreadable or does not match its key is generated again (the paired browsers then show the warning once more; the Android app must be paired again, second spec).
- The certificate's SHA-256 fingerprint is shown in the panel's "Urządzenia" page and is part of the QR code (§5).

## 5. Pairing and devices

**Settings panel page "Urządzenia"** (a new page in the panel's navigation):

- A switch for `remote.enabled` and the listener's address; saving them restarts the daemon as any core key change does.
- The certificate fingerprint.
- The list of paired devices: name, when added, last seen (or "połączone" while connected), and "Odwołaj" per device.
- "Dodaj urządzenie" (disabled while the listener is off, with the reason): the user types the device's name (1 to 40 characters) and the page shows:
  - a QR code with `https://<address>:<port>/pair#c=<code>&fp=<fingerprint>`,
  - the same link as text,
  - the code alone, for typing.
- `<address>` is the computer's address on the default route (found by a UDP socket `connect`, no packet sent), editable in the dialog for a machine with several networks.
- The QR code is an SVG made by the daemon with `segno` (a new dependency, pure Python), served to the panel like its other images (`img-src 'self'`).

**Pairing code:**

- 8 characters from an alphabet without look-alike characters, single use, valid 5 minutes, held only in the daemon's memory.
- One pending code at a time; "Dodaj urządzenie" again replaces it.
- Five wrong attempts on `POST /pair` invalidate the pending code.

**`POST /pair`** with `{code}`:

- a valid code creates the device and answers `{token}` (a device token, 32 random bytes, URL-safe); the dialog in the panel shows "Sparowano: <name>" and closes;
- an invalid or expired code answers 403 with a constant message.

**Devices file:** `devices.json` in the state directory, owner-only. Per device: an id, the name, the SHA-256 of its token (never the token), when added, last seen. Written atomically.

**Revoking** removes the device from the file and closes its open connection at once (§6).

Panel endpoints (behind `SettingsGuard`, like the other settings endpoints): the device list, starting a pairing (returns code, link, SVG and expiry), the state of the pending pairing (for "Sparowano"), revoking.

## 6. A device's connection

- The display connects to `wss://<address>:<port>/display/ws?token=<device token>`. The API already writes no access log, so the token is not logged.
- A known token makes the connection a client of `ClientHub` like the board: hello, snapshot, topics, events and actions, all through `PrivacyGate`. Outside an `active` session data is redacted and actions are rejected (`locked`), as for the board.
- An unknown or revoked token closes the WebSocket with code `4401`; a revoke closes the device's open connection with the same code.
- "Last seen" is updated on connect and on disconnect.

## 7. The web display on a phone

**One build, two pages.**

- `/ui/` on the computer works as today (token from `?token=`).
- `/display/` takes the device token from `localStorage`.
- `ds_platform_web.c` looks for the token in the URL first, then in `localStorage`. The address is `location.host` as today; the page picks `wss` on `https`.

**The pairing page `/pair`** (static HTML and JS, no inline script, served with a CSP):

1. reads `c` from the fragment, posts it, stores the token in `localStorage`;
2. removes the fragment from the address bar;
3. goes to `/display/`.

Without a code in the fragment it shows a field for typing the code. An error shows the message from §5.

**Scaling and touch.**

- The 800×480 canvas is scaled by CSS to the largest size that fits the window, centered on black.
- Touch coordinates are mapped back to 800×480.
- In portrait the page shows "Obróć telefon".

**Kiosk in the browser.**

- The first tap asks for full screen and a Screen Wake Lock.
- The wake lock is asked for again when the page becomes visible.
- When the browser refuses the wake lock, a small note says so, and `setup.md` names the Android setting that keeps the screen on while charging.

**Connection loss.**

- Reconnecting works as today.
- Close code `4401` shows "Urządzenie odwołane, sparuj ponownie", removes the token from `localStorage` and stops reconnecting.

## 8. doctor and documentation

- `doctor` gets a line "wyświetlacze w sieci" with three states:
  - off;
  - on: listener address, number of paired devices, certificate fingerprint;
  - ✘: the listener cannot bind, or the certificate cannot be read or written.
- `docs/setup.md` gets a section on displays over the LAN:
  - turning it on,
  - pairing a phone,
  - the browser's certificate warning,
  - keeping the screen on,
  - the Windows firewall prompt on the first start with the listener.

## 9. Tests

**Daemon (pytest):**

- the `remote` key and its defaults;
- the certificate: generated, reused, regenerated when broken, owner-only;
- pairing codes: alphabet, expiry, single use, five wrong attempts, replacement;
- devices file: hash only, atomic write, owner-only;
- the LAN listener answers only its routes (everything else 404, including `/api/v1/state`, `/api/v1/actions/…`, `/settings/` and the hooks);
- a device connection gets the same projection as the board, locked and unlocked;
- `4401` for an unknown token and on revoke;
- the panel endpoints behind the guard;
- the doctor line.

**Display (ctest):** the token source order (URL, then `localStorage`), close code `4401` stops reconnecting.

**Pairing page (`node --test`):** reading the fragment and the request it builds.

**Live (L1, pc30, Android emulator with Chrome):**

| # | Check |
|---|---|
| 1 | Pairing through the link (the emulator's camera does not read the QR), the browser warning once |
| 2 | The screens as on the board, scaled with bars |
| 3 | Touch: an action from the phone runs on the computer |
| 4 | Locking the computer redacts the phone's screen |
| 5 | Full screen and wake lock |
| 6 | Revoking cuts the phone off with the message |
