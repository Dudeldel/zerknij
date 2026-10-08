# Deskstation: statystyki komputera, plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Siódmy ekran karuzeli „Komputer” z wykresami obciążenia CPU, zużycia RAM, temperatury CPU i ruchu sieciowego z ostatnich 2 minut, zajętością dysku i dwiema listami top 3 procesów (CPU i RAM); dane z nowego tematu `system` daemona, odświeżanego co 2 s.

**Architecture:**
- **Daemon:** moduł `deskstation.integrations.sysstats` czyta `/proc` i `/sys` czystymi funkcjami (CPU, pamięć, czujnik temperatury, liczniki sieci, dysk, procesy). Korzenie drzew są do podmiany w testach. Źródło `SystemSource` co 2 s czyta próbkę w wątku, liczy różnice względem poprzedniej i trzyma historię 60 punktów w pamięci. Temat jest ulotny: nie trafia do SQLite, nie wraca po restarcie, a `health` nie przebudowuje się po każdej jego zmianie. Przy blokadzie temat jest ukryty (`redacted`, `data: null`).
- **Display:**
  - 8 nowych glifów i kolory serii;
  - model i parser tematu `system`, formaty bajtów i przepustowości;
  - ekran „Komputer”: cztery karty z wykresami liniowymi `lv_chart` wypełnionymi gradientem oraz karta dysku i procesów, aktualizowane w miejscu co 2 s.

**Tech Stack:** jak dotąd, bez nowych zależności (bez `psutil`). Daemon: Python 3.12, pydantic, pytest. Display: C11, LVGL 9.6 (`lv_chart`, zdarzenia zadań rysowania), Unity, Emscripten (web), ESP-IDF v6.1 (firmware); font ikon przez `tools/gen-fonts.sh` (`npx lv_font_conv@1.5.2`, Material Symbols Rounded z przypiętego commita).

**Spec:** brak osobnego specu. Decyzje użytkownika i projekt są w tym planie (sekcje „Decyzje użytkownika” i „Ustalenia projektowe”). Kontekst:
- spec daemona `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md`: §5.4 tematy, §6 bramka prywatności, §7 źródła;
- spec ekranu `docs/superpowers/specs/2026-10-06-display-web-design.md`: decyzja 6, tabela ekranów.

Zadanie D2 dopisuje do obu specu temat `system` i ekran „Komputer”. Stan prac i ustalenia: `CLAUDE.md` obu repo.

## Decyzje użytkownika (2026-10-07)

1. **Metryki:** obciążenie CPU, zużycie RAM (ze swapem), temperatura CPU, sieć (pobieranie i wysyłanie), zajętość dysku, top procesy.
2. **Miejsce:** nowy ekran „Komputer”, siódmy w karuzeli (po Makrach). Zmiana użytkownika przy weryfikacji (2026-10-07): między Claude a Muzyką.
3. **Historia:** próbka co 2 s, ostatnie 2 minuty (60 punktów).
4. **Wykresy:** linia z wypełnieniem gradientem.
5. **Procesy:** dwie listy: top 3 według CPU (%) i top 3 według RAM (GB).

## Ustalenia projektowe (do akceptacji razem z planem)

1. **Źródło danych:** bezpośrednio `/proc` i `/sys`.
   - Czujnik temperatury: tylko pakiet CPU, w kolejności:
     1. `coretemp` „Package id 0”;
     2. `k10temp` „Tdie”, a bez niego „Tctl”;
     3. `zenpower` „Tdie”, a bez niego „Tctl”;
     4. strefa `x86_pkg_temp` z `/sys/class/thermal`.
   - Wejść `dell_smm` (i innych układów hwmon) daemon nie czyta nigdy. Na Latitude odczyt `dell_smm` idzie przez SMM i potrafi na chwilę zatrzymać system.
2. **Definicje liczb:**
   - CPU: udział czasu zajętego wszystkich rdzeni między próbkami. Z `/proc/stat` zajęty to `user + nice + system + irq + softirq + steal`, a całość to zajęty plus `idle + iowait`. `guest` jest już wliczony w `user`.
   - RAM: zajęte = `MemTotal − MemAvailable` (jak „used” w `free` z procps 4); swap = `SwapTotal − SwapFree`.
   - Sieć: suma interfejsów fizycznych (te z `device` w `/sys/class/net/<if>/`). Bez `lo`, mostków, `veth`, VPN i sieci minikube.
   - Dysk: system plików `/`, procent jak w `df` (zajęte wobec zajętego plus dostępnego dla użytkownika, zaokrąglone w górę).
   - Procesy: grupowane po nazwie (`comm`). CPU to udział w całej maszynie (wszystkie rdzenie, 0–100%). RAM to pamięć prywatna (`resident − shared` ze `statm`).
3. **Jednostki na ekranie:** potęgi 1024 z etykietami `B`, `kB`, `MB`, `GB`, `TB` i przecinkiem dziesiętnym. Liczby wychodzą jak w `df -h` i `free -h`, np. „32,0 GB” dla 32 GiB.
4. **Temat ulotny:**
   - `system` nie trafia do SQLite i nie wraca po restarcie, więc wykresy zaczynają od pustych.
   - `health` nie przebudowuje się po samej zmianie danych tematu ulotnego. Bez tego `health` co 2 s zapisywałby się do SQLite i szedł w całości do klientów, także przy blokadzie.
5. **Prywatność:**
   - Przy blokadzie `system` zachowuje się jak `mic`: `status: redacted`, `data: null`, bez licznika, bo nazwy procesów mówią, co jest uruchomione.
   - Historia biegnie dalej, więc po odblokowaniu wykresy są pełne.
6. **Skala sieci:** stopnie 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000 MiB/s, najmniejszy nie mniejszy niż maksimum z historii i bieżących wartości. W karcie podpis „skala …”.
7. **Bez configu:** temat jest zawsze włączony, bez sekcji w `config.yaml`. `doctor` pokazuje czujnik, interfejsy i dysk.

## Global Constraints

- **Repozytoria i gałęzie (maszyna `jdud-Latitude-5420`):**
  - daemon: `~/Pulpit/deskstation-daemon`, gałąź etapu `feat/staty-komputera` od `main` w worktree `.worktrees/staty-komputera`. Główny checkout zostaje na `main`, bo działa z niego usługa użytkownika;
  - display: `~/Pulpit/deskstation-display`, gałąź etapu `feat/staty-komputera` od `main` w worktree `.worktrees/staty-komputera`. Główny checkout zostaje na `main`, bo jego `build-web` to `ui.dir` działającej usługi;
  - testy display konfigurowane z `-DDS_PROTOCOL_DIR=/home/jdud/Pulpit/deskstation-daemon/.worktrees/staty-komputera/protocol` (próbki z zadania D2);
  - świeży worktree display konfigurowany jak w `CLAUDE.md` display: `build-host` i `build-web` (`emcmake`) z `-DDS_PROTOCOL_DIR` jak wyżej, firmware raz `idf.py -C firmware -B firmware/build set-target esp32s3`.
- **Po każdym zadaniu zielone:**
  - **daemon:** `uv run pytest -q`, `uv run mypy src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, `cd extensions && node --test`. `protocol/schema.json` musi być aktualny (`tests/test_schema.py`, regeneracja: `uv run deskstation schema > protocol/schema.json`);
  - **display:**
    - host: `cmake --build build-host -j8 && ctest --test-dir build-host --output-on-failure`;
    - web: `source ~/emsdk/emsdk_env.sh && cmake --build build-web -j8`, potem `tools/web-smoke.sh`;
    - firmware: `. ~/esp/esp-idf/export.sh && cmake --build firmware/build -j8` (nigdy gołe `idf.py build`).
- **Kompilacja display:**
  - `-std=c11 -Wall -Wextra -Werror -Wshadow` dla naszych źródeł;
  - testy host z ASan i UBSan;
  - firmware bez ostrzeżeń z naszych źródeł.
- **Styl:** prefiks `ds_`, para `.h`/`.c`, komentarze po polsku, identyfikatory po angielsku; Python jak w repo daemona.
- **Commity:** po polsku (`feat(…): …`), `git add` z jawnymi ścieżkami, na końcu wiadomości linia `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`.
- **TDD bez kodu w planie:** testy akceptacyjne najpierw jako czerwone (z właściwego powodu), potem kod. Wiążące są dosłowne wartości w tym planie: nazwy, sygnatury, stałe, komunikaty, nazwy zrzutów, kolejność i treść próbek.
- **Zgodność wersji:**
  - Starszy ekran z nowym daemonem: nieznany temat i nieznane źródło w `health` są pomijane (sprawdzone w `ds_proto.c`), bez zmian w kodzie.
  - Nowy ekran ze starszym daemonem: bez tematu `system` pokazuje „Brak danych o komputerze”.
  - Pola spoza kontraktu, `null` i dziwne wartości nie wywracają parsera ani formatów.
- **Komunikaty błędów w daemonie** tylko ze stałych. Nazwy procesów nigdy nie trafiają do logów. W temacie `system` nie ma ścieżek do plików użytkownika, adresów ani treści.
- **Wydajność:** jeden odczyt to ok. 20 ms CPU na Latitude (ok. 660 procesów) i musi iść w wątku (`asyncio.to_thread`), nie w pętli zdarzeń. Na ESP aktualizacja co 2 s nie tworzy ani nie usuwa obiektów LVGL.
- **Testy daemona nie czytają prawdziwego `/proc` ani `/sys`:**
  - autouse `sysstats_guard` (D1) podstawia minimalne drzewo;
  - test, który potrzebuje innego drzewa, buduje je przez `tests/helpers/fake_sysstats.py`.
- **Czego agenci nie robią:**
  - nie czytają `~/.config/deskstation/`; nie zmieniają configu użytkownika; nie wykonują `sudo`;
  - nie wgrywają firmware i nie otwierają `/dev/ttyACM*`; nie restartują usługi `deskstation`; nie przełączają głównych checkoutów;
  - nie uruchamiają `sensors` bez wskazania układu i nie czytają plików `/sys/class/hwmon/*/` poza `name` oraz plikami układów `coretemp`, `k10temp` i `zenpower`;
  - nie obciążają maszyny (bez testów obciążeniowych; działa tu minikube).
- **Budowanie:** najwyżej `-j8`.
- **Przeglądy:** po każdym zadaniu implementer, potem jeden łączony przegląd zgodności i jakości. Przegląd głęboki dla:
  - D2: magazyn tematów i `health` są wspólne dla wszystkich tematów;
  - E2: aktualizacja w miejscu, rysowanie gradientu, wydajność na ESP.

## Review Focus

1. **Maszyny z innym sprzętem.**
   - Przypadki: AMD (`k10temp` z „Tctl” i „Tdie”, `zenpower`), brak czujnika, obecny `dell_smm` (nigdy nie czytany), kilka układów `coretemp`.
   - Interfejsy pojawiające się i znikające w trakcie (USB-Ethernet, wyłączone Wi-Fi). Interfejsy wirtualne (docker, `veth`, mostki minikube, VPN) pomijane.
   - Oczekiwane: właściwy czujnik albo `temperature: null`, sieć bez wirtualnych.
   - Test: D1 (czujniki, interfejsy, szpieg otwierania plików), D2 (czujnik pojawia się i znika między odczytami).
2. **Liczniki zerujące się albo stojące.**
   - Przypadki: licznik interfejsu mniejszy niż w poprzedniej próbce, interfejs tylko w jednej próbce, zerowy odstęp czasu, `/proc/stat` bez zmiany, liczba zajętych taktów większa niż całość.
   - Oczekiwane: wartość 0 albo „brak” (`null`), nigdy ujemna, wyjątek ani dzielenie przez zero.
   - Test: D1 (`cpu_percent`, `net_rates`, `top_cpu`).
3. **Procesy.**
   - Przypadki: proces znikający między listowaniem a odczytem, ponownie użyty PID, nazwy ze spacjami, `)`, bajtami spoza UTF-8 i znakami sterującymi, długie nazwy wątków jądra, proces krótki (start po poprzedniej próbce), brak `statm`.
   - Oczekiwane: pominięcie bez błędu, krótki proces policzony, nazwa bezpieczna do wyświetlenia.
   - Test: D1 (`read_processes`, `top_cpu`), D2 (brak nazw procesów w logach).
4. **Cykl życia historii.**
   - Przypadki: pierwsza próbka, krótka historia, restart daemona, błąd `/proc` w trakcie (temat `stale`, potem powrót), blokada.
   - Oczekiwane:
     - pierwsza próbka: CPU i sieć jako „brak”, a nie 0;
     - restart: historia od zera, bez danych z SQLite;
     - błąd `/proc` w trakcie: historia nie znika i biegnie dalej;
     - blokada: temat ukryty, źródło działa.
   - Test: D2 (źródło, magazyn, prywatność, próbki), E2 (ekran przy krótkiej historii).
5. **Ekran na ESP.**
   - Aktualizacja co 2 s w miejscu, bez przebudowy obiektów.
   - Przejścia DATA ↔ STALE ↔ UNAVAILABLE ↔ EMPTY; blokada i rozłączenie czyszczą ekran.
   - Dziwne dane (`null`, ujemne, ułamki, historie dłuższe niż 60, liczby rzędu 2^53) nie wywracają parsera ani formatów.
   - Test: E1 (parser, `ds_fmt_*`, fuzz), E2 (wskaźniki wykresów i liczba obiektów niezmienione po aktualizacji, przejścia stanów).

---

## File Structure

**daemon** (`~/Pulpit/deskstation-daemon`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `src/deskstation/integrations/sysstats.py` (nowy) | D1 | odczyt `/proc` i `/sys`, różnice między próbkami, top procesy |
| `src/deskstation/doctor_desktop.py` | D1 | pozycja „statystyki komputera” |
| `tests/helpers/fake_sysstats.py` (nowy), `tests/conftest.py` | D1 | fałszywe drzewa `/proc` i `/sys`, strażnik `sysstats_guard` |
| `src/deskstation/core/supervisor.py`, `src/deskstation/core/store.py` | D2 | temat ulotny (`volatile`) |
| `src/deskstation/sources/health.py` | D2 | bez przebudowy po samych danych tematu ulotnego |
| `src/deskstation/sources/system.py` (nowy) | D2 | `SystemSource`, modele tematu `system` |
| `src/deskstation/api/schema.py`, `src/deskstation/app.py` | D2 | `TOPIC_MODELS["system"]`, wpięcie źródła |
| `protocol/schema.json`, `protocol/samples/topic_system_ok.json` (nowy), `hello.json`, `snapshot_active.json`, `snapshot_locked.json`, `topic_health_ok.json` | D2 | kontrakt dla repo display |
| spec daemona, spec ekranu, `docs/setup.md`, `docs/verification.md` | D2 | dokumentacja, lista weryfikacji |

**display** (`~/Pulpit/deskstation-display`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `tools/gen-fonts.sh`, `src/assets/ds_icons.h`, `src/assets/font_icons_24.c`, `src/assets/font_icons_32.c` | E1 | 8 nowych glifów |
| `src/ui/ds_theme.h` | E1 | kolory serii |
| `src/model/ds_topics.h`, `src/model/ds_topics.c`, `src/model/ds_model.h`, `src/model/ds_model.c`, `src/model/ds_proto.c` | E1 | `DS_T_SYSTEM`, `ds_system_t`, parser |
| `src/ui/ds_fmt.{h,c}` | E1 | `ds_fmt_bytes`, `ds_fmt_bytes_pair`, `ds_fmt_rate` |
| `src/ui/ds_system_view.{h,c}` (nowe), `cmake/ds_sources.cmake` | E1 | skala sieci, punkty wykresu |
| `tests/test_system.c` (nowy), `tests/test_proto.c`, `tests/test_model.c`, `tests/test_proto_fuzz.c`, `CMakeLists.txt` | E1 | testy modelu, parsera, formatów |
| `src/ui/ds_ui.h`, `src/ui/ds_ui.c`, `src/main/ds_main.c` | E2 | `DS_SCR_SYSTEM`, nazwa „Komputer”, rejestracja |
| `src/ui/scr_system.{h,c}` (nowe) | E2 | ekran „Komputer” |
| `tests/test_scr_system.c` (nowy), `tests/test_main.c`, `tests/test_ui_shell.c`, `tests/snapshots/*.png` | E2 | ekran, siedem ekranów, zrzuty |

## Kolejność

```
D1  odczyt /proc i /sys, doctor (daemon)
D2  temat system: źródło, temat ulotny, health, protokół, dokumentacja (po D1)
E1  ikony, kolory, model, parser, formaty (display, po D2: próbki)
E2  ekran Komputer (po E1)
Potem: K1 akceptacja zrzutów ──► W: wgranie i weryfikacja z użytkownikiem na Latitude ──► scalenie obu repo
```

- Zadania po kolei: E1 czyta próbki z worktree etapu daemona, więc startuje po D2.
- E2 jest jedynym zadaniem, które zmienia istniejące zrzuty (pasek kropek karuzeli).

---

## Zadania daemona

### Zadanie D1: Odczyt statystyk z /proc i /sys, pozycja w doctor

**Repo:** daemon. **Wymaga:** —. **Files:**
- Create: `src/deskstation/integrations/sysstats.py`, `tests/helpers/fake_sysstats.py`, `tests/integrations/test_sysstats.py`
- Modify: `src/deskstation/doctor_desktop.py`, `tests/conftest.py`
- Test: `tests/integrations/test_sysstats.py`, `tests/test_doctor_desktop.py` (w tym `test_desktop_checks_order` i `test_desktop_checks_without_macros_and_standup`)

**Interfaces:**
- Consumes: `Check` z `deskstation.doctor`.
- Produces (`deskstation.integrations.sysstats`):
  - stałe modułu czytane w chwili wywołania (testy podmieniają je przez `monkeypatch`): `PROC = Path("/proc")`, `SYSFS = Path("/sys")`, `DISK_PATH = Path("/")`;
  - `CPU_UNREADABLE = "Brak odczytu /proc/stat"`, `MEMORY_UNREADABLE = "Brak odczytu /proc/meminfo"`, `class SysStatsError(Exception)` z jednym z tych komunikatów;
  - `PROCESS_NAME_CHARS = 32`, `TEMP_MIN_C = -50`, `TEMP_MAX_C = 150`;
  - zamrożone dataclassy:
    - `CpuTimes(busy: int, total: int)`;
    - `MemoryInfo(total_bytes: int, used_bytes: int, pct: int, swap_total_bytes: int, swap_used_bytes: int)`;
    - `TempSensor(input_path: Path, description: str)`;
    - `DiskUsage(path: str, used_bytes: int, total_bytes: int, pct: int)`;
    - `ProcSample(name: str, ticks: int, memory_bytes: int)`;
  - `ProcKey = tuple[int, int]` (pid, starttime);
  - funkcje:
    - `read_cpu_times(proc: Path) -> CpuTimes` (błąd: `SysStatsError(CPU_UNREADABLE)`);
    - `cpu_percent(prev: CpuTimes, cur: CpuTimes) -> int | None`;
    - `read_memory(proc: Path) -> MemoryInfo` (błąd: `SysStatsError(MEMORY_UNREADABLE)`);
    - `find_cpu_sensor(sysfs: Path) -> TempSensor | None`;
    - `read_celsius(sensor: TempSensor) -> int | None`;
    - `physical_interfaces(sysfs: Path) -> list[str]`;
    - `read_net_counters(sysfs: Path, ifaces: Sequence[str]) -> dict[str, tuple[int, int]]` (rx, tx);
    - `net_rates(prev: Mapping[str, tuple[int, int]], cur: Mapping[str, tuple[int, int]], elapsed_s: float) -> tuple[int, int] | None` (pobieranie, wysyłanie w B/s);
    - `disk_usage_of(path: str, st: os.statvfs_result) -> DiskUsage`;
    - `disk_usage(path: Path) -> DiskUsage | None`;
    - `read_processes(proc: Path, page_size: int) -> dict[ProcKey, ProcSample]`;
    - `top_cpu(prev: Mapping[ProcKey, ProcSample], cur: Mapping[ProcKey, ProcSample], total_ticks: int, n: int) -> list[tuple[str, int]]` (nazwa, % CPU);
    - `top_memory(cur: Mapping[ProcKey, ProcSample], n: int) -> list[tuple[str, int]]` (nazwa, bajty).
- Produces (testy, `tests/helpers/fake_sysstats.py`):
  - `write_cpu(proc, *, user, nice=0, system=0, idle, iowait=0, irq=0, softirq=0, steal=0)`;
  - `write_meminfo(proc, *, total_kb, available_kb, swap_total_kb=0, swap_free_kb=0)`;
  - `add_stat_process(proc, pid, comm: str | bytes, *, utime, stime=0, starttime, resident_pages=0, shared_pages=0)`;
  - `add_hwmon(sysfs, index, name, temps: dict[str, int])` (etykieta → milistopnie, pliki `temp<N>_label` i `temp<N>_input`);
  - `add_thermal_zone(sysfs, index, zone_type, millideg)`;
  - `add_net(sysfs, name, *, rx, tx, physical=True)`;
  - `minimal_tree(root: Path) -> tuple[Path, Path, Path]` (proc, sysfs, katalog dysku): `stat` z jedną linią `cpu`, `meminfo` z czterema polami, puste `class/hwmon`, `class/thermal`, `class/net`.
- Produces (`tests/conftest.py`): autouse `sysstats_guard` — `sysstats.PROC`, `sysstats.SYSFS` i `sysstats.DISK_PATH` wskazują na `minimal_tree(tmp_path / "guard-sysstats")`.
- Produces (`deskstation.doctor_desktop`): `async def check_system_stats() -> Check`, wołana w `desktop_checks` zaraz po `check_mic()`.

**Wymagania:**
1. **CPU:**
   - `read_cpu_times` czyta pierwszą linię `cpu ` z `<proc>/stat`:
     - `busy = user + nice + system + irq + softirq + steal`;
     - `total = busy + idle + iowait`;
     - `guest` i `guest_nice` pomijane, bo są już w `user` i `nice`.
   - Brak pliku, brak linii `cpu ` i pola nieliczbowe dają błąd.
   - `cpu_percent`: przy różnicy `total` ≤ 0 zwraca `None`. W pozostałych przypadkach różnica `busy` wobec różnicy `total` razy 100, połówki w górę, przycięte do 0–100.
2. **Pamięć:** `read_memory` czyta `MemTotal`, `MemAvailable`, `SwapTotal`, `SwapFree` (kB × 1024).
   - `used = max(0, total − available)`, `pct` = used/total × 100 z połówkami w górę;
   - `swap_used = max(0, swap_total − swap_free)`; brak pól swapu daje 0 i 0;
   - brak `MemTotal` albo `MemAvailable`, `MemTotal` = 0 i brak pliku dają błąd.
3. **Czujnik:**
   - `find_cpu_sensor` przegląda `<sysfs>/class/hwmon/hwmon*` w kolejności numeru i czyta tylko pliki `name`. Pliki `temp*_label` i `temp*_input` czyta wyłącznie dla układów `coretemp`, `k10temp` i `zenpower`.
   - Kolejność wyboru i opis: `coretemp` z etykietą „Package id 0” (`coretemp: Package id 0`), `k10temp` „Tdie” (`k10temp: Tdie`), a bez niej „Tctl” (`k10temp: Tctl`), potem tak samo `zenpower`. Bez nich pierwsza strefa `<sysfs>/class/thermal/thermal_zone*` z `type` = `x86_pkg_temp` (`thermal_zone: x86_pkg_temp`), w przeciwnym razie `None`.
   - Katalog bez `name` jest pomijany.
   - `read_celsius`: milistopnie na °C z połówkami w górę (zaokrąglenie w stronę +∞). Wynik spoza `TEMP_MIN_C..TEMP_MAX_C` (po zaokrągleniu), błąd odczytu i tekst nieliczbowy dają `None`.
4. **Sieć:**
   - `physical_interfaces`: nazwy z `<sysfs>/class/net/`, które mają wpis `device`, posortowane. Brak katalogu daje `[]`.
   - `read_net_counters`: `statistics/rx_bytes` i `statistics/tx_bytes`; interfejs z błędem odczytu jest pomijany.
   - `net_rates`:
     - `elapsed_s` ≤ 0 daje `None`;
     - inaczej suma różnic interfejsów obecnych w obu próbkach (ujemna różnica liczy się jako 0) przez `elapsed_s`, połówki w górę.
5. **Dysk:**
   - `disk_usage_of`:
     - `used = (f_blocks − f_bfree) · f_frsize`, `total = f_blocks · f_frsize`;
     - `pct` = sufit z `used / (used + f_bavail · f_frsize) · 100`, przy mianowniku 0 równe 0.
   - `disk_usage` woła `os.statvfs`; `OSError` daje `None`.
6. **Procesy:**
   - `read_processes` czyta katalogi o nazwach z samych cyfr, z każdego `stat` i `statm`:
     - nazwa to tekst między pierwszym `(` a ostatnim `)` w `stat`, dekodowany UTF-8 z zamianą błędnych bajtów;
     - znaki sterujące w nazwie są zamieniane na spację, nazwa przycięta do `PROCESS_NAME_CHARS` znaków, pusta po tym to `?`;
     - po `") "` pola liczone od zera: `utime` = pole 11, `stime` = 12, `starttime` = 19; `ticks = utime + stime`;
     - `memory_bytes = max(0, resident − shared) · page_size` (drugie i trzecie pole `statm`).
   - Proces z błędem odczytu (zniknął, brak `statm`, za mało pól, pola nieliczbowe) jest pomijany.
7. **Top CPU:** `top_cpu` grupuje po nazwie z `cur`.
   - Różnica dla klucza obecnego w obu próbkach to `cur − prev`, przy ujemnej 0.
   - Klucz tylko w `cur` z `starttime` większym niż największy `starttime` w `prev` (proces uruchomiony po poprzedniej próbce) liczy się całymi `ticks`; inne klucze tylko w `cur` liczą się jako 0.
   - Procent grupy = suma różnic / `total_ticks` · 100, połówki w górę, najwyżej 100. W wyniku tylko grupy z sumą różnic > 0.
   - Kolejność: suma różnic malejąco, potem nazwa rosnąco; najwyżej `n`. `total_ticks` ≤ 0 albo puste `prev` dają `[]`.
8. **Top RAM:** `top_memory` sumuje `memory_bytes` po nazwie, tylko sumy > 0, malejąco, potem nazwa rosnąco, najwyżej `n`.
9. **`doctor`:** pozycja `statystyki komputera`.
   - Błąd `read_cpu_times(PROC)` albo `read_memory(PROC)` daje ✘ z komunikatem błędu jako szczegółem.
   - Inaczej ✔ ze szczegółem `temperatura CPU: {opis czujnika albo „brak czujnika”}; sieć: {interfejsy po przecinku i spacji albo „brak interfejsów fizycznych”}; dysk {DISK_PATH}: {pct}%` (przy `disk_usage` = `None`: `dysk {DISK_PATH}: brak danych`).
   - Odczyty plików w wątku (`asyncio.to_thread`).

**Testy akceptacyjne** (`tests/integrations/test_sysstats.py` na drzewach z `fake_sysstats`, dane liczbowe dosłownie):

**CPU**
- linia `cpu  100 20 30 400 50 6 7 8 9 10` daje `CpuTimes(busy=171, total=621)`;
- brak pliku, plik bez linii `cpu ` i pole `abc` dają `SysStatsError` z `CPU_UNREADABLE`;
- `cpu_percent` dla `(100, 1000) → (150, 1100)` daje 50;
- przy różnicy `total` 0 i ujemnej: `None`;
- różnice 1/3 → 33, 1/200 → 1, 199/200 → 100;
- `busy` rosnące bardziej niż `total` → 100, `busy` malejące → 0.

**Pamięć**
- `MemTotal 33554432 kB`, `MemAvailable 17825792 kB`, `SwapTotal 8388608 kB`, `SwapFree 8126464 kB` dają `used_bytes = 16106127360`, `total_bytes = 34359738368`, `pct = 47`, `swap_used_bytes = 268435456`, `swap_total_bytes = 8589934592`;
- bez linii swapu: 0 i 0;
- `MemAvailable` większe niż `MemTotal`: `used_bytes = 0`, `pct = 0`;
- bez `MemAvailable`, z `MemTotal 0` i bez pliku: `SysStatsError` z `MEMORY_UNREADABLE`.

**Czujnik**
- `coretemp` z „Core 0” 70000 i „Package id 0” 65500: opis `coretemp: Package id 0`, odczyt 66 (a 65499 daje 65);
- `k10temp` z „Tctl” i „Tdie” wybiera „Tdie”, z samym „Tctl” wybiera „Tctl”; `zenpower` tak samo;
- pierwszeństwo `coretemp` > `k10temp` > `zenpower` > `x86_pkg_temp` (strefa `acpitz` pomijana);
- dwa układy `coretemp` (pierwszy tylko z „Package id 1”, drugi z „Package id 0”): wybrany „Package id 0” z drugiego;
- sam `dell_smm` z etykietą „CPU” daje `None`, a `dell_smm` z `coretemp` daje `coretemp`;
- szpieg otwierania plików (podmiana `io.open` i `builtins.open` przez `monkeypatch`) pokazuje, że z katalogu `dell_smm` czytany był tylko `name`;
- katalog hwmon bez `name` pomijany;
- `read_celsius`: `abc` → `None`, brak pliku → `None`, 151000 → `None`, −51000 → `None`, −50000 → −50.

**Sieć**
- `lo`, `docker0` i `veth1` bez `device` oraz `wlp0s20f3` i `enp0s31f6` z `device` dają `["enp0s31f6", "wlp0s20f3"]`; bez `class/net`: `[]`;
- interfejs bez `statistics/tx_bytes` pomijany w `read_net_counters`;
- `net_rates`:
  - `{eth: (1000, 500)} → {eth: (3048, 1524)}` w 2,0 s daje `(1024, 512)`;
  - licznik mniejszy niż poprzednio liczy się jako 0;
  - interfejs tylko w `cur` jest pomijany;
  - dwa interfejsy są sumowane;
  - różnica 3 B w 2 s daje 2;
  - `elapsed_s` = 0 daje `None`.

**Dysk**
- `f_frsize 4096`, `f_blocks 1000`, `f_bfree 300`, `f_bavail 250` dają `used_bytes = 2867200`, `total_bytes = 4096000`, `pct = 74`;
- mianownik 0 daje `pct = 0`;
- `disk_usage(Path("/nonexistent-deskstation"))` daje `None`.

**Procesy**
- proces 12 o nazwie `my proc) x` z `utime 100`, `stime 50`, `starttime 777`, `statm` z `resident 300` i `shared 100` daje klucz `(12, 777)` i `ProcSample("my proc) x", 150, 200 · page_size)`;
- nazwy:
  - bajty `b"caf\xe9"` dają `"caf�"`;
  - `"a\tb"` daje `"a b"`;
  - 40 znaków daje 32;
  - `()` daje `"?"`;
- pominięte bez błędu:
  - katalog bez `statm`;
  - `stat` z 10 polami;
  - pusty katalog procesu (zniknął);
  - katalogi `self` i `sys`;
- `resident` < `shared` daje `memory_bytes = 0`.

**Top CPU** (`total_ticks` 400)
- `prev` z kluczami `(1, 10)` chrome 100, `(2, 11)` chrome 50, `(3, 12)` gnome-shell 30;
- `cur` z tymi kluczami: chrome 130, chrome 70, gnome-shell 40, oraz nowy `(4, 20)` cc1 25;
- wynik: `[("chrome", 13), ("cc1", 6), ("gnome-shell", 3)]`;
- nowy klucz `(5, 5)` (starszy niż najnowszy w `prev`) nie jest liczony;
- ponownie użyty PID `(7, 100)` a 500 → `(7, 300)` b 20 daje b z 20 taktami, bez ujemnej różnicy;
- malejące `ticks` nie dają wpisu;
- remis sortowany po nazwie, limit `n` przestrzegany;
- `total_ticks` 0 albo puste `prev` dają `[]`;
- grupa ponad 100% daje 100.

**Top RAM**
- sumy po nazwie;
- malejąco, remis po nazwie, bez zer, limit `n`.

**doctor** (`tests/test_doctor_desktop.py`)
- na drzewie strażnika: ✔ `temperatura CPU: brak czujnika; sieć: brak interfejsów fizycznych; dysk {DISK_PATH}: {pct}%`;
- z `coretemp` i dwoma interfejsami: ✔ `temperatura CPU: coretemp: Package id 0; sieć: enp0s31f6, wlp0s20f3; …`;
- bez `stat`: ✘ `Brak odczytu /proc/stat`; bez `meminfo`: ✘ `Brak odczytu /proc/meminfo`;
- kolejność w `desktop_checks`: `media (spotify)`, `mic`, `statystyki komputera`, dalej jak dotąd.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, pełny zestaw daemona zielony
- [ ] Przegląd
- [ ] Commit `feat(system): odczyt statystyk komputera i pozycja w doctor`

### Zadanie D2: Temat `system`

**Repo:** daemon. **Wymaga:** D1. **Files:**
- Create: `src/deskstation/sources/system.py`, `protocol/samples/topic_system_ok.json`, `tests/sources/test_system.py`, `tests/test_app_system.py`
- Modify:
  - kod: `src/deskstation/core/supervisor.py`, `src/deskstation/core/store.py`, `src/deskstation/sources/health.py`, `src/deskstation/api/schema.py`, `src/deskstation/app.py`;
  - protokół: `protocol/schema.json`, `protocol/samples/hello.json`, `protocol/samples/snapshot_active.json`, `protocol/samples/snapshot_locked.json`, `protocol/samples/topic_health_ok.json`;
  - dokumentacja: `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md`, `docs/superpowers/specs/2026-10-06-display-web-design.md`, `docs/setup.md`, `docs/verification.md`.
- Test: `tests/core/test_store.py`, `tests/core/test_supervisor.py`, `tests/sources/test_health.py`, `tests/core/test_privacy.py`, `tests/test_protocol_samples.py`, `tests/sources/test_system.py`, `tests/test_app_system.py`

**Interfaces:**
- Consumes: wszystko z `deskstation.integrations.sysstats` i `tests/helpers/fake_sysstats.py` (D1); `PollingSource`, `SourceFailure`, `ErrorKind`, `StateStore`, `HealthSource`, `PrivacyGate`, `TOPIC_MODELS`, `make_daemon` (istniejące).
- Produces:
  - atrybut klasy `volatile: bool = False` w `PollingSource` i `EventSource`. `Supervisor.add` rejestruje temat z `volatile=source.volatile`;
  - `StateStore.register(self, name: str, *, disabled_reason: str | None = None, volatile: bool = False) -> None` i `StateStore.is_volatile(self, name: str) -> bool`;
  - `deskstation.sources.system`: `INTERVAL_S = 2.0`, `HISTORY_POINTS = 60`, `TOP_PROCESSES = 3`;
  - modele pydantic z polami w tej kolejności:
    - `SystemCpu(pct: int | None, history: list[int | None])`;
    - `SystemMemory(pct: int, used_bytes: int, total_bytes: int, swap_used_bytes: int, swap_total_bytes: int, history: list[int])`;
    - `SystemTemperature(celsius: int | None, history: list[int | None])`;
    - `SystemNetwork(down_bytes_per_s: int | None, up_bytes_per_s: int | None, down_history: list[int | None], up_history: list[int | None])`;
    - `SystemDisk(path: str, pct: int, used_bytes: int, total_bytes: int)`;
    - `TopCpuProcess(name: str, cpu_pct: int)`, `TopMemoryProcess(name: str, memory_bytes: int)`;
    - `SystemProcesses(top_cpu: list[TopCpuProcess], top_memory: list[TopMemoryProcess])`;
    - `SystemData(cpu: SystemCpu, memory: SystemMemory, temperature: SystemTemperature | None, network: SystemNetwork, disk: SystemDisk | None, processes: SystemProcesses)`;
  - `class SystemSource(PollingSource)` z `topic = "system"`, `volatile = True` i `__init__(self, *, proc: Path | None = None, sysfs: Path | None = None, disk_path: Path | None = None, monotonic: Callable[[], float] = time.monotonic, page_size: int | None = None)`. `None` oznacza stałą z `sysstats` czytaną przy każdym odczycie albo `os.sysconf("SC_PAGE_SIZE")`;
  - `TOPIC_MODELS["system"] = SystemData`;
  - kolejność tematów w `hello`: `session`, `clock`, `weather`, `jira`, `bitbucket`, `calendar`, `chat`, `tasks`, `claude_sessions`, `claude_usage`, `messengers`, `mail`, `media`, `mic`, `system`, `macros`, `health` (17).

**Wymagania:**
1. **Temat ulotny w magazynie:**
   - `publish` tematu ulotnego nie zapisuje do bazy (`fail` nie zapisuje do bazy już dziś);
   - `restore()` pomija tematy ulotne, także gdy baza ma wiersz z wcześniejszego uruchomienia; temat zostaje w stanie z `register`;
   - tematy zwykłe bez zmian.
2. **`health`:**
   - `health` pamięta dla każdego tematu ulotnego parę (`status`, `error`) z ostatniej przebudowy albo z ostatniej widzianej zmiany tego tematu.
   - Zmiana tematu ulotnego z tą samą parą nie wybudza `health`. Inna para wybudza jak dotąd (z `debounce_s`) i zostaje zapamiętana.
   - Każda zmiana tematu zwykłego wybudza jak dotąd.
   - Przebudowa co `period_s` i po innych zmianach bierze bieżące `last_ok_at` tematu ulotnego.
3. **Odczyt `SystemSource.poll()`:**
   - Próbka (CPU, pamięć, czujnik, interfejsy i liczniki, dysk, procesy, czas z `monotonic`) czytana w jednym `asyncio.to_thread`. Różnice liczone względem poprzedniej udanej próbki.
   - Historie: każdy udany odczyt dopisuje jeden punkt do każdej historii (od najstarszego), najwyżej `HISTORY_POINTS`, najstarszy wypada.
   - Pierwszy odczyt:
     - `cpu.pct = None`, `cpu.history = [None]`;
     - sieć: obie wartości `None`, obie historie `[None]`;
     - `processes.top_cpu = []`;
     - pamięć, temperatura, dysk i `top_memory` od razu z danymi.
   - Brak wartości w kolejnym odczycie (`cpu_percent` albo `net_rates` daje `None`, odczyt czujnika daje `None`) to `None` w wartości i w historii.
   - Pamięć: `pct`, bajty i historia `pct` z `read_memory`.
   - Temperatura:
     - czujnik szukany przy pierwszym odczycie, po odczycie z wynikiem `None` i przy każdym odczycie bez czujnika;
     - bez czujnika `temperature` = `null`, a do historii temperatury trafia `None`, żeby po pojawieniu się czujnika była wyrównana z innymi;
     - zmiana wyniku wyszukiwania loguje raz `system_sensor` z `sensor=<opis>` albo `sensor=none`.
   - Sieć: interfejsy z `physical_interfaces` przy każdym odczycie, liczniki z `read_net_counters`, szybkości z `net_rates` i różnicy `monotonic`.
   - Dysk: `disk_usage(disk_path)` z `path` jako tekstem ścieżki; `None` daje `disk: null`.
   - Procesy: `top_cpu(prev, cur, total_ticks = różnica total z CpuTimes, n = TOP_PROCESSES)` i `top_memory(cur, TOP_PROCESSES)`.
4. **Błędy:**
   - `SysStatsError` z `read_cpu_times` albo `read_memory` daje `SourceFailure(ErrorKind.UNAVAILABLE, <komunikat błędu>)`. Poprzednia próbka i historie zostają, kolejny udany odczyt je kontynuuje.
   - Pozostałe błędy odczytu dają `None` albo pustą listę w swojej części, bez wyjątku.
   - Bez logów co odczyt, bez nazw procesów w logach.
5. `interval()` zwraca `INTERVAL_S`.
6. **`app.py`:** `self.supervisor.add(SystemSource())` zaraz po bloku `mic`, przed `self.store.register("macros")`.
7. **Prywatność:** bez zmian w `core/privacy.py`, bo temat spoza `VISIBLE_TOPICS` i `COUNTERS` jest ukrywany z `data: null`.
8. **Protokół:**
   - `TOPIC_MODELS["system"]`, `protocol/schema.json` zregenerowany.
   - `protocol/samples/topic_system_ok.json`: temat `system`, `status: ok`, `updated_at: "2026-10-06T09:40:30+02:00"`, `error: null`. Format jak pozostałe próbki (wcięcie 2 spacje, znak nowej linii na końcu). `data` dokładnie:
     ```json
     {
       "cpu": {"pct": 23, "history": [11, 17, 12, 21, 18, 16, 13, 17, 17, 18, 8, 8, 15, 22, 19, 22, 10, 14, 16, 15, 17, 13, 15, 14, 20, 13, 8, 12, 12, 9, 73, 78, 80, 84, 77, 68, 85, 70, 72, 80, 74, 69, 18, 21, 25, 24, 25, 18, 25, 17, 20, 24, 16, 25, 25, 16, 14, 14, 16, 23]},
       "memory": {"pct": 47, "used_bytes": 16106127360, "total_bytes": 34359738368, "swap_used_bytes": 268435456, "swap_total_bytes": 8589934592, "history": [46, 47, 46, 46, 46, 46, 47, 46, 46, 46, 46, 46, 46, 46, 46, 46, 46, 47, 47, 46, 46, 47, 46, 46, 46, 47, 47, 46, 46, 46, 49, 49, 49, 50, 50, 50, 51, 51, 51, 52, 52, 52, 52, 52, 52, 48, 47, 47, 48, 48, 47, 47, 47, 47, 47, 48, 47, 47, 48, 47]},
       "temperature": {"celsius": 55, "history": [54, 54, 54, 55, 55, 55, 55, 55, 55, 55, 54, 54, 54, 55, 55, 56, 55, 55, 55, 55, 55, 55, 55, 55, 55, 55, 54, 54, 54, 54, 60, 66, 69, 72, 73, 72, 74, 74, 73, 74, 74, 73, 67, 64, 62, 60, 59, 58, 58, 57, 57, 57, 56, 57, 57, 57, 56, 55, 55, 55]},
       "network": {"down_bytes_per_s": 34816, "up_bytes_per_s": 12288, "down_history": [12998, 54121, 40810, 39104, 55354, 19538, 20915, 23373, 25381, 21989, 2965472, 4743494, 3811495, 2822227, 3407064, 4710505, 4855959, 3177608, 4160031, 4057104, 4307602, 3574982, 3843151, 44413, 8113, 14067, 15061, 8372, 11829, 55849, 60694, 63856, 31602, 57367, 19244, 10048, 25970, 15706, 27275, 48491, 48733, 31228, 46849, 19374, 41635, 62229, 23789, 38188, 8892, 25414, 25261, 33117, 45588, 12178, 51468, 46251, 13562, 27926, 23410, 34816], "up_history": [12544, 6321, 6336, 3187, 6924, 6602, 14881, 3087, 20878, 20915, 4308, 3863, 4579, 4653, 19629, 15945, 20977, 5907, 4041, 17430, 14300, 18290, 16129, 16960, 7415, 19116, 9196, 19645, 7766, 7482, 19623, 16750, 20178, 3891, 16328, 8530, 11125, 16027, 17390, 8725, 4848, 6164, 16142, 19600, 279065, 314574, 396186, 258943, 294080, 408344, 331564, 14965, 19826, 7721, 10066, 18318, 7263, 12503, 18807, 12288]},
       "disk": {"path": "/", "pct": 61, "used_bytes": 134217728000, "total_bytes": 230854492160},
       "processes": {
         "top_cpu": [{"name": "chrome", "cpu_pct": 9}, {"name": "gnome-shell", "cpu_pct": 4}, {"name": "code", "cpu_pct": 3}],
         "top_memory": [{"name": "chrome", "memory_bytes": 3435973837}, {"name": "java", "memory_bytes": 2254857830}, {"name": "code", "memory_bytes": 1503238554}]
       }
     }
     ```
   - `hello.json`: lista tematów z „Interfaces”.
   - `snapshot_active.json`: temat `system` z tym samym stanem, między `mic` a `macros`.
   - `snapshot_locked.json`: `system` = `{"status": "redacted", "updated_at": "2026-10-06T09:40:30+02:00", "error": null, "data": null}` w tym samym miejscu.
   - `topic_health_ok.json`: `sources.system` = `{"status": "ok", "last_ok_at": "2026-10-06T09:40:30+02:00", "error": null}` zaraz po `mic`.
9. **Spec daemona:**
   - §5.4: wiersz `system` po `mic` z kształtem `data` jak w modelach. Opis: historie od najstarszej, do 60 punktów co 2 s, `null` w historii to brak próbki.
   - §6: `system` w wierszu `claude_usage`, `media`, `mic`, `macros`.
   - Nowy §7.16 `system`: co 2 s, historia w pamięci, definicje i czujniki z „Ustaleń projektowych” punkty 1, 2 i 6, temat ulotny (punkt 4), błędy tylko przy `/proc/stat` i `/proc/meminfo`.
   - §7.15 `health`: zdanie o tematach ulotnych.
10. **Spec ekranu:**
    - decyzja 6: „Start, Komunikacja, Praca, Claude, Muzyka, Makra, Komputer (w tej kolejności; Komputer od 2026-10-07)”;
    - „6 ekranów” → „7 ekranów”;
    - w tabeli ekranów wiersz `| Komputer | wykresy CPU, RAM, temperatury CPU i sieci z ostatnich 2 min, dysk /, top 3 procesy według CPU i RAM z tematu system | — |`.
11. **`docs/setup.md`:** krótka sekcja „Statystyki komputera”: nic do konfiguracji, co pokazuje `doctor`, obsługiwane czujniki (punkt 1 ustaleń), co oznacza „brak czujnika” (moduł `coretemp` albo `k10temp` niezaładowany), jednostki 1024.
12. **`docs/verification.md`:** nowa sekcja „Komputer” z tabelą 11 kroków z „Weryfikacji ręcznej” niżej. Kolumny jak w sekcji „Macro board”: `#`, `Krok`, `Oczekiwane`, `Wynik (jdud-Latitude-5420)`, `Wynik (pc30)`; wyniki puste.

**Testy akceptacyjne:**
- **Magazyn** (`tests/core/test_store.py`):
  - `publish` tematu ulotnego nie zostawia wiersza w bazie, a zwykłego zostawia;
  - po `restore()` temat ulotny z wierszem w bazie ma stan z `register` (`error`, „Jeszcze nie odczytano”), a zwykły jest `stale`;
  - `is_volatile` dla obu rodzajów.
- **Supervisor** (`tests/core/test_supervisor.py`): źródło z `volatile = True` daje `store.is_volatile(topic)`.
- **`health`** (`tests/sources/test_health.py`, krótkie `debounce_s` i `period_s` jak w istniejących testach):
  - dwie publikacje tematu ulotnego z różnymi danymi i statusem `ok` nie dają nowej publikacji `health` przed `period_s`;
  - przejście tematu ulotnego `ok → error` i `error → ok` daje przebudowę;
  - zmiana tematu zwykłego daje przebudowę z bieżącym `last_ok_at` tematu ulotnego.
- **Źródło** (`tests/sources/test_system.py`, drzewa z `fake_sysstats`, atrapa `monotonic`):
  - Pierwszy odczyt jak w wymaganiu 3 (pamięć 47%, temperatura 55 z `coretemp`, dysk z katalogu testu).
  - Drugi odczyt (po zmianie `stat`, liczników `eth0` i procesów, `monotonic` +2,0):
    - `cpu.pct` jak z `cpu_percent`;
    - szybkości jak z `net_rates`;
    - `top_cpu` jak z `top_cpu`;
    - historie długości 2.
  - 61 odczytów daje historie długości 60, a pierwszy punkt pochodzi z odczytu 2.
  - Czujnik dodany przed odczytem 3: odczyty 1–2 mają `temperature: null`, odczyt 3 ma `{celsius: 55, history: [None, None, 55]}`.
  - Usunięty plik wejścia czujnika daje `{celsius: None}` i `None` w historii (czujnik znany, odczyt nieudany). Po przywróceniu pliku kolejny odczyt ma znowu temperaturę.
  - Licznik interfejsu mniejszy niż poprzednio daje szybkość 0.
  - Ścieżka dysku, która nie istnieje, daje `disk: null`.
  - Usunięty `/proc/stat` daje `SourceFailure` z `UNAVAILABLE` i `Brak odczytu /proc/stat`; po przywróceniu odczyt się udaje, a historia CPU ma o jeden punkt więcej niż przed błędem.
  - Proces o nazwie `tajny-proces-xyz` nie występuje w żadnym logu z odczytów (przechwycone logi structlog).
  - `topic == "system"`, `volatile is True`, `interval() == 2.0`.
- **Rozmiar:** najgorszy przypadek mieści się w 16 KB (`len(json.dumps(...).encode()) < 16384`):
  - historie po 60 punktów o wartości 2147483647;
  - po 3 procesy z nazwą z 32 znaków `ż`;
  - dysk z długą ścieżką `/`.
- **Daemon** (`tests/test_app_system.py`, `make_daemon`):
  - `store.names()` ma `system` między `mic` a `macros`;
  - `store.is_volatile("system")`;
  - po starcie źródeł temat `system` dochodzi do `ok` na drzewie strażnika.
- **Prywatność** (`tests/core/test_privacy.py`): `project_topic("system", <stan ok z danymi>, active=False)` daje `redacted`, `data is None`; nie ma licznika.
- **Próbki** (`tests/test_protocol_samples.py`):
  - liczba plików 37 → 38, liczba tematów w `hello` 16 → 17;
  - próbki przechodzą round-trip przez `SystemData`;
  - `snapshot_locked.json` zgodny z bramką;
  - `topic_system_ok.json` równy tematowi w `snapshot_active.json`;
  - każda historia w próbce ma 60 punktów, ostatni punkt równy wartości bieżącej.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, schemat, próbki i dokumentacja zaktualizowane
- [ ] Przegląd głęboki
- [ ] Commit `feat(system): temat system co 2 s`

---

## Zadania display

### Zadanie E1: Ikony, kolory, model, parser i formaty

**Repo:** display. **Wymaga:** D2 (próbki w worktree etapu daemona). **Files:**
- Create: `src/ui/ds_system_view.h`, `src/ui/ds_system_view.c`, `tests/test_system.c`
- Modify: `tools/gen-fonts.sh`, `src/assets/ds_icons.h`, `src/assets/font_icons_24.c`, `src/assets/font_icons_32.c`, `src/ui/ds_theme.h`, `src/model/ds_topics.h`, `src/model/ds_topics.c`, `src/model/ds_model.h`, `src/model/ds_model.c`, `src/model/ds_proto.c`, `src/ui/ds_fmt.h`, `src/ui/ds_fmt.c`, `cmake/ds_sources.cmake`, `CMakeLists.txt`
- Test: `tests/test_system.c`, `tests/test_proto.c`, `tests/test_model.c`, `tests/test_proto_fuzz.c`

**Interfaces:**
- Consumes: `${DS_PROTOCOL_DIR}/samples/topic_system_ok.json`, `snapshot_active.json`, `snapshot_locked.json`, `topic_health_ok.json` (D2).
- Produces:
  - `ds_icons.h`:

    | Stała | Znak Material Symbols |
    |---|---|
    | `DS_ICON_CPU` | `memory` |
    | `DS_ICON_RAM` | `memory_alt` |
    | `DS_ICON_TEMP` | `device_thermostat` |
    | `DS_ICON_NETWORK` | `lan` |
    | `DS_ICON_DOWN` | `arrow_downward` |
    | `DS_ICON_UP` | `arrow_upward` |
    | `DS_ICON_DISK` | `hard_drive` |
    | `DS_ICON_PROCESSES` | `list_alt` |

    Wszystkie są w pliku `codepoints` przypiętego commita.
  - `ds_theme.h`: `DS_C_SYS_CPU 0x2f6fde`, `DS_C_SYS_RAM 0x8e5bd6`, `DS_C_SYS_TEMP 0xe0662b`, `DS_C_SYS_NET_DOWN 0x1aa3b8`, `DS_C_SYS_NET_UP 0xd64a7a`, `DS_C_SYS_DISK 0x2f9e6e`;
  - `ds_topics.h`:
    - `DS_T_SYSTEM` dopisany po `DS_T_HEALTH` (nazwa w protokole `system`);
    - `DS_SYSTEM_POINTS 60`, `DS_SYSTEM_TOP 3`, `DS_SYSTEM_NONE INT32_MIN`;
    - `ds_series_t { int32_t v[DS_SYSTEM_POINTS]; uint8_t n; }` (od najstarszego, `DS_SYSTEM_NONE` = brak próbki);
    - `ds_top_cpu_t { char name[DS_STR_SHORT]; int32_t cpu_pct; }`, `ds_top_mem_t { char name[DS_STR_SHORT]; uint64_t memory_bytes; }`;
    - `ds_system_t` z polami:
      - CPU: `int32_t cpu_pct`, `ds_series_t cpu_history`;
      - pamięć: `int32_t mem_pct`, `uint64_t mem_used`, `mem_total`, `swap_used`, `swap_total`, `ds_series_t mem_history`;
      - temperatura: `bool temp_present`, `int32_t temp_c`, `ds_series_t temp_history`;
      - sieć: `int32_t net_down`, `net_up`, `ds_series_t net_down_history`, `net_up_history`;
      - dysk: `bool disk_present`, `char disk_path[DS_STR_SHORT]`, `int32_t disk_pct`, `uint64_t disk_used`, `disk_total`;
      - procesy: `ds_top_cpu_t top_cpu[DS_SYSTEM_TOP]`, `uint8_t n_top_cpu`, `ds_top_mem_t top_mem[DS_SYSTEM_TOP]`, `uint8_t n_top_mem`;
  - `ds_model_t.system` (czyszczony przez `ds_model_clear_content` jak inne tematy treści); `data_count[DS_T_SYSTEM]` zawsze −1;
  - `ds_fmt.h`:
    - `void ds_fmt_bytes(uint64_t bytes, char *out, size_t cap);`
    - `void ds_fmt_bytes_pair(uint64_t used, uint64_t total, char *out, size_t cap);`
    - `void ds_fmt_rate(int32_t bytes_per_s, char *out, size_t cap);`
  - `ds_system_view.h`:
    - `int32_t ds_system_net_scale(const ds_system_t *s);` — górna granica wykresu sieci w B/s;
    - `void ds_system_points(const ds_series_t *s, int32_t lo, int32_t hi, int32_t out[DS_SYSTEM_POINTS]);` — punkty dla `lv_chart_set_series_values`.

**Wymagania:**
1. **Font:** `tools/gen-fonts.sh` dostaje grupę `# komputer (ekran Komputer)` z 8 wpisami `CPU:memory RAM:memory_alt TEMP:device_thermostat NETWORK:lan DOWN:arrow_downward UP:arrow_upward DISK:hard_drive PROCESSES:list_alt`. Po uruchomieniu skryptu `git status` pokazuje zmiany wyłącznie w skrypcie, `ds_icons.h`, `font_icons_24.c` i `font_icons_32.c`; zmiana fontów Inter to sygnał do zatrzymania i zgłoszenia.
2. **Parser tematu `system`** ustawia każde pole modelu (brak pola to brak wartości, nigdy pozostałość po poprzednim temacie).

   Pola JSON (próbka D2) na pola modelu:
   - `cpu.pct`, `cpu.history` → `cpu_pct`, `cpu_history`;
   - `memory.pct`, `used_bytes`, `total_bytes`, `swap_used_bytes`, `swap_total_bytes`, `history` → `mem_pct`, `mem_used`, `mem_total`, `swap_used`, `swap_total`, `mem_history`;
   - `temperature.celsius`, `history` → `temp_c`, `temp_history`;
   - `network.down_bytes_per_s`, `up_bytes_per_s`, `down_history`, `up_history` → `net_down`, `net_up`, `net_down_history`, `net_up_history`;
   - `disk.path`, `pct`, `used_bytes`, `total_bytes` → `disk_path`, `disk_pct`, `disk_used`, `disk_total`;
   - `processes.top_cpu[]` (`name`, `cpu_pct`) → `top_cpu`, `n_top_cpu`; `processes.top_memory[]` (`name`, `memory_bytes`) → `top_mem`, `n_top_mem`;
   - nazwy procesów i `disk.path` przez `COPY_STR` (`ds_text_copy`, przycięcie do bufora jak w innych tekstach).

   Reguły wartości:
   - `pct` (CPU, pamięć, dysk, `cpu_pct` procesu, elementy historii CPU i pamięci): liczba całkowita z zakresu `int32` przycięta do 0–100. `null`, ułamek, brak i inny typ dają `DS_SYSTEM_NONE` (dla `cpu_pct` procesu: 0).
   - Temperatura (`celsius` i elementy historii): liczba całkowita z −50..150, inaczej `DS_SYSTEM_NONE`.
   - Szybkości sieci (wartości i elementy historii): liczba całkowita ≥ 0 przycięta do `INT32_MAX`; ujemna, ułamek, `null` i inny typ dają `DS_SYSTEM_NONE`.
   - Bajty: liczba całkowita z 0..2^53, inaczej 0.
   - Historie: tablica; zostaje ostatnie `DS_SYSTEM_POINTS` elementów; nie-tablica daje `n = 0`.
   - `temperature`: obiekt daje `temp_present = true`; `null` i brak dają `temp_present = false`, `temp_c = DS_SYSTEM_NONE`, pustą historię.
   - `disk`: obiekt daje `disk_present = true`, `path` jako tekst; `null` i brak dają `disk_present = false`.
   - `processes.top_cpu` i `top_memory`: najwyżej `DS_SYSTEM_TOP` obiektów z niepustym tekstem `name`; inne elementy pomijane (nie zajmują miejsca).
   - Brak obiektu `cpu`, `memory` albo `network`: wartości `DS_SYSTEM_NONE` (bajty 0), puste historie.
3. **`ds_fmt_bytes`:**
   - jednostka: największa z `B`, `kB`, `MB`, `GB`, `TB` (potęgi 1024), w której wartość ≥ 1;
   - `B` jako liczba całkowita, wyżej jedna cyfra po przecinku, gdy wartość zaokrąglona do 0,1 jest mniejsza niż 100, inaczej liczba całkowita;
   - połówki w górę, przecinek dziesiętny.
4. **`ds_fmt_bytes_pair`:** `{used} / {total} {jednostka}`. Jednostka jest wybierana z `total` jak w `ds_fmt_bytes`, a każda liczba z regułą cyfr z `ds_fmt_bytes`.
5. **`ds_fmt_rate`:**
   - `DS_SYSTEM_NONE` i wartości ujemne dają `—`;
   - poniżej 1024: `{n} B/s`;
   - wyżej `kB/s`, `MB/s`, `GB/s` (potęgi 1024), jedna cyfra po przecinku, gdy wartość zaokrąglona do 0,1 jest mniejsza niż 10, inaczej liczba całkowita.
6. **`ds_system_net_scale`:**
   - maksimum z obu historii i bieżących wartości (bez `DS_SYSTEM_NONE`);
   - wynik: najmniejszy stopień z 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000 MiB/s, nie mniejszy niż maksimum;
   - bez danych 1 MiB/s, powyżej 2000 MiB/s także 2000 MiB/s.
7. **`ds_system_points`:**
   - punkty wyrównane do prawej: pierwsze `60 − n` to `LV_CHART_POINT_NONE`, dalej historia;
   - `DS_SYSTEM_NONE` daje `LV_CHART_POINT_NONE`, inne wartości przycięte do `[lo, hi]`.
8. Ekranu jeszcze nie ma (E2); `DS_SCR__COUNT` bez zmian.

**Testy akceptacyjne:**
- **`test_proto.c`, próbka D2:**
  - `cpu_pct` 23, historia CPU `n` 60 od 11 do 23;
  - pamięć: `mem_pct` 47, `mem_used` 16106127360, `mem_total` 34359738368, `swap_used` 268435456, `swap_total` 8589934592, historia 60;
  - temperatura: `temp_present`, `temp_c` 55, historia 60;
  - sieć: `net_down` 34816, `net_up` 12288, historie po 60, najwyższy punkt pobierania 4855959;
  - dysk: `disk_present`, `/`, 61, 134217728000, 230854492160;
  - procesy: top CPU `chrome` 9, `gnome-shell` 4, `code` 3; top RAM `chrome` 3435973837, `java` 2254857830, `code` 1503238554.
- **`test_proto.c`, temat z JSON w teście:**
  - pierwszy odczyt (`cpu.pct: null`, historie `[null]`, `top_cpu: []`): `cpu_pct == DS_SYSTEM_NONE`, historia `n` 1 z `DS_SYSTEM_NONE`, `n_top_cpu` 0;
  - `temperature: null` i `disk: null`: `temp_present` i `disk_present` `false`;
  - wartości `pct` 150 → 100 i −5 → 0; `pct` 23.5 → `DS_SYSTEM_NONE`;
  - temperatura 200 → `DS_SYSTEM_NONE`;
  - szybkość 3000000000 → `INT32_MAX`, −1 → `DS_SYSTEM_NONE`;
  - bajty −1 i 2^60 → 0;
  - historia z 75 elementów: ostatnie 60;
  - `top_cpu` z 5 elementami, w tym bez `name`, z pustym `name` i z liczbą zamiast obiektu: 3 poprawne;
  - temat bez `processes`, `cpu` i `network`: puste listy i `DS_SYSTEM_NONE` bez śmieci po poprzednim temacie.
- **`test_model.c`:**
  - `ds_topic_name(DS_T_SYSTEM)` to `"system"`, `ds_topic_from_name("system")` daje `DS_T_SYSTEM`;
  - `ds_model_clear_content` zeruje temat;
  - `snapshot_locked.json` daje `DS_ST_REDACTED` bez danych;
  - `topic_health_ok.json` ma `sources[DS_T_SYSTEM].present`.
- **`test_system.c`, `ds_fmt_bytes`:**
  - 0 → `0 B`, 1023 → `1023 B`, 1024 → `1,0 kB`, 1536 → `1,5 kB`;
  - 102349 → `100 kB` (99,95 kB, zaokrąglone do 100,0), 102400 → `100 kB`;
  - 3435973837 → `3,2 GB`, 34359738368 → `32,0 GB`, 134217728000 → `125 GB`;
  - 1099511627776 → `1,0 TB`, 2^53 → `8192 TB`.
- **`test_system.c`, `ds_fmt_bytes_pair`:**
  - (16106127360, 34359738368) → `15,0 / 32,0 GB`;
  - (134217728000, 230854492160) → `125 / 215 GB`;
  - (268435456, 8589934592) → `0,3 / 8,0 GB`;
  - (512, 1000) → `512 / 1000 B`.
- **`test_system.c`, `ds_fmt_rate`:**
  - 0 → `0 B/s`, 1023 → `1023 B/s`, 1024 → `1,0 kB/s`;
  - 10189 → `10 kB/s`, 34816 → `34 kB/s`;
  - 4718592 → `4,5 MB/s`, 5242880 → `5,0 MB/s`;
  - 2097152000 → `2,0 GB/s`, `INT32_MAX` → `2,0 GB/s`;
  - −1 → `—`, `DS_SYSTEM_NONE` → `—`;
  - za mały bufor daje ucięty tekst z NUL, bez wyjścia poza bufor.
- **`test_system.c`, `ds_system_net_scale`:**
  - próbka D2: 5 MiB/s;
  - pusty model: 1 MiB/s;
  - maksimum 1048576 daje 1 MiB/s, a 1048577 daje 2 MiB/s;
  - `INT32_MAX` (ok. 2048 MiB/s): 2000 MiB/s.
- **`test_system.c`, `ds_system_points`:**
  - historia `[10, NONE, 30]` przy (0, 100): punkty 0–56 `LV_CHART_POINT_NONE`, potem 10, `LV_CHART_POINT_NONE`, 30;
  - przy (20, 100) wartość 10 daje 20, a 120 daje 100;
  - pełna historia 60 bez przesunięcia.
- **`test_proto_fuzz.c`:** dostaje `topic_system_ok.json` na liście plików i przechodzi (ASan, UBSan).
- **Glify:** każda z 8 nowych stałych `DS_ICON_*` ma glif w `ds_icons_24` i `ds_icons_32` (`lv_font_get_glyph_dsc` daje `true`).

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Font zregenerowany, implementacja do zielonych, web i firmware się budują
- [ ] Przegląd
- [ ] Commit `feat(model): temat system, ikony i formaty`

### Zadanie E2: Ekran „Komputer”

**Repo:** display. **Wymaga:** E1. **Files:**
- Create: `src/ui/scr_system.h`, `src/ui/scr_system.c`, `tests/test_scr_system.c`, `tests/snapshots/scr_system.png`, `tests/snapshots/scr_system_start.png`, `tests/snapshots/scr_system_no_sensor.png`
- Modify: `src/ui/ds_ui.h`, `src/ui/ds_ui.c`, `src/main/ds_main.c`, `cmake/ds_sources.cmake`, `CMakeLists.txt`, `tests/test_main.c`, `tests/test_ui_shell.c`, istniejące `tests/snapshots/*.png` z paskiem kropek

**Interfaces:**
- Consumes: wszystko z E1; `ds_card_create`, `ds_stale_mark_create`, `ds_ui_topic_view`, `ds_ui_unavailable_card`, `ds_ui_register_screen`, `ds_screen_ops_t`, `ds_test_snapshot_check`, `ds_samples_load` (istniejące).
- Produces:
  - `DS_SCR_SYSTEM` w `ds_screen_t` po `DS_SCR_MACROS`; w `k_screens` (`ds_ui.c`) `{"Komputer", DS_ICON_CPU, DS_C_SYS_CPU}`; rejestracja w `ds_main_start` po Makrach;
  - `const ds_screen_ops_t *ds_scr_system_ops(void);` z maską tematów `system` i `session`;
  - `typedef enum { DS_SCR_SYSTEM_CPU, DS_SCR_SYSTEM_RAM, DS_SCR_SYSTEM_TEMP, DS_SCR_SYSTEM_NET } ds_scr_system_chart_t;`
  - `lv_obj_t *ds_scr_system_chart(ds_scr_system_chart_t which);` — wykres karty (NULL, gdy kart nie ma: widok UNAVAILABLE albo EMPTY).

**Wymagania:**
1. **Układ** (kafel 800×416, odstęp od brzegów 16, między kartami 12, karty `ds_card_create` z wcięciem stylu 14):

   | Karta | Położenie | Rozmiar |
   |---|---|---|
   | CPU | (16, 16) | 248×186 |
   | RAM | (276, 16) | 248×186 |
   | Temperatura | (16, 214) | 248×186 |
   | Sieć | (276, 214) | 248×186 |
   | Dysk i procesy | (536, 16) | 248×384 |

2. **Karta z wykresem** (wnętrze 220×158, od góry):
   - **Wiersz tytułu** 24 px: ikona (`ds_icons_24`, kolor serii), 8 px, tytuł (`ds_font_20`, `DS_C_TEXT`): „Procesor” (`DS_ICON_CPU`), „Pamięć” (`DS_ICON_RAM`), „Temperatura” (`DS_ICON_TEMP`), „Sieć” (`DS_ICON_NETWORK`, kolor `DS_C_SYS_NET_DOWN`). Sieć ma po prawej `skala {ds_fmt_rate(ds_system_net_scale)}` (`ds_font_16`, `DS_C_MUTED`). Karta CPU ma po tytule znacznik `ds_stale_mark_create`, widoczny tylko w stanie STALE.
   - Odstęp 6 px.
   - **Blok wartości** 48 px:
     - CPU: `{pct}%` (`ds_font_28`, `DS_C_TEXT`, wyśrodkowany w pionie);
     - Pamięć: `{pct}%` po lewej. Po prawej dwie linie (`ds_font_16`, `DS_C_MUTED`, wyrównane do prawej): `ds_fmt_bytes_pair(mem_used, mem_total)` i `swap {ds_fmt_bytes_pair(swap_used, swap_total)}`, przy `swap_total` 0 `swap —`;
     - Temperatura: `{temp_c} °C`;
     - Sieć: dwie linie po 24 px, każda z ikoną (`ds_icons_24`), odstępem 4 px i `ds_fmt_rate` (`ds_font_20`, `DS_C_TEXT`): `DS_ICON_DOWN` w `DS_C_SYS_NET_DOWN` z `net_down`, `DS_ICON_UP` w `DS_C_SYS_NET_UP` z `net_up`;
     - wartość `DS_SYSTEM_NONE` daje `—` (tak samo w karcie dysku, gdzie pasek dostaje wtedy 0);
     - teksty, które się nie mieszczą, ucinane z wielokropkiem jak na innych ekranach.
   - Odstęp 6 px.
   - **Wykres** 220×74:
     - `lv_chart` typu linia, 60 punktów, `lv_chart_set_div_line_count(chart, 3, 0)`;
     - tło przezroczyste, bez ramki, `pad_all` 0, linie podziału 1 px w `DS_C_CHIP`;
     - linia serii 3 px, bez punktów (wskaźnik o rozmiarze 0);
     - zakresy osi Y: CPU i pamięć 0–100, temperatura 20–100, sieć 0–`ds_system_net_scale` (dwie serie: najpierw pobieranie, potem wysyłanie);
     - punkty z `ds_system_points` z tymi zakresami, ustawiane naraz przez `lv_chart_set_series_values` (bez `lv_chart_set_next_value`).
   - **Bez czujnika** (`temp_present = false`): wartość `—`, wykres ukryty, w jego miejscu wyśrodkowany napis „Brak czujnika temperatury” (`ds_font_16`, `DS_C_MUTED`).
3. **Gradient pod linią:**
   - `lv_obj_set_send_draw_task_events(chart, true)` i wywołanie zwrotne `LV_EVENT_DRAW_TASK_ADDED` jak w `firmware/managed_components/lvgl__lvgl/examples/widgets/chart/lv_example_chart_area_gradient.c`;
   - dla zadań linii części `LV_PART_ITEMS` każdy odcinek bez punktu `LV_DRAW_LINE_POINT_NONE` dostaje trójkąt i prostokąt z pionowym gradientem w kolorze `line_dsc->color` (seria rozpoznawana po kolorze z zadania, więc działa przy dwóch seriach);
   - krycie w punkcie y = 40% · (dół wykresu − y) / wysokość wykresu, czyli 102 przy górnej krawędzi i 0 przy dolnej;
   - wymaga `LV_DRAW_SW_COMPLEX`: firmware ma `CONFIG_LV_DRAW_SW_COMPLEX=y`, a `src/lv_conf.h` (host, web) go nie ustawia, więc obowiązuje domyślne 1;
   - `lvgl_private.h` niepotrzebny, bo pola `points` i `point_cnt` są w publicznym `lv_draw_line.h`.
4. **Karta dysku i procesów** (wnętrze 220×356, od góry):
   - **Dysk:**
     - wiersz 24 px: `DS_ICON_DISK` (`DS_C_SYS_DISK`), „Dysk” (`ds_font_20`), po prawej `{disk_pct}%` (`ds_font_20`, `DS_C_TEXT`);
     - po 8 px pasek 220×10 (promień 5, tło `DS_C_CHIP`, wskaźnik `DS_C_SYS_DISK`, wartość `disk_pct`);
     - po 6 px `ds_fmt_bytes_pair(disk_used, disk_total)` (`ds_font_16`, `DS_C_MUTED`);
     - bez dysku: `—`, pasek 0, `brak danych`.
   - **Procesy** (po 20 px):
     - wiersz 24 px: `DS_ICON_PROCESSES` (`DS_C_MUTED`), „Procesy” (`ds_font_20`);
     - po 8 px podtytuł „CPU” (`ds_font_16`, `DS_C_MUTED`) i 3 wiersze po 24 px;
     - po 8 px podtytuł „RAM” i 3 wiersze;
     - wiersz: nazwa (`ds_font_16`, `DS_C_TEXT`, szerokość 148, wielokropek) i po prawej wartość (`ds_font_16`, `DS_C_MUTED`, szerokość 64, wyrównana do prawej);
     - wartość CPU: `{cpu_pct}%`, przy 0 `<1%`; wartość RAM: `ds_fmt_bytes(memory_bytes)`;
     - pusta lista: pierwszy wiersz z nazwą `—` bez wartości, pozostałe ukryte; wiersze ponad liczbę procesów ukryte.
5. **Stany widoku** (`ds_ui_topic_view(m, DS_T_SYSTEM)`):
   - DATA i STALE: karty, w STALE widoczny znacznik nieaktualności;
   - UNAVAILABLE: `ds_ui_unavailable_card(<kafel>, m, DS_T_SYSTEM, "Komputer")`;
   - EMPTY: wyśrodkowany napis „Brak danych o komputerze” (`ds_font_16`, `DS_C_MUTED`).
6. **Aktualizacja w miejscu:**
   - Karty powstają przy pierwszym DATA albo STALE. Kolejne aktualizacje w DATA albo STALE zmieniają teksty, punkty, zakres skali sieci, pasek, widoczność znacznika, napisu o czujniku i wierszy procesów, bez tworzenia i usuwania obiektów.
   - Przejście do UNAVAILABLE albo EMPTY usuwa karty, a powrót tworzy je od nowa.
7. **Kolejność ekranów:** karuzela ma 7 ekranów, „Komputer” ostatni. Istniejące zrzuty z paskiem kropek zmieniają się tylko w wierszach y ≥ 460 (pasek kropek).

**Testy akceptacyjne** (`tests/test_scr_system.c`, chyba że zaznaczono inaczej):
- **Próbka D2** (`snapshot_active.json`): widoczne napisy:
  - wartości: `23%`, `47%`, `15,0 / 32,0 GB`, `swap 0,3 / 8,0 GB`, `55 °C`, `34 kB/s`, `12 kB/s`, `skala 5,0 MB/s`;
  - dysk: `61%`, `125 / 215 GB`;
  - procesy: `chrome` i `9%`, `gnome-shell` i `4%`, `code` i `3%`, `chrome` i `3,2 GB`, `java` i `2,1 GB`, `code` i `1,4 GB`.
- **Wykresy:**
  - `ds_scr_system_chart` dla czterech wartości nie-NULL;
  - każdy ma flagę `LV_OBJ_FLAG_SEND_DRAW_TASK_EVENTS`;
  - seria CPU (`lv_chart_get_series_next(chart, NULL)` i `lv_chart_get_series_y_array`) równa się punktom z `ds_system_points(&cpu_history, 0, 100, …)`;
  - wykres sieci ma 2 serie.
- **Aktualizacja w miejscu:**
  - trzy kolejne tematy DATA z różnymi wartościami i jeden STALE: wskaźniki wszystkich czterech wykresów te same, a liczba obiektów w drzewie kafla (rekurencyjnie) niezmieniona;
  - po każdym temacie punkty serii i napisy zgodne z danymi;
  - znacznik nieaktualności widoczny tylko w STALE.
- **Krótka historia:** 3 punkty CPU `[10, 20, 30]` dają punkty 57–59 równe 10, 20, 30, a 0–56 `LV_CHART_POINT_NONE`. Temperatura 10 w historii daje w serii 20 (dolna granica zakresu).
- **Bez czujnika:** `temperature: null` daje `—`, ukryty wykres temperatury i widoczny napis „Brak czujnika temperatury”. Powrót czujnika pokazuje wykres i ukrywa napis, a wskaźnik wykresu jest ten sam.
- **Pozostałe przypadki brzegowe:**
  - `disk: null` daje `—`, pasek 0 i `brak danych`;
  - `swap_total` 0 daje `swap —`;
  - `top_cpu` z `cpu_pct` 0 daje `<1%`;
  - pusta `top_cpu` daje `—` w pierwszym wierszu i ukryte pozostałe;
  - nazwa procesu z 47 znaków ma tryb wielokropka i szerokość 148.
- **Stany:**
  - temat `error` bez danych, z komunikatem `Brak odczytu /proc/stat`: karta niedostępności z „Komputer” i komunikatem, `ds_scr_system_chart(DS_SCR_SYSTEM_CPU) == NULL`;
  - powrót do DATA tworzy wykresy;
  - model bez tematu `system` (starszy daemon): „Brak danych o komputerze”, bez wykresów.
- **Blokada i rozłączenie:**
  - temat `session` `locked`: wykresów nie ma, napis „Brak danych o komputerze”;
  - po odblokowaniu i snapshot z próbką karty wracają;
  - rozłączenie działa tak samo.
- **Karuzela** (`tests/test_main.c`, `tests/test_ui_shell.c`): rejestracja siedmiu ekranów, `ds_ui_screen_name(DS_SCR_SYSTEM)` to „Komputer”, przewijanie z Makr prowadzi do „Komputer”, a z „Komputer” do Startu.
- **Zrzuty:**
  - `scr_system`: próbka D2;
  - `scr_system_start`: pierwszy odczyt (CPU i sieć `—`, historie z jednym punktem, `top_cpu` puste, pamięć, temperatura, dysk i top RAM z próbki);
  - `scr_system_no_sensor`: próbka D2 z `temperature: null`, `disk: null`, `top_cpu: []` i `swap_total_bytes: 0`;
  - każdy nowy PNG obejrzany przed commitem: nic się nie nachodzi i nie wychodzi poza karty, gradient widoczny pod liniami, linie podziału nie dominują.
- **Istniejące zrzuty:**
  - przegenerowane z `DS_UPDATE_SNAPSHOTS=1`;
  - porównanie pikseli starej i nowej wersji pokazuje zmiany wyłącznie w wierszach y ≥ 460, np. skrypt Pillow uruchomiony przez `uv run --no-project --with pillow==11.3.0 python -I <skrypt>` ze skryptem w katalogu tymczasowym (nie w repo);
  - inna zmiana to sygnał do zatrzymania i zgłoszenia.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, zrzuty obejrzane i porównane, web (`tools/web-smoke.sh`) i firmware się budują
- [ ] Przegląd głęboki
- [ ] Commit `feat(ui): ekran Komputer`

---

## Kroki użytkownika

### K1. Akceptacja zrzutów (przed wgraniem)

Sesja pokazuje `scr_system.png`, `scr_system_start.png` i `scr_system_no_sensor.png` z gałęzi etapu display. Poprawki wyglądu wracają do E2 przed W.

### W. Wgranie i weryfikacja z użytkownikiem (Latitude)

1. Zadania scalone na gałęziach etapu. Główne checkouty obu repo przełączone na `feat/staty-komputera` (jak w E6), potem `uv sync`, `uv run deskstation install-service` i przebudowa `build-web` w głównym checkoucie display. Config bez zmian.
2. Firmware: `cmake --build firmware/build -j8`, zatrzymanie usługi, `idf.py -C firmware -B firmware/build -p /dev/ttyACM0 flash`, start usługi.
3. Weryfikacja ręczna (tabela niżej) przez ekran. Wyniki trafiają do `docs/verification.md`, sekcja „Komputer”, kolumna `jdud-Latitude-5420`.
4. Scalenie obu repo do `main` po decyzji użytkownika, `stable` = `main`, wypchnięcie; główne checkouty z powrotem na `main`; `CLAUDE.md` obu repo z wynikiem etapu i krokami dla pc30:
   - `git pull` w obu repo, `uv sync`, `install-service`;
   - przebudowa `build-web`, a firmware tylko, jeśli płytka jest przy pc30.

## Weryfikacja ręczna

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | Zrzuty z K1 | zaakceptowane przez użytkownika |
| 2 | `uv run deskstation doctor` | ✔ „statystyki komputera: temperatura CPU: coretemp: Package id 0; sieć: …; dysk /: …%” |
| 3 | Ekran „Komputer” (między Claude a Muzyką) zaraz po restarcie usługi | wykresy wypełniają się od prawej, pełne po ok. 2 min; CPU i sieć `—` tylko przez pierwsze 2 s |
| 4 | Wartości wobec poleceń | RAM ≈ `free -h` (total − available), swap jak w `free -h`; dysk = `df -h /` (Użyte, Rozmiar, Uż%); temperatura ≈ `sensors coretemp-isa-0000` (Package id 0) |
| 5 | Zwykła praca, np. przebudowa `build-web` w display | skok wykresu CPU, kompilator na liście top CPU, temperatura rośnie |
| 6 | Film w Chrome | ruch na wykresie sieci, skala rośnie, a po filmie wraca w ciągu 2 min |
| 7 | Top RAM wobec Monitora systemu | ta sama kolejność największych (suma procesów o tej samej nazwie) |
| 8 | Super+L, potem odblokowanie | przy blokadzie przyciemniony zegar; po odblokowaniu wykresy bez przerwy z okresu blokady |
| 9 | Restart usługi | wykresy zaczynają od pustych (bez danych sprzed restartu) |
| 10 | Wersja web (`uv run deskstation ui`) | to samo co płytka |
| 11 | Płytka na ekranie „Komputer” przez kilka minut | przewijanie karuzeli i dotyk płynne, bez zacięć co 2 s, bez zerwań łącza |

## Pokrycie decyzji

| Decyzja | Zadania |
|---|---|
| 1. Metryki (CPU, RAM ze swapem, temperatura, sieć, dysk, procesy) | D1, D2, E1, E2 |
| 2. Ekran „Komputer”, siódmy w karuzeli | E2, W |
| 3. Co 2 s, ostatnie 2 min (60 punktów) | D2, E1, E2 |
| 4. Linia z gradientem | E2, K1 |
| 5. Dwie listy procesów (CPU, RAM) | D1, D2, E1, E2 |
| Ustalenia 1–2 (źródło, czujniki, definicje) | D1, D2 |
| Ustalenie 3 (jednostki) | E1, E2 |
| Ustalenie 4 (temat ulotny, `health`) | D2 |
| Ustalenie 5 (prywatność) | D2, E2 |
| Ustalenie 6 (skala sieci) | E1, E2 |
| Ustalenie 7 (bez configu, `doctor`) | D1, D2 |
| Weryfikacja ręczna | K1, W |
