# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**Zerknij**: stacja biurkowa, czyli daemon w tle i ekran (web oraz Waveshare ESP32-S3-Touch-LCD-7 przez USB).

- `daemon/`: daemon w Pythonie (uv), instrukcje w `daemon/CLAUDE.md`, spec i plany w `daemon/docs/superpowers/`.
- `display/`: ekran w C na LVGL (host, web, firmware ESP), instrukcje w `display/CLAUDE.md`.
- Commity wypychane na origin bez atrybucji Claude (bez `Co-Authored-By` i `Claude-Session`).

## Komendy

Daemon, w `daemon/` (Python 3.12 przez uv; testy potrzebują `dbus-daemon`):

```
uv sync
uv run pytest -q                                   # ok. 3,4 tys. testów, ok. 75 s na pc30
uv run pytest tests/core/test_store.py::test_registered_topic_starts_as_error -q
uv run mypy src                                    # tryb strict
uv run ruff check src tests
uv run ruff format --check src tests
(cd extensions && node --test)                     # JS rozszerzeń Chrome i Thunderbirda
uv run zerknij schema > protocol/schema.json   # po zmianie modeli protokołu
```

Display, w `display/` (web, firmware ESP i wzorce zrzutów ekranu: `display/CLAUDE.md`):

```
cmake -B build-host -G Ninja -DDS_PLATFORM=host
cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
ctest --test-dir build-host -R '^test_proto$' --output-on-failure   # jeden test
```

Na pc30 działa minikube: buildy najwyżej `-j8`, nic pamięciożernego.

## Architektura

Daemon (`daemon/src/zerknij/`), składany w `app.py` (klasa `Daemon`):

- Temat to model pydantic publikowany przez źródło z `sources/`: `PollingSource` (`poll()`, `interval()`) albo `EventSource` (`run(ctx)`). Źródło zna tylko swojego klienta z `integrations/`. `Supervisor` izoluje awarie i ponawia z opóźnieniem zależnym od `ErrorKind`.
- `StateStore` trzyma pełny stan każdego tematu, ostatni dobry także w SQLite (po restarcie `stale`); temat `volatile` (`system`) tylko w pamięci. Temat bez swojej sekcji w configu: `store.register(nazwa, disabled_reason=…)`.
- Wszystko, co wychodzi do klientów, przechodzi przez `PrivacyGate` (`core/privacy.py`) w chwili wysyłki. Poza sesją `active` (blokada, uśpienie, wylogowanie, `unknown`): `VISIBLE_TOPICS` w całości, tematy z `COUNTERS` jako `{count: N}`, reszta ukryta (fail-closed), zdarzenia obcięte do pól z `EVENT_FIELDS_WHEN_LOCKED`, akcje odrzucane jako `locked`.
- `ClientHub` (`api/clients.py`) prowadzi protokół (hello, snapshot, topic, event, action) po `ClientTransport`: WebSocket `/api/v1/ws` (ekran web, `zerknij watch`) albo USB (`usblink/`: płytka `303a:1001` na `ttyACM*`, ramki COBS z CRC-32). Akcje w `ActionRegistry`, rejestrowane funkcjami `register_*_actions` z `actions/`; makra w `macros/`.
- Serwer aiohttp (domyślnie `127.0.0.1:8765`, token na każdym endpoincie) ma też `/api/v1/state` i `/api/v1/actions/{nazwa}` (CLI), `/ext/{chrome,thunderbird}` dla rozszerzeń (`hubs/`; JS w `extensions/` bez kroku budowania, `extensions/common/daemon_link.js` kopiowany bajt w bajt do `extensions/*/lib/`), `POST /hooks/claude` (hooki Claude Code) i `/ui/` (zbudowany ekran web z `ui.dir` w configu).

Kontrakt daemon ↔ display to `daemon/protocol/`:

- `schema.json` jest generowany z modeli wiadomości i `TOPIC_MODELS` (`api/schema.py`); `tests/test_schema.py` pada, gdy jest nieaktualny.
- `samples/*.json` są pisane ręcznie. Testy daemona (`tests/test_protocol_samples.py`) sprawdzają je z modelami i z projekcją `PrivacyGate` (liczba plików też jest w teście), a testy C ekranu czytają je przez `DS_PROTOCOL_DIR` (domyślnie `../daemon/protocol`).
- `samples/usb/frames.json` to bajty ramek łącza USB sprawdzane po obu stronach (`usblink/frames.py`, `display/src/link/ds_link_frame.c`); `macro_icons.json` to nazwy ikon i kolorów makr (`macros/look.py` i ekran).
- Nowy temat albo zmiana jego pól przechodzi przez: model (zwykle `sources/<temat>.py`), `TOPIC_MODELS` i regenerację `schema.json`, decyzję w `core/privacy.py` (temat spoza `VISIBLE_TOPICS` i `COUNTERS` przy blokadzie znika w całości), próbki, parser C (`display/src/model/ds_topics.*`, `ds_proto.c`) i ekran (`display/src/ui/scr_*.c`).

Display: te same źródła (`display/cmake/ds_sources.cmake`) budują host (testy z ASan, UBSan i zrzutami porównywanymi piksel w piksel), web (Emscripten, jeden plik `build-web/index.html`) i firmware ESP-IDF (`display/firmware/`). Od platformy zależą tylko `src/platform/` (host, web) i `firmware/main/` (ESP). Sieć idzie przez `src/platform/ds_net.h`: web to WebSocket z tokenem w adresie, firmware `src/link/ds_net_usb.c` (łącze USB, bez tokenu), testy atrapa.

## Testy i środowisko

- Autouse fixture'y w `daemon/tests/conftest.py`: `HOME` i `CLAUDE_CONFIG_DIR` w `tmp_path`, atrapy `systemd-run`, `gnome-terminal`, `pactl` i `pgrep` (kod 97, `zerknij-test-guard` na stderr), szyna sesji DBus na nieistniejącym gnieździe, otwarcie prawdziwego `ttyACM*`/`ttyUSB*` przerywa test. Test, który potrzebuje takiego programu, podaje atrapę. DBus tylko na prywatnym `dbus-daemon` (`tests/helpers/fake_dbus.py`), daemon przez `make_daemon` z `tests/test_app.py`, czas z `tests/helpers/clock.py`.
- Usługa użytkownika (`zerknij install-service`) uruchamia `daemon/.venv/bin/zerknij run` tego checkoutu, z pakietem zainstalowanym jako editable: zmiany w `daemon/src/` i `uv sync` trafiają do usługi przy jej następnym starcie (także po awarii, `Restart=on-failure`).
- `uv run zerknij doctor`, `state [temat]` i `watch [tematy]` czytają z działającej usługi, a `zerknij action` wykonuje prawdziwe akcje (np. `session.lock` blokuje ekran). Do prób z daemonem osobna instancja: `ZERKNIJ_CONFIG_DIR` i `ZERKNIJ_STATE_DIR` w katalogu tymczasowym, inny `api.listen` (np. `127.0.0.1:18765`), nigdy config usługi.
- Nie czytaj `~/.config/zerknij*` i `~/.config/deskstation*` (sekrety, `api_token`; druga maszyna może mieć jeszcze stary układ).
- Firmware wgrywa się przy zatrzymanej usłudze (daemon trzyma port USB na wyłączność). Przed wgraniem porównaj wersję firmware z `zerknij doctor` z `main` (`git merge-base --is-ancestor`). Nieznana wersja to zwykle nowsza praca z drugiej maszyny, więc wtedy zapytaj użytkownika.

## Konwencje

- Komentarze, dokumentacja i teksty na ekranie po polsku, identyfikatory po angielsku.
- Commity po polsku (`feat(…): …`), `git add` z jawnymi ścieżkami.
