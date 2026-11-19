# Displays over the LAN — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A phone or tablet on the same network becomes a Zerknij display: the user pairs it on the settings panel's new "Urządzenia" page (QR code, link or code), and its browser shows the board's screens over HTTPS, scaled, full screen and without the screen going off, until the device is revoked.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-19-lan-displays-design.md` (decisions 1–6, not reopened here). The daemon gets a package `zerknij/remote/`: a self-signed certificate, a registry of paired devices (token hashes only), pairing codes, and a second aiohttp site with TLS on `remote.listen` that serves only the display page, the client WebSocket and cover art for device tokens, and the pairing page. The settings panel gets a devices API (`settings/devices.py`) and the page "Urządzenia" (QR drawn by the panel from the module matrix the daemon computes); `doctor` gets a line. The display (one web build for `/ui/` and `/display/`) gets a remote mode: `wss`/`https` endpoints, the device token from the page's storage, close code `4401`, scaling and a kiosk overlay, with the page logic in a `--pre-js` file tested by `node --test`. The Android app (`2026-11-19-android-display.md`) builds on the contract below.

**Tech Stack:** Python 3.12 (uv), aiohttp (a second `AppRunner` with an `ssl.SSLContext`), `cryptography` (now a direct dependency; 50.0.2 in the lock), `segno` (new, pure Python, QR matrix), pydantic, pytest, mypy strict, ruff (daemon); Preact 10 + htm without a build step, `node --test` (panel, pairing page); C11, LVGL 9.6, Emscripten 6.0.11 (`--pre-js`), Unity (display); the Android emulator on pc30 (L1).

**How to read this plan:** as the layout editor plan: no code; binding names, interfaces, requirements, named acceptance tests, files and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen texts in Polish, quoted exactly.

**Issues:** #80 (pairing and secure LAN connection) and its epic #79 (LAN access), #76 (research: the approach for mobile displays, answered by the spec's decisions); all closed in F1. Epic #75 (Mobile display) stays open for #77 (the Android plan) and #78.

---

## Ground rules

- **Branches.** `feat/remote` from `main` after this plan's commit. Each task in `.worktrees/rem-<task>` on `feat/remote-<task>`, created from the main checkout (`git -C /home/pc30/Desktop/zerknij worktree add …`, never inside another worktree), merged back into `feat/remote` after its review. F1 merges into `main`. On pc30 never run `uv sync` in the main checkout while the service runs from it.
- **Full check per task.** Daemon and panel tasks: `uv run ruff check src tests tools`, `uv run ruff format --check src tests tools`, `uv run mypy src tools`, `uv run pytest -q`, the CPython 3.12.3 run (`UV_PROJECT_ENVIRONMENT=<scratchpad>/venv-3123 uv sync --locked --python 3.12.3`, then `uv run --python 3.12.3 pytest -q` with the same variable), `(cd extensions && node --test)`, `(cd tests/settings_ui && node --test)`, from D2 on `(cd tests/remote_ui && node --test)`. Display task: `cmake --build build-host -j8` and `ctest --test-dir build-host --output-on-failure` free of sanitizer reports, `(cd tests/web && node --test)` in `display/`, the web build (`source ~/emsdk/emsdk_env.sh && emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web`, `cmake --build build-web -j8`) with `tools/web-smoke.sh`, and the firmware build (`export PATH=$HOME/esp/bin:$PATH`, then `. ~/esp/esp-idf/export.sh`, `cmake --build firmware/build -j8`; the platform layer grows, so the firmware must still link). Builds at most `-j8`.
- **Reviews.** One combined review per task; **deep review** for D1 (certificate, device tokens, pairing codes), D2 (what the network can reach, the WebSocket's authorization, revoking, the stop budget) and E1 (the token in the page, `4401`).
- **Tests never reach real services** (root `CLAUDE.md`: guards, fake DBus, fake network, no serial ports). Listeners in tests bind `127.0.0.1:0`; test clients connect over TLS and check the server certificate's fingerprint (no certificate verification against a CA). A daemon started by hand (screenshots) is a separate instance: `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR` in a temporary directory, `api.listen: 127.0.0.1:18765`, `remote.listen: 127.0.0.1:18766` (the emulator reaches it as `10.0.2.2:18766`), never the service's config. Never read `~/.config/zerknij*`.
- **Dependencies.** `cryptography` and `segno` in `pyproject.toml` with lower bounds as the other dependencies, `uv lock` updated (the lock is the pin; the Windows runtime is built from it).
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines, never bare `git stash`. No features beyond the spec.

## Notes on the spec

1. **Cover art on the listener.** Spec §3 lists the page, the WebSocket and pairing. The web display also fetches the player's cover art by HTTP (`ds_app_fetch_art`, today `GET /api/v1/media/art` with the API token), so the listener serves the same handler at `GET /display/art`, authorized by a device token; without it the phone's player shows no cover.
2. **The pairing page's files.** `/pair` has no inline script or style (it is served with a CSP), so its script and stylesheet are `/pair/pair.js` and `/pair/pair.css`.
3. **The QR code is drawn by the panel.** The daemon computes the QR module matrix with `segno` and returns it in the pairing answer; the panel draws it as an inline SVG `<path>` with colours from CSS classes. An `<img>` cannot load it from the settings API (every `/api/v1/settings/*` call needs the panel's per-tab session header) and the panel's CSP blocks `data:` images. This replaces spec §5's "an SVG … served to the panel like its other images".
4. **Closing the pairing dialog cancels the code**, so a code lives only while its dialog is open (at most 5 minutes). The dialog also says when five wrong attempts invalidated the code.
5. **Remote mode is `location.protocol === "https:"`**, in the page's script and in C alike: the listener is HTTPS only, `/ui/` is plain HTTP on the loopback.
6. **The first tap goes to an overlay.** „Dotknij, aby włączyć pełny ekran” covers the canvas until the first tap, which asks for full screen and the wake lock, so that tap never reaches a widget (a tap on a macro would run it). The overlay comes back when the page leaves full screen.
7. **`/display/` without a token goes to `/pair`** before the display starts, instead of the offline text „Brak tokenu: otwórz przez zerknij ui”, which names a command the phone does not have.
8. **A listener that cannot start does not stop the daemon.** A port in use, a certificate that cannot be read or written, or a devices file that cannot be read leaves the listener off with a reason: logged with constants, shown on the page, ✘ in `doctor` (spec §8). A devices file that cannot be read is never overwritten.
9. **`doctor` checks the listener itself**: the config, the certificate file, the devices file and a TLS handshake to the listener that compares the certificate. The `health` topic and the protocol do not change.
10. **`remote.listen` must not use `api.listen`'s port** (config validation).
11. **The Origin rule** (spec §3, `POST /pair`) also covers `/display/ws` and `/display/art`.
12. **The Android environment is set up here** (task A0: JDK 17, Android SDK, emulator, AVD), because this plan's L1 runs in the emulator; the Android plan adds only what building the app needs.

## Binding interfaces

### LAN contract (shared with the Android plan)

The Android plan uses these names unchanged; a change here is a change there.

- **Listener.** Core key `remote`: `enabled: bool = false`, `listen: str = "0.0.0.0:8766"` (`host:port`, IPv6 in brackets). HTTPS only (TLS 1.2 or newer) with the daemon's self-signed certificate.
- **Routes on the listener**; every other path answers 404 `{"ok": false, "error": {"code": "not_found", …}}`:
  - `GET /display/` and `GET /display/index.html`: the display's `index.html` from `ui.dir`, read per request; no token.
  - `GET /display/ws?token=<device token>`: the client protocol of `ClientHub`.
  - `GET /display/art?token=<device token>`: the cover art, with the answers of `GET /api/v1/media/art` (note 1).
  - `GET /pair`, `GET /pair/pair.js`, `GET /pair/pair.css`: the pairing page.
  - `POST /pair`: a pairing code for a device token.
- **Origin.** `POST /pair`, `/display/ws` and `/display/art` refuse a request whose `Origin` header is present and is not `https://<Host header>`: HTTP 403 `bad_origin` with the message of `settings/access.py` („Niedozwolone pochodzenie żądania (Origin)”), the WebSocket before the upgrade. A request without `Origin` (the Android app's own request) passes.
- **Pairing link** (the QR content): `https://<address>:<port>/pair#c=<code>&fp=<fingerprint>`; `<address>` an IPv4 address or a host name (IPv6 in brackets); the fragment holds `c`, then `fp`, nothing else.
- **Pairing code:** 8 characters from `ABCDEFGHJKMNPQRSTUVWXYZ23456789`; bare in the link; the panel shows it as `XXXX-XXXX`; the daemon accepts it case-insensitively and ignores `-` and spaces. Single use, valid 5 minutes, one pending code at a time, five wrong attempts invalidate it.
- **Fingerprint:** SHA-256 of the certificate's DER bytes; in the link 64 lowercase hex characters; in the panel uppercase hex pairs joined by `:`; input accepted in either form (case-insensitive, `:` and whitespace ignored).
- **`POST /pair`:** a JSON body `{"code": "<code>"}` of at most 1 KiB.
  - 200 `{"token": "<device token>"}`; a device token is 32 random bytes in URL-safe Base64 without padding (43 characters `[A-Za-z0-9_-]`).
  - 403 `{"ok": false, "error": {"code": "pair_refused", "message": "Nieprawidłowy albo wygasły kod parowania"}}` for any wrong, expired, used or absent code, also when no pairing is pending.
  - 400 `{"ok": false, "error": {"code": "bad_request", "message": "Niepoprawne żądanie"}}` for a body that is not such an object or is too long.
- **Device connection:** the client protocol unchanged (hello, snapshot, subscribe, topics, events, actions, all through `PrivacyGate`). Close codes: `4401` the device is unknown or revoked (right after the upgrade, or at once on revoke); `4001` the daemon stops (as today). After `4401` the display never reconnects.
- **The display page** (`/display/`, the same `index.html` as `/ui/`):
  - Remote mode ⇔ `location.protocol === "https:"`: the WebSocket is `wss://<location.host>/display/ws?token=…`, cover art `https://<location.host>/display/art?token=…`; otherwise as today (`ws://…/api/v1/ws`, `http://…/api/v1/media/art`).
  - Token sources, the first non-empty wins: (1) the page URL's `token` parameter; (2) `window.ZerknijApp.token()` when `window.ZerknijApp` exists (added by the Android plan); (3) in remote mode `localStorage["zerknij.device_token"]`. Storage that throws counts as empty.
  - In remote mode with no token the page goes to `/pair` (`location.replace`) and the display does not start.
  - On `4401`: no reconnect, `localStorage["zerknij.device_token"]` removed, the offline layer shows „Urządzenie odwołane, sparuj ponownie”; when `window.ZerknijApp` exists the page also calls `window.ZerknijApp.revoked()` (added by the Android plan).
  - Kiosk (remote mode, only without `window.ZerknijApp`): the overlay „Dotknij, aby włączyć pełny ekran” takes the first tap, asks for full screen (`document.documentElement.requestFullscreen()`, then `screen.orientation.lock("landscape")` where available, failures ignored) and a Screen Wake Lock, and hides; it shows again when the page leaves full screen; the wake lock is asked for again when the page becomes visible; a refused wake lock shows „Ekran może gasnąć: przeglądarka nie pozwoliła go podtrzymać”.
  - Scaling (remote mode): the 800×480 canvas (its `width` and `height` attributes unchanged) scaled by CSS to the largest size that fits the window, centred on black; in portrait „Obróć telefon” covers it.
  - The page logic is `display/src/platform/web/ds_remote.js`: an Emscripten `--pre-js` classic script defining the global `dsRemote` (`token()`, `remote()`, `revoked()`, and the start: the remote class on `<html>`, the redirect, the kiosk wiring), tested by `node --test` in `display/tests/web/` (the file evaluated with Node's `vm` against fake `location`, `localStorage`, `window`, `document`). C reaches it from `ds_platform_web.c` through `EM_JS`.
- **The pairing page** (`/pair`): reads `c` from the fragment, posts it, stores the token at `localStorage["zerknij.device_token"]`, replaces the address without the fragment and goes to `/display/`; without `c` it shows a field „Kod z panelu Zerknij” with „Sparuj”. While posting it shows „Paruję…”; errors show the daemon's `error.message`, or „Nie można połączyć z komputerem” when there is no answer.

### Daemon

- **`RemoteConfig`** (`config.py`, a core key like `display_usb`): `enabled: bool = False`, `listen: str = "0.0.0.0:8766"` (format checked as `api.listen`'s, `core.error.listen_format`), properties `host` and `port`. `Config.remote: RemoteConfig`; a `Config` validator refuses `remote.port == api.port` (`core.error.remote_port`, „remote.listen nie może używać portu api.listen ({port})”). `remote` is not in `settings/api.CORE_KEYS` (edited on "Urządzenia", as `layout` on "Układ").
- **`remote/cert.py`:** `Certificate(cert_path: Path, key_path: Path, fingerprint: str)` (`fingerprint`: 64 lowercase hex). `ensure_certificate(directory: Path, *, now: datetime, hostname: str) -> Certificate` creates `cert.pem` and `key.pem` when either is missing, unreadable, not PEM or the pair does not match (EC P-256, subject and issuer `Zerknij <hostname>`, valid from `now` minus one day for 3650 days, basic constraints not a CA, extended key usage server auth); the directory 0700, both files owner-only (`config_files.write_temp`, `os.replace`, `sync_dir`; the key first). `load_certificate(directory) -> Certificate | None` never creates. `CertificateError` (constant message). `server_ssl_context(cert) -> ssl.SSLContext` (TLS 1.2 minimum). `fingerprint_text(fp) -> str` (`AB:CD:…`), `normalize_fingerprint(text) -> str | None`.
- **`remote/devices.py`:** `Device(id: str, name: str, token_sha256: str, added: datetime, last_seen: datetime | None)`. `DeviceRegistry(path: Path)`: `load()` (a missing file is an empty registry; anything unreadable or invalid raises `DevicesFileError`), `devices() -> tuple[Device, ...]`, `add(name, token, now) -> Device`, `find(token) -> Device | None` (by the token's SHA-256), `remove(id) -> bool`, `touch(id, now)`. Each change is written at once, atomically, owner-only. File `{"version": 1, "devices": [{"id", "name", "token_sha256", "added", "last_seen"}]}` (times ISO 8601 UTC). `new_device_token() -> str` (`secrets.token_urlsafe(32)`); ids are `secrets.token_hex(6)`.
- **`remote/pairing.py`:** `CODE_ALPHABET`, `CODE_LENGTH = 8`, `CODE_TTL_S = 300`, `MAX_ATTEMPTS = 5`; `normalize_code(text) -> str | None`; `display_code(code) -> str` (`XXXX-XXXX`). `Pairing(clock, registry)`: `start(name) -> PendingPairing(code, name, expires_at)` (replaces a pending one), `redeem(text) -> str | None` (the new device's token; a wrong code counts against the pending pairing and the fifth one invalidates it; codes compared with `hmac.compare_digest`), `cancel()`, `state() -> PairingState(state: Literal["none", "pending", "paired", "expired", "refused"], device: Device | None)`.
- **`remote/link.py`:** `pairing_link(address, port, code, fingerprint) -> str`; `valid_address(text) -> bool` (IPv4, IPv6 or a host name); `default_route_address() -> str | None` (a UDP socket `connect` to `192.0.2.1:9`, no packet sent; `None` on failure or a loopback result); `qr_rows(link) -> list[str]` (`segno`, error level M, no quiet zone, one string of `0`/`1` per row, `1` dark).
- **`remote/server.py`:** `DEVICE_REVOKED_CODE = 4401`. `RemoteServer(hub, art: MediaArt, registry, pairing, clock, *, host, port, ssl_context, display_index: Path | None)`: `start()` (raises `OSError` when it cannot bind), `stop()`, `bound_port`, `connected(device_id) -> int`, `close_device(device_id)` (closes that device's connections with `4401`). Its `AppRunner` has no access log. Routes and answers as the contract; the WebSocket through `ClientHub.open_ws` and `ClientHub.serve`; `touch` on connect and disconnect.
- **`remote/__init__.py`:** `RemoteDisplays(config: RemoteConfig, *, hub, art, clock, directory: Path, display_index: Path | None)` (`directory` is `state_dir() / "remote"`): `start()` loads the registry and, when enabled, the certificate, then starts the server; a failure is recorded with reason `port`, `certificate` or `devices` and logged as `remote_failed` (the reason and the exception class), never raised. `stop()`. `status() -> RemoteStatus(enabled, listen, state: Literal["off", "running", "failed"], reason: str | None, fingerprint: str | None)` (the fingerprint of an existing certificate also while off). `devices() -> list[DeviceView]` (`id`, `name`, `added`, `last_seen`, `connected: bool`). `start_pairing(name, address) -> PairingView` (`code` in display form, `link`, `qr`, `expires_at`; `RemoteOff` unless running). `pairing_state()`, `cancel_pairing()`, `revoke(device_id) -> bool` (the registry, then `close_device`; while off the registry only).
- **`ClientHub.open_ws(request) -> tuple[web.WebSocketResponse, WsTransport]`** (`api/clients.py`): the hub's WebSocket settings (heartbeat, close timeout, no compression), prepared; `ClientHub.handle` uses it, unchanged in behaviour.
- **`media_art_handler(art, active) -> Handler`** (`api/media_art.py`): the handler `media_art_routes` registers, reused by the listener behind its device token check (an unknown token: 401 `unauthorized`, „Nieznane urządzenie”).
- **`Daemon.remote: RemoteDisplays`** (`app.py`): built in `__init__` without IO; started in `start()` after the API server (its failure does not stop the start); stopped in `stop()` in the same `gather` as `server_stop`, listed after it, so `close_all` has already sent the hidden snapshot and `4001` to device connections too; the stop budget does not change.
- **`DevicesApi(remote: RemoteDisplays)`** (`settings/devices.py`, pydantic models of its payloads) with `routes(protect)`; `settings_routes(..., devices: DevicesApi | None = None)` adds them before the catch-alls.
- **`check_remote(config: Config) -> Check`** (`doctor.py`), in `run_checks` right after the USB display's checks.
- File work stays off the event loop: the certificate and the registry's writes (`add`, `remove`, `touch`) run through `asyncio.to_thread`, one write at a time (one lock); `find` reads memory only.
- Logs never carry a device token, a pairing code or a device name; devices are named by id.

### Devices payload (binding for D3 and P1)

`GET /api/v1/settings/devices`:

```
{
  "listener": {"enabled": true, "listen": "0.0.0.0:8766", "state": "running", "reason": null},
  "fingerprint": "AB:CD:…:EF",          # null without a certificate
  "address": "192.168.1.20",            # the default-route guess, null when none
  "defaults": {"enabled": false, "listen": "0.0.0.0:8766"},
  "devices": [
    {"id": "3f9a0c1b2d4e", "name": "Telefon", "added": "2026-11-19T12:00:00Z",
     "last_seen": "2026-11-19T12:03:10Z", "connected": true}
  ]
}
```

- `listener` describes the running daemon (`RemoteDisplays.status()`), not the draft.
- `POST /api/v1/settings/devices/pairing` with `{"name": "Telefon", "address": "192.168.1.20"}`: 200 `{"code": "ABCD-EFGH", "link": "https://192.168.1.20:8766/pair#c=ABCDEFGH&fp=<64 hex>", "qr": ["1111111010…", …], "expires_at": "2026-11-19T12:05:00Z"}`; 409 `remote_off` („Wyświetlacze w sieci są wyłączone”) unless running; 400 `invalid_params` for a name outside 1–40 characters after trimming or an address `valid_address` refuses.
- `GET /api/v1/settings/devices/pairing`: `{"state": "pending", "device": null}` (`none`, `pending`, `paired` with `device: {"id", "name"}`, `expired`, `refused`).
- `DELETE /api/v1/settings/devices/pairing`: `{"ok": true}`.
- `DELETE /api/v1/settings/devices/{id}`: `{"ok": true}`; 404 `not_found` for an unknown id.
- `tests/settings_ui/fixtures/devices.json`: a payload in this shape (listener running, two devices, one connected), written by P1 and validated by D3 against the daemon's model.

### Panel

- Route `#/devices` (`{page: "devices"}`) in `lib/routes.js`; `errorRoute` sends every error whose path starts with `remote` there; `routePath` drops the leading `remote` on that page. The nav link „Urządzenia” follows „Układ”.
- The page edits `remote` in the shared draft (`enabled`, `listen`; the payload's `defaults` while the draft has no key) and the save bar saves it like any core key (a restart).
- `lib/qr_path.js`: `qrPath(rows, quiet = 4) -> {size, d}` (one path of unit squares for the dark modules, offset by the quiet zone, `size` including it), pure.
- `ui/api.js`: `devices()`, `startPairing(name, address)`, `pairingState()`, `cancelPairing()`, `revokeDevice(id)`.

### Display

- `ds_platform.h`: `bool ds_platform_remote(void)` (web: `dsRemote.remote()`; host: false unless `ds_platform_host_set_remote(true)`); `void ds_platform_revoked(void)` (web: `dsRemote.revoked()`; host: counts calls, read and reset by test hooks). `ds_platform_token()` on the web: `dsRemote.token()`. The ESP firmware: `ds_platform_remote()` false, `ds_platform_revoked()` does nothing.
- `ds_app`: `DS_CLOSE_REVOKED` (4401); `ds_app_listener_t.on_revoked` (optional). A `4401` close: state `CONN_DISABLED` (no retries), pending actions `unavailable` as on any close, then `ds_platform_revoked()` and `on_revoked()` once. Remote mode URLs as the contract.
- `ds_main.c`: `on_revoked` sets `ds_ui_set_offline_text("Urządzenie odwołane, sparuj ponownie")`.
- `display/CMakeLists.txt`: `DS_WEB_PRE_JS` (`src/platform/web/ds_remote.js`) linked with `--pre-js`.

## Texts (binding, core catalogs; English texts in the `en` catalogs)

Page: `panel.devices` „Urządzenia”; `panel.devices.intro` „Telefon albo tablet w tej samej sieci może pokazywać ekrany Zerknij w przeglądarce.”; `panel.devices.enabled` „Wyświetlacze w sieci”; `panel.devices.listen` „Adres nasłuchu”; `panel.devices.state.off` „Wyłączone”; `panel.devices.state.running` „Działa na {listen}”; `panel.devices.state.port` „Nie działa: port {listen} jest zajęty”; `panel.devices.state.certificate` „Nie działa: nie można odczytać ani utworzyć certyfikatu”; `panel.devices.state.devices` „Nie działa: nie można odczytać listy urządzeń”; `panel.devices.fingerprint` „Odcisk certyfikatu”; `panel.devices.none` „Brak sparowanych urządzeń”; `panel.devices.added` „dodane {when}”; `panel.devices.last_seen` „ostatnio {when}”; `panel.devices.never` „jeszcze się nie łączyło”; `panel.devices.connected` „połączone”; `panel.devices.revoke` „Odwołaj”; `panel.devices.add` „Dodaj urządzenie”; `panel.devices.add_off` „Najpierw włącz wyświetlacze w sieci i wgraj zmiany”; `panel.devices.name` „Nazwa urządzenia”; `panel.devices.address` „Adres komputera w sieci”; `panel.devices.show_code` „Pokaż kod”; `panel.devices.scan` „Zeskanuj kod aparatem telefonu albo otwórz link w jego przeglądarce. Przeglądarka raz ostrzeże o certyfikacie: wybierz „Zaawansowane” i przejdź dalej.”; `panel.devices.code` „Kod: {code}”; `panel.devices.expires` „Kod ważny do {time}”; `panel.devices.paired` „Sparowano: {name}”; `panel.devices.expired` „Kod wygasł”; `panel.devices.refused` „Kod unieważniony po pięciu błędnych próbach”; `panel.devices.close` „Zamknij”; `panel.devices.name_invalid` „Nazwa musi mieć od 1 do 40 znaków”; `panel.devices.address_invalid` „Niepoprawny adres”.

`doctor`: `check_name.remote` „wyświetlacze w sieci”; `check.remote_off` „wyłączone”; `check.remote_ok` „nasłuch {listen}, sparowane urządzenia: {count}, odcisk {fingerprint}”; `check.remote_no_answer` „nasłuch {listen} nie odpowiada”; `check.remote_other_certificate` „na {listen} odpowiada inny certyfikat”; `check.remote_certificate` „nie można odczytać certyfikatu ({path})”; `check.remote_devices` „nie można odczytać listy urządzeń ({path})”; hint `check.remote_hint` „szczegóły w logu usługi”.

The display, the pairing page and the listener's answers are Polish only, as the rest of the display: the texts in the contract above.

---

## Tasks

Order: **G1** A0 (controller, alongside), D1 and E1 in parallel; **G2** D2 (after D1); **G3** D3 and P1 in parallel (after D2; P1 writes the fixture D3 validates); **G4** D4; then K1, L1, F1.

### Task A0: The Android emulator on pc30 (controller)

**Files:** none in the repo; everything under `~/Android/`.

Requirements:
- JDK: Eclipse Temurin 17 (latest GA, Linux x64, from the Adoptium API), SHA-256 checked against the published checksum, unpacked to `~/Android/jdk-17`. No `sudo`, no shell rc edits: `JAVA_HOME` and `ANDROID_HOME=~/Android/Sdk` set per command.
- Android SDK command-line tools (the current `commandlinetools-linux-…_latest.zip`, SHA-256 from developer.android.com) in `~/Android/Sdk/cmdline-tools/latest`.
- The user accepts the SDK licenses themselves (`! JAVA_HOME=~/Android/jdk-17 ~/Android/Sdk/cmdline-tools/latest/bin/sdkmanager --licenses`).
- `sdkmanager "platform-tools" "emulator" "system-images;android-36;google_apis_playstore;x86_64"` (Chrome included in the image).
- AVD `zerknij` (`avdmanager create avd -n zerknij -k "system-images;android-36;google_apis_playstore;x86_64" -d pixel_6`), `hw.ramSize=2048`, `hw.keyboard=yes`.
- Started with `emulator -avd zerknij -no-snapshot-save -cores 2 -memory 2048 -gpu swiftshader_indirect` (bounded: minikube runs on pc30); `adb shell getprop sys.boot_completed` answers `1` and Chrome opens.

- [ ] Download and check; SDK and AVD ready; the emulator boots with Chrome (versions recorded under L1)

### Task D1: Config key, certificate, devices, pairing codes (deep review)

**Files:** `daemon/pyproject.toml`, `daemon/uv.lock`, `src/zerknij/config.py`, `src/zerknij/remote/__init__.py` (package only, `RemoteDisplays` comes in D2), `src/zerknij/remote/cert.py`, `src/zerknij/remote/devices.py`, `src/zerknij/remote/pairing.py`, `src/zerknij/remote/link.py`, the core catalogs `src/zerknij/i18n/{pl,en}.json` (`core.error.remote_port`), `daemon/config.example.yaml` (a commented `remote` key); tests `tests/remote/test_cert.py`, `tests/remote/test_devices.py`, `tests/remote/test_pairing.py`, `tests/remote/test_link.py` (new), `tests/test_config.py`.

Requirements: the "Daemon" interfaces above for `RemoteConfig`, `cert.py`, `devices.py`, `pairing.py`, `link.py`; the contract's code, fingerprint and token formats.

Acceptance tests (names binding):
- `test_remote_defaults`, `test_remote_listen_format`, `test_remote_port_differs_from_api` (`tests/test_config.py`).
- `test_certificate_created_once` (a second call keeps the files and the fingerprint), `test_certificate_files_owner_only` (`private_files.is_private`), `test_broken_certificate_recreated` (missing certificate, missing key, garbage, a key of another pair), `test_fingerprint_is_sha256_of_der`, `test_load_certificate_never_creates`, `test_server_context_serves_the_certificate` (a TLS handshake on `127.0.0.1:0`: the peer's DER hashes to the fingerprint; TLS 1.1 refused), `test_fingerprint_text_and_normalize` (`tests/remote/test_cert.py`).
- `test_file_holds_only_the_token_hash` (the token's text is nowhere in the file), `test_find_by_token`, `test_remove`, `test_touch_sets_last_seen`, `test_write_is_atomic_and_owner_only` (no temporary file left; a failed write keeps the old file), `test_missing_file_is_empty`, `test_unreadable_file_raises` (garbage, another version, a wrong field), `test_device_token_shape` (`tests/remote/test_devices.py`).
- `test_code_alphabet_and_length`, `test_normalize_code` (case, `-`, spaces; a character outside the alphabet gives `None`), `test_redeem_creates_device`, `test_code_single_use`, `test_code_expires_after_five_minutes` (the test clock), `test_fifth_wrong_attempt_invalidates`, `test_start_replaces_pending`, `test_cancel`, `test_states`, `test_redeem_without_pending_refused` (`tests/remote/test_pairing.py`).
- `test_pairing_link_format` (IPv4, host name, IPv6 in brackets; `c` before `fp`), `test_valid_address`, `test_default_route_address` (a fake socket factory: an address, a loopback answer, an `OSError`), `test_qr_rows_match_segno` (square, 21 + 4k rows of `0`/`1`, equal to `segno`'s matrix for the link) (`tests/remote/test_link.py`).

- [ ] Tests first, red for the right reason
- [ ] Implement; full check green
- [ ] Commit `feat(remote): certificate, devices and pairing codes`

### Task D2: The LAN listener (deep review)

**Files:** `src/zerknij/remote/server.py`, `src/zerknij/remote/__init__.py` (`RemoteDisplays`), `src/zerknij/remote/pair_ui/pair.html`, `pair.js`, `pair.css` (new; package data like `settings_ui/`), `src/zerknij/api/clients.py` (`open_ws`), `src/zerknij/api/media_art.py` (`media_art_handler`), `src/zerknij/app.py`; tests `tests/remote/test_server.py`, `tests/remote/test_remote_displays.py`, `tests/test_app_remote.py` (new), `tests/remote_ui/pair.test.js` and `tests/remote_ui/package.json` (`{"type": "module"}`, new).

Requirements:
- The contract's routes, Origin rule, `POST /pair` answers, close codes and pairing page; the "Daemon" interfaces for `RemoteServer`, `RemoteDisplays`, `open_ws`, `media_art_handler`, `Daemon.remote`.
- The WebSocket: the Origin check, then the upgrade; an unknown token is closed with `4401` before any message; a known one is served by `ClientHub.serve` (so `close_all` covers it on stop); its connections are tracked per device for `close_device` and `connected`.
- `/display/` with the headers of `/ui/` (`Cache-Control: no-store`, `Referrer-Policy: no-referrer`); a missing or unreadable `ui.dir` gives `/ui/`'s message. `/pair` and its files with a CSP (`default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`), `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`.
- `pair.js` is an ES module whose pure functions (reading the fragment, normalizing the code, building the request, choosing the message) run in Node; the page glue runs only with a `document`.

Acceptance tests (names binding):
- `test_only_listener_routes_answer` (404 for `/api/v1/state`, `/api/v1/actions/session.lock`, `/api/v1/ws`, `/api/v1/media/art`, `/api/v1/settings/schema`, `/settings/`, `/ui/`, `/hooks/claude`, `/hooks/codex`, `/ext/chrome`, `/`), `test_plain_http_refused`, `test_display_page_without_token`, `test_display_page_missing_ui_dir`, `test_pair_page_and_files_with_csp`, `test_pair_returns_token`, `test_pair_wrong_code_refused`, `test_pair_bad_body`, `test_pair_foreign_origin_refused`, `test_ws_unknown_token_closed_4401`, `test_ws_device_gets_hello_and_snapshot` (the same messages as `/api/v1/ws` gets, active and locked), `test_ws_device_action` (runs while active, `locked` while locked), `test_ws_foreign_origin_refused`, `test_revoke_closes_connection_4401`, `test_last_seen_on_connect_and_disconnect`, `test_art_requires_device_token`, `test_art_answers_as_api` (423 locked, 404 no cover), `test_logs_carry_no_token_code_or_name` (`tests/remote/test_server.py`).
- `test_disabled_starts_no_listener`, `test_enabled_creates_certificate_and_listens`, `test_port_in_use_reported`, `test_unreadable_devices_file_keeps_listener_off` (the file unchanged), `test_status_and_device_views`, `test_revoke_while_off_updates_file` (`tests/remote/test_remote_displays.py`).
- `test_daemon_starts_remote_when_enabled`, `test_daemon_stop_ends_device_connections` (a device connection gets the hidden snapshot and `4001`), `test_stop_within_budget_with_remote` (`tests/test_app_remote.py`).
- Node (`tests/remote_ui/pair.test.js`): `code from the fragment`, `no code without c`, `normalized code`, `request body`, `daemon message shown`, `network error message`.

- [ ] Tests first, red
- [ ] Implement; full check green (with `tests/remote_ui`)
- [ ] Commit `feat(remote): the LAN listener for displays`

### Task D3: Devices API and the doctor line

**Files:** `src/zerknij/settings/devices.py` (new), `src/zerknij/settings/__init__.py` (`devices=`), `src/zerknij/app.py`, `src/zerknij/doctor.py`, the core catalogs (doctor texts); tests `tests/settings/test_devices.py` (new), `tests/test_doctor_remote.py` (new), the doctor golden files (`tests/test_doctor_golden.py`), `tests/test_i18n_catalogs.py`.

Requirements: the "Devices payload" section; `check_remote` with the doctor texts: off ✔ `check.remote_off`; running ✔ `check.remote_ok` (listen, device count, fingerprint text); ✘ `check.remote_certificate`, `check.remote_devices`, `check.remote_no_answer`, `check.remote_other_certificate`, each with `check.remote_hint`. The handshake goes to `127.0.0.1` for a wildcard host (`::1` for `::`), with a short timeout.

Acceptance tests (names binding):
- `test_devices_payload`, `test_js_fixture_matches_model` (`tests/settings_ui/fixtures/devices.json`), `test_devices_require_panel_session`, `test_start_pairing_returns_code_link_and_qr`, `test_start_pairing_when_off`, `test_start_pairing_invalid_name_or_address`, `test_pairing_state_follows_redeem`, `test_cancel_pairing`, `test_revoke_device`, `test_revoke_unknown_device` (`tests/settings/test_devices.py`).
- `test_remote_off`, `test_remote_running` (a real listener on `127.0.0.1:0` with a test certificate), `test_remote_no_answer`, `test_remote_other_certificate`, `test_remote_certificate_unreadable`, `test_remote_devices_unreadable` (`tests/test_doctor_remote.py`).
- The doctor golden outputs gain the line; `test_remote_texts` (both languages, `tests/test_i18n_catalogs.py`).

- [ ] Tests first, red
- [ ] Implement; full check green
- [ ] Commit `feat(settings): devices API and the doctor line`

### Task P1: The "Urządzenia" page

**Files:** `src/zerknij/settings_ui/ui/devices_page.js` (new), `settings_ui/lib/qr_path.js` (new), `settings_ui/lib/routes.js`, `settings_ui/ui/api.js`, `settings_ui/ui/shell.js` (route, nav link, page, the payload read when the page opens and after each pairing or revoke), `settings_ui/style.css`, the core catalogs (page texts); tests `tests/settings_ui/qr_path.test.js` (new), `tests/settings_ui/routes.test.js`, `tests/settings_ui/api.test.js`, `tests/settings_ui/fixtures/devices.json` (new), `tests/test_i18n_catalogs.py` (page texts in both languages), `tests/settings/test_panel_smoke.py` (new modules served).

Requirements (spec §5 with notes 3 and 4):
- From top to bottom: `panel.devices.intro`; the switch `panel.devices.enabled` and the field `panel.devices.listen` (the draft's `remote`); the running listener's state line (`panel.devices.state.*`); `panel.devices.fingerprint` with the fingerprint text (selectable); the device list (name, `panel.devices.added`, `panel.devices.connected` or `panel.devices.last_seen` or `panel.devices.never`, „Odwołaj”) or `panel.devices.none`; „Dodaj urządzenie”, disabled with `panel.devices.add_off` unless the listener runs.
- The pairing dialog (native `<dialog>` with `showModal`): name and address (prefilled from the payload's `address`), „Pokaż kod”; then the QR (inline SVG from `qrPath`, colours from classes), `panel.devices.scan`, the link as selectable text, `panel.devices.code`, `panel.devices.expires`. It asks `pairingState()` every 2 s while open: `paired` shows `panel.devices.paired`, reads the payload again and closes 2 s later; `expired` and `refused` show their text and „Pokaż kod” again. Closing the dialog any way cancels the pairing.
- Dates in local time through `Intl.DateTimeFormat` in the panel's language. No inline `style` attributes.

Acceptance tests (names binding): `qr path covers the dark modules`, `qr path adds the quiet zone` (`qr_path.test.js`); the devices route and its errors (`routes.test.js`); the devices calls (`api.test.js`).

Checks: the full check, plus headless Chrome against a separate daemon instance (ground rules) with `remote.enabled`, screenshots into the scratchpad for K1: the page off, the page running with two devices (one connected), the pairing dialog with its QR, „Sparowano”.

- [ ] Implement (pure logic in `lib/` with tests)
- [ ] Full check green; screenshots taken
- [ ] Commit `feat(settings): devices page`

### Task E1: The display's remote mode (deep review)

**Files:** `display/src/platform/ds_platform.h`, `display/src/platform/host/ds_platform_host.c`, `display/src/platform/web/ds_platform_web.c`, `display/src/platform/web/ds_remote.js` (new), `display/src/platform/web/shell.html`, `display/CMakeLists.txt`, `display/src/app/ds_app.{h,c}`, `display/src/main/ds_main.c`, `display/firmware/main/ds_platform_esp.c`; tests `display/tests/test_app.c`, `display/tests/test_main.c`, `display/tests/web/ds_remote.test.js` and `display/tests/web/package.json` (new).

Requirements: the contract's display page; the "Display" interfaces. `/ui/` behaves as today (the web smoke run passes unchanged). The token buffers and URLs are wiped and never logged, as today. The kiosk overlay, the rotate message and the wake-lock note are markup in `shell.html` shown only under the remote class; their wiring is in `ds_remote.js`.

Acceptance tests (names binding):
- ctest: `test_remote_ws_and_art_urls`, `test_local_urls_unchanged`, `test_revoked_close_stops_reconnecting`, `test_revoked_calls_platform_and_listener_once`, `test_session_ended_close_still_retries` (`tests/test_app.c`); `test_revoked_offline_text` (`tests/test_main.c`).
- Node (`tests/web/ds_remote.test.js`): `token from the page url first`, `token from local storage in remote mode`, `no stored token outside remote mode`, `blocked storage gives no token`, `remote only over https`, `redirect to pair without a token`, `revoked removes the stored token`, `kiosk overlay only in remote mode without the app` (no overlay outside remote mode or with a `window.ZerknijApp`), `wake lock asked again when visible`, `refused wake lock shows the note`, `portrait shows the rotate message`.

- [ ] Tests first, red
- [ ] Implement; display check green (host ctest, node, web build and smoke, firmware build)
- [ ] Commit `feat(display): remote mode for displays over the LAN`

### Task D4: Documentation

**Files:** `daemon/docs/setup.md` (a section "Displays over the LAN": turning them on on „Urządzenia”, pairing a phone with the QR code, the link or the code, the browser's certificate warning once, the overlay and keeping the screen on, with the Android setting that keeps it on while charging when the browser refuses the wake lock, revoking, the Windows firewall prompt on the first start with the listener), root `CLAUDE.md` (architecture: `remote/`, the listener's routes, device tokens, `settings/devices.py`, the display's remote mode and `ds_remote.js`; commands: `(cd tests/remote_ui && node --test)` and `(cd display/tests/web && node --test)`), `daemon/CLAUDE.md` (spec and plan list: this spec and plan, the Android spec and plan), `display/CLAUDE.md` (remote mode, `ds_remote.js` as `--pre-js`, `tests/web`, the two platform functions, `4401`).

Requirement: every name checked against the code; `tests/test_module_guide.py` stays green.

- [ ] Write; check names
- [ ] Full check green
- [ ] Commit `docs(remote): displays over the LAN`

### K1: Review (controller with the user)

- [ ] The controller shows the P1 screenshots, the pairing page (code field, an error) and the phone display in the emulator (scaled with bars, the overlay, „Obróć telefon”, „Urządzenie odwołane, sparuj ponownie”); the user answers "ok" or changes (made as fix commits on `feat/remote`)

### Task L1: Live checks (user, pc30, emulator)

The service runs `feat/remote` from a worktree (`uv sync` and `uv run zerknij install-service` there); the web display is built in that worktree and the user points `ui.dir` at its `display/build-web` on „Ustawienia ogólne” for these checks (back at F1). The board keeps firmware `1be930d`: the firmware gains only two empty platform functions, nothing to flash. The emulator from A0, Chrome, the computer's LAN address (`panel.devices.address`).

| # | Check | Expected |
|---|---|---|
| RL1 | „Wyświetlacze w sieci” on, „Wgraj zmiany” | after the restart „Działa na 0.0.0.0:8766” and the fingerprint; `doctor` ✔ „wyświetlacze w sieci” |
| RL2 | „Dodaj urządzenie”, the link opened in the emulator's Chrome | the certificate warning once, then the screens; the panel shows „Sparowano: …” and the device „połączone” |
| RL3 | The screens | as on the board, scaled with black bars in landscape; „Obróć telefon” in portrait |
| RL4 | A tap on the overlay | full screen; the screen does not dim (or the wake-lock note) |
| RL5 | A touch action (a macro, play/pause) | it runs on the computer |
| RL6 | Lock the computer, unlock | the phone's screen is redacted like the board's, then back |
| RL7 | The player with a cover | the cover shows on the phone |
| RL8 | „Odwołaj” | „Urządzenie odwołane, sparuj ponownie”, no reconnect; a reload goes to `/pair` |

- [ ] Run with the user; record ✔/✘ in this plan; fixes as separate commits on `feat/remote`

### Task F1: Merge and issues

- [ ] Full check (daemon, panel, display with web and firmware builds), CPython 3.12.3 run
- [ ] `feat/remote` merged into `main`, pushed after the user says so; the service back on the main checkout (`uv sync`, `install-service`), `ui.dir` back to the main checkout's `display/build-web` (rebuilt from `main`); worktrees and merged branches removed
- [ ] Project "Road to public": #80 Done and closed; epic #79 Done and closed; #76 Done and closed; epic #75 stays In Progress (#77 next, Android plan)
