# Deskstation v2: ekran

Ekran stacji biurkowej Deskstation v2: program w C11 na LVGL 9.6, w przeglądarce przez
WebAssembly (makieta Waveshare ESP32-S3-Touch-LCD-7, 800×480) i jako firmware tej płytki
(ESP-IDF v6.1, połączenie z daemonem kablem USB). Dane i akcje pochodzą z daemona (katalog
`daemon/` tego repo), który serwuje zbudowany ekran pod `/ui/` i obsługuje płytkę przez
port szeregowy USB.

Spec i plan leżą w `../daemon`:
`docs/superpowers/specs/2026-10-06-display-web-design.md`,
`docs/superpowers/plans/2026-10-06-display-web.md` (web),
`docs/superpowers/specs/2026-10-06-display-esp-design.md`,
`docs/superpowers/plans/2026-10-06-display-esp.md` (ESP).

## Wymagania

Wszystko bez `sudo`, w katalogu domowym:

- gcc (host) i `git`;
- `cmake` ≥ 3.28 i `ninja`: `uv tool install cmake ninja` (binaria w `~/.local/bin`);
- Emscripten z emsdk 6.0.11 (tylko web, ok. 1–2 GB):
  ```
  git clone https://github.com/emscripten-core/emsdk ~/emsdk
  ~/emsdk/emsdk install 6.0.11
  ~/emsdk/emsdk activate 6.0.11
  ```
- Google Chrome (`google-chrome`) do testu dymnego i do `deskstation ui`;
- repo daemona obok (`../daemon`): testy czytają próbki protokołu z
  `../daemon/protocol/samples/`. Inne położenie: `-DDS_PROTOCOL_DIR=<daemon>/protocol`
  przy konfiguracji.

Zależności C (LVGL `v9.6.0`, cJSON `v1.7.19`, Unity `v2.7.0`) pobiera FetchContent przy
pierwszej konfiguracji do `build-*/_deps`. Bez sieci: `-DFETCHCONTENT_SOURCE_DIR_LVGL=…`,
`-DFETCHCONTENT_SOURCE_DIR_CJSON=…` i `-DFETCHCONTENT_SOURCE_DIR_UNITY=…` z katalogami
`*-src` innego buildu (np. `build-host/_deps/lvgl-src`).

Na maszynie z minikube najwyżej `-j8`.

## Budowanie i testy (host)

```
cmake -B build-host -G Ninja -DDS_PLATFORM=host
cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
```

Testy działają z ASan i UBSan, bez sieci i bez daemona.

### Wzorce zrzutów ekranu

Testy porównują zrzuty piksel w piksel z `tests/snapshots/*.png`. Różnica zapisuje
`build-host/snapshots-actual/<nazwa>.png`. Nowy albo celowo zmieniony wygląd:

```
DS_UPDATE_SNAPSHOTS=1 ctest --test-dir build-host
```

Potem obejrzyj każdy zmieniony PNG (`git status tests/snapshots`) przed commitem.

## Budowanie web

```
source ~/emsdk/emsdk_env.sh
emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web
cmake --build build-web -j8
```

Wynik to jeden plik `build-web/index.html` (JS i WASM w środku, ok. 2 MB).

### Test dymny

```
tools/web-smoke.sh
```

Skrypt serwuje `build-web/` przez `python3 -m http.server` na 127.0.0.1 i robi zrzut
`build-web/smoke.png` w Chrome headless z tymczasowym profilem (przeglądarka użytkownika
nietknięta). Bez daemona zrzut pokazuje zegar i „Brak połączenia z daemonem”. Kod różny
od 0, gdy strona pokazała „Nie można uruchomić ekranu”.

Z działającym daemonem (strona z jego `/ui/`, token z pliku, nie z argv):

```
tools/web-smoke.sh --daemon http://127.0.0.1:8765
tools/web-smoke.sh --daemon http://127.0.0.1:18765 --token-file <katalog>/api_token
```

Domyślny plik tokenu to `$DESKSTATION_CONFIG_DIR/api_token`, a bez tej zmiennej
`~/.config/deskstation/api_token`. Zrzut pokazuje ekran Start z danymi albo zegar blokady.

## Uruchomienie

1. Zbuduj web (wyżej).
2. W configu daemona (`~/.config/deskstation/config.yaml`):
   `ui: {dir: ~/Desktop/zerknij/display/build-web}`, potem
   `systemctl --user restart deskstation`.
3. W `../daemon`: `uv run deskstation ui`. Otwiera się okno Chrome 800×480 z ekranem.
   Token trafia do Chrome przez plik 0600, nie przez listę procesów.

Strona otwarta bez tokenu w adresie pokazuje „Brak tokenu: otwórz przez deskstation ui”.
Szczegóły i rozwiązywanie problemów: `docs/setup.md` w repo daemona, sekcja „Ekran (display)”.

## Firmware (ESP32-S3)

Płytka: Waveshare ESP32-S3-Touch-LCD-7 (panel RGB 800×480, dotyk GT911, ekspander
CH422G, PSRAM 8 MB, flash 8 MB). Projekt ESP-IDF w `firmware/`: komponent `ds_core`
kompiluje te same źródła co host i web (`cmake/ds_sources.cmake`) plus
`src/link/ds_net_usb.c`, a `firmware/main/` to płytka, platforma ESP, port USB łącza i
pętla UI. LVGL, cJSON i sterownik GT911 pochodzą z rejestru komponentów ESP
(`firmware/main/idf_component.yml`, wersje w `firmware/dependencies.lock`).

### Instalacja ESP-IDF v6.1

Bez `sudo`, w katalogu domowym (narzędzia w `~/.espressif`, ok. 1–2 GB):

```
git clone -b v6.1 --recursive --depth 1 --shallow-submodules \
    https://github.com/espressif/esp-idf.git ~/esp/esp-idf
~/esp/esp-idf/install.sh esp32s3
```

`install.sh` potrzebuje Pythona z modułem `venv` (na Ubuntu 22.04 systemowy Python 3.10
go nie ma: wtedy `python3` z uv na początku `PATH`, np. dowiązanie w `~/esp/bin`).

### Budowanie

```
. ~/esp/esp-idf/export.sh
cd firmware
idf.py set-target esp32s3      # raz: tworzy sdkconfig z sdkconfig.defaults, pobiera komponenty
idf.py build
```

Na maszynie z minikube (pc30) zamiast `idf.py build`, które używa wszystkich rdzeni:
`cmake --build build -j8` (w `firmware/`). `idf.py size` pokazuje zajętość pamięci.
Konfiguracja w `sdkconfig.defaults` (wygenerowany `sdkconfig` jest poza repo); po zmianie
`sdkconfig.defaults`: `idf.py reconfigure` po usunięciu `sdkconfig`.

### Wgrywanie

Płytka w natywnym porcie USB (oznaczenie `USB`, nie `UART`). Port może mieć otwarty
tylko jeden program, a daemon trzyma go na wyłączność, więc firmware wgrywa się przy
zatrzymanej usłudze (spec ESP §4.5, `docs/setup.md` daemona, „Wgrywanie firmware”):

```
systemctl --user stop deskstation
cd firmware && . ~/esp/esp-idf/export.sh
idf.py -p /dev/ttyACM0 flash   # numer portu: ls /dev/ttyACM*
systemctl --user start deskstation
```

### Logi

Port USB niesie wyłącznie ramki łącza. Konsola ESP (logi `ESP_LOG*`, `printf` kodu
wspólnego, logi LVGL od WARN) idzie na UART0, czyli port `UART` płytki (mostek CH343),
podłączany drugim kablem tylko do debugowania:

```
idf.py -p <port CH343> monitor
```

Otwarcie tego portu przez `monitor` resetuje płytkę (linie DTR i RTS).

