# Deskstation v2: ekran (klient web na LVGL), plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ekran stacji biurkowej jako program w C na LVGL 9.6, w przeglądarce przez WebAssembly (makieta Waveshare ESP32-S3-Touch-LCD-7, 800×480). Pokazuje dane daemona w karuzeli sześciu ekranów ze stałym paskiem, wywołuje dotykiem wszystkie akcje daemona, przy blokadzie pokazuje przyciemniony zegar. Do tego trzy zmiany w daemonie: `/ui/`, `deskstation ui` i `/api/v1/media/art`.

**Architecture:** Nowe repo `display` w C11 z CMake, z dwoma celami budowania.
- **host:** testy z Unity, zrzuty ekranów przez `lv_snapshot`, ASan i UBSan.
- **web:** Emscripten z SDL2, jeden plik `index.html` (`SINGLE_FILE`).

Kod dzieli się na warstwy. Każda poza `platform` jest niezależna od platformy, więc firmware ESP użyje ich bez zmian.

| Warstwa | Zawartość |
|---|---|
| `model` | stan tematów jako struktury C z parserem protokołu (cJSON); bez LVGL |
| `app` | połączenie, ponawianie, oczekujące akcje i ich limity czasu |
| `ui` | wyłącznie widgety i style LVGL |
| `assets` | czcionki, font ikon i ikony pogody PNG wygenerowane do C |
| `platform` | WebSocket i HTTP, czas, token |

Daemon serwuje zbudowany plik pod `/ui/`, a `deskstation ui` otwiera go w oknie Chrome 800×480.

**Tech Stack:**
- `display`: C11, CMake ≥ 3.28 z Ninja (oba przez `uv tool install`, bez `sudo`), gcc 11 (host), Emscripten z emsdk 6.0.11 (web), LVGL v9.6.0, cJSON v1.7.19, Unity v2.7.0 (FetchContent, przypięte tagi);
- czcionki i ikony: Inter (OFL), Material Symbols Rounded (Apache-2.0), Meteocons (MIT, SVG zamieniane na PNG przez `cairosvg` z `uv run --with`), `lv_font_conv` przez `npx`;
- daemon: Python 3.12 jak dotąd, bez nowych zależności.

**Spec:** `docs/superpowers/specs/2026-10-06-display-web-design.md` (decyzje 1–11), protokół w specu daemona §5, §6 i §9 oraz `protocol/schema.json`. Stan prac i ustalenia: `CLAUDE.md`.

## Global Constraints

- **Repozytoria i gałęzie:**
  - daemon: `~/Desktop/deskstationv2/daemon` (pc30); gałąź etapu `feat/ekran` od `main`;
  - display: nowe repo `~/Desktop/deskstationv2/display`, zakładane w zadaniu 2; praca na gałęzi `feat/web` od pierwszego commitu `main`;
  - zadania równoległe w worktree `.worktrees/<nazwa>` w swoim repo, scalane do gałęzi etapu po przeglądzie;
  - zdalne repo display: K1.
- **Po każdym zadaniu zielone:**
  - **daemon:** `uv run pytest -q`, `uv run mypy`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, `cd extensions && node --test`, `protocol/schema.json` aktualny;
  - **display:** `cmake --build build-host -j8 && ctest --test-dir build-host --output-on-failure`, od zadania 3 także `cmake --build build-web -j8` (polecenia konfiguracji w zadaniach 2 i 3).
- **Kompilacja display:**
  - `-std=c11 -Wall -Wextra -Werror -Wshadow` dla naszych źródeł; ostrzeżenia LVGL, cJSON i Unity nie są błędami;
  - testy host z `-fsanitize=address,undefined -fno-omit-frame-pointer`.
- **Styl display:**
  - nazwy publiczne z prefiksem `ds_`;
  - jeden moduł to para `.h` i `.c`;
  - komentarze po polsku, identyfikatory po angielsku;
  - teksty na ekranie po polsku;
  - bez globalnego stanu poza wskazanymi singletonami (`ds_app`, `ds_ui`).
- **Commity:** po polsku (`feat(…): …`), z liniami atrybucji podanymi w sesji (`Co-Authored-By`, `Claude-Session`), `git add` z jawnymi ścieżkami.
- **TDD bez kodu w planie:** testy akceptacyjne najpierw jako czerwone, potem kod. Dosłowne wartości (nazwy, sygnatury, komunikaty, kolory, ścieżki) są wiążące, bo opierają się na nich inne zadania.
- **Testy daemona** nie uruchamiają prawdziwego Chrome ani `systemd-run` (strażnik z M7 w `tests/conftest.py`).
- **Testy display** nie łączą się z daemonem ani z siecią. Wyjątek: FetchContent przy pierwszej konfiguracji i pobieranie zasobów w zadaniu 5.
- **Prawdziwy Chrome w trybie headless** (osobny proces z tymczasowym `--user-data-dir`) wolno uruchamiać tylko w skrypcie dymnym `tools/web-smoke.sh` (zadanie 3). Nie dotyka przeglądarki użytkownika.
- **Prywatność:**
  - ekran dostaje dane po bramce daemona; poza `active` rysuje tylko zegar blokady i usuwa z modelu treść tematów;
  - nic poza pamięcią programu nie przechowuje tematów ani zdarzeń (bez `localStorage`, bez plików);
  - logi programu (`printf` na konsolę przeglądarki) tylko ze stałych i nazw tematów, bez treści.
- **Komunikaty błędów w daemonie** tylko ze stałych (usługa, kod HTTP, klasa wyjątku), jak w M2–M7.
- **Czego agenci nie robią:**
  - nie czytają `~/.config/deskstation/` (w tym `api_token`);
  - nie uruchamiają `deskstation ui` na prawdziwym tokenie (to K3);
  - nie zmieniają configu użytkownika bez prośby.
- **Instalacje w katalogu domowym** (cmake, ninja, emsdk) i założenie repo na GitHubie tylko po K1.
- **Maszyna z minikube:** budowanie najwyżej `-j8`, bez testów obciążeniowych.
- **Przeglądy:**
  - po każdym zadaniu implementer, potem jeden łączony przegląd zgodności i jakości;
  - zadania 4 (parser protokołu) i 8 (połączenie i akcje) mają przegląd głęboki;
  - zadania 9–11 kończą się przeglądem wyglądu przez użytkownika na zrzutach (K2).

## Review Focus

1. **Parser protokołu odporny na każde wejście:** nieznane pola, brakujące pola, złe typy, `null`, teksty dłuższe niż bufor, niepoprawny UTF-8, bardzo duże ramki. Wynik to zawsze poprawny stan albo zignorowana wiadomość, nigdy wywrotka ani wyjście poza bufor (ASan). Test: zadanie 4.
2. **Prywatność:**
   - poza `active` i bez połączenia na ekranie nie ma żadnej treści, a model jest wyczyszczony;
   - kod 4001 i rozłączenie czyszczą natychmiast;
   - okładka tylko przy `active`.

   Test: zadania 4, 7, 8, 9.
3. **Akcje:**
   - każda ma unikalne `id` i limit czasu (35 s, `macro.run` 600 s);
   - wynik po rozłączeniu albo po limicie nie trafia do nieistniejącego widgetu;
   - przycisk w trakcie jest nieaktywny.

   Test: zadania 8, 10, 11.
4. **Zrzuty ekranów deterministyczne:** stały czas, dane z próbek, te same czcionki. Zmiana wyglądu to świadoma aktualizacja wzorca. Test: zadania 2, 5, 9–11.
5. **`/ui/` i `/api/v1/media/art` za tokenem:** okładka tylko przy `active`, limit rozmiaru, token nigdy w argv procesu Chrome. Test: zadania 6, 7.

---

## File Structure

**daemon** (`~/Desktop/deskstationv2/daemon`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `protocol/samples/*.json` (nowe) | 1 | próbki wiadomości protokołu dla klientów (źródło prawdy dla testów display) |
| `tests/test_protocol_samples.py` (nowy) | 1 | walidacja próbek modelami pydantic, pokrycie tematów i zdarzeń |
| `src/deskstation/config.py`, `config.example.yaml` | 6 | `UiConfig` (`ui.dir`) |
| `src/deskstation/api/ui.py` (nowy) | 6 | trasa `/ui/` |
| `src/deskstation/ui_launch.py` (nowy), `src/deskstation/cli.py` | 6 | polecenie `deskstation ui` |
| `src/deskstation/api/media_art.py` (nowy), `src/deskstation/app.py` | 7 | `GET /api/v1/media/art` i wpięcie tras |
| `docs/setup.md`, `docs/verification.md` | 12 | sekcja ekranu |

**display** (`~/Desktop/deskstationv2/display`, nowe repo):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `CMakeLists.txt`, `cmake/deps.cmake`, `src/lv_conf.h` | 2, 3 | budowanie host i web, zależności, konfiguracja LVGL |
| `CLAUDE.md`, `README.md`, `.gitignore` | 2, 12 | konwencje repo, polecenia |
| `src/platform/ds_platform.h`, `src/platform/host/*.c`, `src/platform/web/*.c`, `src/platform/web/shell.html` | 2, 3, 8 | czas, token i adresy, WebSocket i HTTP (web), atrapy (host) |
| `src/model/ds_text.*`, `ds_time.*`, `ds_topics.*`, `ds_model.*`, `ds_proto.*` | 4 | tekst UTF-8, czas ISO 8601, struktury tematów, stan, parser |
| `src/app/ds_actions.*`, `src/app/ds_app.*` | 8 | budowanie akcji, oczekujące akcje, połączenie i ponawianie |
| `src/assets/*.c`, `tools/gen-fonts.sh`, `tools/gen_weather_icons.py`, `assets-src/` (licencje) | 5 | czcionki, font ikon, ikony pogody |
| `src/ui/ds_theme.*`, `ds_widgets.*` | 5 | kolory, style, wspólne widgety |
| `src/ui/ds_ui.*`, `ds_bar.*`, `ds_carousel.*`, `ds_toast.*`, `ds_modal.*`, `ds_locked.*` | 9 | powłoka ekranu |
| `src/ui/scr_start.*`, `scr_comm.*`, `scr_work.*` | 10 | ekrany Start, Komunikacja, Praca |
| `src/ui/scr_claude.*`, `scr_music.*`, `scr_macros.*` | 11 | ekrany Claude, Muzyka, Makra |
| `tests/support/ds_test_display.*`, `tests/support/ds_samples.*` | 2, 4 | wyświetlacz w pamięci, zrzuty i porównanie, wczytywanie próbek |
| `tests/test_*.c`, `tests/snapshots/*.png` | 2–11 | testy i wzorce zrzutów |
| `tools/web-smoke.sh` | 3 | zrzut strony z Chrome headless |

## Kolejność i równoległość

```
Fala 1:  Z1 próbki (daemon) ║ Z2 szkielet display (po K1) ║ Z6 /ui/ + deskstation ui (daemon) ║ Z7 okładka (daemon)
Fala 2:  Z3 build web ║ Z4 model (po Z1, Z2) ║ Z5 zasoby i motyw (po Z2)
Fala 3:  Z8 połączenie i akcje (po Z3, Z4) ║ Z9 powłoka UI (po Z4, Z5) ──► K2a
Fala 4:  Z10 Start, Komunikacja, Praca ║ Z11 Claude, Muzyka, Makra (po Z8, Z9) ──► K2b
Fala 5:  Z12 złożenie, dokumentacja (po wszystkich) ──► K3 ──► weryfikacja ──► scalenie
```

- Zadania daemona (1, 6, 7) i display nie mają wspólnych plików, więc idą równolegle w swoich repo.
- W display, w fali 2 i 3, wspólne są tylko `CMakeLists.txt` (dopisywanie źródeł i testów jako zwarte bloki) i `CLAUDE.md`.
- Zadanie 11 testuje okładkę na atrapie HTTP, więc nie czeka na scalenie zadania 7.

---

### Zadanie 1: Próbki protokołu w daemonie

**Repo:** daemon. **Files:** Create `protocol/samples/` (pliki niżej), `tests/test_protocol_samples.py`.

**Interfaces:**
- Consumes: `ServerMessage` (`api/protocol.py`), `TOPIC_MODELS` (`api/schema.py`), `EVENT_FIELDS_WHEN_LOCKED` (`core/privacy.py`).
- Produces: katalog `protocol/samples/` z plikami JSON (jedna wiadomość na plik, UTF-8, wcięcie 2). Display czyta go przez zmienną CMake `DS_PROTOCOL_DIR`.

**Wymagania:**
1. Pliki:

   | Plik | Zawartość |
   |---|---|
   | `hello.json` | `hello` z wszystkimi 16 tematami w kolejności daemona |
   | `snapshot_active.json` | `snapshot` z wszystkimi 16 tematami `ok`, `session.state: active` |
   | `snapshot_locked.json` | `snapshot` przy `session.state: locked`: `redacted` z `{count: N}` dla tematów z licznikiem i `data: null` dla `claude_usage`, `media`, `mic`, `macros`; `clock`, `session`, `weather` i `health` bez zmian |
   | `topic_<nazwa>_ok.json` | `topic` z danymi `ok` dla każdego z 16 tematów |
   | `topic_mail_stale.json`, `topic_chat_error.json`, `topic_tasks_disabled.json`, `topic_media_unavailable.json` | stany `stale` (dane + `error`), `error` (`data: null`), `disabled`, `media.available: false` |
   | `event_new_item.json`, `event_new_item_count.json`, `event_meeting_soon.json`, `event_claude_finished.json`, `event_claude_needs_input.json`, `event_macro_finished.json`, `event_meet_autojoin_failed.json`, `event_session_changed.json` | zdarzenia z §5.5 |
   | `action_result_ok.json` (wynik `jira.transitions` z trzema przejściami), `action_result_standup.json` (`macro.run standup` z `text`), `action_result_error.json` (`locked`) | wyniki akcji |
   | `error.json` | `error` `bad_message` |

2. **Dane realistyczne i z przypadkami brzegowymi:**
   - polskie znaki w tytułach, nadawcach i nazwach (ąćęłńóśźż);
   - co najmniej jeden tekst z dokładnie 140 znakami i jeden z wielobajtowymi znakami na granicy 140 znaków;
   - listy w tematach mają 3–20 elementów (mail 20, żeby test sprawdził pełne przycięcie);
   - pola `null`, które protokół dopuszcza (np. `meet_url`, `album`, `last_run`);
   - liczby graniczne: 0 nieprzeczytanych, `used_pct` 100;
   - czasy ISO 8601 ze strefą `+02:00`; `clock` na wtorek 2026-10-06 09:41 (`epoch` 1791272460).
3. **Bez prawdziwych danych użytkownika:** adresy `@example.invalid`, klucze `DEMO-…`, repo `demo`.

**Testy akceptacyjne:**
- każdy plik waliduje `TypeAdapter(ServerMessage)`;
- `data` każdego tematu w stanie `ok` i `stale` waliduje się jego modelem z `TOPIC_MODELS`;
- `snapshot_active.json` i `hello.json` mają dokładnie zbiór tematów z `TOPIC_MODELS`;
- zdarzenia pokrywają wszystkie rodzaje z `EVENT_FIELDS_WHEN_LOCKED` plus `meet.autojoin_failed`, `claude.finished` i `claude.needs_input`;
- `snapshot_locked.json` jest zgodny z `PrivacyGate.project_topic` dla danych z `snapshot_active.json` (projekcja aktywnego snapshotu przy `active=False` daje dokładnie stany z pliku);
- test sprawdzający, że w `protocol/samples/` nie ma `wfirma`, `dudek` ani `@gmail`.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Próbki do zielonych
- [ ] Pełny zestaw daemona
- [ ] Commit `test(protocol): próbki wiadomości dla klientów ekranu`

### Zadanie 2: Szkielet repo display, budowanie host, testy i zrzuty

**Repo:** display (nowe). **Wymaga:** K1. **Files:** Create `CMakeLists.txt`, `cmake/deps.cmake`, `src/lv_conf.h`, `src/platform/ds_platform.h`, `src/platform/host/ds_platform_host.c`, `tests/support/ds_test_display.{h,c}`, `tests/test_smoke.c`, `tests/snapshots/smoke.png`, `CLAUDE.md`, `README.md`, `.gitignore`.

**Interfaces:**
- Produces, `src/platform/ds_platform.h`:
  - `uint32_t ds_platform_ms(void)` (czas monotoniczny w ms);
  - `int64_t ds_platform_epoch(void)` (czas uniksowy w s);
  - `void ds_platform_local_hhmm(char out[6])` (godzina lokalna `HH:MM`);
  - `const char *ds_platform_token(void)`;
  - `const char *ds_platform_origin(void)` (np. `127.0.0.1:8765`).
- Produces, host (`ds_platform_host.c`): te same funkcje ze stanem ustawianym w testach: `void ds_platform_host_set_ms(uint32_t)`, `void ds_platform_host_set_epoch(int64_t)`; godzina lokalna z `epoch` w strefie `Europe/Warsaw` (przez `TZ`).
- Produces, `tests/support/ds_test_display.h`:
  - `lv_display_t *ds_test_display_create(void)`: wyświetlacz 800×480 w pamięci, 32 bity na piksel;
  - `void ds_test_render(void)`: odświeżenie i `lv_timer_handler` bez czekania;
  - `bool ds_test_snapshot_check(lv_obj_t *obj, const char *name)`: zrzut `lv_snapshot_take` porównany piksel w piksel z `tests/snapshots/<name>.png`;
    - przy `DS_UPDATE_SNAPSHOTS=1` zapisuje wzorzec;
    - przy różnicy zapisuje `build-host/snapshots-actual/<name>.png` i zwraca `false`.
- Produces, CMake:
  - opcja `DS_PLATFORM` (`host` albo `web`);
  - zmienna `DS_PROTOCOL_DIR` (domyślnie `${CMAKE_SOURCE_DIR}/../daemon/protocol`);
  - biblioteka `ds_core` (model, app, ui, assets);
  - cel testów `ds_tests` przez CTest.

**Wymagania:**
1. **Narzędzia (po K1):** `uv tool install cmake ninja` (binaria w `~/.local/bin`). Konfiguracja host: `cmake -B build-host -G Ninja -DDS_PLATFORM=host`.
2. **Zależności przez FetchContent z tagami:** LVGL `v9.6.0` (`GIT_SHALLOW`), cJSON `v1.7.19`, Unity `v2.7.0` (tylko host). Pobrane do `build-*/_deps`, nie do repo.
3. **`src/lv_conf.h`:**
   - `LV_COLOR_DEPTH 32`, `LV_USE_STDLIB_MALLOC LV_STDLIB_CLIB` (to samo dla STRING i SPRINTF);
   - `LV_USE_SNAPSHOT 1`, `LV_USE_LODEPNG 1`, `LV_USE_TJPGD 1`;
   - `LV_USE_TILEVIEW`, `LV_USE_ARC`, `LV_USE_BAR`, `LV_USE_LIST`, `LV_USE_MSGBOX` włączone;
   - `LV_USE_SDL` tylko dla `web` (przez definicję z CMake);
   - `LV_USE_LOG 1` z poziomem `WARN`;
   - `LV_USE_ASSERT_NULL` i `LV_USE_ASSERT_MALLOC` włączone.

   LVGL dostaje ścieżkę konfiguracji przez `LV_CONF_PATH`.
4. **Testy host** z Unity, uruchamiane przez CTest, z ASan i UBSan. Czas w testach tylko z `ds_platform_host_*`.
5. **`CLAUDE.md` repo display:** krótko konwencje z Global Constraints, polecenia budowania i testów, zasada aktualizacji wzorców zrzutów, odnośnik do specu i planu w repo daemona.
6. **`.gitignore`:** `build-*/`.
7. **Commit początkowy na `main`**: README i `.gitignore`. Dalej gałąź `feat/web`.

**Testy akceptacyjne:**
- `test_smoke`: LVGL startuje na wyświetlaczu testowym. Etykieta „Deskstation” (domyślna czcionka LVGL; polskie znaki przychodzą z czcionkami w zadaniu 5) daje zrzut zgodny ze wzorcem `smoke.png`, utworzonym w tym zadaniu przez `DS_UPDATE_SNAPSHOTS=1` i obejrzanym przez implementera.
- Zmieniony o 1 piksel obiekt daje `false` i plik `snapshots-actual/smoke.png`.
- `ds_platform_host_set_epoch(1791272460)` daje `ds_platform_local_hhmm` równe `09:41`.
- Pełny przebieg `ctest` bez ostrzeżeń sanitizerów.

- [ ] K1 zrobione (narzędzia, repo)
- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Commit `feat: szkielet display, budowanie host, testy i zrzuty ekranu`

### Zadanie 3: Budowanie web i test dymny

**Repo:** display. **Files:** Create `src/platform/web/ds_platform_web.c`, `src/platform/web/main_web.c`, `src/platform/web/shell.html`, `tools/web-smoke.sh`; Modify `CMakeLists.txt`.

**Interfaces:**
- Consumes: `ds_platform.h` (zadanie 2).
- Produces:
  - `build-web/index.html`: jeden plik z wbudowanym JS i WASM;
  - funkcja `int main(void)` dla web, która w tym zadaniu pokazuje ekran zastępczy (zastąpi go zadanie 12).

**Wymagania:**
1. **Emsdk (po K1):**
   - `git clone https://github.com/emscripten-core/emsdk ~/emsdk`;
   - `~/emsdk/emsdk install 6.0.11`, `~/emsdk/emsdk activate 6.0.11`;
   - budowanie: `source ~/emsdk/emsdk_env.sh && emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web && cmake --build build-web -j8`.
2. **Flagi linkera:** `-sUSE_SDL=2 -sALLOW_MEMORY_GROWTH=1 -sINITIAL_MEMORY=67108864 -sFETCH=1 -lwebsocket.js -sSINGLE_FILE=1 --shell-file src/platform/web/shell.html`, wynik `index.html`. Jeden plik oznacza jedno żądanie do `/ui/`, bez osobnych plików JS i WASM.
3. **`main_web.c`:**
   - `lv_init`, `lv_sdl_window_create(800, 480)`, `lv_sdl_mouse_create()`;
   - tick z `emscripten_get_now`;
   - `emscripten_set_main_loop` z `lv_timer_handler`;
   - ekran zastępczy: tło `#f4efe8` i napis „Deskstation”.
4. **`ds_platform_web.c`:**
   - `ds_platform_token()` czyta parametr `token` z `location.search` (EM_JS, wynik skopiowany do bufora C), pusty przy braku;
   - `ds_platform_origin()` daje `location.host`;
   - czas z `emscripten_get_now` i `time()`;
   - `ds_platform_local_hhmm` z `localtime_r` (strefa przeglądarki).
5. **`shell.html`:**
   - tło `#f4efe8`, `<canvas id="canvas">` 800×480 wyśrodkowany, tytuł „Deskstation”;
   - bez domyślnego interfejsu Emscriptena;
   - bez zasobów zewnętrznych;
   - komunikat „Nie można uruchomić ekranu” przy błędzie ładowania.
6. **`tools/web-smoke.sh`:**
   - serwuje `build-web/` przez `python3 -m http.server` na wolnym porcie 127.0.0.1;
   - robi zrzut `google-chrome --headless=new --user-data-dir=<tymczasowy> --window-size=800,480 --virtual-time-budget=5000 --screenshot=build-web/smoke.png http://127.0.0.1:<port>/index.html?token=test`;
   - sprząta serwer i profil;
   - kod 0 przy powodzeniu.

**Testy akceptacyjne:**
- budowanie web daje dokładnie jeden plik `build-web/index.html` (do kilku MB);
- `tools/web-smoke.sh` kończy się kodem 0, a `build-web/smoke.png` pokazuje ekran zastępczy (implementer ogląda PNG);
- budowanie host i `ctest` dalej zielone.

- [ ] Testy akceptacyjne, uruchomione: najpierw czerwone (brak celu web)
- [ ] Implementacja do zielonych
- [ ] Commit `feat(web): budowanie Emscripten do jednego index.html i test dymny`

### Zadanie 4: Model i parser protokołu

**Repo:** display. **Wymaga:** zadań 1 i 2. **Files:** Create `src/model/ds_text.{h,c}`, `ds_time.{h,c}`, `ds_topics.{h,c}`, `ds_model.{h,c}`, `ds_proto.{h,c}`, `tests/support/ds_samples.{h,c}`, `tests/test_text.c`, `tests/test_time.c`, `tests/test_proto.c`, `tests/test_model.c`; Modify `CMakeLists.txt`.

**Interfaces:**
- Produces, `ds_text.h`:
  - `size_t ds_text_copy(char *dst, size_t cap, const char *src)`: kopia UTF-8 przycięta do `cap` bajtów razem z NUL, na granicy znaku, z `…` (3 bajty) na końcu, gdy przycięta; niepoprawne sekwencje UTF-8 zastąpione `?`; `NULL` daje pusty napis.
- Produces, `ds_time.h`: `bool ds_iso8601_to_epoch(const char *s, int64_t *out)` dla postaci `YYYY-MM-DDTHH:MM[:SS[.ffffff]](Z|±HH:MM)`.
- Produces, `ds_topics.h`:
  - `typedef enum { DS_T_SESSION, DS_T_CLOCK, DS_T_WEATHER, DS_T_JIRA, DS_T_BITBUCKET, DS_T_CALENDAR, DS_T_CHAT, DS_T_TASKS, DS_T_CLAUDE_SESSIONS, DS_T_CLAUDE_USAGE, DS_T_MESSENGERS, DS_T_MAIL, DS_T_MEDIA, DS_T_MIC, DS_T_MACROS, DS_T_HEALTH, DS_T__COUNT } ds_topic_t;`
  - `const char *ds_topic_name(ds_topic_t)`, `bool ds_topic_from_name(const char *, ds_topic_t *)`;
  - `typedef enum { DS_ST_NONE, DS_ST_OK, DS_ST_STALE, DS_ST_ERROR, DS_ST_DISABLED, DS_ST_REDACTED } ds_status_t;`
  - `typedef struct { ds_status_t status; char error[DS_STR_TEXT]; int32_t redacted_count; /* -1: brak */ } ds_topic_meta_t;`
  - struktury danych tematów: nazwy pól jak w JSON (§5.4 specu daemona), typy `char[DS_STR_*]`, `int32_t`, `int64_t` (czasy jako epoch), `bool`, listy jako tablica plus `uint8_t n_<lista>`.
- Produces, `ds_model.h`:
  - `typedef struct ds_model { ds_topic_meta_t meta[DS_T__COUNT]; /* pola danych per temat */ bool connected; } ds_model_t;`
  - `void ds_model_init(ds_model_t *)`;
  - `void ds_model_clear_content(ds_model_t *)`: zeruje dane i stany wszystkich tematów poza `clock`, `session` i `weather`;
  - `bool ds_model_active(const ds_model_t *)`: `session` ma status `ok` i `state == "active"`;
  - `int32_t ds_model_count(const ds_model_t *, ds_topic_t)`: licznik jak w bramce daemona (§6), także z `redacted_count`;
  - stałe `DS_MAX_ITEMS 20`, `DS_MAX_HOURS 12`, `DS_MAX_ACCOUNTS 8`, `DS_MAX_MACROS 16`.
- Produces, `ds_proto.h`:
  - `typedef enum { DS_MSG_IGNORED, DS_MSG_HELLO, DS_MSG_SNAPSHOT, DS_MSG_TOPIC, DS_MSG_EVENT, DS_MSG_ACTION_RESULT, DS_MSG_ERROR } ds_msg_kind_t;`
  - `typedef struct { ds_event_kind_t kind; char topic[32]; char id[DS_STR_ID]; char title[DS_STR_TEXT]; int32_t count; int32_t starts_in_s; char event_id[DS_STR_ID]; char reason[32]; char project[DS_STR_NAME]; char macro_id[72]; bool ok; } ds_event_t;`, rodzaje `DS_EV_NEW_ITEM, DS_EV_MEETING_SOON, DS_EV_CLAUDE_FINISHED, DS_EV_CLAUDE_NEEDS_INPUT, DS_EV_MACRO_FINISHED, DS_EV_MEET_AUTOJOIN_FAILED, DS_EV_SESSION_CHANGED, DS_EV_OTHER`;
  - `typedef struct { char id[40]; bool ok; char error_code[32]; char error_message[DS_STR_TEXT]; char *result_json; /* malloc; NULL przy błędzie */ } ds_action_result_t;`
  - `ds_msg_kind_t ds_proto_apply(ds_model_t *m, const char *json, size_t len, uint32_t *changed, ds_event_t *ev, ds_action_result_t *res)`: stosuje `hello`, `snapshot` i `topic` do modelu; `changed` to maska bitów `1u << ds_topic_t`; `event` i `action_result` wypełnia strukturę wyjściową.
- Rozmiary tekstów (bajty z NUL): `DS_STR_ID 320`, `DS_STR_NAME 96`, `DS_STR_TEXT 576`, `DS_STR_SHORT 48`, `DS_STR_ART_URL 2048`.

**Wymagania:**
1. Parser na cJSON. Ramka większa niż 256 KB jest ignorowana (`DS_MSG_IGNORED`). Wiadomość z `v` ≠ 1 albo bez `type` też.
2. `snapshot` zastępuje stan tematów obecnych w wiadomości, a tematy nieobecne zostawia. Status `redacted` z `data: {count: N}` daje `redacted_count = N`, dane tematu wyzerowane. Przy `data: null` `redacted_count = -1`.
3. Każdy temat z §5.4:
   - wszystkie pola z listy;
   - pola `url` pomijane, bo akcje używają `id`; wyjątek `media.art_url`;
   - złe typy i brak pola dają wartość zerową, a reszta tematu się wczytuje;
   - listy przycinane do stałych `DS_MAX_*`.
4. Teksty przez `ds_text_copy`, czasy przez `ds_iso8601_to_epoch` (błąd daje 0).
5. Po stanie `session` innym niż `active` (także po `snapshot`) `ds_proto_apply` woła `ds_model_clear_content`, czyli treść znika z pamięci, nie tylko z ekranu.
6. `action_result.result` zapisywany jako surowy JSON (`cJSON_PrintUnformatted`, `malloc`). Zwalnia go wołający.

**Testy akceptacyjne** (próbki z `DS_PROTOCOL_DIR/samples`, helper `ds_samples_load(name)`):
- `ds_text_copy`:

  | Wejście | `cap` | Wynik |
  |---|---|---|
  | `"abc"` | 10 | `abc` |
  | `"abcdef"` | 6 | `ab…` |
  | `"zażółć"` | 7 | `za…` (bez połowy `ż`; przy cap 9 wynik to `zaż…`) |
  | `"\xff\xfe"` | 10 | `??` |
  | `NULL` | 10 | `""` |
  | dowolny | 1 | `""` |
- `ds_iso8601_to_epoch`:
  - `2026-10-06T09:41:00+02:00` → 1791272460;
  - `2026-10-06T07:41:00Z` → to samo;
  - z ułamkiem sekund → to samo;
  - `2026-02-30T00:00:00Z`, `"abc"` i `""` → `false`.
- `snapshot_active.json`:
  - wszystkie 16 tematów `DS_ST_OK`;
  - konkretne wartości: `clock.time == "09:41"`, liczba maili 20, pierwszy nadawca z polskimi znakami, `claude_usage.session_5h.used_pct`, `media.title`;
  - `ds_model_active` daje `true`.
- `snapshot_locked.json`: `ds_model_active` daje `false`; `mail` ma `redacted_count` równe `unread_total`, `media` ma -1; dane treści wyzerowane (wszystkie napisy puste).
- `topic_mail_stale.json`, `topic_chat_error.json`, `topic_tasks_disabled.json`: właściwe statusy i `error`.
- Zdarzenia: każdy plik `event_*.json` daje właściwy `ds_event_kind_t` i pola, `new_item` z `count` i bez.
- `action_result_ok.json`: `result_json` z trzema przejściami; `action_result_error.json`: `ok == false`, `error_code == "locked"`.
- Odporność (Review Focus 1), każdy przypadek bez błędów ASan i z niezmienionym poprzednim stanem tematu, gdy wiadomość jest zła:
  - pusty bufor, `[]`, `{}`, `{"v":2,…}`, nieznany `type`;
  - `topic` z nieznaną nazwą;
  - pole tekstowe jako liczba, lista jako obiekt;
  - 10 000 elementów listy;
  - napis 1 MB w polu;
  - zagnieżdżenie 2000 poziomów;
  - ramka 300 KB.
- Po `snapshot_active.json` i potem `event_session_changed.json` z `locked` wraz z `topic` `session` `locked`: model wyczyszczony z treści.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd głęboki (Review Focus 1, 2)
- [ ] Commit `feat(model): stan tematów i parser protokołu daemona`

### Zadanie 5: Zasoby, motyw i wspólne widgety

**Repo:** display. **Wymaga:** zadania 2. **Files:** Create `assets-src/LICENSES.md`, `tools/gen-fonts.sh`, `tools/gen_weather_icons.py`, `src/assets/ds_fonts.h`, `src/assets/font_inter_{16,20,28,72}.c`, `src/assets/font_icons_{24,32}.c`, `src/assets/ds_icons.h`, `src/assets/weather/*.c`, `src/assets/ds_weather_icons.{h,c}`, `src/ui/ds_theme.{h,c}`, `src/ui/ds_widgets.{h,c}`, `tests/test_widgets.c`, `tests/snapshots/widgets_*.png`.

**Interfaces:**
- Produces, `ds_fonts.h`: `extern const lv_font_t ds_font_16, ds_font_20, ds_font_28, ds_font_72, ds_icons_24, ds_icons_32;`
- Produces, `ds_icons.h`: makra `DS_ICON_<NAZWA>` z napisem UTF-8 glifu z fontu ikon. Ikony:

  | Grupa | Ikony |
  |---|---|
  | komunikacja | `MAIL`, `CHAT`, `FORUM`, `SMS` |
  | kalendarz i czas | `EVENT`, `SCHEDULE`, `VIDEOCAM` |
  | odtwarzacz | `PLAY`, `PAUSE`, `NEXT`, `PREV`, `MUSIC` |
  | mikrofon | `MIC`, `MIC_OFF` |
  | blokada i połączenie | `LOCK`, `CLOUD_OFF` |
  | zadania | `TASK`, `CHECK`, `UNCHECKED`, `UNDO` |
  | akcje | `REFRESH`, `OPEN`, `BOLT`, `ROCKET`, `VOICE` |
  | praca | `TICKET`, `MERGE` |
  | Claude | `CLAUDE` (Material `smart_toy`) |
  | stany | `WARNING`, `ERROR`, `SYNC`, `MORE`, `CHEVRON`, `HISTORY`, `HOURGLASS`, `DONE` |
- Produces, `ds_weather_icons.h`: `const lv_image_dsc_t *ds_weather_icon(int wmo_code, bool is_day, bool large)`, który daje PNG 64 albo 128 px. Grupy kodów WMO:
  - 0;
  - 1–2;
  - 3;
  - 45, 48;
  - 51–57;
  - 61–67 i 80–82;
  - 71–77 i 85–86;
  - 95–99;
  - nieznany: ikona „not-available”.

  Warianty dnia i nocy dla 0 i 1–2.
- Produces, `ds_theme.h`:
  - kolory `DS_C_BG 0xf4efe8`, `DS_C_CARD 0xfffaf3`, `DS_C_TEXT 0x2b2622`, `DS_C_MUTED 0x8a8178`, `DS_C_ACCENT 0xe0662b`, `DS_C_DANGER 0xd93b3b`, `DS_C_OK 0x2f9e6e`;
  - kolory źródeł `DS_C_MAIL 0xe0662b`, `DS_C_CHAT 0x2f9e6e`, `DS_C_MESSENGER 0x4b6bdc`, `DS_C_WHATSAPP 0x3bb56b`, `DS_C_JIRA 0x2f6fde`, `DS_C_BITBUCKET 0x3657c9`, `DS_C_CALENDAR 0x8e5bd6`, `DS_C_TASKS 0x2b8fd6`, `DS_C_CLAUDE 0xc96442`, `DS_C_SPOTIFY 0x1db954`, `DS_C_MACROS 0xd64a7a`;
  - `void ds_theme_init(lv_display_t *)` (motyw domyślny LVGL w trybie jasnym z naszymi kolorami i `ds_font_20`);
  - style `ds_style_card` (tło karty, promień 16, cień 14 px o kryciu 12% w kolorze `0x50401e`, wypełnienie 14), `ds_style_title`, `ds_style_muted`.
- Produces, `ds_widgets.h`:
  - `lv_obj_t *ds_card_create(lv_obj_t *parent)`;
  - `lv_obj_t *ds_source_icon_create(lv_obj_t *parent, const char *icon, uint32_t color, int32_t size)`: zaokrąglony kwadrat z gradientem od koloru do koloru przyciemnionego o 15% i białym glifem;
  - `lv_obj_t *ds_badge_create(lv_obj_t *parent)` z `void ds_badge_set(lv_obj_t *, int32_t count)` (ukryty przy 0, `99+` powyżej 99);
  - `lv_obj_t *ds_action_button_create(lv_obj_t *parent, const char *icon, const char *text)` z `void ds_action_button_set_busy(lv_obj_t *, bool)` (kółko `lv_spinner` zamiast ikony, przycisk nieaktywny);
  - `lv_obj_t *ds_stale_mark_create(lv_obj_t *parent)` (ikonka `HISTORY` w kolorze `MUTED`);
  - `lv_obj_t *ds_unavailable_card_create(lv_obj_t *parent, const char *title, const char *message)`.

**Wymagania:**
1. **`tools/gen-fonts.sh`:**
   - pobiera Inter (TTF ze źródeł rsms/inter) i Material Symbols Rounded (`MaterialSymbolsRounded[FILL,GRAD,opsz,wght].ttf` z google/material-design-icons) do `assets-src/` (pliki fontów nie w repo, tylko licencje);
   - generuje `lv_font_conv` (`npx lv_font_conv@1.5.2`) do `src/assets/`;
   - Inter 16, 20 i 28: ASCII 0x20–0x7E plus ąćęłńóśźżĄĆĘŁŃÓŚŹŻ, `…`, `–`, `→`, `„`, `”`, `°`, `·`, `×`;
   - Inter 72: tylko `0–9`, `:` i spacja;
   - ikony 24 i 32: kody z `.codepoints` dla nazw z `ds_icons.h`;
   - `--bpp 4`, `--format lvgl`.

   Wygenerowane pliki `.c` są w repo, więc budowanie nie wymaga node ani sieci.
2. **`tools/gen_weather_icons.py`** (`uv run --no-project --with cairosvg`):
   - pobiera paczkę npm `@bybas/weather-icons@2.0.0` (Meteocons, MIT);
   - zamienia `production/fill/all/<nazwa>.svg` na PNG 64 i 128 px;
   - zapisuje jako tablice C z `lv_image_dsc_t` (`LV_COLOR_FORMAT_RAW_ALPHA`, dekodowane przez LodePNG z pamięci) w `src/assets/weather/`.
3. **`assets-src/LICENSES.md`:** licencje i źródła Inter, Material Symbols i Meteocons.
4. **Motyw:** tylko efekty LVGL 9 (kolory, gradient, cień, zaokrąglenia, przezroczystość, animacje).

**Testy akceptacyjne** (zrzuty, wzorce oglądane przez implementera i przez użytkownika w K2a):
- `widgets_showcase`: karta z ikonami 4 źródeł, odznaki 0, 7 i 120, przycisk zwykły i w trakcie, karta niedostępna, napis Inter 16, 20 i 28 z „Zażółć gęślą jaźń”, zegar 72 px „09:41”, ikony pogody 128 px dla kodów 0 (dzień i noc), 3, 61, 71 i 95;
- `ds_weather_icon`: kod 2 w nocy daje wariant nocny; kod 1000 daje „not-available”; `large` wybiera 128 px;
- `ds_badge_set` 0 ukrywa odznakę, 100 daje tekst `99+`;
- `ds_action_button_set_busy(true)` dodaje stan `LV_STATE_DISABLED`, a `false` go zdejmuje.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Commit `feat(ui): czcionki, ikony, ikony pogody, motyw i wspólne widgety`

### Zadanie 6: `/ui/` i `deskstation ui` w daemonie

**Repo:** daemon. **Files:** Create `src/deskstation/api/ui.py`, `src/deskstation/ui_launch.py`, `tests/api/test_ui_route.py`, `tests/test_ui_launch.py`; Modify `src/deskstation/config.py`, `config.example.yaml`, `src/deskstation/app.py`, `src/deskstation/cli.py`, `tests/test_cli.py`.

**Interfaces:**
- Consumes: `extra_routes` (`ApiServer`), `Launcher` (bez `login_shell`), `browser.chrome_command`, `read_api_token`, `paths.state_dir`, `ApiConfig.client_url`.
- Produces:
  - `class UiConfig(_Strict)`: `dir: Path | None = None` (po `expanduser()` bezwzględna);
  - `Config.ui: UiConfig`;
  - `def ui_routes(index: Path | None) -> list[web.RouteDef]`;
  - `UI_START_FILE = "ui-start.html"`;
  - `async def open_ui(config: Config, token: str, *, launcher: Launcher) -> Path`;
  - podpolecenie CLI `ui`.

**Wymagania:**
1. **`GET /ui/` i `GET /ui/index.html`:**
   - plik `ui.dir/index.html` z `Content-Type: text/html; charset=utf-8` i `Cache-Control: no-store`;
   - token jak na każdym endpoincie: przez middleware z M1, w adresie `?token=`;
   - inne ścieżki pod `/ui/` dają 404;
   - brak `ui.dir` albo pliku: 404 `{"ok": false, "error": {"code": "not_found", "message": "Brak klienta ekranu: ustaw ui.dir w config.yaml i zbuduj display"}}`.
2. **`deskstation ui`:**
   1. Czyta config i token.
   2. Sprawdza `ui.dir/index.html`. Brak: kod 1 i komunikat jak wyżej.
   3. Zapisuje atomowo `paths.state_dir()/ui-start.html` (tryb 0600) z `<script>location.replace("http://<api.client_url host>/ui/?token=<token>")</script>`.
   4. Uruchamia przez `Launcher` `[*browser.chrome_command, "--app=file://<ścieżka ui-start.html>", "--window-size=800,480"]`.
   5. Wypisuje `Otwieram ekran w Chrome`, kod 0.

   **Token nigdy nie trafia do argv** (lista procesów jest widoczna dla innych użytkowników maszyny).
3. **`config.example.yaml`:** sekcja `ui: {dir: ~/Desktop/deskstationv2/display/build-web}` z komentarzem.

**Testy akceptacyjne:**
- trasa (klient testowy aiohttp, plik w `tmp_path`):
  - z tokenem w adresie: 200 i treść pliku;
  - bez tokenu: 401;
  - `/ui/../config.yaml` i `/ui/x.js`: 404;
  - `ui.dir: None` albo brak pliku: 404 z komunikatem;
  - nagłówki jak w wymaganiu 1.
- `open_ui` z atrapą `Launcher.launch`:
  - argv dokładnie jak w wymaganiu 2.4, bez tokenu w żadnym elemencie;
  - plik `ui-start.html` w trybie 0600 zawiera adres z tokenem;
  - brak `index.html`: wyjątek z komunikatem, launcher niewywołany.
- CLI: `deskstation ui --help` działa, a `ui` jest na liście poleceń.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Pełny zestaw daemona
- [ ] Commit `feat(ui): trasa /ui/ i polecenie deskstation ui`

### Zadanie 7: Okładka `GET /api/v1/media/art`

**Repo:** daemon. **Files:** Create `src/deskstation/api/media_art.py`, `tests/api/test_media_art.py`; Modify `src/deskstation/app.py`.

**Interfaces:**
- Consumes: `ClientHub.active()`, `StateStore.get("media")`, `Daemon.new_http_client()`, `http_errors`.
- Produces:
  - `ART_MAX_BYTES = 2 * 1024 * 1024`;
  - `class MediaArt`: `__init__(self, http: httpx.AsyncClient, current_url: Callable[[], str | None])`, `async def get(self) -> tuple[bytes, str]` (rzuca `ArtError(status, code, message)`);
  - `def media_art_routes(art: MediaArt, active: Callable[[], bool]) -> list[web.RouteDef]`.

**Wymagania:**
1. **`GET /api/v1/media/art`:**
   - poza `active`: 423 `locked`, bez pobierania;
   - brak `art_url` w danych tematu `media`: 404 `not_found` `Brak okładki`;
   - w przeciwnym razie bajty z `Content-Type` z odpowiedzi i `Cache-Control: no-store`.
2. **Pobieranie:**
   - tylko adresy `http` i `https`;
   - strumieniowo; przerwanie po `ART_MAX_BYTES` daje 502 `failed` `Okładka: za duża`;
   - `Content-Type` spoza `image/jpeg` i `image/png` daje 502 `Okładka: nieobsługiwany typ`;
   - błędy HTTP i sieci przez `http_errors` dają 502 z komunikatem ze stałych (`Okładka: HTTP 404`).
3. **Pamięć podręczna:** ostatnia para (adres, bajty, typ) w pamięci. Ten sam adres nie jest pobierany ponownie; zmiana adresu zastępuje wpis.
4. **Wpięcie:** w `Daemon` przez `extra_routes`, z własnym klientem HTTP.

**Testy akceptacyjne** (`respx`):
- `active` i JPEG 10 KB: 200, bajty, `image/jpeg`; drugie żądanie bez nowego zapytania HTTP;
- zmiana `art_url`: nowe zapytanie;
- poza `active`: 423 i zero zapytań;
- brak `art_url`: 404;
- 3 MB: 502 `Okładka: za duża`;
- `text/html`: 502;
- 404 od serwera: 502 `Okładka: HTTP 404`, bez treści odpowiedzi w komunikacie;
- `art_url` `file:///etc/passwd` (temat podmieniony w teście): 404 bez zapytania.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Pełny zestaw daemona
- [ ] Commit `feat(media): okładka przez daemona dla ekranu`

### Zadanie 8: Połączenie, akcje i HTTP

**Repo:** display. **Wymaga:** zadań 3 i 4. **Files:** Create `src/app/ds_actions.{h,c}`, `src/app/ds_app.{h,c}`, `src/platform/ds_net.h`, `src/platform/web/ds_net_web.c`, `tests/support/ds_fake_net.{h,c}`, `tests/test_actions.c`, `tests/test_app.c`; Modify `CMakeLists.txt`.

**Interfaces:**
- Produces, `ds_net.h` (implementacja web i atrapa host):
  - `typedef struct { void (*on_open)(void *); void (*on_message)(void *, const char *, size_t); void (*on_close)(void *, int code); void *user; } ds_net_handlers_t;`
  - `bool ds_net_connect(const char *url, const ds_net_handlers_t *h)`;
  - `bool ds_net_send(const char *text, size_t len)`;
  - `void ds_net_close(void)`;
  - `typedef void (*ds_http_cb)(void *user, int status, const uint8_t *data, size_t len, const char *content_type)`;
  - `bool ds_http_get(const char *url, ds_http_cb cb, void *user)`.
- Produces, `ds_actions.h`:
  - `int ds_action_build(char *buf, size_t cap, const char *id, const char *name, const char *params_json)` (`params_json` `NULL` → `{}`);
  - `typedef void (*ds_action_cb)(void *user, const ds_action_result_t *res)`;
  - kolejka oczekujących (najwyżej 32) z `ds_pending_add(id, name, deadline_ms, cb, user)`, `ds_pending_resolve(res)`, `ds_pending_expire(now_ms)` i `ds_pending_fail_all(code, message)`.
- Produces, `ds_app.h`:
  - `void ds_app_init(void)`, `void ds_app_tick(void)` (wołane co klatkę);
  - `const ds_model_t *ds_app_model(void)`;
  - `bool ds_app_connected(void)`;
  - `uint32_t ds_app_action(const char *name, const char *params_json, ds_action_cb cb, void *user)` (0 przy braku połączenia: wtedy `cb` od razu z błędem `unavailable`);
  - `void ds_app_cancel(uint32_t action_id)` (wynik nie trafi do `cb`);
  - `void ds_app_set_listener(const ds_app_listener_t *)`, gdzie `ds_app_listener_t { void (*on_model)(uint32_t changed); void (*on_event)(const ds_event_t *); void (*on_connection)(bool connected); }`;
  - `bool ds_app_fetch_art(ds_http_cb cb, void *user)`.

**Wymagania:**
1. **Połączenie:**
   - adres `ws://<ds_platform_origin()>/api/v1/ws?token=<ds_platform_token()>`;
   - po zamknięciu (każdy kod, także 4001) albo nieudanym otwarciu: `ds_model_clear_content`, `connected = false`, `on_connection(false)`, `ds_pending_fail_all("unavailable", "Brak połączenia z daemonem")`;
   - ponowienie po 1, 2, 5, potem co 10 s od zamknięcia; sukces zeruje licznik.
2. **Wiadomości:** `ds_proto_apply`.
   - `changed` różne od 0 woła `on_model`;
   - `event` woła `on_event`;
   - `action_result` trafia do `ds_pending_resolve`;
   - `error` idzie do logu bez treści.
3. **Akcje:**
   - `id` `"a<numer>"` z licznikiem od 1;
   - limit `35000` ms, dla `macro.run` `600000` ms;
   - przekroczenie limitu woła `cb` z błędem `timeout` `Brak odpowiedzi daemona`;
   - po `ds_app_cancel` i po wywołaniu `cb` wpis znika; drugi wynik z tym samym `id` jest ignorowany;
   - poza `ds_model_active` akcja i tak idzie do daemona, który odpowie `locked`.
4. **Okładka:** `ds_app_fetch_art` woła `ds_http_get("http://<origin>/api/v1/media/art?token=<token>")`.
5. **Web** (`ds_net_web.c`): `emscripten_websocket_*` dla WebSocketu i `emscripten_fetch` dla HTTP. Wywołania zwrotne trafiają na wątek główny (bez wątków).

**Testy akceptacyjne** (atrapa `ds_fake_net` z kolejką wysłanych ramek, sterowanymi zdarzeniami i czasem z `ds_platform_host_set_ms`):
- `ds_action_build` daje dokładnie `{"v":1,"type":"action","id":"a7","name":"mail.open","params":{"id":"x"}}`; bufor za mały daje -1.
- Połączenie:
  - po starcie `ds_net_connect` z adresem z tokenem;
  - `hello` i `snapshot_active.json` dają `on_model` z maską 16 bitów.
- Zamknięcie z 4001:
  - model bez treści;
  - `on_connection(false)`;
  - oczekująca akcja dostaje `unavailable`;
  - ponowienia przy ms 1000, 3000, 8000, 18000 (od zamknięcia: 1, 2, 5, 10 s);
  - po udanym otwarciu następne zamknięcie znowu daje 1 s.
- Akcje:
  - `ds_app_action` wysyła ramkę i po `action_result_ok.json` z tym `id` woła `cb` z `result_json`;
  - po 35 001 ms bez wyniku `cb` z `timeout`;
  - `macro.run` nie wygasa po 35 s, wygasa po 600 s;
  - `ds_app_cancel` przed wynikiem: `cb` niewywołane;
  - wynik z nieznanym `id`: ignorowany;
  - bez połączenia `ds_app_action` zwraca 0 i woła `cb` z `unavailable`;
  - 33. jednoczesna akcja daje od razu `busy` `Za dużo akcji naraz`.
- Zdarzenie `event_new_item.json` trafia do `on_event` z polami.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd głęboki (Review Focus 2, 3)
- [ ] Commit `feat(app): połączenie z daemonem, akcje z limitami i okładka`

### Zadanie 9: Powłoka ekranu

**Repo:** display. **Wymaga:** zadań 4 i 5. **Files:** Create `src/ui/ds_ui.{h,c}`, `ds_bar.{h,c}`, `ds_carousel.{h,c}`, `ds_toast.{h,c}`, `ds_modal.{h,c}`, `ds_locked.{h,c}`, `tests/test_ui_shell.c`, `tests/snapshots/shell_*.png`; Modify `CMakeLists.txt`.

**Interfaces:**
- Consumes: `ds_model_t`, `ds_event_t` (zadanie 4), motyw i widgety (zadanie 5).
- Produces, `ds_ui.h`:
  - `void ds_ui_init(lv_display_t *disp, const ds_ui_deps_t *deps)`, gdzie `ds_ui_deps_t` zawiera wskaźniki na `ds_app_action`, `ds_app_cancel` i `ds_app_fetch_art` (testy podają atrapy);
  - `void ds_ui_model_changed(const ds_model_t *m, uint32_t changed)`;
  - `void ds_ui_event(const ds_event_t *ev)`;
  - `void ds_ui_connection(bool connected)`;
  - `void ds_ui_error(const char *message)`;
  - `typedef enum { DS_SCR_START, DS_SCR_COMM, DS_SCR_WORK, DS_SCR_CLAUDE, DS_SCR_MUSIC, DS_SCR_MACROS, DS_SCR__COUNT } ds_screen_t;`
  - rejestr ekranów `void ds_ui_register_screen(ds_screen_t, const ds_screen_ops_t *)`, gdzie `ds_screen_ops_t { void (*create)(lv_obj_t *tile); void (*update)(const ds_model_t *, uint32_t changed); uint32_t topics; /* maska */ }`.

    Ekrany z zadań 10 i 11 rejestrują się tutaj. Do tego czasu kafel ekranu pokazuje jego nazwę.
- Produces, `ds_modal.h`:
  - `lv_obj_t *ds_modal_open(const char *title)`: okno na środku z przyciskiem zamknięcia, zawartość przewijana; zwraca kontener na zawartość;
  - `void ds_modal_close(void)`.
- Produces, `ds_toast.h`:
  - `void ds_toast_event(const ds_event_t *)`;
  - `void ds_toast_error(const char *message)`;
  - `void ds_toast_undo(const char *text, void (*on_undo)(void *), void *user)`.

**Wymagania:**
1. **Pasek** (44 px, tło `DS_C_CARD`):
   - godzina i data z `clock`;
   - liczniki z odznakami: poczta `MAIL`, Chat `CHAT`, komunikatory `SMS`, Jira `TICKET`, PR-y `MERGE`, w kolorach źródeł, liczby z `ds_model_count`; dotknięcie przewija na ekran (Komunikacja albo Praca);
   - przycisk mikrofonu `MIC` albo `MIC_OFF` (`DS_C_DANGER` przy wyciszeniu), dotknięcie wywołuje `mic.toggle_mute` (przycisk w trakcie nieaktywny);
   - pogoda: ikona 64 px przeskalowana do 32 i temperatura;
   - kropka połączenia (zielona albo czerwona).
2. **Karuzela:**
   - `lv_tileview` z sześcioma kafelkami w poziomie, kropki pozycji na dole (aktywna szersza, `DS_C_ACCENT`);
   - automatyczne przejście co `15000` ms z animacją;
   - dotyk gdziekolwiek wstrzymuje przewijanie na `60000` ms od ostatniego dotyku;
   - przesunięcie palcem działa zawsze.
3. **Aktualizacja:** `ds_ui_model_changed` odświeża pasek i ekrany, których maska `topics` przecina się z `changed`; pozostałych nie przerysowuje.
4. **Blokada:** gdy `!ds_model_active(m)`:
   - warstwa na całym ekranie: tło `0x1a1714`, zegar 72 px w kolorze `0x8a8178` z `clock.time` i data 20 px;
   - pasek, karuzela, okna i powiadomienia ukryte (otwarte okno zamknięte, kolejka powiadomień wyczyszczona);
   - po powrocie do `active` warstwa znika.
5. **Brak połączenia** (`ds_ui_connection(false)`): ta sama warstwa z godziną z `ds_platform_local_hhmm`, ikona `CLOUD_OFF` i napis „Brak połączenia z daemonem”. Zastępuje warstwę blokady.
6. **Powiadomienia:**
   - kafelek wysuwa się z góry (animacja 200 ms) na `5000` ms;
   - kolorowa ikona źródła (mapowanie `topic` na ikonę i kolor), nagłówek ze źródła i tytuł;
   - `new_item` zbiorcze: „<Źródło>: <N> nowe”;
   - `meeting.soon`: „Spotkanie za <N> min”;
   - `claude.finished`: „Claude skończył” z projektem;
   - `claude.needs_input`: „Claude czeka na odpowiedź”;
   - `macro.finished`: „Makro <id>: gotowe” albo „… błąd”;
   - `meet.autojoin_failed`: „Nie udało się dołączyć do spotkania”;
   - `session.changed` pomijane;
   - kolejka najwyżej 10, przy przepełnieniu odrzucane najstarsze; kolejne pokazuje się po zniknięciu poprzedniego.
7. **Błąd akcji** (`ds_toast_error`): czerwony kafelek na 4 s z komunikatem z daemona. **Cofnij** (`ds_toast_undo`): kafelek z przyciskiem „Cofnij” na 5 s.
8. **Temat niedostępny** (dla ekranów, gotowe do użycia przez zadania 10 i 11):
   - `stale`: zwykłe dane i `ds_stale_mark_create` przy tytule;
   - `error` i `disabled`: `ds_unavailable_card_create` z komunikatem `error.message` albo „Wyłączone w configu”.

**Testy akceptacyjne** (zrzuty przy czasie `09:41`, dane z próbek):
- `shell_start_tile`: pasek z danymi `snapshot_active.json` i pierwszy kafel;
- `shell_locked`: po `snapshot_locked.json`;
- `shell_disconnected`;
- `shell_toast_new_item`: powiadomienie `new_item` 100 ms po zdarzeniu (animacja zakończona);
- `shell_toast_error`;
- `shell_modal`: okno z długim tekstem.

Testy zachowania:
- przy czasie 15 000 ms kafel 2, przy 30 000 ms kafel 3;
- dotyk przy 20 000 ms wstrzymuje przewijanie do 80 000 ms;
- 12 zdarzeń naraz daje 10 w kolejce;
- po `snapshot_locked.json` otwarte okno jest zamknięte i kolejka pusta;
- dotknięcie licznika poczty przewija na kafel 2;
- dotknięcie mikrofonu wywołuje atrapę akcji z `mic.toggle_mute`, a przycisk jest w trakcie do wyniku;
- zmiana tylko `mail` nie wywołuje `update` ekranu Muzyka (licznik wywołań w atrapie ekranu).

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] K2a: zrzuty `widgets_*` i `shell_*` pokazane użytkownikowi, poprawki według uwag
- [ ] Commit `feat(ui): pasek, karuzela, powiadomienia, blokada i okna`

### Zadanie 10: Ekrany Start, Komunikacja, Praca

**Repo:** display. **Wymaga:** zadań 8 i 9. **Files:** Create `src/ui/scr_start.{h,c}`, `scr_comm.{h,c}`, `scr_work.{h,c}`, `tests/test_screens_a.c`, `tests/snapshots/scr_{start,comm,work}*.png`; Modify `CMakeLists.txt`.

**Wymagania:**

| Ekran | Układ (800×392 pod paskiem, nad kropkami) | Dotyk |
|---|---|---|
| Start (`calendar`, `weather`, `clock`) | lewa karta: następne spotkanie (`next_id`): tytuł, godziny, odliczanie „za N min”, „trwa”, „za N h M min”; przycisk „Dołącz” z ikoną `VIDEOCAM` przy `meet_url`. Prawa karta: pogoda teraz (ikona 128 px, temperatura 28 px, opis, min i max), pod spodem 12 godzin w poziomej przewijanej liście (godzina, ikona 64 px przeskalowana do 40, temperatura). Na dole lista spotkań na dziś. Bez spotkań: „Brak spotkań dziś” | „Dołącz”: `meet.join {event_id}`; przycisk w trakcie; wynik `autojoin: false`: powiadomienie „Otwarto spotkanie” |
| Komunikacja (`mail`, `chat`, `messengers`) | siatka 2×2: Poczta (ikona `MAIL`, licznik `unread_total`, 4 najnowsze: nadawca i temat), Chat (ikona `CHAT`, 4 przestrzenie z nieprzeczytanymi: nazwa, `last.sender`: `last.text`), Messenger, WhatsApp (ikona `SMS` w kolorach źródeł, licznik, „otwarty” albo „zamknięty”). Dotknięcie kafla Poczta albo Chat otwiera okno z pełną listą | wiersz maila: `mail.open {id}`; przestrzeń: `chat.open {id}`; kafel komunikatora: `messengers.open {app}`; przytrzymanie kafla: `source.refresh {topic}` z powiadomieniem „Odświeżanie…” |
| Praca (`jira`, `bitbucket`, `tasks`) | trzy kolumny: Jira (ikona `TICKET`, grupy po `status` z licznikami, wiersz: klucz i `summary`), Bitbucket (`MERGE`, PR: `repo#nr`, tytuł, autor, `my_state`), Tasks (`TASK`, tytuł, termin) | ticket: okno z „Otwórz” (`jira.open {key}`) i przyciskiem „Zmień status” (`jira.transitions {key}`, potem lista przejść, wybór: `jira.transition {key, transition_id}`); PR: `bitbucket.open {id}`; zadanie: `tasks.complete {id}`, a po sukcesie `ds_toast_undo` „Odhaczono” z „Cofnij”: `tasks.uncomplete {id}`; przytrzymanie nagłówka kolumny: `source.refresh` |

Dla wszystkich ekranów:
- stany tematu jak w zadaniu 9, wymaganie 8;
- błąd każdej akcji: `ds_toast_error`;
- widget z oczekującą akcją, zniszczony przed wynikiem (odświeżenie listy), anuluje akcję przez `ds_app_cancel` w `LV_EVENT_DELETE`;
- teksty dłuższe niż wiersz: `LV_LABEL_LONG_MODE_DOTS`.

**Testy akceptacyjne:**
- zrzuty `scr_start`, `scr_comm`, `scr_work` z `snapshot_active.json`;
- `scr_start_no_meetings` (pusta lista);
- `scr_comm_mail_stale` (`topic_mail_stale.json`);
- `scr_work_tasks_disabled`;
- dotknięcie przycisku „Dołącz”: atrapa akcji z `meet.join` i `{"event_id": …}` z próbki, przycisk w trakcie, po wyniku aktywny;
- dotknięcie wiersza maila: `mail.open` z `id`;
- zadanie: `tasks.complete`, po wyniku `ok` kafelek „Cofnij”, a dotknięcie go daje `tasks.uncomplete` z tym samym `id`;
- ticket: `jira.transitions`, po `action_result_ok.json` lista trzech przejść, wybór drugiego daje `jira.transition` z jego `id`;
- odświeżenie listy w trakcie akcji anuluje ją (atrapa `cancel` wywołana, `cb` nie trafia do usuniętego widgetu: ASan czysty);
- przytrzymanie kafla Poczta: `source.refresh {"topic": "mail"}`.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] K2b (część): zrzuty pokazane użytkownikowi, poprawki według uwag
- [ ] Commit `feat(ui): ekrany Start, Komunikacja i Praca`

### Zadanie 11: Ekrany Claude, Muzyka, Makra

**Repo:** display. **Wymaga:** zadań 8 i 9. **Files:** Create `src/ui/scr_claude.{h,c}`, `scr_music.{h,c}`, `scr_macros.{h,c}`, `tests/test_screens_b.c`, `tests/snapshots/scr_{claude,music,macros}*.png`, `tests/fixtures/art_baseline.jpg`; Modify `CMakeLists.txt`.

**Wymagania:**

| Ekran | Układ | Dotyk |
|---|---|---|
| Claude (`claude_usage`, `claude_sessions`) | dwa `lv_arc` (180 px): „Limit 5 h” i „Tydzień”: procent w środku 28 px, pod spodem „reset <dzień> <HH:MM>”. Kolor łuku: `DS_C_OK` poniżej 70%, `DS_C_ACCENT` 70–90%, `DS_C_DANGER` od 90%. Karta „Koszt”: dziś i miesiąc (tokeny w mln z jednym miejscem po przecinku, USD z dwoma). Lista sesji: projekt, stan z ikoną i kolorem (`working` `SYNC`, `waiting_input` `HOURGLASS` w kolorze `ACCENT`, `idle` i `done` `DONE`), „od <HH:MM>”. Pola `null`: „—” | — |
| Muzyka (`media`, `mic`) | okładka 240×240 z zaokrągleniem 16. Brak okładki, błąd pobrania albo nieudane dekodowanie: kafel `DS_C_SPOTIFY` z ikoną `MUSIC`. Tytuł 28 px, wykonawca 20 px, album `MUTED`. Przyciski `PREV`, `PLAY`/`PAUSE` (większy, `DS_C_SPOTIFY`) i `NEXT`. Przełącznik mikrofonu (`lv_switch` z ikoną `MIC`, włączony = mikrofon działa). `available: false`: „Spotify nie gra” i nieaktywne przyciski | `media.previous`, `media.play_pause`, `media.next`; przełącznik: `mic.set_mute {muted}` z nowym stanem (wynik ustawia przełącznik, błąd go cofa); przy zmianie `art_url` `ds_app_fetch_art` i JPG albo PNG z pamięci przez `lv_image_dsc_t` (stara okładka zwolniona) |
| Makra (`macros`) | siatka przycisków (2 kolumny) z tematu `macros`: ikona (`startup` `ROCKET`, `standup` `VOICE`, `branch.*` `TICKET`/`MERGE`, inne `BOLT`), `label`, ostatnie uruchomienie („ok 09:12”, „błąd: <code>” na czerwono, „nie uruchamiano”), w trakcie (`running`) kółko | `macro.run {id}`; przycisk w trakcie do wyniku (limit 600 s); wynik standupu: okno „Standup” z `result.text` (przewijane, czcionka 16); wynik z `ok: false` w makrze z krokami: `ds_toast_error` z pierwszym błędem kroku |

**Testy akceptacyjne:**
- zrzuty `scr_claude`, `scr_music` (z okładką z `tests/fixtures/art_baseline.jpg` podaną przez atrapę `fetch_art`), `scr_music_unavailable`, `scr_music_no_art`, `scr_macros`, `scr_macros_standup_modal`;
- łuki dla 65%, 85% i 100% mają kolory zgodne z progami;
- zmiana `art_url` w `topic_media_ok` wywołuje atrapę `fetch_art` raz, a ta sama wartość ponownie nie wywołuje;
- atrapa zwraca 404 albo uszkodzony JPEG: kafel zastępczy, bez wywrotki;
- przyciski muzyki wywołują trzy akcje z pustymi parametrami;
- przełącznik mikrofonu wyłączony daje `mic.set_mute {"muted": true}`; błąd akcji przywraca poprzednią pozycję;
- `macro.run standup`, potem `action_result_standup.json`: okno z tekstem zawierającym pierwszą linię `Standup (od`;
- wynik makra z `ok: false` w `result`: powiadomienie z pierwszym błędem kroku.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] K2b (część): zrzuty pokazane użytkownikowi, poprawki według uwag
- [ ] Commit `feat(ui): ekrany Claude, Muzyka i Makra`

### Zadanie 12: Złożenie, dokumentacja, weryfikacja

**Repo:** display i daemon. **Wymaga:** wszystkich. **Files:** Modify `src/platform/web/main_web.c` (display), `README.md`, `CLAUDE.md` (display), `docs/setup.md`, `docs/verification.md` (daemon).

**Wymagania:**
1. **`main_web.c`:**
   - `ds_theme_init`, `ds_ui_init` z zależnościami z `ds_app`, rejestracja sześciu ekranów;
   - `ds_app_set_listener` przekierowuje do `ds_ui_*`;
   - `ds_app_tick` w pętli głównej przed `lv_timer_handler`;
   - brak tokenu w adresie: warstwa braku połączenia z napisem „Brak tokenu: otwórz przez deskstation ui”.
2. **`README.md` display:** wymagania (K1), budowanie host i web, testy, aktualizacja wzorców, `tools/web-smoke.sh`, uruchomienie przez `deskstation ui`.
3. **`docs/setup.md` daemona:** sekcja „Ekran (display)”:
   - zbudowanie display;
   - `ui.dir` w configu;
   - restart usługi;
   - `deskstation ui`;
   - rozwiązywanie problemów: 404 „Brak klienta ekranu”, pusta okładka, „Brak połączenia z daemonem”.
4. **`docs/verification.md` daemona:** sekcja „Ekran (web)” z tabelą z „Weryfikacji ręcznej” poniżej (kolumny pc30 i Latitude).
5. **Test dymny web** z prawdziwym daemonem na porcie testowym:
   - skrypt `tools/web-smoke.sh` z opcją `--daemon <url>` używa strony z `/ui/` zamiast `http.server`;
   - wykonuje go implementer na osobnym daemonie: `uv run deskstation run` z `DESKSTATION_CONFIG_DIR` i `DESKSTATION_STATE_DIR` w katalogu tymczasowym, config z `api.listen: 127.0.0.1:18765` i `ui.dir` na `build-web`, bez sekcji integracji; nie na usłudze użytkownika;
   - zrzut pokazuje ekran Start z danymi albo warstwę blokady.

**Testy akceptacyjne:**
- pełne zestawy obu repo zielone;
- budowanie web daje `index.html`;
- `tools/web-smoke.sh` przechodzi;
- przegląd dokumentacji: polecenia z README działają w czystym klonie (`git clone` do `tmp` i budowanie host).

- [ ] Testy akceptacyjne
- [ ] Commit display `feat(web): złożenie ekranu` i daemon `docs(display): ekran w setup i weryfikacji`
- [ ] Prośba do użytkownika o K3, potem weryfikacja ręczna

---

## Kroki użytkownika

### K1. Zgody na start (przed zadaniem 2)

Agent prosi o zgodę na:
1. Instalację bez `sudo` w katalogu domowym:
   - `uv tool install cmake ninja`;
   - klon `emsdk` do `~/emsdk` i `emsdk install 6.0.11` (ok. 1–2 GB pobierania);
   - przy zadaniu 5 jednorazowe `npx lv_font_conv@1.5.2` i paczki `@bybas/weather-icons`.
2. Utworzenie prywatnego repo `Dudeldel/deskstation-display` przez `gh repo create --private` i wypchnięcie gałęzi. Alternatywa: repo tylko lokalnie.

### K2. Przegląd wyglądu

- **K2a (po zadaniu 9):** agent wysyła zrzuty `widgets_showcase`, `shell_start_tile`, `shell_locked`, `shell_disconnected` i `shell_toast_new_item`, a użytkownik zgłasza uwagi.
- **K2b (po zadaniach 10 i 11):** to samo dla zrzutów ekranów.

Uwagi trafiają do zadania jako poprawki przed commitem.

### K3. Uruchomienie na pc30 (po zadaniu 12)

1. `cd ~/Desktop/deskstationv2/display && source ~/emsdk/emsdk_env.sh && cmake --build build-web -j8`.
2. Do `~/.config/deskstation/config.yaml`: `ui: {dir: ~/Desktop/deskstationv2/display/build-web}`. Agent może to dopisać na prośbę.
3. Usługa z gałęzi daemona `feat/ekran` (`uv run deskstation install-service` z jej worktree) i `systemctl --user restart deskstation`.
4. `uv run deskstation ui`.

## Weryfikacja ręczna

Przygotowanie: K3. Okno ekranu otwarte, w terminalu `uv run deskstation watch`.

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | `uv run deskstation ui` | okno Chrome bez pasków z ekranem 800×480, pasek z godziną i licznikami, ekran Start |
| 2 | Odczekaj 30 s, potem kliknij w ekran | po 15 s ekran Komunikacja, po 30 s Praca; po kliknięciu przewijanie stoi ok. 60 s |
| 3 | Porównaj liczniki paska i ekranów z `uv run deskstation state` | zgodne (poczta, Chat, komunikatory, Jira, PR-y) |
| 4 | Pogoda i spotkania na ekranie Start | zgodne z tematami `weather` i `calendar`; ikony pogody pasują do opisu |
| 5 | Kliknij mail, przestrzeń Chatu, kafel Messengera, ticket („Otwórz”), PR | każdy otwiera się w Chrome na komputerze |
| 6 | Ticket: „Zmień status”, wybierz przejście | status zmieniony w Jirze (sprawdź w przeglądarce), ekran po chwili zgodny |
| 7 | Odhacz zadanie, potem „Cofnij” | zadanie odhaczone i przywrócone w tasks.google.com |
| 8 | Spotify gra | ekran Muzyka: okładka, tytuł, wykonawca; przyciski sterują Spotify; mikrofon przełącza wyciszenie (pasek i ekran zgodne) |
| 9 | Makra: „Standup” | okno z tekstem standupu |
| 10 | Wyślij sobie maila na konto z configu | powiadomienie „Poczta” z tytułem w ≤ 1 min |
| 11 | Super+L | w ≤ 1 s przyciemniony zegar, żadnej treści; po odblokowaniu wraca karuzela |
| 12 | `systemctl --user stop deskstation`, po 10 s `start` | „Brak połączenia z daemonem” od razu; po starcie ekran wraca sam (≤ 10 s) |
| 13 | DevTools okna ekranu: zakładka Application → Local Storage | pusto |
| 14 | `ps -ef \| grep -c "token="` w czasie, gdy ekran działa | `1` (tylko sam `grep`) |

## Uwagi wobec specu

- **Jeden plik `index.html`** (`SINGLE_FILE`), a nie katalog plików statycznych (spec §3.2 p. 1). Jedno żądanie z tokenem w adresie wystarcza, więc nie trzeba ciasteczek ani obsługi wielu plików. `/ui/` serwuje wyłącznie `ui.dir/index.html`.
- **Token poza argv:** `deskstation ui` otwiera tymczasowy plik `ui-start.html` (0600) z przekierowaniem, a nie adres z tokenem. Lista procesów jest widoczna dla innych użytkowników maszyny.
- **Próbki protokołu** należą do daemona (`protocol/samples/`, walidowane jego modelami), a display czyta je przez `DS_PROTOCOL_DIR`. Zmiana protokołu bez aktualizacji próbek daje czerwony test w daemonie, a bez aktualizacji parsera czerwony test w display.
- **Głębia koloru 32 bity** w web i testach. ESP prawdopodobnie użyje RGB565 (16 bitów) i własnych wzorców zrzutów, co rozstrzygnie spec firmware.
- **Dekoder JPG** (TJPGD) obsługuje tylko JPEG baseline. Okładki Spotify (`i.scdn.co`) powinny być baseline, ale nie sprawdzono tego na żywo, bo podczas pisania planu Spotify nie grał. Przypadek progresywnego JPEG daje kafel zastępczy (zadanie 11), a sprawdza go krok 8 weryfikacji.
- **Messenger i WhatsApp** nie mają znaków w Material Symbols, więc dostają ogólną ikonę `SMS` w kolorach marek.
- **Test dymny przez Chrome headless** to osobny proces z tymczasowym profilem i nie dotyka przeglądarki użytkownika.

## Pokrycie specu

| Spec | Zadanie |
|---|---|
| §2 decyzje 1–2 (makieta ESP, LVGL w C przez Emscripten) | 2, 3 |
| §2 decyzje 3–6 (karuzela, przewijanie, pasek, kolejność ekranów) | 9, 10, 11 |
| §2 decyzja 7 (przyciemniony zegar) | 4, 9 |
| §2 decyzja 8 (powiadomienia) | 9 |
| §2 decyzja 9 (wszystkie akcje) | 8, 9, 10, 11 |
| §2 decyzja 10 (pc30, 127.0.0.1) | 6, 12 |
| §2 decyzja 11, §4.6 (styl B) | 5 |
| §3.1 warstwy | 2, 3, 4, 5, 8, 9 |
| §3.2 `/ui/`, `deskstation ui`, okładka | 6, 7 |
| §4.1–§4.5 | 9, 10, 11 |
| §4.7 zasoby | 5, 11 |
| §5 budowanie | 2, 3, 12 |
| §6 prywatność | 4, 6, 7, 8, 9, weryfikacja 11–14 |
| §7 testy | 1, 2, 4–11, weryfikacja |
