# Android display app: design

- **Date:** 2026-11-19
- **Issues:** #77 (Android display), epic #75 (Mobile display). Built on `2026-11-19-lan-displays-design.md` (the LAN listener, the certificate, pairing, device tokens, the web display at `/display/`), which is built first.
- **Status:** accepted in brainstorming, 2026-11-19.

## 1. Goal

An Android phone or tablet runs a Zerknij app: it pairs with the daemon once, then shows the display full screen, keeps the screen on, trusts the daemon's certificate without a warning, and returns to pairing when revoked.

## 2. User decisions (2026-11-19)

1. The app is a WebView running the web build served by the daemon; the display code is not in the APK, so the display always matches the daemon's version.
2. The daemon's self-signed certificate is pinned by its SHA-256 fingerprint from the pairing QR code.
3. A paired device can do what the board can (first spec).
4. Live checks run in the Android emulator on pc30.

## 3. Project

- Directory `android/` at the repo root: Kotlin, one `Activity`, the Gradle wrapper, minSdk 24 (Android 7), landscape only.
- Dependencies:
  - AndroidX: `appcompat`, `webkit`, `security-crypto` for `EncryptedSharedPreferences`;
  - zxing (`zxing-android-embedded`) for the QR scan, without Google Play Services.
- Build environment on pc30, set up by the first task of the plan:
  - JDK 17;
  - the Android SDK command-line tools in `~/Android/Sdk`;
  - an emulator system image (KVM).
- The release APK is signed with a key kept outside the repo; the user hands the APK file to the colleague.

## 4. Pairing

The first start (and any start without stored pairing data) shows "Sparuj z Zerknij" with two ways:

- **Scan the QR code** from the panel's "Dodaj urządzenie": the app reads the address, port, code and fingerprint from `https://<address>:<port>/pair#c=<code>&fp=<fingerprint>`.
- **Enter by hand:** address with port, fingerprint, code.

Then the app:

1. posts the code to `/pair` itself, over TLS that accepts only the certificate with that fingerprint;
2. stores the address, the fingerprint and the device token in `EncryptedSharedPreferences` (keys in the Android Keystore);
3. opens the display.

Errors show the daemon's message (invalid or expired code), "Nie można połączyć z <adres>" or "Certyfikat nie zgadza się z kodem QR".

## 5. The display

- The WebView loads `https://<address>:<port>/display/`.
- `onReceivedSslError` lets the load through only when the server certificate's SHA-256 equals the pinned fingerprint; any other certificate cancels it and shows "Certyfikat nie zgadza się z kodem QR".
- The app adds `window.ZerknijApp` through `addJavascriptInterface`, answering only for pages from the paired origin:
  - `token()` returns the device token;
  - `revoked()` tells the app the device was revoked.
- The display's token source order (first spec) gets a step between the URL and `localStorage`: the URL, then `ZerknijApp.token()`, then `localStorage`. On close code `4401` the display calls `ZerknijApp.revoked()` when present.

## 6. Kiosk

- `FLAG_KEEP_SCREEN_ON`, immersive full screen, fixed landscape.
- The 800×480 picture is scaled by the page as in the browser (first spec).
- A setting "Uruchamiaj po włączeniu telefonu" (`BOOT_COMPLETED`), off by default.
- The app's settings open with a long press in a screen corner. They hold:
  - the boot setting;
  - "Sparuj ponownie", which forgets the stored data and returns to pairing.

## 7. Errors

- **The computer is not reachable** (load error before the display connects): the app's own screen "Brak połączenia z <adres>, ponawiam" retries every 5 s and reloads the display when the page loads.
- **Revoked** (`ZerknijApp.revoked()`): the app forgets the stored data and returns to pairing with "Urządzenie odwołane".
- **A new certificate on the daemon:** the pinned fingerprint no longer matches, so the app shows "Certyfikat nie zgadza się z kodem QR" with "Sparuj ponownie".

## 8. Tests

**JVM unit tests (`./gradlew test`):**

- parsing the QR link and the hand-entered data (bad address, port, fingerprint format, missing code);
- the fingerprint comparison;
- the app's state machine: pairing, then the display, then revoked or certificate mismatch back to pairing.

**Display (ctest):** the `ZerknijApp` step in the token source order and the `revoked()` call on `4401`.

**Live (L1, pc30, Android emulator):**

| # | Check |
|---|---|
| 1 | Pairing by hand, the display opens without a certificate warning |
| 2 | The screen stays on, full screen, landscape |
| 3 | An action from the app runs on the computer; locking the computer redacts the screen |
| 4 | The daemon stopped: "Brak połączenia…", the display comes back when it starts |
| 5 | Revoking in the panel returns the app to pairing |
| 6 | "Uruchamiaj po włączeniu telefonu": the app starts after the emulator reboots |
