# Deskstation: macro board, plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ekran Makra z trzema ulubionymi makrami i kaflem „Wszystkie”, który otwiera pełnoekranowy popup z siatką ikon wszystkich makr; ikony, kolory i ulubione pochodzą z configu przez temat `macros`.

**Architecture:**
- **Daemon:** nowy moduł `deskstation.macros.look` ze stałymi wyglądu (53 ikony, 9 kolorów, wygląd makr wbudowanych). Makro niesie `icon` i `color`; silnik makr publikuje je w temacie `macros` razem z listą `favorites`. Config dostaje `macros[].icon`, `macros[].color` i sekcję `macro_board`. Lista ikon i kolorów trafia do `protocol/macro_icons.json`, wspólnego z repo display.
- **Display:** font ikon z 32 nowymi glifami, moduł `ds_macro_look` (nazwa → glif i kolor z bezpiecznym zapasem), model z nowymi polami, ekran Makra (ulubione + „Wszystkie”) i pełnoekranowy wariant okna `ds_modal` na popup.

**Tech Stack:** jak dotąd. Daemon: Python 3.12, pydantic, pytest. Display: C11, LVGL 9.6, Unity, Emscripten (web), ESP-IDF v6.1 (firmware); font ikon przez `tools/gen-fonts.sh` (`npx lv_font_conv@1.5.2`, Material Symbols Rounded z przypiętego commita).

**Spec:** `docs/superpowers/specs/2026-10-06-macro-board-design.md` (decyzje 1–7 z 2026-10-06). Do tego spec daemona §5 i §10 oraz `protocol/schema.json`. Stan prac i ustalenia: `CLAUDE.md` obu repo.

## Global Constraints

- **Repozytoria i gałęzie (maszyna `jdud-Latitude-5420`):**
  - daemon: `~/Pulpit/deskstation-daemon`, gałąź etapu `feat/macro-board` od `main` w worktree `.worktrees/macro-board`. Główny checkout zostaje na `main`, bo działa z niego usługa użytkownika;
  - display: `~/Pulpit/deskstation-display`, gałąź etapu `feat/macro-board` od `main` w worktree `.worktrees/macro-board`. Główny checkout zostaje na `main`, bo jego `build-web` to `ui.dir` działającej usługi;
  - zadania równoległe w worktree `.worktrees/<zadanie>` swojego repo, scalane do gałęzi etapu po przeglądzie;
  - testy display konfigurowane z `-DDS_PROTOCOL_DIR=/home/jdud/Pulpit/deskstation-daemon/.worktrees/macro-board/protocol` (próbki i `macro_icons.json` z zadania D1).
- **Po każdym zadaniu zielone:**
  - **daemon:** `uv run pytest -q`, `uv run mypy src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, `cd extensions && node --test`; `protocol/schema.json` aktualny (`tests/test_schema.py`, regeneracja: `uv run deskstation schema > protocol/schema.json`);
  - **display:** `cmake --build build-host -j8 && ctest --test-dir build-host --output-on-failure`; `source ~/emsdk/emsdk_env.sh && cmake --build build-web -j8` i `tools/web-smoke.sh`; firmware `. ~/esp/esp-idf/export.sh && cmake --build firmware/build -j8` (nigdy gołe `idf.py build`).
- **Kompilacja display:** `-std=c11 -Wall -Wextra -Werror -Wshadow` dla naszych źródeł, testy host z ASan i UBSan, firmware bez ostrzeżeń z naszych źródeł.
- **Styl:** prefiks `ds_`, para `.h`/`.c`, komentarze po polsku, identyfikatory po angielsku; Python jak w repo daemona.
- **Commity:** po polsku (`feat(…): …`), `git add` z jawnymi ścieżkami, na końcu wiadomości linia `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`.
- **TDD bez kodu w planie:** testy akceptacyjne najpierw jako czerwone (z właściwego powodu), potem kod. Wiążące są dosłowne wartości w tym planie: nazwy, sygnatury, stałe, komunikaty, nazwy zrzutów, kolejność i treść próbek.
- **Zgodność wersji:** ekran nie może się wywrócić ani pokazać śmieci przy temacie bez nowych pól (starszy daemon) ani przy nieznanej nazwie ikony albo koloru (nowszy daemon); daemon nie zakłada nic o wersji ekranu.
- **Komunikaty błędów w daemonie** tylko ze stałych i wartości z configu (nazwa ikony, id makra), jak w M2–M7.
- **Czego agenci nie robią:** nie czytają `~/.config/deskstation/`; nie zmieniają configu użytkownika; nie wykonują `sudo`; nie wgrywają firmware i nie otwierają `/dev/ttyACM*`; nie restartują usługi `deskstation`; nie przełączają głównych checkoutów.
- **Budowanie:** najwyżej `-j8`.
- **Przeglądy:** po każdym zadaniu implementer, potem jeden łączony przegląd zgodności i jakości; przegląd głęboki dla E2 (cykl życia popupu i oczekujących akcji).

## Review Focus

1. **Wersje daemona i firmware się rozjeżdżają:** temat bez `icon`, `color` i `favorites` (starszy daemon) daje ulubione z pierwszych trzech makr i błyskawicę w kolorze makr; nieznana nazwa ikony lub koloru daje to samo co `null`. Test: E1 (parser i `ds_macro_look`), E2 (ekran z tematem bez nowych pól).
2. **Temat zmienia się przy otwartym popupie:** makro dochodzi, znika albo zaczyna działać. Kafle są związane z id, nie z indeksem; dotknięcie kafla makra, którego już nie ma, nic nie wysyła; wskaźnik „w trakcie” nadąża za tematem. Test: E2.
3. **Blokada i rozłączenie przy otwartym popupie oraz wynik akcji po zamknięciu popupu:** popup znika, żadna akcja nie wychodzi po odblokowaniu, wynik makra uruchomionego z popupu trafia do ekranu (wiersz stanu ulubionego, dymek przy błędzie, okno „Podsumowania wczoraj”). Test: E2.
4. **Dużo makr i długie nazwy:** 24 makra (25. przycięte przez model), nazwa 64 znaki łamana na 2 linie z wielokropkiem, przewijanie popupu w pionie, nic się nie nachodzi. Test: E2 (zrzut `scr_macros_board_full` i test przycięcia), E1 (limit modelu).
5. **Ulubione na krawędziach:** jawna pusta lista (`favorites: []`) daje sam kafel „Wszystkie”; ulubione makro wbudowane, którego w tej chwili nie ma, jest pomijane; powtórzenia i nieznane id to błąd configu. Test: D1 (silnik), D2 (config, `doctor`).

---

## File Structure

**daemon** (`~/Pulpit/deskstation-daemon`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `src/deskstation/macros/look.py` (nowy) | D1 | `MACRO_ICONS`, `MACRO_COLORS`, `FAVORITES_MAX`, `BUILTIN_LOOKS` |
| `src/deskstation/macros/model.py` | D1 | `MacroInfo.icon`, `MacroInfo.color`, `MacrosData.favorites`, `Macro.icon`, `Macro.color` |
| `src/deskstation/macros/engine.py` | D1 | `favorites` w konstruktorze, `MacroEngine.favorites()`, publikacja nowych pól |
| `src/deskstation/macros/steps.py`, `src/deskstation/macros/standup.py` | D1 | wygląd `StepsMacro`, makr `branch.*` i `StandupMacro` |
| `protocol/macro_icons.json` (nowy), `protocol/schema.json`, `protocol/samples/topic_macros_ok.json`, `protocol/samples/snapshot_active.json` | D1 | kontrakt dla repo display |
| `src/deskstation/config.py` | D2 | `MacroConfig.icon`, `MacroConfig.color`, `MacroBoardConfig`, `Config.macro_board` |
| `src/deskstation/app.py` | D2 | wygląd i ulubione z configu do silnika |
| `src/deskstation/doctor_desktop.py` | D2 | pozycja „ulubione makra” |
| `config.example.yaml`, `docs/setup.md`, `docs/verification.md` | D2 | przykład, opis, lista weryfikacji |

**display** (`~/Pulpit/deskstation-display`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `tools/gen-fonts.sh`, `src/assets/ds_icons.h`, `src/assets/font_icons_24.c`, `src/assets/font_icons_32.c` | E1 | 32 nowe glify |
| `src/ui/ds_theme.h` | E1 | `DS_C_YELLOW`, `DS_C_CYAN` |
| `src/ui/ds_macro_look.{h,c}` (nowe), `cmake/ds_sources.cmake` | E1 | nazwa ikony i koloru → glif i kolor |
| `src/model/ds_topics.h`, `src/model/ds_proto.c` | E1 | `DS_MAX_MACROS` 24, `icon`, `color`, `favorites` |
| `tests/test_macro_look.c` (nowy), `tests/test_proto.c`, `tests/test_proto_fuzz.c`, `CMakeLists.txt` | E1 | testy wyglądu i parsera |
| `src/ui/ds_modal.{h,c}` | E2 | pełnoekranowy wariant okna |
| `src/ui/ds_fmt.{h,c}` | E2 | `ds_fmt_plural` |
| `src/ui/scr_macros.{h,c}` | E2 | ulubione, kafel „Wszystkie”, popup |
| `tests/test_screens_b.c`, `tests/snapshots/scr_macros*.png` | E2 | dotyk, zrzuty |

## Kolejność i równoległość

```
Fala 1:  D1 kontrakt wyglądu i silnik (daemon)
Fala 2:  D2 config, wpięcie, doctor, dokumentacja (po D1) ║ E1 ikony, wygląd i model (po D1)
Fala 3:  E2 ekran Makra i popup (po E1)
Potem:   K1 akceptacja zrzutów ──► W: wgranie i weryfikacja z użytkownikiem na Latitude ──► scalenie obu repo
```

- E1 czyta próbki i `macro_icons.json` z worktree etapu daemona (po scaleniu D1), więc startuje po D1.
- D2 i E1 nie mają wspólnych plików (różne repo).
- E2 jest jedynym zadaniem, które dotyka `scr_macros.c` i `ds_modal.c`.

---

## Zadania daemona

### Zadanie D1: Kontrakt wyglądu makr i silnik

**Repo:** daemon. **Wymaga:** —. **Files:**
- Create: `src/deskstation/macros/look.py`, `protocol/macro_icons.json`, `tests/macros/test_look.py`
- Modify: `src/deskstation/macros/model.py`, `src/deskstation/macros/engine.py`, `src/deskstation/macros/steps.py`, `src/deskstation/macros/standup.py`, `protocol/schema.json`, `protocol/samples/topic_macros_ok.json`, `protocol/samples/snapshot_active.json`
- Test: `tests/macros/test_look.py`, `tests/macros/test_engine.py`, `tests/macros/test_steps_basic.py`, `tests/macros/test_standup.py`, `tests/test_protocol_samples.py`, `tests/test_app_macros.py`, `tests/actions/test_macro_actions.py` (atrapy makr i oczekiwane dane tematu)

**Interfaces:**
- Consumes: `TAB_GROUP_COLORS` z `deskstation.hubs.watch`.
- Produces (`deskstation.macros.look`):
  - `MACRO_ICONS: tuple[str, ...]` — dokładnie 53 nazwy w tej kolejności: `mail`, `chat`, `forum`, `sms`, `event`, `schedule`, `videocam`, `music_note`, `mic`, `lock`, `task_alt`, `refresh`, `open_in_new`, `bolt`, `rocket_launch`, `record_voice_over`, `confirmation_number`, `merge`, `smart_toy`, `sync`, `history`, `apps`, `language`, `link`, `home`, `work`, `code`, `terminal`, `folder`, `description`, `bug_report`, `build`, `settings`, `search`, `cloud`, `database`, `dns`, `shopping_cart`, `payments`, `receipt_long`, `account_balance`, `school`, `star`, `favorite`, `bookmark`, `calendar_month`, `call`, `groups`, `person`, `photo_camera`, `monitoring`, `dashboard`, `map`;
  - `MACRO_COLORS: tuple[str, ...] = TAB_GROUP_COLORS` (`grey`, `blue`, `red`, `yellow`, `green`, `pink`, `purple`, `cyan`, `orange`);
  - `FAVORITES_MAX = 3`;
  - `BUILTIN_LOOKS: dict[str, tuple[str, str]] = {"standup": ("record_voice_over", "purple"), "branch.open_ticket": ("confirmation_number", "blue")}`.
- Produces (`deskstation.macros.model`):
  - `MacroInfo` z polami w kolejności `id: str`, `label: str`, `icon: str | None`, `color: str | None`, `running: bool`, `last_run: LastRun | None` (wszystkie wymagane w JSON);
  - `MacrosData` z polami `macros: list[MacroInfo]`, `favorites: list[str]` (oba wymagane);
  - protokół `Macro` z atrybutami `id: str`, `label: str`, `icon: str | None`, `color: str | None` i `async def run(self) -> MacroOutcome`.
- Produces (silnik i makra):
  - `MacroEngine.__init__(self, *, publish, events, clock, initial, favorites: Sequence[str] | None = None)`;
  - `MacroEngine.favorites(self) -> list[str]`;
  - `StepsMacro.__init__(self, macro_id, label, steps, executors, *, active, icon: str | None = None, color: str | None = None)`, atrybuty `icon`, `color`;
  - makra z `branch_macros(...)` z wyglądem z `BUILTIN_LOOKS[<id>]`;
  - `StandupMacro.icon == "record_voice_over"`, `StandupMacro.color == "purple"` (z `BUILTIN_LOOKS["standup"]`).

**Wymagania:**
1. `MacroEngine.favorites()`:
   - przy `favorites=None`: pierwsze `FAVORITES_MAX` id w kolejności dodania;
   - przy liście: id z listy, w jej kolejności, tylko te, które są w silniku (pozostałe pomijane bez błędu i bez logu z treścią); pusta lista daje pustą listę.
2. Każda publikacja tematu (`start`, zmiana `running`, koniec makra) niesie `icon` i `color` każdego makra oraz `favorites()`.
3. `protocol/macro_icons.json` ma dokładnie `{"icons": [...], "colors": [...]}` z `MACRO_ICONS` i `MACRO_COLORS` w tej kolejności (JSON z wcięciem 2 spacji, UTF-8, znak nowej linii na końcu).
4. `protocol/samples/topic_macros_ok.json`: temat `macros` ze statusem `ok` i dokładnie tymi makrami w tej kolejności (pola `id`, `label`, `icon`, `color`, `running`, `last_run`):
   1. `startup`, „Startup”, `rocket_launch`, `orange`, `false`, `{at: "2026-10-06T07:59:10+02:00", ok: true, error: null}`;
   2. `lock`, „Zablokuj”, `lock`, `null`, `false`, `null`;
   3. `standup`, „Podsumowanie wczoraj”, `record_voice_over`, `purple`, `false`, `{at: "2026-10-06T09:05:00+02:00", ok: false, error: {code: "failed", message: "Jira: błąd HTTP 503"}}`;
   4. `focus`, „Skupienie”, `null`, `null`, `true`, `null`;
   5. `jira`, „Jira”, `confirmation_number`, `blue`, `false`, `null`;
   6. `docs`, „Dokumentacja projektu i notatki zespołu”, `description`, `green`, `false`, `null`;
   7. `branch.open_ticket`, „Ticket z gałęzi”, `confirmation_number`, `blue`, `false`, `null`;

   oraz `favorites: ["startup", "lock", "standup"]`. Temat `macros` w `snapshot_active.json` ma te same dane. `updated_at` jak dotąd w próbkach.
5. `protocol/schema.json` zregenerowany.

**Testy akceptacyjne:**
- `test_look.py`: `len(MACRO_ICONS) == 53`, bez powtórzeń, pierwsza `mail`, ostatnia `map`; `MACRO_COLORS == TAB_GROUP_COLORS`; ikony i kolory z `BUILTIN_LOOKS` należą do list; `protocol/macro_icons.json` po wczytaniu równa się `{"icons": list(MACRO_ICONS), "colors": list(MACRO_COLORS)}`.
- Silnik: bez `favorites` pierwsze trzy z pięciu atrap; z `["c", "a"]` daje `["c", "a"]`; z `["x", "a"]` daje `["a"]`; z `[]` daje `[]`; opublikowane dane mają `favorites` i `icon`/`color` każdej atrapy (atrapa z `icon="lock"`, `color=None`).
- `StepsMacro` przekazuje `icon` i `color`; makro `branch.open_ticket` z `branch_macros` ma `("confirmation_number", "blue")`; `StandupMacro` ma `("record_voice_over", "purple")`.
- `tests/test_protocol_samples.py` przechodzi z nowymi próbkami (walidacja przez `TOPIC_MODELS`).
- Istniejące testy tematu `macros` (`test_app_macros.py`, `test_macro_actions.py`, `test_engine.py`) zaktualizowane o nowe pola i przechodzą.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, schemat i próbki zaktualizowane
- [ ] Przegląd
- [ ] Commit `feat(macros): wygląd makr i ulubione w temacie macros`

### Zadanie D2: Config, wpięcie, doctor i dokumentacja

**Repo:** daemon. **Wymaga:** D1. **Files:**
- Modify: `src/deskstation/config.py`, `src/deskstation/app.py`, `src/deskstation/doctor_desktop.py`, `config.example.yaml`, `docs/setup.md`, `docs/verification.md`
- Test: `tests/test_config_m7.py` (walidacja i sekcja `config.example.yaml`), `tests/test_app_macros.py`, `tests/test_doctor_desktop.py`

**Interfaces:**
- Consumes: `MACRO_ICONS`, `MACRO_COLORS`, `FAVORITES_MAX` (D1); `MacroEngine(..., favorites=...)`, `StepsMacro(..., icon=..., color=...)` (D1); `BUILTIN_MACRO_IDS` (config).
- Produces:
  - `MacroConfig.icon: str | None = None`, `MacroConfig.color: str | None = None`;
  - `class MacroBoardConfig(_Strict)` z `favorites: list[str]` (domyślnie pusta lista, najwyżej `FAVORITES_MAX`);
  - `Config.macro_board: MacroBoardConfig | None = None`;
  - `def check_favorites(config: Config) -> Check` w `deskstation.doctor_desktop` (bez wejścia-wyjścia, więc synchroniczna), wołana w `desktop_checks` po pozycjach makr.

**Wymagania:**
1. Walidacja configu, komunikaty dosłownie:
   - `icon` spoza `MACRO_ICONS`: `nieznana ikona {wartość}; dozwolone: {MACRO_ICONS po przecinku i spacji}`;
   - `color` spoza `MACRO_COLORS`: `nieznany kolor {wartość}; dozwolone: {MACRO_COLORS po przecinku i spacji}`;
   - więcej niż 3 ulubione: komunikat walidacji długości pydantic dla `macro_board.favorites`;
   - powtórzone id: `macro_board.favorites: id {id} powtarza się`;
   - id, które nie jest id makra z `macros` ani `BUILTIN_MACRO_IDS`: `macro_board.favorites: nieznane makro {id}`.
2. `app.py`: `StepsMacro` z `icon` i `color` z configu; `MacroEngine(..., favorites=config.macro_board.favorites if config.macro_board is not None else None)`.
3. `doctor`, pozycja `ulubione makra` (zawsze ✔):
   - dostępne makra liczone jak w daemonie: id z `macros` w kolejności configu, potem `standup` przy sekcji `standup`, potem `branch.open_ticket` przy sekcji `jira`;
   - szczegół: id ulubionych, które daemon opublikuje, po przecinku i spacji (bez `macro_board`: pierwsze trzy dostępne); przy pustym wyniku `brak (tylko „Wszystkie”)`;
   - pominięte id dopisuje jako `; pominięte: {id} (brak sekcji standup)` albo `; pominięte: {id} (brak sekcji jira)`.
4. `config.example.yaml`:
   - sekcja `macro_board: {favorites: [startup, lock, standup]}` przed `macros`, z komentarzem o limicie 3 i domyślnych pierwszych trzech;
   - `startup` z `icon: rocket_launch` i `color: orange`; `lock` z `icon: lock`;
   - nowe makro po `lock`: `id: jira`, `label: Jira`, `icon: confirmation_number`, `color: blue`, jeden krok `browser.tabs` z kartą `https://wfirma.atlassian.net/jira/your-work`.
5. `docs/setup.md`, sekcja „Pulpit (M7)” → „Makra”: podsekcja „Macro board” z opisem `icon`, `color` (paleta), `macro_board.favorites` (limit, kolejność, domyślne pierwsze trzy, jawna pusta lista = sam kafel „Wszystkie”, pomijanie makr wbudowanych bez sekcji), pełną listą 53 ikon z odnośnikiem do fonts.google.com/icons, przykładem makra-linku; w „Rozwiązywaniu problemów” wpis o błędzie `nieznana ikona`.
6. `docs/verification.md`: nowa sekcja „Macro board” z tabelą 9 kroków ze specu (kolumny jak w sekcji „Ekran USB (ESP)”: `#`, `Krok`, `Oczekiwane`, `Wynik (jdud-Latitude-5420)`, `Wynik (pc30)`), wyniki puste.

**Testy akceptacyjne:**
- Config: każdy z komunikatów z wymagania 1 (ikona, kolor, 4 ulubione, powtórzenie, nieznane id); poprawny config z `favorites: [standup, startup]` i makrem `startup` przechodzi; `favorites: []` przechodzi; config bez `macro_board` ma `macro_board is None`.
- `config.example.yaml` ładuje się bez błędów (istniejący test przykładu).
- Daemon (`make_daemon`): makro z `icon="code"`, `color="cyan"` ma te wartości w temacie; `macro_board.favorites=["standup", "demo"]` bez sekcji `standup` daje w temacie `["demo"]`; bez `macro_board` temat ma pierwsze trzy id.
- `doctor`: szczegół przy ulubionych z configu; pominięty `standup` bez sekcji `standup`; pominięty `branch.open_ticket` bez sekcji `jira`; pusta lista daje `brak (tylko „Wszystkie”)`; bez `macro_board` pierwsze trzy.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, dokumentacja i przykład zaktualizowane
- [ ] Przegląd
- [ ] Commit `feat(macros): ikony, kolory i ulubione w configu`

---

## Zadania display

### Zadanie E1: Ikony, wygląd makr i model

**Repo:** display. **Wymaga:** D1 (próbki i `macro_icons.json` w worktree etapu daemona). **Files:**
- Create: `src/ui/ds_macro_look.h`, `src/ui/ds_macro_look.c`, `tests/test_macro_look.c`
- Modify: `tools/gen-fonts.sh`, `src/assets/ds_icons.h`, `src/assets/font_icons_24.c`, `src/assets/font_icons_32.c`, `src/ui/ds_theme.h`, `src/model/ds_topics.h`, `src/model/ds_proto.c`, `cmake/ds_sources.cmake`, `CMakeLists.txt`
- Test: `tests/test_macro_look.c`, `tests/test_proto.c`, `tests/test_proto_fuzz.c`

**Interfaces:**
- Consumes: `${DS_PROTOCOL_DIR}/macro_icons.json`, `${DS_PROTOCOL_DIR}/samples/topic_macros_ok.json`, `snapshot_active.json` (D1).
- Produces:
  - `ds_icons.h`: nowe makra `DS_ICON_APPS`, `DS_ICON_LANGUAGE`, `DS_ICON_LINK`, `DS_ICON_HOME`, `DS_ICON_WORK`, `DS_ICON_CODE`, `DS_ICON_TERMINAL`, `DS_ICON_FOLDER`, `DS_ICON_DESCRIPTION`, `DS_ICON_BUG`, `DS_ICON_BUILD`, `DS_ICON_SETTINGS`, `DS_ICON_SEARCH`, `DS_ICON_CLOUD`, `DS_ICON_DATABASE`, `DS_ICON_DNS`, `DS_ICON_CART`, `DS_ICON_PAYMENTS`, `DS_ICON_RECEIPT`, `DS_ICON_BANK`, `DS_ICON_SCHOOL`, `DS_ICON_STAR`, `DS_ICON_FAVORITE`, `DS_ICON_BOOKMARK`, `DS_ICON_CALENDAR_MONTH`, `DS_ICON_CALL`, `DS_ICON_GROUPS`, `DS_ICON_PERSON`, `DS_ICON_CAMERA`, `DS_ICON_MONITORING`, `DS_ICON_DASHBOARD`, `DS_ICON_MAP` dla znaków Material Symbols: `apps`, `language`, `link`, `home`, `work`, `code`, `terminal`, `folder`, `description`, `bug_report`, `build`, `settings`, `search`, `cloud`, `database`, `dns`, `shopping_cart`, `payments`, `receipt_long`, `account_balance`, `school`, `star`, `favorite`, `bookmark`, `calendar_month`, `call`, `groups`, `person`, `photo_camera`, `monitoring`, `dashboard`, `map`;
  - `ds_theme.h`: `DS_C_YELLOW 0xd4a017`, `DS_C_CYAN 0x1aa3b8`;
  - `ds_topics.h`: `DS_MAX_MACROS 24`, `DS_MAX_FAVORITES 3`, `DS_STR_MACRO_LOOK 32`; `ds_macro_t` z `char icon[DS_STR_MACRO_LOOK]` i `char color[DS_STR_MACRO_LOOK]`; `ds_macros_t` z `char favorites[DS_MAX_FAVORITES][DS_STR_MACRO_ID]`, `uint8_t n_favorites`, `bool favorites_present`;
  - `ds_macro_look.h`:
    - `const char *ds_macro_icon_glyph(const char *name);` — glif dla nazwy z `macro_icons.json`, `NULL` dla `NULL`, pustej i nieznanej nazwy;
    - `bool ds_macro_color_hex(const char *name, uint32_t *out);` — `true` i kolor dla nazwy z palety, inaczej `false` bez zapisu;
    - `void ds_macro_look(const ds_macro_t *mac, const char **glyph, uint32_t *color);` — z zapasem `DS_ICON_BOLT` i `DS_C_MACROS`.

**Wymagania:**
1. `tools/gen-fonts.sh`: 32 nowe wpisy w `ICONS` (nazwy z „Interfaces”), uruchomienie skryptu regeneruje `ds_icons.h`, `font_icons_24.c`, `font_icons_32.c`. Po uruchomieniu `git status` pokazuje zmiany wyłącznie w tych trzech plikach i w skrypcie; zmiana innych wygenerowanych plików (fonty Inter) to sygnał do zatrzymania i zgłoszenia.
2. `ds_macro_icon_glyph` obsługuje dokładnie 53 nazwy z `macro_icons.json` (21 istniejących glifów i 32 nowe).
3. Kolory palety: `grey` 0x6d645c, `blue` 0x2f6fde, `red` 0xd93b3b, `yellow` 0xd4a017, `green` 0x2f9e6e, `pink` 0xd64a7a, `purple` 0x8e5bd6, `cyan` 0x1aa3b8, `orange` 0xe0662b.
4. Parser tematu `macros`:
   - `icon` i `color`: tekst (przycięty do rozmiaru pola), `null` albo brak daje pusty tekst;
   - `favorites`: `favorites_present` jest `true`, gdy pole jest tablicą; kopiowane najwyżej 3 elementy tekstowe (inne typy pomijane);
   - najwyżej `DS_MAX_MACROS` makr, nadmiar przycięty.
5. Ekran Makra jeszcze się nie zmienia (E2); obecny `macro_look` po id w `scr_macros.c` zostaje do E2.

**Testy akceptacyjne:**
- `test_macro_look.c`:
  - każda nazwa z `icons` w `${DS_PROTOCOL_DIR}/macro_icons.json` ma glif różny od `NULL` i różny od glifu `bolt` (poza samą nazwą `bolt`);
  - każdy kolor z `colors` daje `true` i wartość z wymagania 3;
  - `NULL`, `""`, `"nieznana"` dają `NULL`/`false`;
  - `ds_macro_look` dla makra z pustymi polami i dla `icon="nieznana"`, `color="magenta"` daje `DS_ICON_BOLT` i `DS_C_MACROS`; dla `icon="lock"`, `color="blue"` daje `DS_ICON_LOCK` i 0x2f6fde.
- `test_proto.c`: próbki z D1 — 7 makr, `icon`, `color` jak w próbce, `favorites == {"startup","lock","standup"}`, `favorites_present`; JSON bez `favorites` daje `favorites_present == false` i `n_favorites == 0`; `favorites: []` daje `favorites_present == true` i `n_favorites == 0`; `favorites` z 5 elementami i liczbą w środku daje 3 pierwsze teksty; 30 makr daje `n_macros == 24`.
- `test_proto_fuzz.c` przechodzi z nowym rozmiarem modelu.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Font zregenerowany, implementacja do zielonych, web i firmware się budują
- [ ] Przegląd
- [ ] Commit `feat(model): ikony i kolory makr, ulubione`

### Zadanie E2: Ekran Makra i popup „Wszystkie”

**Repo:** display. **Wymaga:** E1. **Files:**
- Modify: `src/ui/ds_modal.h`, `src/ui/ds_modal.c`, `src/ui/ds_fmt.h`, `src/ui/ds_fmt.c`, `src/ui/scr_macros.h`, `src/ui/scr_macros.c`, `tests/test_screens_b.c`, `tests/test_ui_shell.c` (testy okna), `tests/snapshots/scr_macros.png`, `tests/snapshots/scr_macros_standup_modal.png`
- Create: `tests/snapshots/scr_macros_board.png`, `tests/snapshots/scr_macros_board_full.png`

**Interfaces:**
- Consumes: `ds_macro_look`, `DS_ICON_APPS`, `DS_MAX_MACROS`, pola `favorites`, `n_favorites`, `favorites_present`, `icon`, `color` (E1); `ds_modal_*`, `ds_ui_action`, `ds_ui_cancel`, `ds_ui_model`, `ds_source_icon_create` (istniejące).
- Produces:
  - `lv_obj_t *ds_modal_open_full(const char *title);` — jak `ds_modal_open`, ale okno 800×480 w (0, 0), bez zaokrągleń, zakrywa też pasek górny; te same zasady zamykania i `ds_modal_set_on_close`;
  - `const char *ds_fmt_plural(uint32_t n, const char *one, const char *few, const char *many);` — polska odmiana: `one` dla 1; `few` dla n%10 w 2–4 i n%100 poza 12–14; `many` w pozostałych przypadkach (także 0);
  - `lv_obj_t *ds_scr_macros_button(const char *id);` — przycisk kafla ulubionego (NULL, gdy makro nie jest ulubione albo go nie ma);
  - `lv_obj_t *ds_scr_macros_all_button(void);` — kafel „Wszystkie” (NULL, gdy brak makr);
  - `lv_obj_t *ds_scr_macros_board_tile(const char *id);` — kafel makra w otwartym popupie (NULL, gdy popup zamknięty albo brak makra).

**Wymagania:**
1. **Ulubione:** przy `favorites_present` id z `favorites` obecne w `macros` (w kolejności listy), inaczej pierwsze `min(3, n)` makra. Kafel ulubionego w obecnej formie (ikona, nazwa, wiersz stanu, gniazdo „uruchom”), ikona i kolor z `ds_macro_look` zamiast `macro_look` po id (funkcję po id usunąć).
2. **Kafel „Wszystkie”:** po ulubionych, tylko gdy `n_macros ≥ 1`; ikona `DS_ICON_APPS` w kolorze `DS_C_MUTED`, tytuł „Wszystkie”, drugi wiersz „{n} {ds_fmt_plural(n, "makro", "makra", "makr")}” w `DS_C_MUTED`, w gnieździe po prawej `DS_ICON_CHEVRON` zamiast „uruchom”. Siatka 2 kolumny jak dziś (algorytm wysokości wierszy bez zmian, liczony dla ulubionych + 1). Bez makr zostaje dotychczasowy napis „Brak makr w configu”.
3. **Popup:** dotknięcie „Wszystkie” otwiera `ds_modal_open_full("Makra")`. Zawartość: siatka 6 kolumn, odstępy 12 px, kafel o szerokości `(800 − 2·16 − 5·12) / 6` = 118 px i wysokości 120 px; na kaflu `ds_source_icon_create` 64 px w kolorze makra, pod nim nazwa (`ds_font_16`, wyśrodkowana, szerokość kafla, najwyżej 2 linie, dalej wielokropek; pusta nazwa → id). Kolejność jak w temacie, najwyżej `DS_MAX_MACROS` kafli. Przewijanie w pionie, gdy kafli jest więcej niż mieści się na ekranie.
4. **Dotknięcie kafla w popupie:** gdy makro nie działa (`running`) i nie ma oczekującej akcji: wysyła `macro.run` z `{"id": <id>}` tą samą ścieżką co przycisk ulubionego (wspólna tablica oczekujących po id) i od razu zamyka popup. Kafel makra w trakcie: zamiast ikony kółko ładowania w kolorze makra, stan `LV_STATE_DISABLED`, dotknięcie nic nie robi.
5. **Zmiana tematu przy otwartym popupie:** kafle odzwierciedlają nowy temat (lista, nazwy, wygląd, „w trakcie”); kafle wiążą się z makrem po id. Popup nie zamyka się sam z tego powodu. Dotknięcie kafla, którego makra już nie ma w temacie, nic nie wysyła.
6. **Zamknięcie:** „Zamknij”, blokada, rozłączenie i kolejne `ds_modal_open*`. Callback zamknięcia zeruje wskaźniki popupu; usunięcie ekranu Makra przy otwartym popupie zamyka popup. Oczekujące akcje anulowane tylko przy usunięciu ekranu (jak dziś), nie przy zamknięciu popupu.
7. **Wynik makra uruchomionego z popupu:** jak dziś: wiersz stanu ulubionego, dymek przy błędzie (`ds_ui_error`), okno z tekstem przy wyniku z polem `text`. Tytuł tego okna to nazwa makra z tematu (dla `standup` „Podsumowanie wczoraj”), przy braku nazwy id.

**Testy akceptacyjne:**
- `ds_fmt_plural`: 0 → many, 1 → one, 2–4 → few, 5–21 → many, 22–24 → few, 112–114 → many, 122 → few.
- `ds_modal_open_full` (`tests/test_ui_shell.c`): okno 800×480 w (0, 0) nad paskiem górnym; zamykają je „Zamknij”, blokada, rozłączenie i `ds_modal_open`; callback zamknięcia wołany dokładnie raz; poza `active` zwraca NULL; po nim zwykłe `ds_modal_open` ma znów okno 660×400.
- Próbka D1: ulubione `startup`, `lock`, `standup` (`ds_scr_macros_button` dla nich nie-NULL, dla `focus`, `jira`, `docs`, `branch.open_ticket` NULL); „Wszystkie” z tekstem „7 makr”.
- Temat bez `favorites` (próbka po usunięciu pola): ulubione to `startup`, `lock`, `standup` (pierwsze trzy); `favorites: []`: brak ulubionych, sam kafel „Wszystkie”; `favorites: ["x", "jira"]`: jeden ulubiony `jira`.
- Dotknięcie „Wszystkie” otwiera popup z 7 kaflami (`ds_scr_macros_board_tile` dla każdego id nie-NULL); kafel `focus` ma `LV_STATE_DISABLED`; dotknięcie `jira` wysyła jedną akcję `macro.run` z `{"id":"jira"}` (atrapa sieci) i zamyka popup (`ds_modal_is_open() == false`).
- Dotknięcie kafla `focus` (w trakcie) nic nie wysyła; po temacie z `focus.running = false` kafel jest aktywny bez ponownego otwierania popupu.
- Przy otwartym popupie temat bez `docs`: `ds_scr_macros_board_tile("docs") == NULL`, popup otwarty; wcześniej pobrany wskaźnik nie jest używany (test przez ponowne pobranie).
- Blokada (temat `session` `locked`) i rozłączenie zamykają popup; po odblokowaniu żadna akcja nie wychodzi.
- Wynik `macro.run` dla `standup` z polem `text` po zamknięciu popupu otwiera okno z tytułem „Podsumowanie wczoraj”; błąd akcji daje dymek.
- 30 makr w temacie: popup ma 24 kafle; makro z nazwą 64 znaków ma etykietę w 2 liniach z wielokropkiem (wysokość etykiety najwyżej 2 linie `ds_font_16`).
- Zrzuty:
  - `scr_macros` — próbka D1 (3 ulubione + „Wszystkie”, „7 makr”);
  - `scr_macros_standup_modal` — okno z tytułem „Podsumowanie wczoraj”;
  - `scr_macros_board` — popup z próbką D1 (7 kafli, `focus` z kółkiem ładowania, `docs` w 2 liniach);
  - `scr_macros_board_full` — popup z 24 makrami (ikony po kolei z `macro_icons.json`, kolory po kolei z palety, jedna nazwa 64 znaki, jedno w trakcie), przewinięty na górę.
  Każdy nowy i zmieniony PNG obejrzany przed commitem (nic się nie nachodzi, nic nie wychodzi poza ekran, nazwy czytelne).

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, zrzuty obejrzane, web (`tools/web-smoke.sh`) i firmware się budują
- [ ] Przegląd głęboki
- [ ] Commit `feat(ui): macro board na ekranie Makra`

---

## Kroki użytkownika

### K1. Akceptacja zrzutów (przed wgraniem)

Sesja pokazuje `scr_macros.png`, `scr_macros_board.png` i `scr_macros_board_full.png` z gałęzi etapu display. Poprawki wyglądu wracają do E2 przed W.

### K2. Makra-linki (dowolnie)

Użytkownik podaje makra-linki do swojego configu (nazwa, adres, ikona z listy, kolor). Sesja W wpisuje je do `config.yaml` Latitude na prośbę użytkownika; na pc30 użytkownik przenosi je sam albo prosi o to sesję na pc30.

### W. Wgranie i weryfikacja z użytkownikiem (Latitude)

1. Scalone zadania na gałęziach etapu; główne checkouty obu repo przełączone na `feat/macro-board` (jak w E6), `uv sync`, `uv run deskstation install-service`, przebudowa `build-web` w głównym checkoucie display.
2. Config Latitude: `macro_board: {favorites: [startup, lock, standup]}`, `icon`/`color` dla `startup` (`rocket_launch`, `orange`) i `lock` (`lock`), makra-linki z K2; kopia configu przed zmianą; restart usługi.
3. Firmware: `cmake --build firmware/build -j8`, zatrzymanie usługi, `idf.py -C firmware -B firmware/build -p /dev/ttyACM0 flash`, start usługi.
4. Weryfikacja ręczna (tabela niżej) przez ekran, wyniki w `docs/verification.md`, sekcja „Macro board”, kolumna `jdud-Latitude-5420`.
5. Scalenie obu repo do `main` po decyzji użytkownika, `stable` = `main`, wypchnięcie; główne checkouty z powrotem na `main`.

## Weryfikacja ręczna

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | Zrzuty z K1 | zaakceptowane przez użytkownika |
| 2 | `uv run deskstation doctor` | ✔ „ulubione makra: startup, lock, standup” |
| 3 | Ekran Makra | Startup, Zablokuj, Podsumowanie wczoraj i „Wszystkie” z liczbą makr |
| 4 | „Wszystkie” | popup na cały ekran, wszystkie makra z ikonami i kolorami z configu |
| 5 | Makro-link z popupu | popup się zamyka, Chrome przełącza na kartę albo ją otwiera |
| 6 | Startup uruchomiony, potem „Wszystkie” | kafel Startup z kółkiem ładowania, nie reaguje na dotyk |
| 7 | Super+L przy otwartym popupie | popup znika, przyciemniony zegar; po odblokowaniu ekran Makra bez popupu |
| 8 | Wersja web (`uv run deskstation ui`) | to samo co płytka |
| 9 | Nieznana ikona w configu (na kopii configu) | usługa nie startuje, komunikat podaje dozwolone nazwy; po przywróceniu configu działa |

## Uwagi wobec specu

1. **Warunki istnienia makr wbudowanych:** `standup` powstaje przy sekcji `standup`, `branch.open_ticket` przy sekcji `jira` (spec poprawiony w commicie 5f53091).
2. **Jawna pusta lista ulubionych** (`macro_board: {favorites: []}`) daje sam kafel „Wszystkie”; pierwsze trzy makra tylko bez sekcji `macro_board` (spec mówi wyłącznie o braku sekcji).
3. **Limit 24 makr dotyczy ekranu:** daemon publikuje wszystkie makra, ekran pokazuje pierwsze 24 (w ulubionych i w popupie).
4. **Tytuł okna z tekstem „Podsumowania wczoraj”** to nazwa makra z tematu zamiast stałego „Standup” (skutek zmiany nazwy z etapu „od ręki”).
5. **Wartości kolorów palety** ustalone w planie (spec: „spójne z motywem”); dwie nowe stałe motywu `DS_C_YELLOW` i `DS_C_CYAN`.
6. **Popup przy zmianie tematu:** kafle po id, odświeżane na bieżąco (spec milczy).
7. **Kafel „Wszystkie” bez makr** nie powstaje; zostaje napis „Brak makr w configu”.
8. **Lista ikon w `protocol/macro_icons.json`** (spec: „osobny plik w `protocol/`”) razem z paletą kolorów.

## Pokrycie specu

| Sekcja specu | Zadania |
|---|---|
| Decyzje 1–7 | D1, D2, E1, E2, W |
| Config | D2 |
| Daemon (wygląd wbudowanych, pomijanie ulubionych, `doctor`, przykład, dokumentacja) | D1, D2 |
| Protokół (temat, lista ikon, schemat, próbki, zgodność) | D1, E1 |
| Ekran: ekran Makra | E2 |
| Ekran: popup „Wszystkie” | E2 |
| Ekran: model | E1 |
| Ikony | D1, E1 |
| Testy | D1, D2, E1, E2 |
| Weryfikacja ręczna | K1, W |
