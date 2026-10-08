# Deskstation v2: ekran na ESP32-S3 przez USB, plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ekran Deskstation na płytce Waveshare ESP32-S3-Touch-LCD-7 z tym samym kodem ekranu co wersja web. Płytka łączy się z daemonem komputera, do którego jest wpięta, wyłącznie kablem USB.

**Architecture:**
- **Daemon:** `ClientConnection` dostaje transport.
  - WebSocket i port szeregowy to dwa transporty tej samej klasy, więc bramka prywatności jest jedna.
  - Nowy pakiet `deskstation.usblink` wykrywa płytkę w sysfs i otwiera `/dev/ttyACM*`.
  - Uzgadnia połączenie i prowadzi sesję po ramkach (COBS, CRC-32): tekst protokołu, okładka, puls i koniec sesji.
- **Display:**
  - nowa warstwa `src/link` (ramki i łącze, niezależne od platformy, testowane na hoście);
  - projekt ESP-IDF w `firmware/`, który kompiluje te same `model`, `app`, `ui`, `assets` i `link`.

  Zależne od płytki są tylko:
  - panel RGB, dotyk GT911 i ekspander CH422G;
  - port USB-Serial-JTAG z zadaniem odbioru;
  - czas z tematu `clock`.

**Tech Stack:**
- **daemon:** Python 3.12 jak dotąd, bez nowych zależności. Port obsługuje stdlib: `os`, `termios`, `fcntl`, pętla asyncio bez wątków.
- **display:**
  - C11 i CMake jak w ekranie web;
  - ESP-IDF v6.1 (tag `v6.1`, najnowsze stabilne wydanie z 2026-08-27);
  - komponenty z ESP Component Registry, przypięte w `firmware/dependencies.lock`:
    - `lvgl/lvgl` 9.6.0, ta sama wersja co FetchContent;
    - `espressif/esp_lcd_touch_gt911` 1.2.1;
    - `espressif/cjson` 1.7.19, ta sama wersja co host;
  - sterowniki z ESP-IDF: `esp_lcd` (panel RGB), `esp_driver_i2c` (nowe API `i2c_master`), `esp_driver_usb_serial_jtag`.

**Spec:** `docs/superpowers/specs/2026-10-06-display-esp-design.md` (decyzje 1–5). Do tego spec ekranu web, spec daemona §5, §6 i §9 oraz `protocol/schema.json`. Stan prac i ustalenia: `CLAUDE.md` obu repo.

## Global Constraints

- **Repozytoria i gałęzie:**
  - daemon: `~/Desktop/deskstationv2/daemon`, gałąź etapu `feat/ekran-usb` od `main`;
  - display: `~/Desktop/deskstationv2/display`, gałąź etapu `feat/esp` od `main`;
  - zadania równoległe w worktree `.worktrees/<nazwa>` swojego repo, scalane do gałęzi etapu po przeglądzie;
  - główny checkout daemona zostaje na `main`, bo działa z niego usługa użytkownika;
  - worktree etapu daemona: `.worktrees/ekran-usb` (gałąź `feat/ekran-usb`). Do scalenia display konfiguruje `-DDS_PROTOCOL_DIR=/home/pc30/Desktop/deskstationv2/daemon/.worktrees/ekran-usb/protocol` (próbki łącza z D1).
- **Po każdym zadaniu zielone:**
  - **daemon:** `uv run pytest -q`, `uv run mypy`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, `cd extensions && node --test`. `protocol/schema.json` aktualny (`tests/test_schema.py`).
  - **display:**
    - `cmake --build build-host -j8 && ctest --test-dir build-host --output-on-failure`;
    - `cmake --build build-web -j8` i `tools/web-smoke.sh`;
    - od zadania E5 także firmware: `cmake --build firmware/build -j8` po `. ~/esp/esp-idf/export.sh`.
- **Kompilacja display:**
  - jak w ekranie web: `-std=c11 -Wall -Wextra -Werror -Wshadow` dla naszych źródeł, testy host z ASan i UBSan;
  - w firmware te same flagi dla naszych źródeł. Ostrzeżenia ESP-IDF, LVGL i komponentów nie są błędami.
- **Styl:**
  - jak w ekranie web: prefiks `ds_`, para `.h`/`.c`, komentarze po polsku, identyfikatory po angielsku;
  - Python jak w repo daemona.
- **Commity:** po polsku (`feat(…): …`), z liniami atrybucji podanymi w sesji (`Co-Authored-By`, `Claude-Session`), `git add` z jawnymi ścieżkami.
- **TDD bez kodu w planie:** testy akceptacyjne najpierw jako czerwone, potem kod. Wiążące są:
  - dosłowne wartości w tym planie (nazwy, sygnatury, stałe, kody, układ bajtów);
  - kontrakt łącza poniżej, bo opiera się na nim drugie repo.
- **Testy daemona:**
  - nie otwierają prawdziwego `/dev/ttyACM*` i nie czytają prawdziwego `/sys/class/tty` (strażnik autouse z zadania D3);
  - porty to pary pseudo-terminali, a sysfs to drzewo w `tmp_path`.
- **Testy display** nie łączą się z daemonem ani z siecią. Wyjątek: FetchContent i rejestr komponentów ESP przy pierwszej konfiguracji.
- **Prywatność:**
  - ESP dostaje dane wyłącznie przez tę samą bramkę co WebSocket. Poza `active` i po utracie łącza nie pokazuje treści, a model jest wyczyszczony.
  - Logi łącza w daemonie i na ESP tylko ze stałych (zdarzenie, port, kody, liczby), nigdy z treścią ramek.
  - Wersja firmware w `health` i logach przechodzi przez filtr: ASCII 0x20–0x7E, najwyżej 32 znaki.
- **Komunikaty błędów w daemonie** tylko ze stałych (usługa, kod, klasa wyjątku), jak w M2–M7.
- **Czego agenci nie robią:**
  - nie czytają `~/.config/deskstation/`;
  - nie zmieniają configu użytkownika bez prośby;
  - nie wykonują poleceń z `sudo` (kroki użytkownika);
  - nie wgrywają firmware poza sesją na Latitude z płytką (K3).
- **Instalacje w katalogu domowym** (ESP-IDF v6.1 w `~/esp/esp-idf`, narzędzia w `~/.espressif`) tylko po K1.
- **Maszyna z minikube (pc30):**
  - budowanie najwyżej `-j8`;
  - firmware przez `cmake --build firmware/build -j8`, nie gołe `idf.py build`, które bierze wszystkie 32 rdzenie;
  - bez testów obciążeniowych.
- **Przeglądy:**
  - po każdym zadaniu implementer, potem jeden łączony przegląd zgodności i jakości;
  - przegląd głęboki dla D2 (transport klienta), D4 (sesja USB) i E2 (łącze w C);
  - E6 to uruchomienie na sprzęcie z użytkownikiem.

## Kontrakt łącza USB (wersja 1)

Wiąże zadania D1, D4, E1, E2 i E5. Liczby całkowite są little-endian.

### Ramka

- **Bajty przed kodowaniem:** `typ (1 B) | dane (N B) | CRC-32 (4 B)`. CRC-32/ISO-HDLC (jak `zlib.crc32`) liczone z bajtów `typ | dane`.
- **Kodowanie:** COBS (Cheshire–Baker, bloki do 254 bajtów danych), po zakodowanej ramce bajt `0x00`.
- **Dekodowanie** bajtów między kolejnymi `0x00`, w tej kolejności:
  1. odcinek pusty jest pomijany bez błędu;
  2. odcinek dłuższy niż `M + 5 + ⌈(M + 5) / 254⌉ + 1` bajtów daje błąd `too_long`. Dekoder odrzuca bajty do najbliższego `0x00` i ich nie przechowuje. `M` to limit danych dekodera;
  3. niepoprawny COBS (blok sięga poza koniec odcinka) daje `cobs`;
  4. mniej niż 5 bajtów po dekodowaniu daje `short`;
  5. zła suma daje `crc`;
  6. więcej niż `M` bajtów danych daje `too_long`.
- **Limit `M`:**
  - daemon (ramki od ESP): 262 144 B;
  - ESP (ramki od daemona): 2 097 152 + 1024 B.
- **Ramka bez błędu, ale z nieznanym typem albo złym układem danych** jest pomijana i nie liczy się do błędów. `hello_device` o złym układzie albo znaczniku oznacza brak uzgodnienia.

| Typ | Nazwa | Kierunek | Dane |
|---|---|---|---|
| `0x01` | `hello_device` | ESP → daemon | `"DSKS"` (4 B ASCII), wersja łącza u8 = 1, numer próby u32, wersja firmware (ASCII 0x20–0x7E, 1–32 B) |
| `0x02` | `hello_reply` | daemon → ESP | status u8 (0 `ok`, 1 `busy`, 2 `version`), numer próby u32 (z `hello_device`) |
| `0x10` | `text` | oba | jedna wiadomość protokołu jako JSON w UTF-8, najwyżej 262 144 B (te same typy co WS) |
| `0x20` | `art_request` | ESP → daemon | numer prośby u32 |
| `0x21` | `art_reply` | daemon → ESP | numer prośby u32, status u16 (200, 404, 423, 502), długość typu u8, typ (ASCII; przy 200 `image/jpeg` albo `image/png`, przy innych pusty), bajty obrazu (tylko przy 200, najwyżej 2 097 152 B) |
| `0x30` | `ping` | daemon → ESP | numer u32 |
| `0x31` | `pong` | ESP → daemon | numer u32 z pingu |
| `0x40` | `end` | daemon → ESP | kod u16 (4001 zatrzymanie daemona, 1011 błąd wewnętrzny, 1006 brak pongu albo postępu zapisu, 1002 zepsute ramki, 1009 przepełnienie bufora) |

### Czasy i liczniki

| Co | Wartość |
|---|---|
| Wyszukiwanie portów przez daemona | co 2 s |
| Oczekiwanie daemona na `hello_device` po otwarciu portu | 3 s (daemon w tym czasie nic nie wysyła) |
| Kolejne próby portu bez uzgodnienia (także po `busy` i `version`) | po 5, 10, 30 i 60 s. Potem port jest ignorowany do zniknięcia urządzenia z sysfs (nowe wpięcie to nowy `devnum`) albo restartu daemona. Rozłączenie aktywnej płytki zeruje liczniki pozostałych portów |
| Ping daemona | co 2 s od uzgodnienia. Następny dopiero po pongu poprzedniego |
| Brak pongu | 5 s od chwili, gdy bajty pingu trafiły do portu |
| Brak postępu zapisu daemona | 5 s przy niepustym buforze |
| Bufor wyjściowy daemona | 512 KiB, bez ramki okładki w trakcie wysyłki. Okładka trafia do bufora dopiero, gdy jest pusty |
| `hello_device` z ESP | co 1 s w trakcie łączenia, każde poprzedzone bajtem `0x00` (domyka śmieci, np. logi ROM przy starcie) |
| ESP bez bajtów od daemona | 5 s, potem rozłączenie z kodem 1006 |
| Zepsute ramki | po uzgodnieniu 5 w ciągu 10 s rozłącza (ESP: kod 1002). Przed uzgodnieniem są pomijane bez liczenia |
| Kolejka wyjściowa ESP | 64 KiB, przepełnienie rozłącza z kodem 1011 |
| Oczekujące prośby o okładkę na ESP | najwyżej 4 |

### Uzgodnienie i sesje

1. **Daemon po otwarciu portu tylko czyta.** Pierwsze poprawne `hello_device`:
   - **wersja łącza ≠ 1:** `hello_reply(version)`, port zamknięty, `health.display_usb.problem = "version"`, kolejne próby według tabeli;
   - **inna płytka już połączona:** `hello_reply(busy)`, port zamknięty, kolejne próby według tabeli;
   - **w pozostałych przypadkach:** `hello_reply(ok, numer próby)`, port przechodzi w tryb wyłączny (`TIOCEXCL`) i rusza nowa sesja: `ClientConnection` z transportem USB (`hello`, `snapshot`, dalej jak w WS).
2. **`hello_device` w trakcie sesji:**
   - z tym samym numerem próby: znowu `hello_reply(ok)`, sesja bez zmian (zdublowane powitania z bufora USB);
   - z innym numerem: bieżąca sesja kończy się bez ramki `end`, nowa rusza jak w punkcie 1.
3. **Koniec sesji:**
   - kończy ją zamknięcie przez hub, brak pongu, brak postępu zapisu, przepełnienie bufora albo seria zepsutych ramek. Daemon dopisuje wtedy `end` z kodem do bufora, a port zostaje otwarty i czeka na `hello_device`;
   - błąd portu albo zniknięcie urządzenia zamyka port bez `end`.
4. **ESP:** `ds_link_connect` zwiększa numer próby (start losowy po włączeniu) i wysyła powitania aż do `hello_reply` z tym numerem:
   - `ok`: połączenie otwarte;
   - `busy`: zamknięcie z kodem 4002;
   - `version`: zamknięcie z kodem 4003.

   Odpowiedzi z innym numerem są pomijane.
5. **Okładka (daemon):**
   - prośby obsługiwane po kolei;
   - poza `active` od razu `art_reply(423)`;
   - inaczej `MediaArt.get()`: błąd daje status z `ArtError` (404 albo 502), sukces daje 200 z typem i bajtami;
   - stan sesji sprawdzany jeszcze raz w chwili wpisania ramki do bufora: poza `active` 423.

## Review Focus

1. **Prywatność przez kabel:**
   - ta sama bramka co WS;
   - wiadomość budowana i wpisana do bufora portu bez `await` pomiędzy (fail-closed jak §6 specu daemona);
   - przy zatrzymaniu ostatni snapshot bez treści i `end`;
   - okładka sprawdzana w chwili wysyłki;
   - ESP po utracie łącza czyści model od razu.

   Test: zadania D2, D4, E2.
2. **Odporność ramek:**
   - dowolne bajty wejściowe nie wywracają dekodera i nie wychodzą poza bufor (ASan);
   - po śmieciach następna poprawna ramka jest odczytana;
   - implementacje w Pythonie i C dają te same bajty dla tych samych próbek.

   Test: zadania D1, E1.
3. **Obce urządzenia `303a:1001`:**
   - przed poprawnym `hello_device` daemon nie zapisuje do portu ani jednego bajtu;
   - próby są ograniczone (tabela);
   - tryb wyłączny włącza się dopiero po uzgodnieniu.

   Test: zadanie D4.
4. **Ponowne łączenie:**
   - po restarcie i zabiciu daemona, resecie ESP, odłączeniu kabla i przy duplikatach powitań połączenie wraca samo;
   - duża ramka okładki nie zrywa pulsu;
   - żadna strona nie zostaje w stanie „połączony” z martwym łączem.

   Test: zadania D4, E2, E6.
5. **Pamięć ESP:**
   - model i stan statyczny `ds_core` w PSRAM;
   - JPEG skalowany bez bufora całego obrazu;
   - zapas wewnętrznej DRAM.

   Test: zadania E3, E5, E6.
6. **WebSocket bez zmian:** istniejące testy klientów przechodzą bez zmian, z jednym wyjątkiem z zadania D2.

---

## File Structure

**daemon** (`~/Desktop/deskstationv2/daemon`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `src/deskstation/usblink/__init__.py`, `frames.py` | D1 | ramki: COBS, CRC-32, typy, układ danych, dekoder |
| `protocol/samples/usb/frames.json` | D1 | próbki bajtów łącza (źródło prawdy dla testów C) |
| `src/deskstation/api/transport.py` (nowy), `src/deskstation/api/clients.py` | D2 | `ClientTransport`, `WsTransport`, `ClientHub.serve` |
| `src/deskstation/usblink/port.py`, `scan.py` | D3 | port szeregowy na deskryptorze, wyszukiwanie w sysfs |
| `tests/helpers/serial.py`, `tests/conftest.py` | D3 | para pseudo-terminali, atrapa sysfs, strażnik autouse |
| `src/deskstation/usblink/session.py`, `transport.py`, `link.py` | D4 | sesja na porcie, `UsbTransport`, `UsbDisplayLink` |
| `src/deskstation/config.py`, `config.example.yaml` | D4 | `DisplayUsbConfig` (`display_usb.enabled`) |
| `src/deskstation/sources/health.py`, `protocol/schema.json`, `protocol/samples/*health*`, `snapshot_*.json` | D4 | `DisplayUsbHealth`, `health.display_usb` |
| `src/deskstation/app.py` | D4 | wspólny `MediaArt`, start i zatrzymanie łącza, `health` |
| `src/deskstation/doctor.py` | D5 | linie „ekran USB” |
| `docs/setup.md`, `docs/verification.md` | D5 | reguła udev, wgrywanie, rozwiązywanie problemów, lista weryfikacji |

**display** (`~/Desktop/deskstationv2/display`):

| Plik | Zad. | Odpowiedzialność |
|---|---|---|
| `src/ui/ds_art.{h,c}`, `tests/test_art.c` | E3 | JPEG skalowany w trakcie dekodowania, limity zależne od platformy |
| `cmake/ds_sources.cmake`, `src/main/ds_main.{h,c}`, `src/platform/web/main_web.c`, `tests/test_main.c` | E4 | wspólna lista źródeł, wspólny start ekranu |
| `src/link/ds_link_frame.{h,c}`, `tests/test_link_frame.c`, `tests/support/ds_hex.{h,c}` | E1 | ramki w C, zgodne z próbkami daemona |
| `src/link/ds_link_port.h`, `src/link/ds_link.{h,c}`, `src/link/ds_net_usb.c`, `tests/support/ds_fake_port.{h,c}`, `tests/test_link.c` | E2 | łącze (uzgodnienie, puls, okładka) i `ds_net` przez łącze |
| `src/platform/ds_net.h`, `src/platform/web/ds_net_web.c`, `tests/support/ds_fake_net.*`, `src/app/ds_app.*` | E2 | `ds_net_needs_token`, `ds_net_poll`, `ds_app` bez tokenu |
| `firmware/**`, `src/lv_conf.h`, `.gitignore`, `README.md`, `CLAUDE.md` | E5 | projekt ESP-IDF, płytka, port USB, platforma ESP |

## Kolejność i równoległość

```
Fala 1:  D1 ramki (Py) ║ D2 transport klienta ║ D3 port i sysfs ║ E3 okładka bez bufora ║ E4 wspólny start
Fala 2:  D4 sesja USB i wpięcie (po D1, D2, D3) ║ E1 ramki w C (po D1)
Fala 3:  D5 doctor i dokumentacja (po D4) ║ E2 łącze w C (po E1, E4)
Fala 4:  E5 firmware (po E2, E3, E4 i K1)
Potem:   K2 (Latitude) ──► E6 = K3: wgranie i weryfikacja w sesji na Latitude ──► scalenie obu repo
```

- Zadania daemona i display nie mają wspólnych plików. Jedyny styk to `protocol/samples/usb/frames.json`: E1 czyta go przez `DS_PROTOCOL_DIR` z worktree D1 albo z gałęzi `feat/ekran-usb`.
- W fali 1 w daemonie wspólne są tylko `tests/conftest.py` (D3) i `tests/api/test_server.py` (D2): różne miejsca plików.
- W display wspólne są `CMakeLists.txt` (zwarte bloki) i `CLAUDE.md`. E4 przenosi listę źródeł do `cmake/ds_sources.cmake`, więc E3 dopisuje swoje pliki tam, gdzie będą po scaleniu: przy konflikcie wygrywa układ z E4.

---

## Zadania daemona

### Zadanie D1: Ramki łącza w Pythonie i wspólne próbki

**Repo:** daemon. **Wymaga:** —. **Files:** Create `src/deskstation/usblink/__init__.py`, `src/deskstation/usblink/frames.py`, `protocol/samples/usb/frames.json`, `tests/usblink/__init__.py`, `tests/usblink/test_frames.py`.

**Interfaces (`deskstation.usblink.frames`):**
- Stałe:
  - `MAGIC = b"DSKS"`, `LINK_VERSION = 1`;
  - `MAX_TEXT_BYTES = 262_144`, `MAX_ART_BYTES = 2_097_152`;
  - `DAEMON_MAX_PAYLOAD = 262_144` (limit dekodera daemona);
  - `DEVICE_MAX_PAYLOAD = 2_097_152 + 1024` (limit dekodera ESP, do próbek i testów).
- Typy:
  - `class FrameType(IntEnum)`: `HELLO_DEVICE = 0x01`, `HELLO_REPLY = 0x02`, `TEXT = 0x10`, `ART_REQUEST = 0x20`, `ART_REPLY = 0x21`, `PING = 0x30`, `PONG = 0x31`, `END = 0x40`;
  - `class HelloStatus(IntEnum)`: `OK = 0`, `BUSY = 1`, `VERSION = 2`.
- Kodowanie i dekodowanie:
  - `def encode_frame(frame_type: int, payload: bytes) -> bytes` daje ramkę zakodowaną COBS z końcowym `0x00`;
  - `@dataclass(frozen=True) class Frame: type: int; payload: bytes`;
  - `@dataclass(frozen=True) class FrameError: kind: Literal["too_long", "cobs", "short", "crc"]`;
  - `class FrameDecoder` z `__init__(self, max_payload: int)` i `feed(self, data: bytes) -> list[Frame | FrameError]`.
- Układ danych: `@dataclass(frozen=True)` z metodami `pack() -> bytes` i `@classmethod unpack(cls, payload: bytes) -> Self | None` (None przy złym układzie):
  - `HelloDevice(link_version: int, attempt: int, firmware: str)`: `unpack` sprawdza też znacznik `DSKS`;
  - `HelloReply(status: int, attempt: int)`;
  - `ArtRequest(seq: int)`;
  - `ArtReply(seq: int, status: int, content_type: str, data: bytes)`;
  - `Ping(seq: int)`, `Pong(seq: int)`, `End(code: int)`.

**Wymagania:**
1. Ramka, kolejność kontroli przy dekodowaniu i układ danych dokładnie według „Kontraktu łącza”.
2. `feed` nigdy nie rzuca wyjątku. Dane mogą przychodzić w dowolnych kawałkach, także po jednym bajcie, a wynik jest ten sam.
3. Bez pętli bajt po bajcie w Pythonie: podział po `0x00` i wycinki. Ramkę 2 MiB koduje się i dekoduje w mniej niż 0,2 s na pc30.
4. `HelloDevice.firmware` przy `pack` i `unpack`:
   - tylko ASCII 0x20–0x7E, 1–32 B;
   - inne znaki albo długość dają `None` przy `unpack` i `ValueError` przy `pack`.
5. Plik `protocol/samples/usb/frames.json` ma trzy sekcje:
   - **`encode`:** lista `{name, type, payload_hex, frame_hex}`. Musi objąć:
     - każdy typ;
     - dane z bajtami `0x00`;
     - dane o długości 0, 253, 254, 255 i 508 B;
     - tekst 300 B.
   - **`decode`:** lista `{name, max_payload, stream_hex, expect}`, gdzie `expect` to lista `{type, payload_hex}` albo `{error}`. Musi objąć:
     - dwie ramki w jednym strumieniu;
     - zera na początku (pomijane);
     - śmieci przed ramką: tekst `ESP-ROM:esp32s3\r\n` bez `0x00`, sklejony z następną ramką, po nim poprawna ramka;
     - każdy rodzaj błędu;
     - `too_long` z małym `max_payload`.
   - **`payloads`:** lista `{name, type, fields, payload_hex}` dla każdej struktury z „Interfaces”:
     - `hello_device` z `attempt = 305419896` i `firmware = "0.1.0"`;
     - `art_reply` 200 z typem i trzema bajtami obrazu;
     - `art_reply` 423 bez typu i danych;
     - `end` 4001.

**Testy akceptacyjne:**
- **Próbki:**
  - każdy przypadek `encode` daje `frame_hex`;
  - każdy `decode` daje dokładnie `expect`;
  - każdy `payloads` pakuje się do `payload_hex` i rozpakowuje do `fields`.
- **Ten sam strumień w kawałkach:** całość, po jednym bajcie i w losowych kawałkach (stałe ziarno) daje ten sam wynik.
- **Przejście w obie strony:** 2000 losowych ramek (stałe ziarno) z danymi z dużą liczbą zer koduje się i dekoduje bez zmian.
- **Odporność:** 10 000 losowych strumieni (stałe ziarno) przechodzi przez `feed` bez wyjątku. Po każdym strumieniu dopisane `0x00` i poprawna ramka dają tę ramkę na końcu wyniku.
- **Limit:** odcinek dłuższy niż limit daje jeden `too_long`, a pamięć dekodera nie rośnie ponad limit (atrybut z rozmiarem bufora).
- **Wydajność:** ramka 2 MiB kodowana i dekodowana w mniej niż 0,2 s.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, próbki zapisane i sprawdzone
- [ ] Przegląd
- [ ] Commit `feat(usblink): ramki łącza USB i próbki bajtów`

### Zadanie D2: Transport klienta

**Repo:** daemon. **Wymaga:** —. **Przegląd głęboki.** **Files:** Create `src/deskstation/api/transport.py`, `tests/api/test_transport.py`; Modify `src/deskstation/api/clients.py`, `tests/api/test_server.py` (tylko konstrukcja `ClientConnection` w `test_serve_cancelled_twice_still_closes_subscriptions`).

**Interfaces:**
- `class ClientTransport(Protocol)`:
  - `closed: bool` (właściwość);
  - `close_code: int | None` (właściwość);
  - `async def send_text(self, data: str) -> None`. Bajty trafiają do bufora transportu przed pierwszym `await`. Zamknięty transport daje `ConnectionError`;
  - `def receive(self) -> AsyncIterator[str | bytes]`: tekst albo bajty (WS BINARY). Kończy się przy zamknięciu;
  - `async def close(self, code: int, message: bytes = b"") -> None`.
- `class WsTransport` (owija `web.WebSocketResponse`, zachowanie jak dziś).
- `ClientConnection(hub: ClientHub, transport: ClientTransport)`.
- `async def ClientHub.serve(self, transport: ClientTransport) -> None`:
  - rejestruje połączenie i obsługuje je do końca;
  - przy `closing` od razu `close(SESSION_ENDED_CODE)`.

  `ClientHub.handle(request)` przygotowuje WS i woła `serve(WsTransport(ws))`.

**Wymagania:**
1. Logika `ClientConnection` (hello, snapshot, forwardery, akcje, `_guard`, `end_session`) zostaje bez zmian, tylko na transporcie.
2. Zachowanie WS bez zmian:
   - te same ramki, kody zamknięcia i limity;
   - `close_all` obejmuje każde połączenie niezależnie od transportu.
3. Komentarz w `transport.py` opisuje kontrakt fail-closed z §6 specu daemona. Transport, który nie wpisuje bajtów do bufora przed pierwszym `await`, łamie bramkę.

**Testy akceptacyjne:**
- Wszystkie istniejące testy przechodzą. Jedyna zmiana to `ClientConnection(harness.hub, WsTransport(...))` w `test_serve_cancelled_twice_still_closes_subscriptions`.
- Atrapa transportu w pamięci, która zapisuje stan `hub.active()` w chwili zapisu do bufora:
  - kolejność `hello`, `snapshot`;
  - akcja z wynikiem;
  - blokada daje snapshot bez treści;
  - `close_all` daje snapshot bez treści i `close(4001)`;
  - bajty od klienta dają `error` `bad_message`.
- **Fail-closed:** wiadomość zbudowana przy `active`, potem blokada. W atrapie nie ma wiadomości z treścią zapisanej po zmianie stanu. Atrapa sprawdza, że zapis nastąpił w tym samym kroku pętli co budowa.
- **`serve` w trakcie `closing`:** od razu `close(4001)`, bez `hello`.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd głęboki (Review Focus 1, 6)
- [ ] Commit `refactor(api): transport klienta dla WebSocketu i USB`

### Zadanie D3: Port szeregowy i wyszukiwanie płytki

**Repo:** daemon. **Wymaga:** —. **Files:** Create `src/deskstation/usblink/port.py`, `src/deskstation/usblink/scan.py`, `tests/helpers/serial.py`, `tests/usblink/test_port.py`, `tests/usblink/test_scan.py`; Modify `tests/conftest.py`.

**Interfaces:**
- `deskstation.usblink.scan`:
  - stałe: `SYSFS_ROOT = Path("/sys")`, `DEV_ROOT = Path("/dev")`, `USB_VID = "303a"`, `USB_PID = "1001"`;
  - `@dataclass(frozen=True) class PortCandidate: path: Path; device_key: str`;
  - `def find_candidates(sysfs_root: Path = SYSFS_ROOT, dev_root: Path = DEV_ROOT) -> list[PortCandidate]`.
- `deskstation.usblink.port`:
  - `class PortError(Exception)` z atrybutem `kind: Literal["permission", "busy", "gone", "io"]`;
  - `class SerialPort` z metodami:
    - `@classmethod async def open(cls, path: Path) -> SerialPort`;
    - `async def read(self) -> bytes` (czeka na dane; EOF albo EIO dają `PortError("gone")`);
    - `def write(self, data: bytes) -> None` (bajty od razu w buforze, bez `await`);
    - `pending: int` (właściwość: bajty w buforze);
    - `last_progress: float` (czas monotoniczny ostatniego udanego zapisu do deskryptora albo opróżnienia bufora);
    - `async def drain_below(self, limit: int) -> None`;
    - `def set_exclusive(self) -> None`;
    - `def close(self) -> None`.

**Wymagania:**
1. **Wyszukiwanie:**
   - `class/tty/ttyACM*` w `sysfs_root`;
   - z dowiązania `device` katalog interfejsu, a w katalogu nadrzędnym `idVendor`, `idProduct`, `busnum` i `devnum`;
   - tylko `303a:1001`;
   - `device_key` to ścieżka urządzenia USB w sysfs z `busnum` i `devnum`, więc nowe wpięcie daje nowy klucz;
   - `path` to `dev_root / ttyACMn`;
   - brakujące pliki i zepsute dowiązania pomijane bez wyjątku.
2. **Otwarcie:**
   - `O_RDWR | O_NOCTTY | O_NONBLOCK`, termios w trybie surowym z `CLOCAL` i `HUPCL`;
   - DTR i RTS niezmieniane: jądro podnosi oba przy otwarciu i opuszcza oba przy zamknięciu, więc ESP się nie resetuje;
   - `EACCES` daje `permission`, `EBUSY` daje `busy`, brak pliku daje `gone`, reszta `io`.
3. **I/O:**
   - przez `loop.add_reader` i `add_writer`, bez wątków;
   - częściowy zapis nie gubi bajtów;
   - `close` idempotentne, zdejmuje czytnik i pisarza.
4. **`set_exclusive`:** `TIOCEXCL`. Kolejne otwarcie tego samego portu przez inny program daje `EBUSY`.
5. **Strażnik autouse w `tests/conftest.py`:**
   - `scan.SYSFS_ROOT` i `scan.DEV_ROOT` wskazują puste katalogi w `tmp_path`;
   - `SerialPort.open` ścieżki pod prawdziwym `/dev/ttyACM*` albo `/dev/ttyUSB*` kończy test błędem.
6. **`tests/helpers/serial.py`:**
   - para pseudo-terminali: ścieżka strony „płytki” i deskryptor strony testu;
   - budowniczy atrapy sysfs: urządzenie z VID, PID, `devnum` i dowiązaniem `dev_root/ttyACMn` do pseudo-terminala.

**Testy akceptacyjne:**
- **Wyszukiwanie:** atrapa sysfs z `303a:1001`, innym VID i niepełnymi wpisami daje tylko płytkę; zmiana `devnum` zmienia `device_key`.
- **Para pseudo-terminali:**
  - zapis i odczyt w obie strony;
  - zapis 2 MiB przy wolnym czytelniku dochodzi w całości;
  - `pending` maleje, a `last_progress` rośnie przy zapisie.
- **Rodzaje błędów:**
  - zamknięcie strony testu: `read` daje `gone`;
  - plik bez praw: `open` daje `permission`;
  - po `set_exclusive` drugie `open` tego samego portu daje `busy`.
- **Strażnik:** test z `/dev/ttyACM0` kończy się błędem strażnika.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd
- [ ] Commit `feat(usblink): port szeregowy i wyszukiwanie płytki w sysfs`

### Zadanie D4: Sesja USB, wykrywanie i wpięcie w daemona

**Repo:** daemon. **Wymaga:** D1, D2, D3. **Przegląd głęboki.** **Files:**
- Create: `src/deskstation/usblink/session.py`, `src/deskstation/usblink/transport.py`, `src/deskstation/usblink/link.py`, `tests/usblink/test_session.py`, `tests/usblink/test_link.py`, `tests/usblink/test_app_usb.py`.
- Modify: `src/deskstation/config.py`, `config.example.yaml`, `src/deskstation/sources/health.py`, `src/deskstation/app.py`, `protocol/schema.json`, próbki z `health` w `protocol/samples/` (`topic_health_ok.json`, `snapshot_active.json`, `snapshot_locked.json`), testy `health`.

**Interfaces:**
- `deskstation.usblink.link`:
  - `@dataclass(frozen=True) class UsbTiming`:
    - `scan_interval_s = 2.0`, `handshake_timeout_s = 3.0`;
    - `ping_interval_s = 2.0`, `pong_timeout_s = 5.0`, `write_stall_s = 5.0`;
    - `bad_frames_max = 5`, `bad_frames_window_s = 10.0`;
    - `probe_retry_s: tuple[float, ...] = (5.0, 10.0, 30.0, 60.0)`;
    - `close_flush_s = 1.0`.
  - `OUT_BUFFER_MAX = 512 * 1024`.
  - `class UsbDisplayLink`:
    - `__init__(self, hub: ClientHub, art: MediaArt, *, timing: UsbTiming = UsbTiming(), sysfs_root: Path = SYSFS_ROOT, dev_root: Path = DEV_ROOT)`;
    - `start(self) -> None`, `async close(self) -> None`;
    - `health(self) -> DisplayUsbHealth`.
- `deskstation.usblink.transport.UsbTransport` (`ClientTransport` jednej sesji).
- `deskstation.sources.health`:
  - `class DisplayUsbHealth(BaseModel)`:
    - `state: Literal["disabled", "searching", "connected"]`;
    - `port: str | None = None`;
    - `firmware: str | None = None`;
    - `since: datetime | None = None`;
    - `problem: Literal["permission", "version"] | None = None`;
  - `HealthData.display_usb: DisplayUsbHealth`;
  - `HealthSource(…, display_usb: Callable[[], DisplayUsbHealth] = …)` przebudowuje `health` po zmianie, tak jak przy rozszerzeniach.
- `deskstation.config`: `class DisplayUsbConfig(_Strict): enabled: bool = True` i `Config.display_usb: DisplayUsbConfig`.
- `Daemon`:
  - `self.media_art: MediaArt`, wspólny dla trasy HTTP i łącza;
  - `self.usb_link: UsbDisplayLink | None` (`None` przy `enabled: false`).

**Wymagania:**
1. Wykrywanie, uzgodnienie, sesje, puls, okładka, bufory i kody `end` według „Kontraktu łącza”.
2. **`UsbTransport.send_text`:**
   - koduje ramkę `text` i wpisuje ją do bufora portu bez `await`;
   - potem czeka, aż bufor spadnie poniżej 256 KiB;
   - koniec sesji przerywa czekanie z `ConnectionError`;
   - wiadomość większa niż 262 144 B jest pomijana z logiem `usb_display_message_too_large` (tylko typ wiadomości).
3. **`UsbTransport.close(code)`:** dopisuje `end(code)`. Koniec sesji czeka na wysłanie najwyżej `close_flush_s`.
4. **Daemon:**
   - `start` uruchamia łącze po starcie API;
   - `stop` zamyka je równolegle z serwerem i hubami (budżet §11 bez zmian);
   - `close_all` zostawia płytce ostatni snapshot bez treści i `end(4001)`, zanim port zostanie zamknięty.
5. **`health.display_usb`:**
   - `disabled` przy `enabled: false`, `searching` bez płytki, `connected` z portem, firmware (po filtrze) i `since`;
   - `problem = "permission"` po `PortError("permission")`, do udanego otwarcia;
   - `problem = "version"` po odmowie wersji, do uzgodnienia.
6. **Logi** tylko ze stałych:
   - `usb_display_probe`;
   - `usb_display_connected` (port, firmware);
   - `usb_display_session_ended` (port, powód z listy kodów);
   - `usb_display_handshake_failed` (port, powód `timeout`, `busy`, `version`);
   - `usb_display_port_error` (port, rodzaj).
7. **Config:**
   - `config.example.yaml` z sekcją `display_usb` i komentarzem;
   - `protocol/schema.json` i próbki z `health` zaktualizowane (testy próbek zielone).

**Testy akceptacyjne** (pseudo-terminale, atrapa sysfs, `UsbTiming` skrócone do setnych części sekundy; strona testu koduje i dekoduje ramki przez `frames.py`):
- **Uzgodnienie:**
  - płytka wysyła `hello_device`, a daemon odpowiada `hello_reply(ok, numer)`, potem `text` z `hello` i `snapshot`;
  - przed `hello_device` strona testu nie dostaje żadnego bajtu, także przy śmieciach i zepsutych ramkach.
- **Brak uzgodnienia:**
  - port zamknięty po `handshake_timeout_s`, kolejne próby po `probe_retry_s`;
  - po ostatniej próbie port nieotwierany do zmiany `device_key`;
  - przez cały czas zero zapisanych bajtów.
- **Odmowy:**
  - druga płytka dostaje `busy`, a po rozłączeniu pierwszej łączy się przy następnej próbie;
  - zła wersja daje `version` i `problem = "version"`.
- **Powitania w trakcie sesji:** zdublowane `hello_device` (ten sam numer) daje ponowne `ok` bez nowego `snapshot`; nowy numer daje nową sesję z `hello` i `snapshot`.
- **Puls:**
  - `ping` co `ping_interval_s`, `pong` utrzymuje sesję;
  - brak pongu daje `end(1006)` i koniec sesji, port otwarty;
  - nowe `hello_device` daje nową sesję.
- **Zapis:**
  - strona testu nie czyta: po `write_stall_s` koniec sesji;
  - przy zapchanym buforze ponad `OUT_BUFFER_MAX` koniec sesji z kodem 1009.
- **Zepsute ramki:** 5 zepsutych ramek w oknie po uzgodnieniu daje `end(1002)`; 4 nie rozłączają.
- **Prywatność:**
  - blokada w trakcie sesji daje `snapshot` bez treści;
  - wiadomość zbudowana przy `active` jest w buforze portu, zanim pętla obsłuży blokadę (sprawdzenie bufora tuż po pierwszym kroku coroutine `send_text`);
  - po blokadzie żadna ramka z treścią.
- **Okładka:**
  - `art_request` przy `active` daje `art_reply(200)` z typem i bajtami z atrapy HTTP;
  - poza `active` 423;
  - blokada w trakcie pobierania daje 423;
  - brak okładki 404, błąd źródła 502;
  - okładka 2 MiB dochodzi w całości, a puls w tym czasie nie zrywa sesji.
- **Zatrzymanie daemona:** strona testu dostaje snapshot bez treści, potem `end(4001)`, w budżecie zatrzymania.
- **Zniknięcie urządzenia:** zamknięcie strony testu i usunięcie wpisu z atrapy sysfs daje `state = "searching"` i log `usb_display_port_error`.
- **`health`:**
  - `connected` z portem i firmware;
  - firmware z niedozwolonymi znakami nie przechodzi uzgodnienia;
  - `permission` przy porcie bez praw;
  - `disabled` przy `display_usb.enabled: false`, a wtedy daemon nie czyta atrapy sysfs ani razu.
- **WS bez zmian:** pełny zestaw zielony.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd głęboki (Review Focus 1, 3, 4)
- [ ] Commit `feat(usblink): sesja USB z płytką ekranu i wpięcie w daemona`

### Zadanie D5: `doctor` i dokumentacja

**Repo:** daemon. **Wymaga:** D4. **Files:** Modify `src/deskstation/doctor.py`, `docs/setup.md`, `docs/verification.md`; Create `tests/test_doctor_display_usb.py` (wzór: `tests/test_doctor_extensions.py`).

**Wymagania:**
1. **Linia „ekran USB”** z `health.display_usb`, tylko gdy `health` jest `ok`:

   | Stan | Linia |
   |---|---|
   | `disabled` | ✔ „wyłączony (display_usb.enabled: false)” |
   | `searching` bez problemu | ✔ „brak podłączonej płytki” |
   | `problem = "permission"` | ✘ „brak dostępu do portu <port>: reguła udev z docs/setup.md” |
   | `problem = "version"` | ✘ „płytka z niezgodną wersją łącza: wgraj aktualny firmware” |
   | `connected` | ✔ „podłączony: <port>, firmware <wersja>, od <HH:MM>” |
2. **Linia „ekran USB: ModemManager”** (tylko przy `display_usb.enabled`):
   - ✔ „nieaktywny”, gdy `systemctl is-active ModemManager` nie zwraca `active`;
   - ✔ „reguła udev obecna”, gdy w `/etc/udev/rules.d`, `/run/udev/rules.d`, `/usr/lib/udev/rules.d` albo `/lib/udev/rules.d` jest niezakomentowany wiersz z `303a` i `ID_MM_DEVICE_IGNORE`;
   - inaczej ✘ „ModemManager może sondować płytkę: brak reguły udev (docs/setup.md)”.

   Katalogi reguł i polecenie da się podmienić w testach.
3. **`docs/setup.md`, sekcja „Ekran USB (ESP32-S3)”:**
   - plik `/etc/udev/rules.d/70-deskstation-esp.rules` z jednym wierszem:

     ```
     ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"
     ```

     oraz `sudo udevadm control --reload-rules && sudo udevadm trigger`. `uaccess` daje zalogowanemu użytkownikowi dostęp bez grupy `dialout` i bez ponownego logowania; grupa `dialout` zostaje jako zapasowa;
   - wgrywanie według §4.5 specu;
   - rozwiązywanie problemów: „Brak połączenia z daemonem” na płytce, `doctor`, `journalctl --user -u deskstation | grep usb_display`, „port zajęty” przy wgrywaniu, niezgodna wersja łącza.
4. **`docs/verification.md`, sekcja „Ekran USB (ESP)”:** tabela z „Weryfikacji ręcznej” poniżej, kolumny `jdud-Latitude-5420` i pc30.

**Testy akceptacyjne:**
- Każdy wiersz tabeli z punktu 1 na odpowiedzi `/api/v1/state` z atrapy.
- Trzy przypadki ModemManagera na atrapie katalogów i polecenia.
- Brak linii, gdy `health` nie jest `ok`.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych, dokumentacja
- [ ] Przegląd
- [ ] Commit `feat(doctor): ekran USB i dokumentacja płytki`

---

## Zadania display

### Zadanie E3: Okładka bez bufora całego obrazu

**Repo:** display. **Wymaga:** —. **Files:** Modify `src/ui/ds_art.{h,c}`; Create `tests/test_art.c`; Modify `CMakeLists.txt` (test).

**Interfaces:**
- `DS_ART_MAX_SRC_PIXELS` (JPEG) bez zmian.
- Nowe `DS_ART_MAX_PNG_PIXELS`: `#ifndef`, domyślnie `1024u * 1024u`; firmware ustawia `262144u`.
- W buildzie testów (`DS_PLATFORM_HOST`):
  - `size_t ds_art_peak_bytes(void)`;
  - `void ds_art_reset_peak(void)`.

  Licznik szczytu własnych alokacji `ds_art`, łącznie z wynikiem.

**Wymagania:**
1. **JPEG, gdy źródło ma obie strony ≥ rozmiaru celu:**
   - blok MCU z TJpgDec idzie od razu do akumulatorów wierszy celu, bez bufora całego obrazu;
   - LVGL ma `JD_USE_SCALE 0` na stałe, więc skalowanie dzieje się w wywołaniu zwrotnym wyjścia;
   - ta sama średnia z obszaru co dotąd, z tymi samymi granicami całkowitymi i tym samym zaokrągleniem: wynik identyczny bajt w bajt.
2. **JPEG mniejszy od celu w którejś osi:** dotychczasowa ścieżka z pełnym buforem (najwyżej 240×240×3 B).
3. **PNG:** bez zmian w algorytmie, limit `DS_ART_MAX_PNG_PIXELS` sprawdzany przed dekodowaniem.

**Testy akceptacyjne:**
- **Identyczny wynik** dla:
  - `tests/fixtures/art_baseline.jpg`;
  - trzech JPEG generowanych w teście z tablic (241×240, 640×427, 1024×1024).

  CRC-32 pikseli wyniku jest równe sumom zapisanym w teście, policzonym na kodzie przed zmianą (krok czerwony to test z sumami przy starym kodzie: przechodzi, potem test szczytu jest czerwony).
- **Szczyt alokacji:**
  - JPEG 640×640: `ds_art_peak_bytes()` ≤ 262 144 B;
  - JPEG 1024×1024: ≤ 262 144 B;
  - JPEG 200×200: ≤ 393 216 B.
- **PNG ponad limit** (limit ustawiony w teście na 64×64) daje NULL bez alokacji obrazu.
- **Zrzuty `scr_music*` bez zmian.**

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd
- [ ] Commit `perf(ui): okładka JPEG skalowana w trakcie dekodowania`

### Zadanie E4: Wspólna lista źródeł i wspólny start

**Repo:** display. **Wymaga:** —. **Files:** Create `cmake/ds_sources.cmake`, `src/main/ds_main.{h,c}`, `tests/test_main.c`; Modify `CMakeLists.txt`, `src/platform/web/main_web.c`, `CLAUDE.md`.

**Interfaces:**
- `cmake/ds_sources.cmake` ustawia `DS_CORE_SOURCES` (ścieżki względem korzenia repo) dla `model`, `assets`, `ui`, `app` i `main`. Używa go `CMakeLists.txt`, a w zadaniu E5 komponent firmware.
- `src/main/ds_main.h`:
  - `typedef void (*ds_main_model_hook_t)(const ds_model_t *m, uint32_t changed);`
  - `void ds_main_start(lv_display_t *disp, ds_main_model_hook_t hook);`

**Wymagania:**
1. `ds_main_start` robi to, co dziś `main_web.c` między utworzeniem wyświetlacza a pętlą, w tej samej kolejności:
   - `ds_theme_init`;
   - rejestracja sześciu ekranów;
   - `ds_ui_init` z zależnościami z `ds_app`;
   - napis „Brak tokenu…”, gdy token pusty;
   - listener (`on_model` woła `ds_ui_model_changed`, potem `hook`, jeśli niepusty);
   - `ds_app_init`.
2. `main_web.c` woła `ds_main_start(disp, NULL)`. Zachowanie web bez zmian, `tools/web-smoke.sh` przechodzi.

**Testy akceptacyjne:**
- `test_main.c` na wyświetlaczu testowym i atrapie sieci:
  - po `ds_main_start` sześć ekranów zarejestrowanych;
  - `hello` i `snapshot_active.json` z atrapy dają pasek z licznikami jak w `shell_start_tile`;
  - `hook` dostaje maskę z bitem `clock`;
  - `hook = NULL` działa.
- Pełny zestaw i budowanie web zielone.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd
- [ ] Commit `refactor(main): wspólna lista źródeł i start ekranu`

### Zadanie E1: Ramki łącza w C

**Repo:** display. **Wymaga:** D1 (próbki). **Files:** Create `src/link/ds_link_frame.{h,c}`, `tests/support/ds_hex.{h,c}`, `tests/test_link_frame.c`; Modify `cmake/ds_sources.cmake` (albo `CMakeLists.txt` przed scaleniem E4), `CMakeLists.txt` (test).

**Interfaces (`src/link/ds_link_frame.h`):**
- **Stałe:**
  - `DS_LINK_MAGIC "DSKS"`, `DS_LINK_VERSION 1u`;
  - `DS_LINK_MAX_TEXT (256u * 1024u)`, `DS_LINK_MAX_ART (2u * 1024u * 1024u)`;
  - `DS_LINK_DEVICE_MAX_PAYLOAD (DS_LINK_MAX_ART + 1024u)`.
- **Typy ramek:** `typedef enum { DS_LINK_HELLO_DEVICE = 0x01, DS_LINK_HELLO_REPLY = 0x02, DS_LINK_TEXT = 0x10, DS_LINK_ART_REQUEST = 0x20, DS_LINK_ART_REPLY = 0x21, DS_LINK_PING = 0x30, DS_LINK_PONG = 0x31, DS_LINK_END = 0x40 } ds_link_type_t;`
- **Statusy powitania:** `DS_LINK_HELLO_OK 0u`, `DS_LINK_HELLO_BUSY 1u`, `DS_LINK_HELLO_VERSION 2u`.
- **Błędy:** `typedef enum { DS_LINK_ERR_TOO_LONG, DS_LINK_ERR_COBS, DS_LINK_ERR_SHORT, DS_LINK_ERR_CRC } ds_link_err_t;`
- **Kodowanie:**
  - `uint32_t ds_link_crc32(const uint8_t *p, size_t n);`
  - `size_t ds_link_encoded_max(size_t payload_len);`
  - `size_t ds_link_encode(uint8_t type, const uint8_t *payload, size_t len, uint8_t *out, size_t cap);`: liczba bajtów z końcowym `0x00`, 0 przy za małym `cap`.
- **Dekoder:**
  - `typedef struct { void (*frame)(void *user, uint8_t type, const uint8_t *payload, size_t len); void (*error)(void *user, ds_link_err_t err); void *user; } ds_link_sink_t;`
  - `ds_link_decoder_t` (pola prywatne w nagłówku);
  - `bool ds_link_decoder_init(ds_link_decoder_t *d, size_t max_payload);`, `void ds_link_decoder_free(ds_link_decoder_t *d);`, `void ds_link_decoder_reset(ds_link_decoder_t *d);`;
  - `void ds_link_decoder_feed(ds_link_decoder_t *d, const uint8_t *data, size_t len, const ds_link_sink_t *sink);`
- **Układ danych:**
  - `size_t ds_link_put_hello_device(uint8_t *out, size_t cap, uint32_t attempt, const char *firmware);`
  - `void ds_link_put_u32(uint8_t out[4], uint32_t v);`
  - `bool ds_link_get_hello_reply(const uint8_t *p, size_t n, uint8_t *status, uint32_t *attempt);`
  - `bool ds_link_get_u32(const uint8_t *p, size_t n, uint32_t *v);` (dokładnie 4 B: `ping`, `pong`, `art_request`)
  - `bool ds_link_get_end(const uint8_t *p, size_t n, uint16_t *code);`
  - `typedef struct { uint32_t seq; uint16_t status; char type[16]; const uint8_t *data; size_t len; } ds_link_art_reply_t;`, `bool ds_link_get_art_reply(const uint8_t *p, size_t n, ds_link_art_reply_t *out);` (typ dłuższy niż 15 znaków to zły układ).

**Wymagania:**
1. Zgodność z „Kontraktem łącza”.
2. Dekoder:
   - trzyma bufor na stercie, rosnący do limitu;
   - po ramce większej niż 64 KiB zwalnia bufor;
   - nie przechowuje bajtów odcinka `too_long`.
3. Nigdy nie czyta ani nie pisze poza bufor (ASan, UBSan).

**Testy akceptacyjne:**
- `protocol/samples/usb/frames.json` przez `DS_PROTOCOL_DIR`: wszystkie przypadki `encode`, `decode` (wynik `sink` porównany z `expect`) i `payloads`.
- Ten sam strumień całością i po jednym bajcie daje ten sam wynik.
- 10 000 losowych strumieni (stałe ziarno) bez błędów ASan i UBSan; dopisane `0x00` i poprawna ramka dają tę ramkę na końcu.
- Ramka 2 MiB + 1024 B przechodzi przy limicie ESP; o bajt dłuższa daje `too_long`.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd
- [ ] Commit `feat(link): ramki łącza USB w C`

### Zadanie E2: Łącze USB w C i `ds_app` bez tokenu

**Repo:** display. **Wymaga:** E1, E4. **Przegląd głęboki.** **Files:**
- Create: `src/link/ds_link_port.h`, `src/link/ds_link.{h,c}`, `src/link/ds_net_usb.c` (tylko firmware), `tests/support/ds_fake_port.{h,c}`, `tests/test_link.c`.
- Modify: `src/platform/ds_net.h`, `src/platform/web/ds_net_web.c`, `tests/support/ds_fake_net.{h,c}`, `src/app/ds_app.{h,c}`, `src/main/ds_main.c`, `tests/test_app.c`, `cmake/ds_sources.cmake`, `CMakeLists.txt`, `CLAUDE.md`.

**Interfaces:**
- `ds_net.h`, nowe:
  - `bool ds_net_needs_token(void);` (web: true, USB: false; atrapa: ustawiane przez `ds_fake_net_set_needs_token(bool)`, domyślnie true);
  - `void ds_net_poll(void);`: wołane z `ds_app_tick` przed limitami. Web i atrapa nic nie robią, atrapa liczy wywołania (`ds_fake_net_poll_count()`).
- `src/link/ds_link_port.h`: `typedef struct { size_t (*write)(const uint8_t *data, size_t len); size_t (*read)(uint8_t *buf, size_t cap); } ds_link_port_t;` (oba bez czekania; `write` zwraca liczbę przyjętych bajtów, 0 przy pełnym buforze).
- `src/link/ds_link.h`:
  - stałe:
    - `DS_LINK_HELLO_INTERVAL_MS 1000u`, `DS_LINK_IDLE_TIMEOUT_MS 5000u`;
    - `DS_LINK_BAD_FRAMES_MAX 5u`, `DS_LINK_BAD_FRAMES_WINDOW_MS 10000u`;
    - `DS_LINK_OUT_MAX (64u * 1024u)`, `DS_LINK_ART_PENDING_MAX 4u`;
    - `DS_LINK_CLOSE_IDLE 1006`, `DS_LINK_CLOSE_PROTOCOL 1002`, `DS_LINK_CLOSE_OVERFLOW 1011`, `DS_LINK_CLOSE_BUSY 4002`, `DS_LINK_CLOSE_VERSION 4003`;
  - `void ds_link_init(const ds_link_port_t *port, const char *firmware, uint32_t attempt_seed);`
  - `bool ds_link_connect(const ds_net_handlers_t *h);`
  - `bool ds_link_send_text(const char *text, size_t len);`
  - `void ds_link_close(void);`
  - `bool ds_link_art_get(ds_http_cb cb, void *user);`
  - `void ds_link_poll(void);`
- `src/link/ds_net_usb.c`: `ds_net_*` i `ds_http_get` przez `ds_link_*`. Adres jest pomijany, `ds_net_needs_token` daje false, `ds_net_poll` woła `ds_link_poll`.

**Wymagania:**
1. **Łącze według „Kontraktu łącza”:**
   - łączenie bez limitu czasu: powitania co 1 s aż do odpowiedzi albo `ds_link_close`;
   - nieudany zapis powitania (pełny bufor) jest pomijany.
2. **W stanie otwartym:**
   - `text` idzie do `on_message`;
   - `ping` dostaje od razu `pong` z tym numerem;
   - `art_reply` z pasującym numerem woła `cb`: dane i typ tylko przy 200, ważne w trakcie wywołania;
   - `end` daje `on_close(kod)`;
   - 5 s bez bajtów daje `on_close(1006)`;
   - seria zepsutych ramek daje `on_close(1002)`;
   - przepełnienie kolejki wyjściowej daje `on_close(1011)`.
3. **Wywołania zwrotne** tylko z `ds_link_poll` (zasada `ds_net.h`). `ds_link_close` i `on_close` zostawiają oczekujące okładki ze statusem 0, wołane w najbliższym `ds_link_poll`.
4. **`ds_link_poll`:**
   - czyta wszystko, co dostępne, ale najwyżej 256 KiB na wywołanie;
   - opróżnia kolejkę wyjściową, ile przyjmie port;
   - pilnuje czasów (`ds_platform_ms`).
5. **`ds_app`:**
   - przy `ds_net_needs_token() == false` łączy się mimo pustego tokenu (bez `CONN_DISABLED`), z adresem `"usb"`;
   - okładka przez `ds_http_get("usb", …)`;
   - `ds_app_tick` woła `ds_net_poll()` na początku.

   `ds_main` pokazuje „Brak tokenu…” tylko przy `ds_net_needs_token()`.
6. **Prywatność:** każde zamknięcie (kod z `end`, 1006, 1002, 1011, 4002, 4003) czyści treść i sesję w `ds_app`, jak zamknięcie WS (istniejąca ścieżka `connection_lost`).

**Testy akceptacyjne** (atrapa portu z buforami w pamięci, czas z `ds_platform_host_set_ms`; strona testu koduje i dekoduje ramki przez `ds_link_frame`):
- **Powitanie:**
  - po `ds_link_connect` atrapa dostaje `0x00` i `hello_device` z numerem próby i wersją;
  - bez odpowiedzi kolejne powitania co 1000 ms;
  - `hello_reply(ok)` z tym numerem daje `on_open`;
  - z innym numerem nic się nie dzieje;
  - `busy` daje `on_close(4002)`, `version` daje `on_close(4003)`;
  - następne `ds_link_connect` używa nowego numeru.
- **Puls:** `ping(7)` daje `pong(7)` w tym samym `ds_link_poll`. 4999 ms bez bajtów utrzymuje połączenie, 5000 ms daje `on_close(1006)`, a bajty części dużej ramki (bez `0x00`) też odnawiają czas.
- **Tekst:** ramka `text` z `snapshot_active.json` dochodzi do `on_message` w całości.
- **Okładka:**
  - `ds_link_art_get` wysyła `art_request` z rosnącym numerem;
  - `art_reply(200, image/jpeg)` daje `cb` z danymi;
  - odpowiedź z nieznanym numerem jest pomijana;
  - piąta oczekująca prośba daje false;
  - zamknięcie daje `cb` ze statusem 0 w następnym `poll`.
- **Koniec i błędy:**
  - `end(4001)` daje `on_close(4001)`;
  - 5 zepsutych ramek w 10 s daje `on_close(1002)`, a przed `on_open` zepsute ramki nie liczą się;
  - atrapa portu, która nie przyjmuje bajtów: przepełnienie kolejki daje `on_close(1011)`.
- **`ds_app` z atrapą sieci i `needs_token = false`:**
  - pusty token nie wyłącza łączenia;
  - `ds_net_connect` z adresem `"usb"`;
  - `ds_app_fetch_art` woła `ds_http_get`;
  - `ds_app_tick` woła `ds_net_poll`;
  - po `on_close(1006)` model bez treści, a sesja nieaktywna.
- **Web bez zmian:** `test_app` z `needs_token = true` bez zmian, smoke zielony.

- [ ] Testy akceptacyjne jako testy, uruchomione: czerwone z właściwego powodu
- [ ] Implementacja do zielonych
- [ ] Przegląd głęboki (Review Focus 1, 2, 4)
- [ ] Commit `feat(link): łącze USB w C i połączenie bez tokenu`

### Zadanie E5: Firmware ESP-IDF

**Repo:** display. **Wymaga:** E2, E3, E4 i K1. **Files:**
- Create:
  - `firmware/CMakeLists.txt`, `firmware/sdkconfig.defaults`, `firmware/partitions.csv`, `firmware/dependencies.lock`;
  - `firmware/main/{CMakeLists.txt, idf_component.yml, main_esp.c, ds_board.h, ds_board.c, ds_platform_esp.h, ds_platform_esp.c, ds_usb_port.h, ds_usb_port.c, ds_lv_mem_esp.c, linker.lf}`;
  - `firmware/components/ds_core/CMakeLists.txt`.
- Modify: `src/lv_conf.h`, `.gitignore`, `README.md`, `CLAUDE.md`.

**Wymagania:**
1. **Projekt:**
   - ESP-IDF v6.1, cel `esp32s3`;
   - komponent `ds_core` kompiluje źródła z `cmake/ds_sources.cmake` (od E1 i E2 z `src/link/ds_link_frame.c` i `src/link/ds_link.c`) oraz `src/link/ds_net_usb.c`, które jest tylko w firmware;
   - globalne definicje `DS_PLATFORM_ESP=1`, `LV_CONF_PATH` na `src/lv_conf.h` i `DS_ART_MAX_PNG_PIXELS=262144u`;
   - LVGL konfigurowany plikiem, nie Kconfig (`CONFIG_LV_CONF_SKIP=n`);
   - cJSON z `espressif/cjson` z `CJSON_NESTING_LIMIT=64` (stos pętli UI);
   - `dependencies.lock` w repo;
   - w `.gitignore`: `firmware/build/`, `firmware/sdkconfig`, `firmware/sdkconfig.old`, `firmware/managed_components/`.
2. **`src/lv_conf.h`, gałąź `DS_PLATFORM_ESP`:**
   - `LV_COLOR_DEPTH 16`;
   - `LV_USE_STDLIB_MALLOC LV_STDLIB_CUSTOM` z `ds_lv_mem_esp.c` (`heap_caps_*` z `MALLOC_CAP_SPIRAM`);
   - `LV_USE_OS LV_OS_NONE`, `LV_USE_SNAPSHOT 0`;
   - log LVGL od `WARN` przez `printf` (UART0);
   - pozostałe opcje (widgety, dekodery PNG i JPEG, `LV_CACHE_DEF_SIZE` 1 MiB) jak w host i web.
3. **`sdkconfig.defaults`:**
   - procesor: `CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ_240`;
   - flash: `CONFIG_ESPTOOLPY_FLASHMODE_QIO`, `CONFIG_ESPTOOLPY_FLASHFREQ_80M`, `CONFIG_ESPTOOLPY_FLASHSIZE_8MB`;
   - partycje z `partitions.csv`: `nvs` 24 KiB i `factory` 4 MiB;
   - PSRAM: `CONFIG_SPIRAM`, `CONFIG_SPIRAM_MODE_OCT`, `CONFIG_SPIRAM_SPEED_80M`, `CONFIG_SPIRAM_XIP_FROM_PSRAM`, `CONFIG_SPIRAM_ALLOW_BSS_SEG_EXTERNAL_MEMORY`;
   - cache: `CONFIG_ESP32S3_DATA_CACHE_64KB`, `CONFIG_ESP32S3_DATA_CACHE_LINE_64B`, `CONFIG_ESP32S3_INSTRUCTION_CACHE_32KB`;
   - `CONFIG_SPIRAM_USE_MALLOC` z domyślnym progiem 16 KiB (`CONFIG_SPIRAM_MALLOC_ALWAYSINTERNAL`), więc większe alokacje (bufor ramki łącza, okładka, cJSON dużych wiadomości) trafiają do PSRAM;
   - system: `CONFIG_FREERTOS_HZ=1000`, `CONFIG_COMPILER_OPTIMIZATION_PERF`;
   - konsola na UART0 bez drugiej konsoli: `CONFIG_ESP_CONSOLE_UART_DEFAULT`, `CONFIG_ESP_CONSOLE_SECONDARY_NONE`, bo USB-Serial-JTAG niesie wyłącznie ramki;
   - nazwy opcji sprawdzone w v6.1, a nieistniejące zastąpione odpowiednikami z komentarzem.
4. **Płytka (`ds_board`)** według oficjalnego dema Waveshare `waveshareteam/ESP32-S3-Touch-LCD-7`, `examples/ESP-IDF/09_lvgl_v9_demo` (link i commit w komentarzu):
   - **panel RGB:**
     - 800×480, 16 bit, PCLK 16 MHz;
     - HSYNC: impuls 4, tył 8, przód 8; VSYNC: 4, 8, 8; `pclk_active_neg = 1`;
     - piny: HSYNC 46, VSYNC 3, DE 5, PCLK 7, DATA0–15 = 14, 38, 18, 17, 10, 39, 0, 45, 48, 47, 21, 1, 2, 42, 41, 40;
     - dwa bufory ramki w PSRAM, bufor odbicia 800×10 pikseli, `psram_trans_align = 64`;
   - **I2C:** nowe API `i2c_master`, SDA 8, SCL 9, 400 kHz;
   - **CH422G:**
     - zapis 0x01 pod adres 0x24 włącza wyjścia;
     - bajt wyjść pod adres 0x38: bity EXIO1 reset dotyku (1 praca), EXIO2 podświetlenie, EXIO3 reset LCD (1), EXIO4 CS karty SD (1), EXIO5 wybór USB/CAN (0 = USB, zawsze 0);
     - kolejność: 0x18, po 100 ms przy GPIO4 w stanie niskim 0x1A, po pierwszej wyrenderowanej klatce 0x1E;
   - **GT911:**
     - `esp_lcd_touch_gt911`, adres 0x5D, bez pinów resetu i przerwania w konfiguracji;
     - po resecie GPIO4 jako wejście;
     - odczyt w `read_cb` urządzenia wejścia LVGL;
   - **Wi-Fi i Bluetooth:** nigdy nie inicjalizowane.
5. **Pętla (`main_esp.c`):**
   - zadanie 32 KiB stosu:
     - `lv_init`, `lv_tick_set_cb(ds_platform_ms)`;
     - wyświetlacz `LV_DISPLAY_RENDER_MODE_DIRECT` na dwóch buforach ramki panelu z `flush_wait_cb` do vsync (wzór: ESP-IDF v6.1 `examples/peripherals/lcd/rgb_panel`);
     - dotyk;
     - `ds_main_start(disp, on_model_hook)`;
     - w pętli `ds_app_tick()` i `lv_timer_handler()` z `vTaskDelay` 1–10 ms;
   - stan statyczny `ds_core` (model ok. 270 KB) w PSRAM przez `linker.lf` (`libds_core.a`, `* (extram_bss)`).
6. **Port USB (`ds_usb_port`):**
   - `usb_serial_jtag_driver_install` (bufory RX i TX po 16 KiB);
   - zadanie odbioru przekazuje bajty przez `StreamBuffer` 64 KiB (magazyn w PSRAM) do `read` z `ds_link_port_t`;
   - `write` przez `usb_serial_jtag_write_bytes` z czasem 0;
   - `ds_link_init(&port, wersja z esp_app_get_description()->version, esp_random())`.
7. **Platforma (`ds_platform_esp`):**
   - `ds_platform_ms` z `esp_timer`;
   - `ds_platform_esp_set_time(int64_t epoch, int32_t offset_s)` ustawia bazę czasu;
   - `ds_platform_epoch` i `ds_platform_local_hhmm` liczone od bazy, przed pierwszym ustawieniem `0` i `"--:--"`;
   - token pusty, origin `"usb"`.

   `on_model_hook` przy bicie `clock` i `epoch > 0` woła `ds_platform_esp_set_time(m->clock.epoch, ds_fmt_offset_s(m))`.
8. **Logi** `ESP_LOG*` tylko ze stałych: start, połączenie, kod zamknięcia, błędy płytki.
9. **Kod wspólny** kompiluje się bez ostrzeżeń kompilatorem xtensa (32-bitowe `long` i `size_t`). Poprawki w kodzie wspólnym przy zielonych testach host i web.
10. **`README.md`:**
    - instalacja ESP-IDF v6.1;
    - budowanie: `. ~/esp/esp-idf/export.sh`, `cd firmware`, `idf.py set-target esp32s3`, `idf.py build`;
    - wgrywanie według §4.5 specu;
    - logi przez port UART: `idf.py -p <port CH343> monitor`, które resetuje płytkę przy otwarciu.

    `CLAUDE.md` z poleceniami dla agentów (`cmake --build firmware/build -j8`) i uwagami o pamięci.

**Testy akceptacyjne** (bez sprzętu, na pc30):
- `idf.py set-target esp32s3` i `cmake --build firmware/build -j8` przechodzą bez ostrzeżeń w naszych źródłach.
- `idf.py size`:
  - obraz aplikacji ≤ 3 MiB (zapas ≥ 25% partycji 4 MiB);
  - statyczne użycie wewnętrznej DRAM ≤ 160 KiB;
  - `ds_core` `.bss` w PSRAM.
- Pełny zestaw host, budowanie web i smoke zielone.

- [ ] Konfiguracja i budowanie przechodzą
- [ ] Przegląd (Review Focus 5)
- [ ] Commit `feat(firmware): ekran na ESP32-S3 przez USB`

### Zadanie E6: Uruchomienie na sprzęcie (K3, sesja na Latitude)

**Repo:** oba. **Wymaga:** E5, D5, K2. Wykonuje sesja Claude na `jdud-Latitude-5420` z użytkownikiem przy płytce. Sesja czyta ten plan i `CLAUDE.md` obu repo.

**Wymagania:**
1. **Wgranie:**
   - `systemctl --user stop deskstation`;
   - `idf.py -p <port płytki> flash` w `firmware/`;
   - `systemctl --user start deskstation`.
2. **Uruchomienie w kolejności:**
   - podświetlenie i obraz: kolory jak w wersji web, bez przesunięcia i pływania;
   - dotyk: kierunki osi;
   - łącze: `doctor` „podłączony”, ekran z danymi;
   - wydajność: karuzela, okładka.

   Poprawki płytki (np. bity CH422G, kierunki dotyku, timingi panelu) w `firmware/` z opisem w commicie.
3. Poprawki commitowane na `feat/esp` (i `feat/ekran-usb`, jeśli dotyczą daemona) i wypychane. pc30 pobiera je przed scaleniem.
4. Wyniki w `docs/verification.md` daemona, sekcja „Ekran USB (ESP)”, kolumna `jdud-Latitude-5420`.
5. **Do sprawdzenia na sprzęcie (z przeglądów E5, 2026-10-06).** Polecenia wgrywania są w `docs/setup.md` daemona, sekcja „Wgrywanie firmware”. Logi płytki idą na UART0 (port `UART`, CH343, drugi kabel; otwarcie monitora resetuje płytkę).
   1. **Integralność łącza:**
      - po uzgodnieniu daemon nie liczy złych ramek (`crc`, `cobs`, `short` w `journalctl`);
      - logi płytki są tylko na UART.
   2. **Przeciążenie odbioru:** zmiana utworu z dużą okładką w trakcie animacji karuzeli. Liczba złych ramek po obu stronach i zamknięć 1011 (znacznik przepełnienia StreamBuffera).
      - Strata w samym przerwaniu USB, przy pełnym pierścieniu sterownika 16 KiB, nie jest wykrywana przez znacznik.
      - Jeśli pojawiają się złe ramki, to decyzja użytkownika: ESP zamyka łącze po pierwszej złej ramce zamiast po 5 w 10 s, albo wyższy priorytet zadania odbioru.
   3. **Obraz:**
      - pływanie i migotanie przy pobieraniu i dekodowaniu okładki (bufor odbicia 20 linii, `RESTART_IN_VSYNC`);
      - kolejność bajtów RGB565.
   4. **CH422G:**
      - podświetlenie i resety (0x18, 0x1A, 0x1E);
      - EXIO5 = 0 nie odłącza USB (`dmesg` bez rozłączeń po starcie aplikacji, po RST i ze startu z zimna).
   5. **Dotyk:** GT911 pod 0x5D, brak „touch unavailable” na UART, kierunki osi.
   6. **Czas startu:**
      - z testem PSRAM (`CONFIG_SPIRAM_MEMTEST`), wymóg ≤ 10 s do paska;
      - przy zatrzymanym i działającym daemonie.
   7. **Pamięć:**
      - wolna PSRAM, największy blok i minimum wewnętrznej sterty po kilku zmianach okładki (jednorazowy log na UART);
      - powtarzające się ostrzeżenia LVGL na UART, bo przy 115200 bodów blokują pętlę UI.
   8. **Płynność:** czy czekanie na koniec klatki nie dobija do limitu 100 ms. Obciążenie rdzeni przerwaniami USB (rdzeń 1, z pętlą UI) i bufora odbicia (rdzeń 0).
   9. **Wgrywanie:** `idf.py flash` przez natywny USB przy działającej aplikacji resetuje płytkę bez przycisku BOOT.
   10. **Błąd startu płytki:** `ds_board_init` kończy `app_main` bez ponowienia, do decyzji, czy `esp_restart()`.

- [ ] Wgranie i uruchomienie
- [ ] Weryfikacja ręczna (tabela niżej)
- [ ] Poprawki wypchnięte, wyniki wpisane

---

## Kroki użytkownika

### K1. Zgoda na ESP-IDF na pc30 (przed zadaniem E5)

Agent prosi o zgodę na:
- `git clone -b v6.1 --recursive --depth 1 --shallow-submodules https://github.com/espressif/esp-idf.git ~/esp/esp-idf`;
- `~/esp/esp-idf/install.sh esp32s3` (narzędzia w `~/.espressif`, ok. 1–2 GB, bez `sudo`);
- pobranie komponentów z rejestru przy pierwszej konfiguracji.

### K2. Przygotowanie Latitude (przed E6)

1. **Z `sudo`:** plik `/etc/udev/rules.d/70-deskstation-esp.rules` z `docs/setup.md` i przeładowanie reguł.
2. **ESP-IDF v6.1** jak w K1, w `~/esp/esp-idf`. `install.sh` potrzebuje modułu `venv`. Na pc30 systemowy Python go nie miał, więc `~/esp/bin/python3` jest dowiązaniem do Pythona 3.12 z uv, a środowisko ładuje się przez `PATH=$HOME/esp/bin:$PATH . ~/esp/esp-idf/export.sh`. Na Latitude (Python 3.12) wystarczy pakiet `python3-venv` (z `sudo`) albo to samo obejście.
3. **Repo:**
   - display: `git clone git@github.com:Dudeldel/deskstation-display.git ~/Pulpit/deskstation-display` i `git switch feat/esp`. Na Latitude potrzebny jest dostęp do GitHuba: klucz SSH albo `gh auth login`;
   - daemon w `~/Pulpit/deskstation-daemon`:
     - `git fetch && git switch feat/ekran-usb && uv sync`;
     - `uv run deskstation install-service && systemctl --user restart deskstation`.
4. **Płytka** w natywnym porcie USB (oznaczenie `USB`, nie `UART`).

### K3. Sesja na Latitude

Użytkownik otwiera sesję Claude w `~/Pulpit/deskstation-display` i prosi o zadanie E6. Kroki weryfikacji wykonuje przy płytce.

## Weryfikacja ręczna

Przygotowanie: K2, firmware wgrany (E6). W terminalu `uv run deskstation watch`.

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | `uv run deskstation doctor` | „ekran USB: podłączony: /dev/ttyACM…, firmware …”; „ekran USB: ModemManager” ✔ |
| 2 | Wgranie według §4.5 specu | po starcie płytki ≤ 10 s pasek z godziną z daemona |
| 3 | Obraz | kolory jak w wersji web (porównanie ze zrzutem `shell_start_tile`), bez przesunięć i pływania; pasy w gradientach do akceptacji |
| 4 | Dotyk | przesunięcie karuzeli palcem, dotknięcie licznika przewija ekran, okno i „Zamknij” |
| 5 | Karuzela | sama co 15 s, animacja do akceptacji |
| 6 | Akcja | przytrzymanie kafla (odświeżenie) albo mikrofon: wynik na ekranie |
| 7 | Okładka (Spotify gra na komputerze) | ekran Muzyka z okładką ≤ 3 s po zmianie utworu; przyciski sterują Spotify |
| 8 | Powiadomienie (jeśli na Latitude jest źródło zdarzeń, np. hooki Claude) | kafelek powiadomienia |
| 9 | Super+L | ≤ 1 s przyciemniony zegar, żadnej treści; po odblokowaniu karuzela |
| 10 | `systemctl --user stop deskstation`, po 10 s `start` | „Brak połączenia z daemonem” od razu (`end`); po starcie połączenie samo ≤ 15 s |
| 11 | `systemctl --user kill -s KILL deskstation` (usługa wstaje sama) | ≤ 6 s „Brak połączenia”, potem połączenie samo ≤ 20 s |
| 12 | `systemctl --user restart deskstation` | płytka się nie resetuje (bez ekranu startowego), tylko „Brak połączenia” i powrót |
| 13 | Przycisk RST na płytce | ponowne połączenie bez restartu usługi |
| 14 | Odłączenie i ponowne wpięcie kabla | ekran gaśnie; `health.display_usb.state = searching`; po wpięciu połączenie samo |
| 15 | Wersja web otwarta jednocześnie (`uv run deskstation ui`) | oba ekrany pokazują te same dane |
| 16 | `journalctl --user -u deskstation \| grep usb_display` | tylko zdarzenia łącza ze stałymi, bez treści |
| 17 | Uśpienie komputera (można pominąć) | po 5 s bez pulsu „Brak połączenia”; po wybudzeniu połączenie samo |

## Uwagi wobec specu

1. **Skalowanie JPEG** (spec §5.5): TJpgDec w LVGL ma `JD_USE_SCALE 0` na stałe, więc zamiast skalowania 1/2 blok wyjścia jest uśredniany od razu do wierszy celu (E3). Efekt ten sam: bez bufora 1,2 MB. Wynik jest identyczny z dotychczasowym.
2. **Wykrywanie przez sysfs** (`/sys/class/tty/ttyACM*` z VID i PID urządzenia), nie przez nazwy w `/dev/serial/by-id/` (spec §4.2). Nazwy w `by-id` nie niosą VID i PID.
3. **Port bez uzgodnienia jest próbowany do czterech razy (po 5, 10, 30 i 60 s), a dopiero potem ignorowany do odłączenia** (spec §4.2 i §6: od razu do odłączenia). Po restarcie daemona ESP może jeszcze przez 5 s uważać połączenie za żywe i nie wysyłać powitań. Bez ponownej próby zostałoby bez połączenia do przepięcia kabla.
4. **Numer próby w powitaniu i numer prośby w okładce:** odróżniają zdublowane powitania z bufora USB od nowego łączenia i przypisują odpowiedź do prośby.
5. **Statusy `art_reply` obejmują 502:** błąd pobrania, jak w `MediaArt` (spec §3.2 wymienia 200, 404 i 423).
6. **Puls (spec §3.3, „5 s bez żadnej ramki”):**
   - ESP liczy 5 s bez żadnego bajtu;
   - daemon liczy pong od chwili zapisania pingu do portu oraz brak postępu zapisu.

   Ramka okładki 2 MiB może iść dłużej niż 5 s i nie może zerwać łącza.
7. **Limit 512 KiB** bufora daemona nie obejmuje ramki okładki: ta trafia do bufora dopiero, gdy jest pusty.
8. **`UsbDisplayLink` nie jest źródłem supervisora** (spec §4.2), bo źródło to temat. Jest zadaniem daemona jak huby rozszerzeń: start po API, zatrzymanie razem z serwerem.
9. **Reguła udev z `TAG+="uaccess"`** daje dostęp do portu bez grupy `dialout` i bez ponownego logowania (spec §8). `dialout` zostaje jako zapasowa droga, a `doctor` zgłasza brak dostępu z `health` usługi.
10. **PSRAM 80 MHz i PCLK 16 MHz** jak w oficjalnym demie ESP-IDF z LVGL 9 dla tej płytki, zamiast 120 MHz i 21 MHz z wiki (spec §5.2). To sprawdzone ustawienia na start; zmiana tylko wtedy, gdy na sprzęcie zabraknie płynności (E6).
11. **Pętla UI to własne zadanie jak `main_web.c`**, bez `esp_lvgl_port`. Logika ekranu zostaje jednowątkowa, wzór: przykład `rgb_panel` z ESP-IDF v6.1.
12. **Tryb wyłączny portu (`TIOCEXCL`) po uzgodnieniu:** wgrywanie przy działającej usłudze kończy się błędem „zajęty port”, co pasuje do kolejności z §4.5.
13. **Odbiór na ESP** (spec §5.4: „gotowe ramki trafiają przez kolejkę”): zadanie odbioru przekazuje bajty przez `StreamBuffer`, a ramki dekoduje `ds_link_poll` w pętli UI. Cała logika łącza jest wtedy jednowątkowa i testowana na hoście.
14. **Kody zamknięcia na ESP:**
    - 1006: brak bajtów;
    - 1002: zepsute ramki;
    - 1011: przepełnienie kolejki;
    - 4002: płytka `busy`;
    - 4003: niezgodna wersja.

    `ds_app` traktuje każde zamknięcie tak samo (czyszczenie, ponowienie).
15. **Zmiany kontraktu z przeglądów D4 i E2 (2026-10-06):**
    - gdy `end` nie wyjdzie z bufora daemona w czasie zamknięcia (płytka nie odbiera), daemon zamyka port, porzucając stare ramki, i otwiera go przy następnym wyszukiwaniu. Ramki z treścią nie dojdą wtedy do płytki, która wznowi odczyt już po blokadzie;
    - wiadomość większa niż 262 144 B jest przy `active` pomijana z logiem, a poza `active` kończy sesję kodem 1009, bo mogła ukrywać treść;
    - ramka tekstu, na której wysłanie czeka `send_text`, nie liczy się do limitu 512 KiB, więc wiadomość maksymalnej wielkości i następujące po niej ramki sterujące nie dają fałszywego 1009;
    - ESP: każdy błąd dekodera po uzgodnieniu kończy najstarszą oczekującą prośbę o okładkę statusem 0 (daemon odpowiada po kolei, a brak pamięci dekodera to `too_long`). Do tego każda prośba ma limit 60 s (`DS_LINK_ART_TIMEOUT_MS`), więc zgubiona odpowiedź nie blokuje okładek do końca sesji.

## Pokrycie specu

| Spec | Zadanie |
|---|---|
| §1 Cel i zakres | E5, E6 |
| §2 Decyzje 1–5 | całość; decyzja 4: D5 (dokumentacja), E5 (README); decyzja 5: K1–K3, E6 |
| §3.1 Fizycznie | E5 (USB-Serial-JTAG, EXIO5, bez Wi-Fi i Bluetooth, logi na UART0) |
| §3.2 Ramki | D1, E1, kontrakt |
| §3.3 Puls i rozłączenie | D4, E2 |
| §4.1 Transport klienta | D2, D4 |
| §4.2 Wykrywanie płytki | D3, D4 |
| §4.3 Okładka | D4 |
| §4.4 Config, `health`, `doctor` | D4, D5 |
| §4.5 Wgrywanie | D5, E5, E6 |
| §5.1 Projekt | E4, E5 |
| §5.2 Sprzęt | E5, E6 |
| §5.3 Platforma | E2 (`ds_app` bez tokenu), E5 |
| §5.4 Łącze | E1, E2, E5 (zadanie odbioru) |
| §5.5 Pamięć | E3, E5 |
| §5.6 Wygląd | E6 |
| §6 Błędy i zachowanie | D4, E2, E6 |
| §7 Testy i weryfikacja | wszystkie, weryfikacja ręczna |
| §8 Kroki użytkownika | K1–K3 |
