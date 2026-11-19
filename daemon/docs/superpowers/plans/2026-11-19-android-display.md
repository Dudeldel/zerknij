# Android display app — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An Android app (`android/`) that pairs with the daemon once (QR code or by hand, the daemon's certificate pinned by its fingerprint), then shows the daemon's web display full screen with the screen kept on, and goes back to pairing when the device is revoked; the display page takes its device token from the app.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-19-android-display-design.md` (decisions 1–4, not reopened here), built on the LAN displays spec and plan (`2026-11-19-lan-displays-design.md`, `2026-11-19-lan-displays.md`), whose code is in `main` when this plan starts: the LAN listener, pairing, `/display/` and the page logic `ds_remote.js`; that plan's "LAN contract" is binding here. The app (Kotlin, one Activity) keeps every decision in pure Kotlin under `core/` (link and hand-entry parsing, the fingerprint, the pairing answer, origins, page tracking, the boot rule, the corner gesture and the app's state machine), tested on the JVM. Around it: the pairing request over TLS that accepts only the pinned certificate (`net/`, JVM-tested against a local HTTPS server), the pairing sealed with an Android Keystore key, the WebView that loads `https://<address>:<port>/display/`, lets a certificate through only when its SHA-256 equals the pin and stays on the paired origin, the `ZerknijApp` bridge, the kiosk window and the boot receiver. The display page gets one more token source and one call in `ds_remote.js`. No daemon code changes.

**Tech Stack:** Kotlin 2.4.21 (AGP's built-in Kotlin), Android Gradle Plugin 9.5.1, Gradle 9.9.1, JDK 17 (Temurin, from the LAN plan's A0), Android SDK (compileSdk 37, targetSdk 36, minSdk 24), AndroidX AppCompat 1.8.0, zxing-android-embedded 4.3.0, JUnit 4.13.2 and org.json 20260814 (JVM tests); JavaScript with `node --test` and Emscripten 6.0.11 (the display page); the Android emulator on pc30 (AVD `zerknij`, API 36).

**How to read this plan:** as the layout editor plan: no code; binding names (Kotlin types and functions, test names, resource names, texts), interfaces, requirements, named acceptance tests, files and checkbox steps; the implementer writes the code in TDD (JVM tests first for everything under `core/` and `net/`). Comments, KDoc and commits in English; on-screen texts in Polish, quoted exactly.

**Issues:** #77 (Android display), closed in F1. Epic #75 (Mobile display) stays open for #78 (iOS).

---

## Ground rules

- **Start and branches.** This plan starts after the LAN plan's F1 (its code and A0's environment: JDK 17 in `~/Android/jdk-17`, the SDK in `~/Android/Sdk`, the AVD `zerknij`). `feat/android` from `main` after this plan's commit. Each task in `.worktrees/and-<task>` on `feat/android-<task>` (task id in lower case), created from the main checkout (`git -C /home/pc30/Desktop/zerknij worktree add …`, never inside another worktree), merged back into `feat/android` after its review; S1's branch is never merged. F1 merges into `main`. On pc30 never run `uv sync` in the main checkout while the service runs from it.
- **Environment per command.** `JAVA_HOME=$HOME/Android/jdk-17` and `ANDROID_HOME=$HOME/Android/Sdk` on every Gradle, `sdkmanager`, `adb` and `emulator` command (no shell rc edits; `adb` is `$ANDROID_HOME/platform-tools/adb`, `emulator` is `$ANDROID_HOME/emulator/emulator`); Gradle only through the wrapper, from `android/`. No `sudo`. When an SDK package asks for a license, the user accepts it (`sdkmanager --licenses`).
- **Resources on pc30** (minikube runs there). Gradle with at most 8 workers, a bounded heap and the Kotlin compiler in the Gradle process (`android/gradle.properties`); `./gradlew --stop` once a task's checks are done. Web builds `-j8`. One emulator at a time; agents start it headless (`emulator -avd zerknij -no-window -no-audio -no-boot-anim -no-snapshot -wipe-data -cores 2 -memory 2048 -gpu swiftshader_indirect`) and stop it (`adb emu kill`) when done.
- **Full check per task.** Android tasks: `./gradlew test lintDebug assembleDebug` green, lint without errors. W1: `(cd display/tests/web && node --test)`, the web build in `display/` (`source ~/emsdk/emsdk_env.sh && emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web`, `cmake --build build-web -j8`) and `tools/web-smoke.sh`. D1: `uv run pytest -q` in `daemon/` (tests read `docs/setup.md`).
- **Reviews.** One combined review per task; **deep review** for N1 (the pinned TLS, the sealed token) and U2 (the WebView's certificate check, the navigation rules, the bridge).
- **Tests never reach real services** (root `CLAUDE.md`). JVM tests use loopback servers on `127.0.0.1:0` only. Emulator runs by agents talk to a separate daemon instance run from the task's worktree: `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR` in a scratchpad directory, a v2 config with only `api.listen: 127.0.0.1:18765`, `ui.dir` (the worktree's `display/build-web`) and `remote` (`enabled: true`, `listen: 127.0.0.1:18766`), no module sections; the emulator reaches it as `10.0.2.2:18766`; pairing codes and revokes on that instance's „Urządzenia” page. Never the service's config; never read `~/.config/zerknij*` or `~/.config/deskstation*`. The user's service and its listener only in L1, with the user.
- **Secrets.** The app and the checks never log the device token, a pairing code or a URL carrying the token. The release key and `android/keystore.properties` are the user's: agents never read or print them (only Gradle reads the file); A1 checks signing with a throwaway key in the scratchpad.
- **Dependencies** only from `android/gradle/libs.versions.toml` ("Build" below); another version or library is a plan change.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines, never bare `git stash`. No features beyond the spec.

## Notes on the spec

1. **Storage without `security-crypto`.** Every API of `androidx.security:security-crypto` is deprecated (1.1.0: "in favour of existing platform APIs and direct use of Android Keystore"). The pairing (address, fingerprint, token) is one value sealed with AES-256-GCM under a key that lives in the Android Keystore, kept in plain `SharedPreferences`; a value that cannot be opened counts as no pairing and is removed. `android:allowBackup="false"` (a restored value could not be opened anyway).
2. **No `androidx.webkit`.** Every WebView call the app makes exists in the framework at API 24; the dependency is left out.
3. **The scanner is the library's activity** (`ScanContract` of zxing-android-embedded); the app's own code has one Activity.
4. **Display tests are node tests.** The LAN plan put the token order and the revoke handling into `display/src/platform/web/ds_remote.js`, tested with `node --test` in `display/tests/web/`; spec §8's "Display (ctest)" line becomes W1's node tests with a web build and smoke run (no C changes).
5. **Boot start on Android 10+.** A `BOOT_COMPLETED` receiver may start an activity only when the user granted "Display over other apps" (`SYSTEM_ALERT_WINDOW`, an exemption from the background start limits). Turning the setting on asks for it (an explanation, then the system screen; since Android 11 that may be the list of apps); without it the switch stays off; below Android 10 nothing is needed. Off by default, as in the spec.
6. **Every certificate reaches the pin.** WebView calls `onReceivedSslError` only for certificates the system does not trust. The app's network security config trusts no CA (empty `<trust-anchors>`, no cleartext), so every certificate, also one a public CA signed, goes through the fingerprint check (S1 checks that WebView follows the config).
7. **WebSocket and cover art.** WebView keeps a `proceed()` for that host and certificate, so `/display/ws` and `/display/art` pass once the page was let through (S1 checks it before the app is built; L1 checks 1 and 3 show it). Forgetting the pairing clears these decisions (`clearSslPreferences`).
8. **A new certificate while the display is open.** If WebView reports the reconnecting WebSocket's certificate (S1 records whether it does), the mismatch screen comes at once; otherwise the display shows its own „Brak połączenia z daemonem” and the mismatch screen comes at the next page load (the app's next start). The settings („Sparuj ponownie”) are reachable on both screens.
9. **The bridge answers only the paired origin.** Navigations to another origin are refused and requests to one get an empty 403, so no foreign page or frame ever loads. `token()` returns the token only while the main frame's page is on the paired origin, tracked from the load the app starts and from each page the WebView commits (taking the app's own start avoids a race between the commit callback on the main thread and the page's first call on the bridge thread); otherwise an empty string, and `revoked()` does nothing.
10. **The pairing request's TLS.** Only the pinned certificate is accepted: the leaf's DER SHA-256 must equal the fingerprint; the hostname check is the same comparison; CAs and validity dates play no part. No `Origin` header. An answer with neither a token nor an `error.message` (e.g. a daemon without the listener's `/pair`) is shown as „Nie można połączyć z <adres>”.
11. **A mismatch keeps the pairing** until „Sparuj ponownie” (on another network the same address may be another computer); the next start tries it again. „Sparuj ponownie” and a revoke forget the address, fingerprint and token; the boot setting stays.
12. **"Not reachable" is a network error of the page load** (main frame). An HTTP error answer (e.g. the daemon's message about a missing `ui.dir`) is shown as served.
13. **The settings gesture:** one finger held 3 s within 48 dp of any screen corner without moving. The app only watches touches (the display still gets them, and a cancel when the settings open), so the display's own long presses (LVGL, 400 ms) keep working. Available on every screen with a stored pairing (display, unreachable, mismatch).
14. **Texts the spec does not name** (labels, input errors, the camera and permission messages) are fixed under "Binding texts"; `<adres>` is `host:port` (IPv6 in brackets).
15. **Landscape on tablets.** For an app targeting API 36, Android 16+ ignores the orientation lock on large screens (smallest width 600 dp and up) unless the app opts out; the app sets the documented opt-out property (not checked live: the emulator is a phone).
16. **Console messages stay out of logcat.** The WebView's console messages are consumed by the app: a failing WebSocket's message names its URL, token included.
17. **Where things are checked.** Parsing, fingerprint, origins, page tracking, the boot rule, the corner gesture and the state machine: JVM tests; the pairing request's TLS: JVM tests against a local HTTPS server; the WebView glue and the Keystore: the emulator (S1, U1, U2, L1). The DER path for Android 7–9 (`SslCertificate.saveState`, key `x509-certificate`) is not run live (the emulator is API 36). The QR scan is checked up to the scanner (the emulator's camera does not read the code, LAN spec §9); L1 pairs by hand (spec §8).
18. **S1, a WebView spike before the app** (not in the spec), checks notes 6–8 first; a negative result for the WebSocket or the cover art stops the plan for the user's decision.

## Binding interfaces

### LAN contract (from the LAN plan, unchanged)

The app relies on: the listener `remote.listen` (default `0.0.0.0:8766`, HTTPS, the daemon's self-signed certificate); `GET /display/` (no token), `/display/ws?token=`, `/display/art?token=`; the `Origin` rule (no `Origin` passes); the pairing link `https://<address>:<port>/pair#c=<code>&fp=<fingerprint>` (fragment `c` then `fp`, nothing else); the code (8 characters of `ABCDEFGHJKMNPQRSTUVWXYZ23456789`); the fingerprint (SHA-256 of the DER bytes; 64 lowercase hex in the link, `AB:CD:…` on the panel); `POST /pair` with `{"code": …}` answering 200 `{"token": …}` (43 characters `[A-Za-z0-9_-]`), 403 `pair_refused` or 400 `bad_request` with `error.message`; close code `4401` (revoked, never reconnect) and `4001`. From the LAN plan's daemon interfaces, the checks also use the certificate files `cert.pem` and `key.pem` in the state directory's `remote/`.

### Build (A1)

- **Directory `android/`:** `settings.gradle.kts` (project `zerknij-android`, module `:app`; repositories `google()` and `mavenCentral()` only, plugins also `gradlePluginPortal()`), `build.gradle.kts` (the AGP plugin `apply false`; the Kotlin Gradle plugin of the catalog's `kotlin` version on the build classpath, the way the AGP 9.0 release notes raise built-in Kotlin's version), `gradle.properties`, `gradle/libs.versions.toml`, the wrapper, `app/`.
- **Versions** (newest stable on 2026-11-19), catalog aliases:

| Alias | Coordinates | Version |
|---|---|---|
| plugin `android-application` | `com.android.application` | 9.5.1 (9.6.0 is alpha) |
| `kotlin-gradle-plugin` | `org.jetbrains.kotlin:kotlin-gradle-plugin` | 2.4.21 |
| `androidx-appcompat` | `androidx.appcompat:appcompat` | 1.8.0 |
| `zxing-android-embedded` | `com.journeyapps:zxing-android-embedded` | 4.3.0 (zxing core 3.4.1 through it) |
| `junit` (tests) | `junit:junit` | 4.13.2 |
| `json` (tests) | `org.json:json` | 20260814 (the framework's `org.json` is a stub on the JVM) |

- **Wrapper:** Gradle 9.9.1, `gradle-9.9.1-bin.zip`, `distributionSha256Sum=d8a18a7a841dd5df825d35a685fad6f2d7f12ac0c280e57b67c27b4a520ba228`; `gradle-wrapper.jar` SHA-256 `621008afc4f5d59357fcf06ffa644dd5aade5e091bdc363742710445f73cdaf8`; `gradlew` executable (mode `100755` in git).
- **`gradle.properties`:** `org.gradle.jvmargs=-Xmx2g -Dfile.encoding=UTF-8`, `org.gradle.workers.max=8`, `kotlin.compiler.execution.strategy=in-process`.
- **App module:** `applicationId` and `namespace` `io.github.dudeldel.zerknij` (the user's decision, 2026-11-19: the GitHub Pages domain of the repo's owner; it never changes once installed); `minSdk 24`; `compileSdk 37` (the newest AGP 9.5 supports; current AndroidX releases are built against 36.1 and later); `targetSdk 36` (the emulator's level, so L1 sees the behaviour the app targets); Java and Kotlin target 17; `versionCode 1`, `versionName "0.1.0"`; the release build not minified (the bridge's `@JavascriptInterface` methods and the library stay as they are); lint `abortOnError` on. Polish texts in `res/values/strings.xml` only (no translations, as the display).
- **SDK packages A1 adds:** `build-tools;36.0.0` (AGP 9.5's default) and the API 37 platform under the name `sdkmanager --list` shows (`platforms;android-37.0` at the time of writing).
- **Signing:** `android/keystore.properties` (git-ignored) with `storeFile` (an absolute path outside the repo), `storePassword`, `keyAlias`, `keyPassword`; the release build type signs with it; without the file `assembleRelease` fails with a message naming it; debug builds use the debug key.
- **`android/.gitignore`:** `.gradle/`, `.kotlin/`, `build/`, `local.properties`, `keystore.properties`, `*.jks`, `*.keystore`, `.idea/`, `*.iml`, `captures/`.
- **Commands** (in `android/`, the variables from the ground rules): `./gradlew test lintDebug assembleDebug`; `./gradlew assembleRelease`; APKs in `app/build/outputs/apk/{debug,release}/`.

### Core (`io.github.dudeldel.zerknij.core`, C1; no `android.*` or `androidx.*` import)

- `PairingCode.ALPHABET` = `ABCDEFGHJKMNPQRSTUVWXYZ23456789`; `PairingCode.normalize(text: String): String?`: upper case, `-` and whitespace removed; exactly 8 characters of the alphabet, else `null`.
- `Fingerprint`: `Fingerprint.parse(text: String): Fingerprint?` (64 hex digits in any case once `:` and whitespace are removed), `Fingerprint.of(der: ByteArray): Fingerprint` (SHA-256), `matches(der: ByteArray?): Boolean` (false for `null` or empty; constant-time comparison), `hex` (64 lowercase digits); equal by value.
- `DaemonAddress(host: String, port: Int)`: `DaemonAddress.parse(text: String): Parsed<DaemonAddress>`: `host:port` with an IPv4 address (four decimal parts 0–255), a DNS name (labels of letters, digits and inner hyphens, 1–63 characters, 253 in all) or an IPv6 address in brackets (no zone); port 1–65535; a missing or bad port is `PORT`, anything else (a scheme, a path, spaces, an empty field) `ADDRESS`. `hostPort` (`host:port`, IPv6 in brackets: the `<adres>` of the texts), `origin` (`https://<hostPort>`), `displayUrl` (`<origin>/display/`), `pairUrl` (`<origin>/pair`).
- `PairingInput(address: DaemonAddress, fingerprint: Fingerprint, code: String)` (the code normalized). `InputError` `ADDRESS`, `PORT`, `FINGERPRINT`, `CODE`, `LINK`. `Parsed<T>`: `Parsed.Ok(value: T)`, `Parsed.Error(error: InputError)`.
- `PairingLink.parse(text: String): Parsed<PairingInput>`: exactly the contract's link (scheme `https` in any case, no user info, `<address>:<port>`, path `/pair`, no query, fragment `c=<code>&fp=<fingerprint>` in that order and nothing else); a wrong shape is `LINK`; within the shape the address, port, fingerprint and code errors as in hand entry.
- `HandEntry.parse(address: String, fingerprint: String, code: String): Parsed<PairingInput>`: fields trimmed; the first error in the order address, port, fingerprint, code.
- `PairOutcome`: `Paired(token: String)`, `Refused(message: String)`, `Unreachable`, `CertificateMismatch`. `PairAnswer.parse(status: Int, body: String): PairOutcome`: 200 with a JSON object whose `token` matches `[A-Za-z0-9_-]{43}` is `Paired`; any status with a JSON object whose `error.message` is a non-empty string is `Refused` (the message cut to 200 characters); anything else `Unreachable` (note 10).
- `Pairing(address: DaemonAddress, fingerprint: Fingerprint, token: String)`; `PairingCodec.encode(pairing): String` (a JSON object with `address` = `hostPort`, `fingerprint` = `hex`, `token`), `PairingCodec.decode(text: String): Pairing?` (`null` for anything malformed or incomplete; fields checked with the parsers above and the token pattern).
- `Origins.isPaired(url: String?, address: DaemonAddress): Boolean`: scheme `https`, host equal ignoring case (IPv6 in brackets), port equal with a missing port meaning 443; `null`, `about:`, `data:`, `blob:`, `intent:` and other schemes are foreign.
- `PageTracker(address: DaemonAddress)`: `appLoad(url)` (the app is about to start a main-frame load: the page's origin becomes `url`'s, the load's failure mark is cleared), `committed(url)` (the WebView committed a main-frame page), `mainFrameFailed()`, `pairedPage: Boolean` (the tracked origin is the paired one; safe to read from any thread), `loadOk: Boolean` (no failure since the last `appLoad`).
- `BootRule.BOOT_COMPLETED` = `android.intent.action.BOOT_COMPLETED`; `needsOverlayPermission(sdkInt: Int): Boolean` (`sdkInt >= 29`); `switchOn(enabled: Boolean, sdkInt: Int, canDrawOverlays: Boolean): Boolean` (enabled, and the permission where needed); `shouldStart(action: String?, enabled: Boolean, sdkInt: Int, canDrawOverlays: Boolean): Boolean` (the boot action and `switchOn`).
- `CornerPress(cornerPx: Float, slopPx: Float, holdMs: Long = 3_000)`: `down(x, y, width, height, timeMs)`, `move(x, y)`, `pointerDown()` (a second finger), `up()`, `due(timeMs): Boolean`: true once for a single finger that went down inside a `cornerPx` square at any corner, stayed within `slopPx` of that point and has been held `holdMs`.
- `AppMachine`: `state: AppState` (initially `Starting`), `handle(event: AppEvent): List<Effect>`; `RETRY_MS` = 5,000.
  - `AppState`: `Starting`, `Unpaired(notice: Notice?)`, `Pairing(input: PairingInput)`, `Display(pairing)`, `Unreachable(pairing)`, `Mismatch(pairing)`.
  - `Notice`: `Revoked`, `Refused(message)`, `CannotConnect(address: DaemonAddress)`, `CertificateMismatch`.
  - `AppEvent`: `Started(stored: Pairing?)`, `PairRequested(input)`, `PairFinished(outcome: PairOutcome)`, `LoadFailed`, `LoadFinished(ok: Boolean)`, `CertificateRejected`, `RetryDue`, `Revoked`, `RepairRequested`.
  - `Effect`: `PostPair(input)`, `Store(pairing)`, `Forget`, `LoadDisplay(pairing)`, `ScheduleRetry(delayMs = RETRY_MS)` (replaces a pending retry), `CancelRetry`.

| From | Event | To | Effects |
|---|---|---|---|
| `Starting` | `Started(null)` | `Unpaired(null)` | — |
| `Starting` | `Started(p)` | `Display(p)` | `LoadDisplay(p)` |
| `Unpaired` | `PairRequested(i)` | `Pairing(i)` | `PostPair(i)` |
| `Pairing(i)` | `PairFinished(Paired(t))` | `Display(p)`, `p` = `Pairing(i.address, i.fingerprint, t)` | `Store(p)`, `LoadDisplay(p)` |
| `Pairing(i)` | `PairFinished(Refused(m))` | `Unpaired(Notice.Refused(m))` | — |
| `Pairing(i)` | `PairFinished(Unreachable)` | `Unpaired(CannotConnect(i.address))` | — |
| `Pairing(i)` | `PairFinished(CertificateMismatch)` | `Unpaired(Notice.CertificateMismatch)` | — |
| `Display(p)`, `Unreachable(p)` | `LoadFailed`, `LoadFinished(false)` | `Unreachable(p)` | `ScheduleRetry` |
| `Unreachable(p)` | `RetryDue` | `Unreachable(p)` | `LoadDisplay(p)` |
| `Unreachable(p)` | `LoadFinished(true)` | `Display(p)` | — |
| `Display(p)`, `Unreachable(p)` | `CertificateRejected` | `Mismatch(p)` | `CancelRetry` |
| `Display(p)`, `Unreachable(p)` | `Revoked` | `Unpaired(Notice.Revoked)` | `CancelRetry`, `Forget` |
| `Display`, `Unreachable`, `Mismatch` | `RepairRequested` | `Unpaired(null)` | `CancelRetry`, `Forget` |
| any other pair | | unchanged | none |

### Network (`io.github.dudeldel.zerknij.net`, N1; JDK classes only)

- `PinnedTls(pin: Fingerprint)`: `socketFactory: SSLSocketFactory` (an `SSLContext` whose only trust manager accepts a server chain whose first certificate's DER SHA-256 matches the pin and otherwise throws `PinMismatch`, a `CertificateException`; no CA, hostname or date check; client chains refused); `hostnameVerifier: HostnameVerifier` (true only when the session's first peer certificate matches the pin).
- `PairClient(connectTimeoutMs: Int = 10_000, readTimeoutMs: Int = 10_000)`: `pair(input: PairingInput): PairOutcome`, blocking (never on the main thread): `POST` to `input.address.pairUrl` through `HttpsURLConnection` with `PinnedTls`, `Content-Type: application/json`, the body `{"code": "<code>"}`, no `Origin` header, no redirects followed, no caches; the answer read up to 16 KiB and given to `PairAnswer.parse`; a TLS failure caused by `PinMismatch` is `CertificateMismatch`, any other I/O failure (refused, timeout, unknown host, another TLS error) `Unreachable`.

### Storage (`io.github.dudeldel.zerknij`, N1)

- `SecretBox`: `seal(plain: ByteArray): ByteArray`, `open(sealed: ByteArray): ByteArray` (throws on any failure). `KeystoreBox(alias = "zerknij_pairing")`: an AES-256 key in `AndroidKeyStore` (GCM, no padding, created on first use, no user authentication), a fresh 12-byte IV per `seal`, the output the IV followed by the ciphertext with its 128-bit tag.
- `PairingStore(prefs: SharedPreferences, box: SecretBox)`: `load(): Pairing?` (`null`, and the value removed, when it cannot be opened or decoded), `save(pairing)`, `forget()`, `bootEnabled: Boolean` (read and write). Preferences file `zerknij`; keys `pairing` (lowercase hex of the sealed `PairingCodec` text) and `boot_start`.

### Android pieces (`io.github.dudeldel.zerknij`, U1, U2)

- `MainActivity`: the only Activity of the app's code; owns the `AppMachine` and applies its effects on the main thread; `Started(PairingStore.load())` in `onCreate`.
- `DisplayWebClient`: the WebView's `WebViewClient` (U2); a `WebChromeClient` that consumes console messages (note 16).
- `ZerknijBridge`: added with `addJavascriptInterface` as `ZerknijApp`; `@JavascriptInterface` `token(): String` and `revoked()`.
- `BootReceiver`: `BOOT_COMPLETED` (U2).
- Manifest: permissions `INTERNET` (U1), `RECEIVE_BOOT_COMPLETED` and `SYSTEM_ALERT_WINDOW` (U2); `CAMERA` comes with the library. `res/xml/network_security_config.xml` (U2): the base config without cleartext and with an empty `<trust-anchors>`.

### Display page (`ds_remote.js`, W1)

- `dsRemote.token()`: (1) the page URL's `token`; (2) when `window.ZerknijApp` exists, `window.ZerknijApp.token()`, called in a `try` and used only when it returns a non-empty string; (3) in remote mode `localStorage["zerknij.device_token"]` (storage that throws counts as empty). The start's redirect to `/pair` uses the same order.
- `dsRemote.revoked()`: as the LAN plan left it (the stored token removed), then, when `window.ZerknijApp` exists, `window.ZerknijApp.revoked()` once, in a `try`.

## Binding texts (`android/app/src/main/res/values/strings.xml`)

| Resource | Text |
|---|---|
| `app_name` | „Zerknij” |
| `pair_title` | „Sparuj z Zerknij” |
| `pair_scan` | „Zeskanuj kod QR” |
| `pair_by_hand` | „Wpisz ręcznie” |
| `pair_address` | „Adres z portem” |
| `pair_address_hint` | „np. 192.168.1.20:8766” |
| `pair_fingerprint` | „Odcisk certyfikatu” |
| `pair_code` | „Kod parowania” |
| `pair_code_hint` | „XXXX-XXXX” |
| `pair_submit` | „Sparuj” |
| `pair_back` | „Wróć” |
| `pair_busy` | „Parowanie…” |
| `scan_prompt` | „Skieruj aparat na kod QR z panelu Zerknij” |
| `scan_no_camera` | „Brak dostępu do aparatu: wpisz dane ręcznie” |
| `input_address` | „Nieprawidłowy adres” |
| `input_port` | „Nieprawidłowy albo brakujący port” |
| `input_fingerprint` | „Odcisk certyfikatu musi mieć 64 znaki szesnastkowe” |
| `input_code` | „Nieprawidłowy albo brakujący kod parowania” |
| `input_link` | „To nie jest kod QR parowania Zerknij” |
| `notice_cannot_connect` | „Nie można połączyć z %1$s” |
| `notice_certificate` | „Certyfikat nie zgadza się z kodem QR” |
| `notice_revoked` | „Urządzenie odwołane” |
| `unreachable` | „Brak połączenia z %1$s, ponawiam” |
| `repair` | „Sparuj ponownie” |
| `settings_title` | „Ustawienia” |
| `settings_boot` | „Uruchamiaj po włączeniu telefonu” |
| `settings_close` | „Zamknij” |
| `boot_permission` | „Żeby aplikacja Zerknij uruchamiała się po włączeniu telefonu, zezwól jej na wyświetlanie nad innymi aplikacjami.” |
| `boot_permission_open` | „Otwórz ustawienia” |
| `boot_permission_cancel` | „Anuluj” |

`%1$s` is `DaemonAddress.hostPort`. A refusal shows the daemon's `error.message` as it came (e.g. „Nieprawidłowy albo wygasły kod parowania”).

---

## Tasks

Order: **G1** A1, W1 in parallel; **G2** S1, C1 in parallel (after A1); **G3** N1 (after C1); **G4** U1 (after N1); **G5** U2 (after U1, and only when S1 is positive); **G6** D1 and K1; then L1, F1.

### Task A1: Android project and build

**Files:** `android/.gitignore`, `android/settings.gradle.kts`, `android/build.gradle.kts`, `android/gradle.properties`, `android/gradle/libs.versions.toml`, `android/gradle/wrapper/gradle-wrapper.jar`, `android/gradle/wrapper/gradle-wrapper.properties`, `android/gradlew`, `android/gradlew.bat`, `android/app/build.gradle.kts`, `android/app/src/main/AndroidManifest.xml`, `android/app/src/main/kotlin/io/github/dudeldel/zerknij/MainActivity.kt` (a black screen), `android/app/src/main/res/values/strings.xml` (`app_name`), `android/app/src/main/res/values/themes.xml`, the launcher icon resources.

Requirements: the "Build" interfaces. The app module declares every catalog library now (AppCompat and zxing-android-embedded for the app, JUnit and org.json for tests), so later tasks leave the build files alone. The manifest: label `app_name`, the icon, a black AppCompat theme without an action bar, `android:allowBackup="false"`; `MainActivity` exported with the launcher filter, `launchMode="singleTask"`, `screenOrientation="landscape"`, and the configuration changes the Activity handles itself (keyboard, orientation, screen size and layout, smallest width, UI mode, density), so the WebView is never recreated. The launcher icon in the tray icon's look: a white „Z” on a `#e0662b` circle (`DS_C_ACCENT`), as vector drawables (an adaptive icon for API 26+, a legacy icon for 24–25).

- [ ] `sdkmanager` adds `build-tools;36.0.0` and the API 37 platform (its exact name in the commit message)
- [ ] The Gradle 9.9.1 distribution downloaded into a new empty scratchpad directory and checked against its SHA-256; the wrapper generated with `distributionSha256Sum`; `gradle-wrapper.jar` checked against its SHA-256; the distribution not committed
- [ ] Project files; `./gradlew test lintDebug assembleDebug` green
- [ ] Signing checked with a throwaway key in the scratchpad (a temporary `keystore.properties`, removed afterwards): `assembleRelease` signs, `apksigner verify --print-certs` (build-tools 36.0.0) shows that key; without the file `assembleRelease` fails naming it
- [ ] The debug APK installs and starts in the headless emulator: a black landscape screen, the icon in the launcher
- [ ] Commit `build(android): Android project, Gradle wrapper and signing`

### Task W1: Display: the app's token and revoke call

**Files:** `display/src/platform/web/ds_remote.js`, `display/tests/web/ds_remote.test.js`.

Requirements: the "Display page" interfaces. Nothing else in the page changes (`/ui/`, the browser's kiosk overlay and the pairing page as the LAN plan left them).

Acceptance tests (names binding, `ds_remote.test.js`): `ZerknijApp token comes between the URL and localStorage`, `empty, non-string or throwing ZerknijApp token falls through`, `a ZerknijApp token alone starts the display without redirect`, `revoked removes the stored token and calls ZerknijApp.revoked once`, `revoked without ZerknijApp is unchanged`, `a throwing ZerknijApp.revoked does not break revoked`.

- [ ] Tests first, red for the right reason
- [ ] Implement; W1 check green (node tests, web build, `tools/web-smoke.sh`)
- [ ] Commit `feat(display): device token and revoke through the Android app`

### Task S1: WebView spike (throwaway)

Purpose: check notes 6 and 7 and observe note 8 before the app is built. Branch `feat/android-s1` from `feat/android` after A1, never merged; only the results are committed, to this plan on `feat/android`.

Setup: the separate daemon instance (ground rules) with the web display built in the S1 worktree; a device token from `POST /pair` on `127.0.0.1:18766` with a code from the instance's „Urządzenia” page. A throwaway Activity with a WebView (JavaScript and DOM storage on, note 6's network security config) loads `https://10.0.2.2:18766/display/?token=<token>` (the contract's URL token step); its `onReceivedSslError` proceeds only when the certificate's DER SHA-256 equals the instance's fingerprint and logs each call (the resource's path without the query, and the primary error).

Record:
- (a) the display connects after one `proceed()` for the page (live data on a screenshot, `adb exec-out screencap -p`);
- (b) a `fetch` of `/display/art?token=…` run in the page (`evaluateJavascript`) gets an HTTP status (any status), not a network error;
- (c) the spike's WebView sent to `https://www.android.com/` calls `onReceivedSslError` (a CA-signed certificate reaches the check under note 6's config); "not checked" when the emulator has no internet;
- (d) after the instance restarts with a new certificate (`cert.pem` and `key.pem` deleted from its `remote/` state directory), whether `onReceivedSslError` is called for the reconnecting WebSocket.

Gate: (a) and (b) positive, U2 goes ahead as planned; otherwise stop and report to the controller (the user decides). (c) negative: the config stays (harmless), and D1 does not claim more than S1 showed.

- [ ] Spike run; screenshots in the scratchpad
- [ ] Results recorded below; commit `docs(android): S1 WebView spike results` on `feat/android`

**S1 results:** (filled in by S1)

### Task C1: Core logic (pure Kotlin, JVM tests)

**Files:** `android/app/src/main/kotlin/io/github/dudeldel/zerknij/core/` (`PairingCode.kt`, `Fingerprint.kt`, `DaemonAddress.kt`, `PairingInput.kt` with `PairingLink` and `HandEntry`, `PairAnswer.kt`, `Pairing.kt`, `Origins.kt`, `PageTracker.kt`, `BootRule.kt`, `CornerPress.kt`, `AppMachine.kt`); tests in `android/app/src/test/kotlin/io/github/dudeldel/zerknij/core/`.

Requirements: the "Core" interfaces and the state machine table.

Acceptance tests (names binding):
- `PairingLinkTest`: `linkWithIpv4AddressParses`, `linkWithHostNameOrIpv6AddressParses`, `linkCodeAndFingerprintAreNormalized`, `linkWithoutPortOrWithBadPortIsPortError`, `linkWithBadFingerprintIsFingerprintError`, `linkWithoutCodeIsCodeError`, `otherSchemePathQueryOrFragmentIsLinkError`.
- `HandEntryTest`: `handEntryParses`, `badAddressIsAddressError` (a scheme, a path, spaces, `300.1.1.1:8766`, empty), `missingOrBadPortIsPortError` (none, 0, 65536, letters), `bothFingerprintFormsAreAccepted`, `shortOrNonHexFingerprintIsFingerprintError`, `missingCodeOrLookAlikeCharactersIsCodeError` (`O`, `0`, `I`, `1`, `L`), `firstErrorWinsInFieldOrder`.
- `FingerprintTest`: `fingerprintIsSha256OfDer`, `otherOrMissingDerDoesNotMatch`.
- `PairAnswerTest`: `tokenAnswerIsPaired`, `tokenOfWrongShapeIsUnreachable`, `errorMessageIsRefused`, `answerWithoutTokenOrMessageIsUnreachable`.
- `PairingCodecTest`: `pairingRoundTrips`, `malformedOrIncompleteTextIsNull`.
- `OriginsTest`: `pairedOriginMatches`, `missingPortMeans443`, `otherSchemeHostOrPortIsForeign`, `ipv6OriginMatchesInBrackets`, `urlsWithoutHostAreForeign`.
- `PageTrackerTest`: `appLoadOfTheDisplayCountsBeforeCommit`, `foreignOrBlankPageIsNotPaired`, `errorMarksTheLoadUntilTheNextAppLoad`.
- `BootRuleTest`: `startsOnlyOnBootWhenEnabledAndAllowed`, `overlayPermissionNeededFromAndroid10`.
- `CornerPressTest`: `pressHeldInACornerFires`, `pressOutsideCornersDoesNotFire`, `movedReleasedOrSecondFingerDoesNotFire`.
- `AppMachineTest`: `startWithoutPairingShowsPairing`, `startWithPairingLoadsDisplay`, `pairingSuccessStoresAndLoadsDisplay`, `pairingFailuresReturnToPairingWithTheirNotice`, `loadErrorShowsUnreachableAndSchedulesRetry`, `retryLoadsAgainAndCleanLoadShowsDisplay`, `failedLoadKeepsUnreachable`, `certificateRejectedShowsMismatchAndStopsRetries`, `eventsAfterMismatchAreIgnored`, `repairForgetsFromEveryPairedScreen`, `revokedForgetsAndShowsRevoked`, `strayEventsAreIgnored`.
- `CoreBoundaryTest`: `coreAndNetImportNothingFromAndroid` (no `android.` or `androidx.` import under `core/` and `net/`).

- [ ] Tests first, red for the right reason
- [ ] Implement; full check green
- [ ] Commit `feat(android): pairing input, fingerprint and the app's state machine`

### Task N1: Pinned pairing request and sealed storage (deep review)

**Files:** `android/app/src/main/kotlin/io/github/dudeldel/zerknij/net/PinnedTls.kt`, `net/PairClient.kt`, `android/app/src/main/kotlin/io/github/dudeldel/zerknij/SecretBox.kt` (`SecretBox`, `KeystoreBox`), `PairingStore.kt`; tests `android/app/src/test/kotlin/io/github/dudeldel/zerknij/net/PairClientTest.kt`, `android/app/src/test/kotlin/io/github/dudeldel/zerknij/PairingStoreTest.kt`, resources `android/app/src/test/resources/tls/pinned.p12` and `other.p12` (two self-signed EC P-256 test certificates made once with the JDK's `keytool`; the test's KDoc says how).

Requirements: the "Network" and "Storage" interfaces; notes 1 and 10. `PairClientTest` serves HTTPS on `127.0.0.1:0` with the JDK's `HttpsServer` and the test certificates (whose name does not match `127.0.0.1`); `PairingStoreTest` uses in-memory preferences and a reversible fake `SecretBox`. `KeystoreBox` is checked in the emulator (U1).

Acceptance tests (names binding):
- `PairClientTest`: `pinnedCertificateIsAcceptedWithoutHostnameMatch`, `otherCertificateIsMismatchAndSendsNothing` (the server's handler never runs), `requestCarriesCodeAndNoOrigin` (method, path `/pair`, content type, body, no `Origin`), `refusalCarriesDaemonMessage`, `unexpectedAnswerIsUnreachable`, `closedPortIsUnreachable`, `silentServerTimesOutAsUnreachable` (short timeouts in the test).
- `PairingStoreTest`: `savedPairingLoadsBack`, `undecryptableValueCountsAsUnpairedAndIsRemoved`, `forgetRemovesThePairingButNotTheBootSetting`, `everythingStoredGoesThroughTheBox`.

- [ ] Test certificates; tests first, red
- [ ] Implement; full check green
- [ ] Commit `feat(android): pinned pairing request and sealed storage`

### Task U1: Pairing screens

**Files:** `android/app/src/main/kotlin/io/github/dudeldel/zerknij/MainActivity.kt`, `android/app/src/main/res/layout/` (the pairing choice and the hand-entry form), `res/values/strings.xml`, `AndroidManifest.xml` (`INTERNET`).

Requirements:
- `MainActivity` owns the `AppMachine`, a `PairingStore` with a `KeystoreBox`, and a single-thread executor for `PairClient` (no coroutines library); results go back to the machine on the main thread; `Store` calls `PairingStore.save`.
- `Unpaired`: `pair_title`, the notice's text (`notice_revoked`, the refusal's message, `notice_cannot_connect`, `notice_certificate`), the buttons `pair_scan` and `pair_by_hand`.
- Scan: the library's `ScanContract` with QR codes only, `scan_prompt`, no beep, orientation locked; the text goes through `PairingLink.parse`: an error shows its `input_*` text, an input sends `PairRequested`; a cancelled scan changes nothing; a refused camera permission (the result's `MISSING_CAMERA_PERMISSION` extra) shows `scan_no_camera`.
- Hand entry: the three fields with their labels and hints, without suggestions or autocorrect; `pair_submit` runs `HandEntry.parse` and shows the first error's text under the form or sends `PairRequested`; `pair_back` and the system back return to the choice; the typed values stay after an error or a refusal.
- `Pairing`: `pair_busy`, the inputs disabled.
- `Display`, `Unreachable` and `Mismatch` show an empty black screen until U2, and the display's effects (`LoadDisplay`, the retry effects, `Forget` beyond `PairingStore.forget()`) do nothing until then. The app's screens are on black and keep their content clear of the display cutout.

Checks (headless emulator, the separate instance): a missing port shows `input_port`; a fingerprint with one character changed shows `notice_certificate` and nothing is stored; a wrong code shows the daemon's message; the right data pairs (the instance's page lists the device) and the app leaves pairing; after `am force-stop` and a start the app does not show pairing (the sealed pairing opens); `pair_scan` opens the scanner and asks for the camera, a refusal shows `scan_no_camera`.

- [ ] Implement (UI glue; decisions stay in `core/` with tests)
- [ ] Full check and emulator checks green
- [ ] Commit `feat(android): pairing screens`

### Task U2: Display, kiosk, settings and boot start (deep review)

**Files:** `MainActivity.kt`, `DisplayWebClient.kt`, `ZerknijBridge.kt`, `BootReceiver.kt` (in `android/app/src/main/kotlin/io/github/dudeldel/zerknij/`), `res/layout/` (display, unreachable, mismatch, settings dialog), `res/xml/network_security_config.xml`, `res/values/strings.xml`, `AndroidManifest.xml`.

Requirements:
- **WebView:** JavaScript and DOM storage on (`dsRemote` reads `localStorage`), file and content access off, no multiple windows, mixed content never, black background; remote debugging only in a debuggable build; `ZerknijBridge` added as `ZerknijApp` before the first load; the `WebChromeClient` consumes console messages.
- **`LoadDisplay(p)`:** with a `PageTracker` for the held pairing (made with it, dropped on `Forget`), `PageTracker.appLoad(p.address.displayUrl)`, then `loadUrl` of it; behind the unreachable screen the WebView loads hidden and is shown on `LoadFinished(true)`.
- **`DisplayWebClient`:** `onReceivedSslError` calls `proceed()` only when `Origins.isPaired(error.url, address)` and `fingerprint.matches(der)`, with `der` from `SslCertificate.getX509Certificate()` on API 29+ and from `SslCertificate.saveState(cert)`'s `x509-certificate` bytes on 24–28; otherwise (also with no pairing held) `cancel()` and `CertificateRejected`; the same for every resource. `shouldOverrideUrlLoading` allows only the paired origin (other hosts, `intent:`, `mailto:` and the like are refused and open nothing). `shouldInterceptRequest` answers an http(s) request off the paired origin with an empty 403. `doUpdateVisitedHistory` → `PageTracker.committed`; a main-frame `onReceivedError` → `PageTracker.mainFrameFailed()` and `LoadFailed`; a main-frame `onPageFinished` → `LoadFinished(PageTracker.loadOk)`; sub-resource errors and HTTP error answers change nothing.
- **`ZerknijBridge`** (called on the WebView's bridge thread): `token()` returns the stored token only while a pairing is held and `PageTracker.pairedPage`, otherwise an empty string; `revoked()` posts to the main thread, which sends `Revoked` only under the same condition.
- **`Forget`:** `PairingStore.forget()`, the bridge's pairing and the tracker dropped, `WebView.clearSslPreferences()`, the WebView on `about:blank` with its history cleared, a pending retry cancelled.
- **Retry:** `ScheduleRetry`, `CancelRetry` and `RetryDue` on the main `Handler`; a new schedule replaces the pending one; cancelled in `onDestroy`.
- **Screens:** `Unreachable` shows `unreachable`; `Mismatch` shows `notice_certificate` and the button `repair` (`RepairRequested`).
- **Kiosk:** `FLAG_KEEP_SCREEN_ON` while the Activity is shown; the system bars hidden on every screen (a swipe shows them for a moment); the WebView also under the display cutout (short edges); the manifest property `android.window.PROPERTY_COMPAT_ALLOW_RESTRICTED_RESIZABILITY` (note 15).
- **Settings:** the Activity passes every touch on unchanged and feeds `CornerPress` (48 dp corners, the system touch slop, 3 s); when it fires on `Display`, `Unreachable` or `Mismatch`, the WebView gets a cancel for that touch and the settings dialog opens: `settings_title`, a switch `settings_boot` showing `BootRule.switchOn(…)`, the button `repair` (`RepairRequested`, the dialog closes), `settings_close`.
- **The boot switch:** turned on while `BootRule.needsOverlayPermission` holds and `Settings.canDrawOverlays` is false, it shows `boot_permission` with `boot_permission_open` (the system screen `Settings.ACTION_MANAGE_OVERLAY_PERMISSION` for the app) and `boot_permission_cancel`; back from the system screen the switch and `bootEnabled` follow `canDrawOverlays`; turned off, it clears `bootEnabled`.
- **`BootReceiver`:** in the manifest with `android:exported="false"` and the `BOOT_COMPLETED` filter; starts `MainActivity` (`FLAG_ACTIVITY_NEW_TASK`) only when `BootRule.shouldStart(intent.action, bootEnabled, SDK_INT, canDrawOverlays)`.

Checks (headless emulator, the separate instance with the web display built in the worktree):
1. Pairing by hand: the display without a warning, live data; after `am force-stop` and a start the display again without pairing.
2. The instance stopped: the display's „Brak połączenia z daemonem”, back by itself when the instance starts; the app started while the instance is stopped: `unreachable`, the display about 5 s after the instance is up.
3. The instance's certificate replaced (`cert.pem`, `key.pem` deleted from its `remote/` state directory, the instance restarted): the mismatch screen (at once or after an app restart, as S1 (d) found); `repair` leads to pairing.
4. A revoke on the instance's page: pairing with `notice_revoked`.
5. The settings by a 3 s corner press; the permission explanation; the boot: the switch on with the permission granted by `adb shell appops set io.github.dudeldel.zerknij SYSTEM_ALERT_WINDOW allow`, `adb reboot`, the app starts by itself; the switch off, `adb reboot`, it does not.
6. `adb logcat` of the whole run holds no device token, pairing code or URL with a token.

Screenshots for K1 (in the scratchpad): pairing (empty, with `notice_revoked`, with an input error, with the daemon's refusal), the scanner, the display, `unreachable`, the mismatch screen, the settings dialog, `boot_permission`, the launcher icon.

- [ ] Implement (UI glue; decisions stay in `core/`)
- [ ] Full check and emulator checks green; screenshots taken
- [ ] Commit `feat(android): display, kiosk, settings and boot start`

### Task D1: Documentation

**Files:** `daemon/docs/setup.md`, root `CLAUDE.md`, `daemon/CLAUDE.md`, `display/CLAUDE.md`.

Requirements (every name checked against the code):
- `daemon/docs/setup.md`: a section "Android app" right after the LAN displays section (LAN plan, D4): what the app is (the daemon's display in a WebView; the certificate pinned from pairing; needs the listener on); installing the APK (installs from unknown sources allowed for the app that opens the file); pairing by the QR code from „Dodaj urządzenie” (camera permission) or by hand (the address and port from the link, the fingerprint from „Urządzenia”, the code; the dialog stays open meanwhile); the settings by a 3 s press in a corner („Uruchamiaj po włączeniu telefonu” and the "Display over other apps" permission on Android 10+, „Sparuj ponownie”); the messages („Brak połączenia z …, ponawiam”, „Urządzenie odwołane”, „Certyfikat nie zgadza się z kodem QR” after the daemon's certificate changed: pair again, with what S1 (d) showed); building (JDK 17 and the SDK through `JAVA_HOME`, `ANDROID_HOME`; `./gradlew test lintDebug assembleDebug`); the release key (`keytool -genkeypair`, an RSA 3072 key valid 10,000 days kept outside the repo), `android/keystore.properties` and its four keys, `./gradlew assembleRelease`, the APK's path.
- Root `CLAUDE.md`: `android/` in the opening list; the Android commands next to the others (the variables named, the pc30 paths stay where the LAN plan's A0 recorded them; `./gradlew --stop`); an architecture paragraph (one Activity, `core/` and `net/` pure and JVM-tested, the pin in `onReceivedSslError` with the empty trust anchors, the origin rules and `ZerknijApp`, the sealed pairing, the boot receiver with the overlay permission); under tests: JVM tests only, emulator runs against a separate daemon instance, one emulator at a time.
- `daemon/CLAUDE.md`: the entry for the Android spec and plan (added by the LAN plan's D4) names the tasks (A1, W1, S1, C1, N1, U1, U2, D1, K1, L1, F1), the "Notes on the spec" rule and that live check results are appended to the plan.
- `display/CLAUDE.md`: the `ds_remote.js` description gets the `ZerknijApp` token step and the `revoked()` call.

- [ ] Write; check names
- [ ] D1 check green
- [ ] Commit `docs(android): Android display app`

### K1: Screens review (controller with the user)

- [ ] The controller shows U2's screenshots (pairing in its four states, the scanner, the display, `unreachable`, the mismatch screen, the settings, `boot_permission`, the launcher icon); the user answers "ok" or asks for changes (fix commits on `feat/android`)

**K1 decisions:** (filled in by K1)

### Task L1: Live checks (user, pc30, emulator)

The service runs from the main checkout (this plan changes no daemon code) with `remote.enabled` on. For these checks the user points `ui.dir` at `.worktrees/and-main/display/build-web` (a worktree of `feat/android`, the web display built there) on „Ustawienia ogólne” (back at F1). The board keeps its firmware (no display C code changes). The user creates the release key (`setup.md`, D1) and writes `android/keystore.properties` in `.worktrees/and-main`; the controller builds the release APK there, starts the emulator with a window (`emulator -avd zerknij -no-snapshot -wipe-data -cores 2 -memory 2048 -gpu swiftshader_indirect`) and installs the APK (`adb install`). The computer's address is the one in the panel's link (`10.0.2.2:8766` reaches it too).

| # | Check (spec §8) | How in the emulator | Expected |
|---|---|---|---|
| 1 | Pairing by hand, the display opens without a certificate warning | „Urządzenia” → „Dodaj urządzenie”, name „Emulator”, the dialog left open. In the app „Wpisz ręcznie”: the address and port from the link, the fingerprint with one character changed, the code, „Sparuj”; then the right fingerprint, „Sparuj”. With a track playing on pc30, the Muzyka screen. Then the app closed (Recents) and opened. | The changed fingerprint: „Certyfikat nie zgadza się z kodem QR”, nothing stored. The right one: „Sparowano: Emulator” on the panel; the display at once with live data, no warning and no browser UI; the track's cover on Muzyka; after reopening, the display without pairing |
| 2 | The screen stays on, full screen, landscape | Emulator settings: screen timeout 15 s. The display for 1 min, then the home screen for 30 s; back to the app; the emulator rotated (toolbar); a swipe from the bottom edge | The screen stays on with the display and goes off on the home screen; no status or navigation bar (the swipe shows them for a moment); the display stays landscape when the emulator turns |
| 3 | An action from the app runs on the computer; locking the computer redacts the screen | An action on the display (play/pause on Muzyka or a macro). Then the controller schedules `adb exec-out screencap -p` at +15 s and +30 s, the user locks pc30 (Super+L), waits 40 s and unlocks | The action happens on pc30; the screenshots show the screens redacted; the data comes back after unlocking |
| 4 | The daemon stopped: „Brak połączenia…”, the display comes back when it starts | (a) `systemctl --user stop zerknij` with the display shown, 10 s, `systemctl --user start zerknij`. (b) The service stopped, the app closed (Recents) and opened, 15 s, the service started | (a) The display's „Brak połączenia z daemonem”, then the display again by itself. (b) „Brak połączenia z <adres>, ponawiam”, the display about 5 s after the daemon is up |
| 5 | Revoking in the panel returns the app to pairing | „Urządzenia” → „Odwołaj” at „Emulator”; then the app closed and opened | Pairing with „Urządzenie odwołane” at once; after reopening, pairing again (nothing stored) |
| 6 | „Uruchamiaj po włączeniu telefonu”: the app starts after the emulator reboots | Paired again as in check 1. A 3 s press in a screen corner → the switch on → „Otwórz ustawienia” → Zerknij allowed under "Display over other apps" → back. `adb reboot`. Then the switch off, `adb reboot` | The switch is on after the permission; after the first reboot the app starts by itself and shows the display; after the second it does not start |

- [ ] Run with the user; record ✔/✘ in this plan; fixes as separate commits on `feat/android`

**Results:** (filled in by L1)

### Task F1: Merge and issues

- [ ] Full check of everything CI would run (CI is local): daemon (ruff, format, mypy, pytest, the CPython 3.12.3 run, the `extensions`, `tests/settings_ui` and `tests/remote_ui` node tests), display (host build and ctest, the `tests/web` node tests, the web build and `tools/web-smoke.sh`), Android (`./gradlew test lintDebug assembleDebug`)
- [ ] `feat/android` merged into `main`, pushed after the user says so; `ui.dir` back to the main checkout's `display/build-web`, rebuilt from `main`; worktrees removed, the merged branches and `feat/android-s1` deleted
- [ ] The release APK built from `main` with the user's key (`android/keystore.properties` in the main checkout), `apksigner verify` passes; the user hands the file to the colleague
- [ ] Project "Road to public": #77 Done and closed; epic #75 stays open, In Progress (#78)
