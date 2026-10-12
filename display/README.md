# Zerknij: display

The display of the Zerknij desk station: a C11 program on LVGL 9.6, running in the browser via
WebAssembly (a mock-up of the Waveshare ESP32-S3-Touch-LCD-7, 800×480) and as firmware for that
board (ESP-IDF v6.1, connected to the daemon with a USB cable). Data and actions come from the
daemon (the `daemon/` directory of this repo), which serves the built display under `/ui/` and
talks to the board over the USB serial port.

The spec and plans live in `../daemon` (in Polish):
`docs/superpowers/specs/2026-10-06-display-web-design.md`,
`docs/superpowers/plans/2026-10-06-display-web.md` (web),
`docs/superpowers/specs/2026-10-06-display-esp-design.md`,
`docs/superpowers/plans/2026-10-06-display-esp.md` (ESP).

## Requirements

Everything without `sudo`, in the home directory:

- gcc (host) and `git`;
- `cmake` ≥ 3.28 and `ninja`: `uv tool install cmake ninja` (binaries in `~/.local/bin`);
- Emscripten from emsdk 6.0.11 (web only, about 1–2 GB):
  ```
  git clone https://github.com/emscripten-core/emsdk ~/emsdk
  ~/emsdk/emsdk install 6.0.11
  ~/emsdk/emsdk activate 6.0.11
  ```
- Google Chrome (`google-chrome`) for the smoke test and for `zerknij ui`;
- the daemon next to it (`../daemon`): tests read the protocol samples from
  `../daemon/protocol/samples/`. Another location: `-DDS_PROTOCOL_DIR=<daemon>/protocol`
  at configure time.

C dependencies (LVGL `v9.6.0`, cJSON `v1.7.19`, Unity `v2.7.0`) are fetched by FetchContent on
the first configure into `build-*/_deps`. Offline: `-DFETCHCONTENT_SOURCE_DIR_LVGL=…`,
`-DFETCHCONTENT_SOURCE_DIR_CJSON=…` and `-DFETCHCONTENT_SOURCE_DIR_UNITY=…` pointing at the
`*-src` directories of another build (e.g. `build-host/_deps/lvgl-src`).

The commands below use `-j8`; lower it on a machine that also runs other heavy workloads.

## Build and tests (host)

```
cmake -B build-host -G Ninja -DDS_PLATFORM=host
cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
```

Tests run with ASan and UBSan, without network and without the daemon.

### Snapshot baselines

Tests compare screenshots pixel by pixel with `tests/snapshots/*.png`. A difference writes
`build-host/snapshots-actual/<name>.png`. For a new or deliberately changed look:

```
DS_UPDATE_SNAPSHOTS=1 ctest --test-dir build-host
```

Then look at every changed PNG (`git status tests/snapshots`) before committing.

## Web build

```
source ~/emsdk/emsdk_env.sh
emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web
cmake --build build-web -j8
```

The output is a single file `build-web/index.html` (JS and WASM inside, about 2 MB).

### Smoke test

```
tools/web-smoke.sh
```

The script serves `build-web/` with `python3 -m http.server` on 127.0.0.1 and takes a screenshot
`build-web/smoke.png` in headless Chrome with a temporary profile (the user's browser is left
untouched). Without the daemon the screenshot shows the clock and "Brak połączenia z daemonem"
(no connection to the daemon). The exit code is non-zero when the page showed "Nie można
uruchomić ekranu" (the display could not start).

With a running daemon (page from its `/ui/`, token from a file, not from argv):

```
tools/web-smoke.sh --daemon http://127.0.0.1:8765
tools/web-smoke.sh --daemon http://127.0.0.1:18765 --token-file <directory>/api_token
```

The default token file is `$ZERKNIJ_CONFIG_DIR/api_token`, and without that variable
`~/.config/zerknij/api_token`. The screenshot shows the Start screen with data or the lock clock.

## Running

1. Build web (above).
2. In the daemon config (`~/.config/zerknij/config.yaml`):
   `ui: {dir: ~/zerknij/display/build-web}` (the path of your checkout), then
   `systemctl --user restart zerknij`.
3. In `../daemon`: `uv run zerknij ui`. A Chrome window of 800×480 opens with the display.
   The token reaches Chrome through a 0600 file, not through the process list.

A page opened without a token in the URL shows "Brak tokenu: otwórz przez zerknij ui" (no token:
open via zerknij ui). Details and troubleshooting: `docs/setup.md` of the daemon, section
"Display".

## Firmware (ESP32-S3)

Board: Waveshare ESP32-S3-Touch-LCD-7 (800×480 RGB panel, GT911 touch, CH422G expander,
8 MB PSRAM, 8 MB flash). ESP-IDF project in `firmware/`: the `ds_core` component compiles the
same sources as host and web (`cmake/ds_sources.cmake`) plus `src/link/ds_net_usb.c`, and
`firmware/main/` is the board, the ESP platform, the link's USB port and the UI loop. LVGL,
cJSON and the GT911 driver come from the ESP component registry
(`firmware/main/idf_component.yml`, versions in `firmware/dependencies.lock`).

### Installing ESP-IDF v6.1

Without `sudo`, in the home directory (tools in `~/.espressif`, about 1–2 GB):

```
git clone -b v6.1 --recursive --depth 1 --shallow-submodules \
    https://github.com/espressif/esp-idf.git ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
```

`install.sh` needs a Python with the `venv` module (on Ubuntu 22.04 the system Python 3.10
lacks it: then put `python3` from uv first on `PATH`, e.g. a symlink in `~/esp/bin`).

### Building

```
. ~/esp/esp-idf/export.sh
cd firmware
idf.py set-target esp32s3      # once: creates sdkconfig from sdkconfig.defaults, fetches components
idf.py build
```

To limit the job count instead of `idf.py build`, which uses all cores:
`cmake --build build -j8` (in `firmware/`). `idf.py size` shows memory usage.
Configuration lives in `sdkconfig.defaults` (the generated `sdkconfig` is not in the repo);
after changing `sdkconfig.defaults`: `idf.py reconfigure` after deleting `sdkconfig`.

### Flashing

The board in its native USB port (labelled `USB`, not `UART`). Only one program can have the
port open, and the daemon holds it exclusively, so firmware is flashed with the service stopped
(ESP spec §4.5, the daemon's `docs/setup.md`, "Flashing the firmware"):

```
systemctl --user stop zerknij
cd firmware && . ~/esp/esp-idf/export.sh
idf.py -p /dev/ttyACM0 flash   # port number: ls /dev/ttyACM*
systemctl --user start zerknij
```

### Logs

The USB port carries link frames only. The ESP console (`ESP_LOG*` logs, `printf` from shared
code, LVGL logs from WARN) goes to UART0, i.e. the board's `UART` port (CH343 bridge),
connected with a second cable for debugging only:

```
idf.py -p <CH343 port> monitor
```

Opening that port with `monitor` resets the board (DTR and RTS lines).
