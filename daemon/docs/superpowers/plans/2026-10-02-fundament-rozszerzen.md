# Deskstation: fundament rozszerzeń (przed M4 i M5): plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Wspólna infrastruktura rozszerzeń dla M4 (Chrome) i M5 (Thunderbird): endpoint WS `/ext/{nazwa}` z protokołem z §8, bazowy hub z RPC `request()` i stanem połączenia, `health.extensions`, zamykanie połączeń przy zatrzymaniu, pozycje `doctor` dla rozszerzeń, `UrlOpener.open(url, match=…)` oraz moduł JS połączenia z daemonem. Po scaleniu M4 i M5 idą równolegle, bez wspólnych zmian w hubie (decyzja użytkownika z 2026-10-02).

**Architecture:** `hubs/protocol.py` definiuje koperty wiadomości rozszerzeń (`hello`, `ping`, `cmd`, `cmd_result`, `event`). `hubs/base.py` ma klasę `ExtensionHub`: obsługuje jedno aktywne połączenie WS na rozszerzenie (token sprawdza middleware API z M1), wymaga `hello`, wysyła `config`, rozsyła `cmd` z korelacją `id` i limitem czasu, przekazuje wiadomości stanu i zdarzenia do metod podklasy, a zmiany stanu ogłasza subskrybentom. `BrowserHub` (M4) i `MailHub` (M5) to podklasy. Daemon trzyma huby w `Daemon.extensions`, dokłada ich trasy do `extra_routes` serwera, pokazuje ich stan w `health.extensions` i zamyka połączenia przy zatrzymaniu. W JS `extensions/common/daemon_link.js` to czysta logika połączenia (hello, ping co 20 s, ponawianie 1→30 s) z wstrzykiwanym `WebSocket` i timerami, kopiowana bajt w bajt do katalogów rozszerzeń (bez kroku budowania).

**Tech Stack:** Python 3.12, `aiohttp` 3.14 (serwer WS, klient testowy), `pydantic` v2, `structlog`; testy `pytest`, `pytest-asyncio`, `pytest-aiohttp`. JS: ES modules, `node --test` (Node ≥ 20, bez zależności npm).

**Spec:** `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md`: §4.1 (`hubs/`), §5.1 (token na każdym endpoincie), §5.4 (`health.extensions`), §6 (wejścia przyjmowane przy blokadzie), §8 (wspólny protokół rozszerzeń), §11 (zatrzymanie w 5 s), §12, §15 (`node --test`).

**Podstawa:** `main` z M3 i M6 (oba scalone 2026-10-02). Fundament korzysta tylko z M6: `extra_routes` w `build_app`/`ApiServer` (`api/server.py`) i `claude_hook_routes(…)` w `app.py`. Gałąź `feat/fundament-rozszerzen` od `main`, worktree `.worktrees/fundament-rozszerzen`.

---

## Global Constraints

Każde zadanie spełnia też wszystko z tej sekcji.

**Narzędzia i styl**
- Po każdym zadaniu zielone: `uv run pytest`, `uv run mypy --strict src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`; zadania, które dotykają `extensions/`, dodatkowo `(cd extensions && node --test)`. Node z nvm jest w `PATH` powłoki na obu maszynach (pc30: v20, `jdud-Latitude-5420`: v22).
- Komentarze, docstringi i komunikaty po polsku, identyfikatory po angielsku, styl jak w kodzie M1–M3.
- Commity po polsku (`feat(hubs): …`, `feat(ext): …`), `git add` z jawnymi ścieżkami, z liniami atrybucji wymaganymi w danej sesji.
- Bez kodu w planie: implementer pisze kod sam w TDD (najpierw test, który nie przechodzi z właściwego powodu). Dosłowne wartości w planie (ścieżki, nazwy, kody zamknięcia, komunikaty, sygnatury) są wiążące, bo opierają się na nich M4 i M5.
- Bez nowych zależności Pythona. JS bez zależności npm i bez kroku budowania (spec §4.2): tylko `node:test` i `node:assert/strict` w testach.
- Przeglądy w trybie lżejszym (`CLAUDE.md`): implementer, potem jeden łączony przegląd zgodności i jakości. Zadanie 1 (współbieżność RPC, zastępowanie połączeń, treść w logach) dostaje przegląd głęboki.

**Bezpieczeństwo i dane**
- Agenci nie czytają `~/.config/deskstation/`, `~/.config/deskstation-v1/` ani `~/.claude/.credentials.json`, nie uruchamiają `deskstation run`/`doctor` na prawdziwym configu i nie restartują usługi użytkownika. Testy działają na `tmp_path` i prywatnej szynie DBus (`tests/helpers/fake_dbus.py`).
- Wiadomości z rozszerzeń niosą treść (tytuły kart, nadawców i tematy maili). Nie trafiają do logów w żadnej postaci, także przy złym JSON-ie, złym kształcie (`ValidationError` pydantic zawiera `input_value`) i wyjątku w metodzie podklasy. W logu wolno zapisać tylko: nazwę zdarzenia, `ext` (nazwa huba), `type` (gdy pasuje do wzorca typu, inaczej `"?"`), `reason` (stała), `code` (kod zamknięcia), `bytes` (długość ramki), `error` (nazwa klasy wyjątku), `version` (po walidacji).
- Hub nigdy nie wysyła niczego klientom API. Dane z rozszerzeń trafiają do klientów wyłącznie jako tematy i zdarzenia przez `StateStore`/`EventBus` i `PrivacyGate` (spec §6). Wejścia z rozszerzeń są przyjmowane także przy blokadzie (§6, ostatni punkt).
- `health` jest widoczny przy blokadzie, więc `health.extensions` zawiera tylko `connected`, zwalidowaną `version` i `since`.
- Komunikaty wyjątków huba składają się wyłącznie ze stałych, etykiety huba (`Chrome`, `Thunderbird`), nazwy komendy, kodu błędu po walidacji i limitu czasu. Tekst błędu przysłany przez rozszerzenie (`error.message`) nie wychodzi poza hub.
- Na maszynie działa minikube: nic pamięciożernego, bez testów obciążeniowych. Ramkę ponad limit wysyłamy w teście raz.

**Wartości ze specu (dosłownie)**
- §8: „Wspólny protokół: `{"v": 1, "type": …}` przez WS z tokenem w `?token=`. Token wpisuje się na stronie opcji rozszerzenia. Rozszerzenie wysyła `ping` co 20 s. Po zerwaniu łączy się ponownie z backoffem 1→30 s.”
- §8, tabela: rozszerzenie → daemon: `hello` (`ext: chrome|thunderbird`, `version`), `tabs` (Chrome), `mail_state` (TB), `cmd_result` (`id`, `ok`, `result` albo `error`), `event` (`kind`, `data`); daemon → rozszerzenie: `config` (Chrome: `watch`, `meet`; TB: brak pól), `cmd` (`id`, `name`, `params`).
- §4.1: „`BrowserHub` i `MailHub`. Utrzymują połączenia z rozszerzeniami, trzymają ich ostatni stan i udostępniają RPC `request(cmd, params, timeout)`.”
- §4 (diagram): `WS /ext/chrome`, `WS /ext/thunderbird`.
- §5.1: token wymagany na **każdym** endpoincie (nagłówek `Authorization: Bearer` albo `?token=`); brak lub zły token daje HTTP 401 przed uzgodnieniem połączenia.
- §5.4: `health` = `{…, extensions: {chrome: {connected, version, since}, thunderbird: {…}}, …}`.
- §11: zatrzymanie w maksymalnie 5 s (`tests/api/test_server.py::test_stop_budget_fits_spec`).

## Review Focus

1. **Treść z rozszerzenia w logach:** ramka z `SEKRET` w tytule karty albo temacie maila, także niepoprawna (zły JSON, zły typ pola, za długi napis) albo taka, na której metoda podklasy rzuca wyjątek z `SEKRET` w komunikacie. W przechwyconym wyjściu logów nie ma `SEKRET`. Test: zadanie 1.
2. **Wyścigi RPC:** odpowiedź po upływie limitu, rozłączenie w trakcie komendy, zastąpienie połączenia w trakcie komendy, anulowanie wołającego. Żadna przyszłość nie zostaje w słowniku oczekujących, żaden wyjątek nie wycieka do pętli (brak `Future exception was never retrieved`). Test: zadanie 1.
3. **Zastąpienie połączenia:** `finally` starego połączenia, które kończy się po zaakceptowaniu nowego, nie oznacza huba jako rozłączonego i nie woła `on_disconnected`. Test: zadanie 1.
4. **Zatrzymanie:** rozszerzenie dostaje zamknięcie 1001, połączenie nawiązane w trakcie zatrzymania jest od razu zamykane 1001 bez `config`, a budżet §11 się nie zmienia (`test_stop_budget_fits_spec` przechodzi bez zmian). Test: zadanie 2.
5. **JS:** nigdy dwa gniazda albo dwa zaplanowane połączenia naraz (także przy `restart()` w trakcie oczekiwania), `ping` tylko przy otwartym połączeniu, backoff zerowany dopiero po `config` od daemona. Test: zadanie 3.

---

## Kolejność i równoległość

```
Zadanie 1 (protokół i ExtensionHub) ──► Zadanie 2 (daemon, health, doctor, UrlOpener) ──┐
Zadanie 3 (JS daemon_link, osobny worktree) ────────────────────────────────────────────┴──► scalenie do main ──► M4 ∥ M5
```

- **Zadania 1 i 3 równolegle** w osobnych worktree: nie mają wspólnych plików.
- **Zadanie 2** po zadaniu 1.
- Po scaleniu fundamentu do `main` gałęzie M4 i M5 startują od `main`, każda we własnym worktree.

## File Structure

| Plik | Zadanie | Odpowiedzialność |
|---|---|---|
| `src/deskstation/hubs/__init__.py` (nowy) | 1 | pakiet hubów (spec §4.1); tylko docstring, bez importów (`config.py` w M4 importuje `deskstation.hubs.watch`, a reeksport `ExtensionHub` dałby cykl importów) |
| `src/deskstation/hubs/protocol.py` (nowy) | 1 | koperty wiadomości rozszerzeń, stałe, `parse_frame` |
| `src/deskstation/hubs/base.py` (nowy) | 1 | `ExtensionHub`, wyjątki, `to_action_error`, `HubSubscription` |
| `tests/helpers/extension.py` (nowy) | 1 | atrapa rozszerzenia w testach: `connect_extension`, `next_json` (używają jej też M4 i M5) |
| `tests/hubs/__init__.py`, `tests/hubs/test_protocol.py`, `tests/hubs/test_base.py` (nowe) | 1 | testy zadania 1 |
| `src/deskstation/app.py` | 2 | `Daemon(…, extension_hubs=…)`, `Daemon.extensions`, trasy, dostawca `health.extensions`, zamykanie hubów w `stop()` |
| `src/deskstation/sources/health.py` | 2 | `build_health(…, extensions=…)`, `HealthSource(…, extensions=…)`, przebudowa po zmianie stanu rozszerzeń |
| `src/deskstation/integrations/chrome.py` | 2 | `UrlOpener.open(url, *, match=None)`, `ChromeOpener` ignoruje `match` |
| `tests/helpers/opener.py` | 2 | `RecordingOpener.matches` |
| `src/deskstation/doctor.py` | 2 | `check_extensions`, wywołanie w `run_checks` |
| `tests/test_app.py` | 2 | tylko `make_daemon(…, extension_hubs=…)` |
| `tests/test_app_extensions.py`, `tests/sources/test_health_extensions.py`, `tests/integrations/test_opener_match.py`, `tests/test_doctor_extensions.py` (nowe) | 2 | testy zadania 2 |
| `docs/verification.md` | 2 | sekcja „Fundament rozszerzeń: kontrola po scaleniu” |
| `extensions/package.json` (nowy) | 3 | `{"private": true, "type": "module"}`: Node traktuje `.js` jako ES modules; plik leży poza katalogami rozszerzeń, więc nie trafia do Chrome ani do XPI |
| `extensions/common/daemon_link.js` (nowy) | 3 | kanoniczna kopia logiki połączenia z daemonem |
| `extensions/tests/common/daemon_link.test.js` (nowy) | 3 | testy `node --test` |
| `tests/test_extensions_shared.py` (nowy) | 3 | każda kopia `extensions/*/lib/daemon_link.js` jest identyczna z kanoniczną |

Układ katalogów JS (wiąże M4 i M5): moduły rozszerzenia w `extensions/<ext>/` (czysta logika w `extensions/<ext>/lib/`), testy JS wyłącznie w `extensions/tests/<ext>/`, nigdy w katalogu rozszerzenia (Chrome ładuje cały katalog, a XPI pakuje cały katalog).

---

### Zadanie 1: Protokół rozszerzeń i `ExtensionHub`

Bazowy hub bez żadnego konkretnego rozszerzenia. Testy używają podklasy testowej `RecordingHub` z `tests/helpers/extension.py` (domyślnie nazwa `test`, etykieta `Test`), której używa też zadanie 2. Równolegle z zadaniem 3.

**Files:**
- Create: `src/deskstation/hubs/__init__.py`, `src/deskstation/hubs/protocol.py`, `src/deskstation/hubs/base.py`, `tests/helpers/extension.py`, `tests/hubs/__init__.py`, `tests/hubs/test_protocol.py`, `tests/hubs/test_base.py`

**Interfaces:**
- Consumes: `deskstation.api.clients.HEARTBEAT_S`, `CLOSE_TIMEOUT_S`; `deskstation.api.auth.auth_middleware` (w testach aplikacja z middleware'em tokenu, wzór `tests/api/test_server.py`); `deskstation.core.clock.Clock`; `deskstation.core.actions.ActionError`; `deskstation.sources.health.ExtensionHealth`; `tests.helpers.clock.FakeClock`, `tests.helpers.wait.wait_until`.
- Produces:
  - `deskstation.hubs.protocol`: `EXT_PROTOCOL_VERSION = 1`; `HELLO_TIMEOUT_S = 5.0`; `MAX_MESSAGE_BYTES = 1024 * 1024`; `BAD_HELLO_CODE = 4400`; `REPLACED_CODE = 4002`; `TYPE_PATTERN = r"^[a-z][a-z_]{0,31}$"`; `VERSION_PATTERN = r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,31}$"`; `CODE_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"`; `KIND_PATTERN = r"^[a-z][a-z_]{0,63}$"`; `class BadFrame(Exception)` z atrybutem `reason: str`; `parse_frame(data: str) -> dict[str, Any]`; modele pydantic `ExtHello` (`type: Literal["hello"]`, `ext: str`, `version: str`), `ExtCmdError` (`code: str`, `message: Any = None`: dowolna wartość, hub jej nie używa, więc `null` nie zamienia odmowy w czekanie do limitu; zmiana z przeglądu zadania 1), `ExtCmdResult` (`type: Literal["cmd_result"]`, `id: str`, `ok: bool`, `result: dict[str, Any] | None = None`, `error: ExtCmdError | None = None`), `ExtEvent` (`type: Literal["event"]`, `kind: str`, `data: dict[str, Any] = {}`).
  - `deskstation.hubs.base`: `class ExtensionError(Exception)` z atrybutem `message: str`; podklasy `ExtensionUnavailable`, `ExtensionTimeout`, `ExtensionCommandFailed` (dodatkowy atrybut `code: str`); `to_action_error(exc: ExtensionError) -> ActionError`; `class HubSubscription` z `async wait() -> None` i `close() -> None`; `class ExtensionHub` z konstruktorem `ExtensionHub(*, name: str, label: str, clock: Clock)` oraz:
    - `name: str`, `label: str`, `connected: bool` (właściwość), `closing: bool` (właściwość, czy `close()` już ruszyło), `pending_requests: int` (właściwość, liczba oczekujących komend);
    - `routes() -> list[web.RouteDef]`, `async handle(request: web.Request) -> web.WebSocketResponse`;
    - `health() -> ExtensionHealth`;
    - `async request(cmd: str, params: Mapping[str, Any] | None = None, *, timeout_s: float) -> dict[str, Any]`;
    - `async wait_connected(timeout_s: float) -> bool`;
    - `subscribe() -> HubSubscription`, `notify() -> None`;
    - `async close() -> None`;
    - metody dla podklas (domyślnie puste albo z wpisem w logu): `config_payload() -> dict[str, Any]` (domyślnie `{}`), `on_connected() -> None`, `on_disconnected() -> None`, `on_message(type: str, payload: dict[str, Any]) -> None` (domyślnie log `ext_message_ignored`), `on_event(kind: str, data: dict[str, Any]) -> None` (domyślnie log `ext_event_ignored`).
  - `tests.helpers.extension`: `async connect_extension(session: aiohttp.ClientSession, base_url: str, name: str, *, token: str, version: str = "0.1.0") -> tuple[aiohttp.ClientWebSocketResponse, dict[str, Any]]` (łączy się z `{base_url}/ext/{name}?token=…`, wysyła `hello`, zwraca gniazdo i odebrany `config`); `async next_json(ws: aiohttp.ClientWebSocketResponse, *, timeout: float = 2.0) -> dict[str, Any]` (następna ramka tekstowa jako JSON); `class RecordingHub(ExtensionHub)` z konstruktorem `RecordingHub(clock: Clock, *, name: str = "test", label: str = "Test")`, który zapisuje wywołania `on_connected`, `on_disconnected`, `on_message`, `on_event` (listy `connected_calls`, `disconnected_calls`, `messages`, `events`), a `config_payload()` zwraca `{"answer": 42}`; ustawiony atrybut `fail_with: Exception | None` sprawia, że `on_message` rzuca ten wyjątek.
  - Testy podmieniają `deskstation.hubs.base.HELLO_TIMEOUT_S` i `deskstation.hubs.base.HEARTBEAT_S` (`monkeypatch.setattr`), więc hub czyta obie stałe jako zmienne globalne swojego modułu w chwili użycia (nazwy importowane z `hubs.protocol` i `api.clients`).

**Wymagania:**
1. `name` musi pasować do `^[a-z]{1,32}$` (inaczej `ValueError` w konstruktorze). `routes()` zwraca `[web.get(f"/ext/{name}", self.handle)]`. Token sprawdza middleware aplikacji API przed uzgodnieniem połączenia (§5.1), więc hub go nie sprawdza.
2. `parse_frame(data)`: JSON (`json.loads`; `ValueError` i `RecursionError` → `BadFrame("json")`), obiekt (inaczej `BadFrame("not_object")`), `v == 1` (inaczej `BadFrame("version")`), `type` będący napisem pasującym do `TYPE_PATTERN` (inaczej `BadFrame("type")`). Każdy napis w wyniku (wartości i klucze, na każdej głębokości) ma samotne surogaty (U+D800–U+DFFF, które `json.loads` przepuszcza z `"\ud83d"`) zamienione na U+FFFD; poprawne pary zostają. Bez tego `model_dump_json`, zapis tematu do SQLite i `quote` rzucają wyjątek na tytule karty albo temacie maila. Wynik to cały obiekt. Modele mają `extra="ignore"` (rozszerzenie z repo może być nowsze albo starsze od daemona do czasu przeładowania, decyzja 2), a wymagane pola są ścisłe (`strict=True`: bez rzutowania typów).
3. `handle(request)`: `web.WebSocketResponse(heartbeat=HEARTBEAT_S, timeout=CLOSE_TIMEOUT_S, compress=False, max_msg_size=MAX_MESSAGE_BYTES)`. Hub po `close()` od razu zamyka nowe połączenie kodem `WSCloseCode.GOING_AWAY` (1001) z komunikatem `b"daemon stopping"`, bez czekania na `hello`.
4. **`hello`:** pierwsza ramka w ciągu `HELLO_TIMEOUT_S` musi być tekstem, przejść `parse_frame`, mieć `type == "hello"`, przejść walidację `ExtHello`, mieć `ext == name` i `version` pasującą do `VERSION_PATTERN`. Inaczej zamknięcie kodem `BAD_HELLO_CODE` z komunikatem `b"bad hello"` i wpis `ext_bad_hello` z `ext` i `reason` równym jednej ze stałych: `timeout`, `binary`, `json`, `not_object`, `version`, `type`, `fields`, `ext`. Hub nie wysyła wtedy `config` i nie zmienia stanu.
5. **Zaakceptowane `hello`:**
   - gdy inne połączenie jest aktywne: zamknięcie go kodem `REPLACED_CODE` z komunikatem `b"replaced"`, jego oczekujące komendy kończą się `ExtensionUnavailable`, wpis `ext_replaced` (decyzja 1);
   - nowe połączenie staje się aktywne: `connected = True`, `version` z `hello`, `since = clock.now()`;
   - pierwsza wiadomość do rozszerzenia to `{**config_payload(), "v": 1, "type": "config"}` (podklasa nie nadpisze `v` ani `type`);
   - potem `on_connected()`, `notify()` i wpis `ext_connected` (`ext`, `version`).
6. **Pętla odbioru** (aktywne połączenie): każda ramka tekstowa przez `parse_frame`; `BadFrame` → wpis `ext_bad_frame` (`reason`, `bytes`), dalej. Ramka binarna → `ext_bad_frame` z `reason="binary"`. Według `type`:
   - `ping` → nic (aktywność utrzymuje service worker Chrome, §8.1);
   - `hello` → wpis `ext_duplicate_hello`, nic więcej;
   - `cmd_result` → walidacja `ExtCmdResult` (błąd → `ext_bad_frame` z `reason="fields"` i `type`); rozstrzygnięcie oczekującej komendy o tym `id` tego połączenia; nieznane albo już rozstrzygnięte `id` → wpis `ext_unexpected_result` (bez wartości `id`);
   - `event` → walidacja `ExtEvent` i `kind` pasujący do `KIND_PATTERN` (błąd → `ext_bad_frame`); `on_event(kind, data)`;
   - każdy inny typ → `on_message(type, payload)`, gdzie `payload` to obiekt bez kluczy `v` i `type`.
   Wyjątek z `on_message` albo `on_event` → wpis `ext_handler_failed` (`type`, `error` = nazwa klasy) i połączenie działa dalej.
7. **Koniec połączenia** (zamknięcie przez rozszerzenie, brak ponga w `heartbeat`, ramka ponad `MAX_MESSAGE_BYTES` z kodem 1009, zamknięcie przez daemona): tylko gdy to wciąż aktywne połączenie: `connected = False`, `since = clock.now()`, oczekujące komendy kończą się `ExtensionUnavailable(f"{label}: rozszerzenie rozłączyło się w trakcie komendy")`, potem `on_disconnected()`, `notify()`, wpis `ext_disconnected` (`ext`, `code`). Koniec połączenia zastąpionego nie zmienia stanu huba (Review Focus 3).
8. **`request(cmd, params, timeout_s)`:**
   - `cmd` musi pasować do `TYPE_PATTERN` (inaczej `ValueError`: to błąd programisty);
   - brak aktywnego połączenia → od razu `ExtensionUnavailable(f"{label}: rozszerzenie niepołączone")`;
   - `id = f"d{n}"` z licznika huba rosnącego od 1; wysyłka `{"v": 1, "type": "cmd", "id": id, "name": cmd, "params": params or {}}` pod blokadą wysyłki połączenia; błąd wysyłki (`ConnectionError`, zamknięte gniazdo) → `ExtensionUnavailable` z tym samym komunikatem co przy braku połączenia;
   - brak odpowiedzi w `timeout_s` → `ExtensionTimeout(f"{label}: brak odpowiedzi rozszerzenia w {timeout_s:g} s")`;
   - `ok: true` → `result`, a dla `result: null` → `{}`;
   - `ok: false` → `ExtensionCommandFailed` z `code` równym `error.code`, gdy pasuje do `CODE_PATTERN`, inaczej `"unknown"` (także przy braku `error`), i komunikatem `f"{label}: komenda {cmd} nie powiodła się ({code})"`;
   - każda ścieżka (także anulowanie wołającego) usuwa wpis z oczekujących; spóźniona odpowiedź na usunięty wpis to tylko `ext_unexpected_result`.
9. `to_action_error(exc)`: `ExtensionUnavailable` → `ActionError("unavailable", exc.message)`, `ExtensionTimeout` → `ActionError("timeout", exc.message)`, `ExtensionCommandFailed` → `ActionError("failed", exc.message)`.
10. `health()` → `ExtensionHealth(connected=…, version=…, since=…)` (decyzja 3): `since` to chwila ostatniej zmiany `connected`, a przed pierwszym połączeniem chwila utworzenia huba (`clock.now()` w konstruktorze); `version` z ostatniego zaakceptowanego `hello`, zostaje po rozłączeniu, `None` przed pierwszym połączeniem.
11. `subscribe()`: nowa subskrypcja jest „brudna”, więc pierwsze `wait()` wraca od razu. `notify()` oznacza wszystkie subskrypcje. Kilka `notify()` przed `wait()` daje jeden powrót (koalescencja jak w `StateStore.Subscription`). `close()` wypisuje subskrypcję z huba. Hub woła `notify()` przy połączeniu i rozłączeniu; podklasy wołają je po zapisaniu nowego stanu z rozszerzenia.
12. `wait_connected(timeout_s)`: `True` od razu przy aktywnym połączeniu; inaczej czeka na zaakceptowane `hello` najwyżej `timeout_s`, potem `False`. Przeznaczenie: `tab_group` w M4 („uruchamia Chrome i czeka do 20 s na rozszerzenie”, spec §9).
13. `close()`: idempotentne; od tej chwili nowe połączenia dostają 1001 (wymaganie 3); aktywne połączenie zamykane kodem 1001 z komunikatem `b"daemon stopping"` w limicie `CLOSE_TIMEOUT_S` (po przekroczeniu `close()` i tak wraca); oczekujące komendy kończą się `ExtensionUnavailable`.
14. Logi spełniają sekcję „Bezpieczeństwo i dane” (Review Focus 1). Pól `id`, `params`, `result`, `error.message`, `payload` i `data` nie loguje się nigdy.

**Testy akceptacyjne** (aplikacja `web.Application(middlewares=[auth_middleware(TOKEN)])` z `hub.routes()`, klient testowy aiohttp, `RecordingHub(FakeClock())`; logi przechwytywane jak w `tests/test_logging.py`):
- `parse_frame`: `'{"v":1,"type":"tabs","tabs":[]}'` → obiekt; `"[1]"` → `not_object`; `'{"v":2,"type":"x"}'` → `version`; `'{"v":1,"type":"Zły"}'` → `type`; `"{zly"` → `json`; `ExtCmdResult` z `"ok": "true"` (napis) → błąd walidacji (tryb ścisły); `ExtHello` z dodatkowym polem `extra` → przechodzi. Surogaty: `'{"v":1,"type":"tabs","t":"a\\ud83db","\\udc00k":["\\ud83d\\ude00"]}'` → `t == "a\ufffdb"`, klucz `"\ufffdk"`, para `😀` bez zmian; wynik przechodzi `json.dumps(…, ensure_ascii=False).encode()` bez wyjątku.
- Bez tokenu albo ze złym tokenem → HTTP 401, bez uzgodnienia połączenia.
- Poprawne `hello` (`connect_extension`) → pierwsza wiadomość od daemona to dokładnie `{"answer": 42, "v": 1, "type": "config"}`; `hub.health()` ma `connected=True`, `version="0.1.0"`, `since` z zegara; `on_connected` wywołane raz; subskrypcja obudzona.
- Złe `hello` → zamknięcie 4400 i `ext_bad_hello` z właściwym `reason`, `config` niewysłany, `health().connected is False`, osobno dla: `ext: "inne"`, `v: 2`, brak `version`, `version: "1 0"`, `version` z 33 znakami, nie-JSON, ramka binarna, brak `hello` w ciągu `HELLO_TIMEOUT_S` obniżonego przez `monkeypatch` do 0,05 s.
- **Review Focus 3:** drugie połączenie z poprawnym `hello` → pierwsze dostaje zamknięcie 4002; po zakończeniu pierwszego `health().connected` dalej `True`, `version` z drugiego `hello`, `on_disconnected` niewywołane.
- `request("echo", {"a": 1}, timeout_s=1)` → rozszerzenie dostaje dokładnie `{"v": 1, "type": "cmd", "id": "d1", "name": "echo", "params": {"a": 1}}`; odpowiedź `{"v": 1, "type": "cmd_result", "id": "d1", "ok": true, "result": {"b": 2}}` → wynik `{"b": 2}`; `result: null` → `{}`; dwie komendy naraz z odpowiedziami w odwrotnej kolejności → każda dostaje swój wynik.
- **Review Focus 2:** brak odpowiedzi przy `timeout_s=0.05` → `ExtensionTimeout` z komunikatem `Test: brak odpowiedzi rozszerzenia w 0.05 s`, potem spóźniony `cmd_result` dla `d1` → tylko `ext_unexpected_result`, następna komenda działa; rozłączenie w trakcie → `ExtensionUnavailable` z „rozłączyło się w trakcie komendy”; zastąpienie w trakcie → `ExtensionUnavailable`; anulowanie zadania wołającego → `pending_requests == 0`; po każdym z tych przypadków test kończy się bez ostrzeżeń `Future exception was never retrieved` (pytest z `-W error::pytest.PytestUnraisableExceptionWarning` dla tego pliku albo sprawdzenie, że nie zalogowano wyjątku pętli).
- `ok: false` z `error {code: "no_tab", message: "SEKRET"}` → `ExtensionCommandFailed`, `code == "no_tab"`, komunikat `Test: komenda echo nie powiodła się (no_tab)`; `code: "Zły kod!"` i brak `error` → `code == "unknown"`; `SEKRET` ani w komunikacie, ani w logach.
- Brak połączenia → `request` od razu rzuca `ExtensionUnavailable` z `Test: rozszerzenie niepołączone`; `to_action_error` daje kody `unavailable`, `timeout`, `failed` z tym samym komunikatem.
- **Review Focus 1:** ramka `{"v":1,"type":"tabs","tabs":[{"title":"SEKRET"}]}` → `on_message("tabs", {"tabs": [{"title": "SEKRET"}]})`; gdy `on_message` rzuca `RuntimeError("SEKRET")` → wpis `ext_handler_failed` z `error="RuntimeError"`, połączenie działa (kolejne `request` przechodzi); ramki `"{SEKRET"`, `["SEKRET"]`, `{"v":1,"type":"cmd_result","id":"SEKRET"}` (brak `ok`) i `{"v":1,"type":"event","kind":"Zły","data":{"x":"SEKRET"}}` → pominięte, połączenie działa; w całym przechwyconym wyjściu logów nie ma `SEKRET`.
- `event` `{"v":1,"type":"event","kind":"meet_joined","data":{"x":1}}` → `on_event("meet_joined", {"x": 1})`.
- Ramka większa niż `MAX_MESSAGE_BYTES` (wysłana raz) → połączenie zamknięte, `health().connected is False`, `on_disconnected` wywołane.
- Brak ponga: klient z `autoping=False` przy `HEARTBEAT_S` obniżonym przez `monkeypatch` (stała czytana przez hub z modułu `deskstation.hubs.base`) zostaje rozłączony, hub `connected is False`.
- `close()` → rozszerzenie dostaje zamknięcie 1001; nowe połączenie po `close()` → 1001 bez `config`; oczekująca komenda → `ExtensionUnavailable`; drugie `close()` nie rzuca.
- `wait_connected(0.05)` bez rozszerzenia → `False`; z rozszerzeniem łączącym się w trakcie czekania → `True`.
- Subskrypcja: pierwsze `wait()` wraca od razu; następne czeka do połączenia; po rozłączeniu wraca znowu; trzy `notify()` przed `wait()` → jeden powrót, a kolejne `wait()` czeka.

- [ ] **Krok 1:** Napisz testy akceptacyjne i pomocnik `tests/helpers/extension.py`; uruchom: nie przechodzą z powodu braku modułów.
- [ ] **Krok 2:** Zaimplementuj `hubs/protocol.py` i `hubs/base.py`.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `feat(hubs): protokół rozszerzeń i ExtensionHub`.

---

### Zadanie 2: Huby w daemonie: trasy, `health.extensions`, zatrzymanie, `doctor`, `UrlOpener` z `match`

Po zadaniu 1. Fundament nie rejestruje żadnego konkretnego huba: robią to M4 (`chrome`) i M5 (`thunderbird`) w swoich blokach `Daemon.__init__`. Testy podają hub testowy przez parametr `extension_hubs`.

**Files:**
- Create: `tests/test_app_extensions.py`, `tests/sources/test_health_extensions.py`, `tests/integrations/test_opener_match.py`, `tests/test_doctor_extensions.py`
- Modify: `src/deskstation/app.py` (`Daemon.__init__`, `Daemon.stop`), `src/deskstation/sources/health.py`, `src/deskstation/integrations/chrome.py`, `tests/helpers/opener.py`, `src/deskstation/doctor.py` (`check_extensions`, linia w `run_checks`), `tests/test_app.py` (tylko `make_daemon`), `docs/verification.md`

**Interfaces:**
- Consumes: zadanie 1 (`ExtensionHub`, `connect_extension`, `next_json`); M6: `ApiServer(…, extra_routes=…)`, `claude_hook_routes`; M1: `check_daemon` (wzór zapytania `/api/v1/state`), `tests.helpers.fake_dbus.export_desktop`, `tests.helpers.wait.wait_until`.
- Produces:
  - `Daemon.__init__(…, extension_hubs: Sequence[ExtensionHub] = ())`; atrybut `Daemon.extensions: dict[str, ExtensionHub]`.
  - `build_health(store, detection, daemon, extensions: Callable[[], dict[str, ExtensionHealth]] = dict)`; `HealthSource(store, detection, daemon, *, extensions: Callable[[], dict[str, ExtensionHealth]] = dict, debounce_s=…, period_s=…)`.
  - `UrlOpener.open(self, url: str, *, match: str | None = None) -> None`: `match` to początek adresu karty, której szuka rozszerzenie (M4); `None` oznacza regułę domyślną z §8.1 (pochodzenie + ścieżka). `ChromeOpener.open(url, *, match=None)` ignoruje `match`.
  - `RecordingOpener.matches: list[str | None]` (dopisywane razem z `urls`).
  - `async deskstation.doctor.check_extensions(api: ApiConfig, token: str) -> list[Check]`.
  - `tests.test_app.make_daemon(…, extension_hubs: Sequence[ExtensionHub] = ())` przekazuje parametr do `Daemon`.

**Wymagania:**
1. `Daemon.__init__`: `self.extensions = {hub.name: hub for hub in extension_hubs}` przed linią `self.opener = ChromeOpener(…)` i przed pierwszym `register_*` (powtórzona nazwa → `ValueError`). Blok M4 tworzy tam swój hub i podmienia `self.opener`, zanim akcje dostaną opener przy rejestracji. Bloki M4 i M5 dopiszą tu swoje huby (`self.extensions[hub.name] = hub`) przed utworzeniem `ApiServer`: trasy hubów są zbierane tuż przed nim i dokładane do `extra_routes` za trasami hooków Claude: `extra_routes=[*claude_hook_routes(…), *(route for hub in self.extensions.values() for route in hub.routes())]`.
2. `HealthSource` dostaje `extensions=lambda: {name: hub.health() for name, hub in self.extensions.items()}` (odczyt w chwili budowy tematu, więc kolejność dopisywania hubów nie ma znaczenia).
3. `Daemon.stop()`: po `mark_logging_out()` `await asyncio.gather(self.server.stop(), *(hub.close() for hub in self.extensions.values()), return_exceptions=True)`; wyjątek któregoś elementu → wpis `extension_close_failed` (`error` = nazwa klasy), zatrzymanie idzie dalej. Kolejność §11 bez zmian (klienci WS dostają 4001 jak dotąd), a zamykanie hubów biegnie równolegle ze `server.stop()`, więc nie wydłuża budżetu (`test_stop_budget_fits_spec` bez zmian).
4. `build_health`: `extensions` w temacie to wynik dostawcy (bez hubów `{}`, więc istniejący test `health.extensions == {}` przechodzi bez zmian). `HealthSource` przebudowuje temat także wtedy, gdy zmienił się wynik dostawcy: obecne porównanie `detection()` co `debounce_s` obejmuje parę `(detection(), extensions())`.
5. `UrlOpener` i `ChromeOpener` jak w „Interfaces”; wywołania z M2 i M3 (`opener.open(url)`) zostają bez zmian. `RecordingOpener.open(url, *, match=None)` dopisuje `url` do `urls` i `match` do `matches`, a ustawiony `error` dalej rzuca przed zapisem.
6. `check_extensions(api, token)`: `GET {api.client_url}/api/v1/state` z tymi samymi nagłówkami i limitem co `check_daemon`. Gdy temat `health` ma status `ok`: jedna pozycja na wpis `data.extensions`, alfabetycznie po nazwie, nazwa pozycji `rozszerzenie {nazwa}`:
   - `connected: true` → ✔ `połączone, wersja {version}`;
   - `connected: false` → ✘ `niepołączone od {since w Europe/Warsaw, %Y-%m-%d %H:%M}; instrukcja: docs/setup.md` (decyzja 4).
   Pusty `extensions`, błąd zapytania, kod inny niż 200, zły JSON, odpowiedź spoza protokołu albo `health` w stanie innym niż `ok` → `[]` (problem z API zgłasza już `check_daemon`). `run_checks` dokłada wynik zaraz po `check_daemon`, gdy token się wczytał.
7. `docs/verification.md`: nowa sekcja „Fundament rozszerzeń: kontrola po scaleniu” z tabelą kroków z sekcji „Kontrola po scaleniu” tego planu (kolumny „Wynik (pc30)” i „Wynik (jdud-Latitude-5420)” puste).

**Testy akceptacyjne:**
- Daemon (`make_daemon(…, extension_hubs=[RecordingHub(SystemClock())])`, prywatna szyna jak w `tests/test_app.py`): `connect_extension` na `ws://127.0.0.1:{bound_port}/ext/test` → `config`; w ciągu 2 s `GET /api/v1/state` pokazuje wpis `health.data.extensions["test"] == {"connected": true, "version": "0.1.0", "since": …}` (asercja na wpisie, nie na całym słowniku, bo M4 rejestruje hub `chrome` w każdym daemonie); po zamknięciu gniazda `connected: false`; `/ext/test` bez tokenu → 401.
- Przy blokadzie w atrapie logind `health` dalej zawiera `extensions` (temat widoczny, spec §6).
- **Review Focus 4:** `daemon.stop()` przy połączonym rozszerzeniu → rozszerzenie dostaje zamknięcie 1001, klient API dostaje 4001 jak dotąd, a całe `stop()` trwa krócej niż `SHUTDOWN_TIMEOUT_S`; to samo, gdy atrapa rozszerzenia nie odpowiada na zamknięcie (nie czyta gniazda); połączenie z `/ext/test` po rozpoczęciu `stop()` → 1001 bez `config`.
- Dwa huby o tej samej nazwie → `ValueError`.
- `build_health(…, extensions=lambda: {"test": ExtensionHealth(connected=True, version="1.0", since=…)})` → `health.extensions["test"].connected is True`; `HealthSource` z `debounce_s=0.01` i dostawcą zmieniającym wynik publikuje nowy `health` bez żadnej zmiany innych tematów.
- `ChromeOpener.open(url, match="https://x.example/")` uruchamia dokładnie ten sam argv co `open(url)` (atrapa `Launcher`); `RecordingOpener` po `open("https://a.example/", match="https://a.example/")` i `open("https://b.example/")` ma `urls` z oboma adresami i `matches == ["https://a.example/", None]`; istniejące testy M2 i M3 przechodzą bez zmian.
- `check_extensions` (serwer testowy aiohttp z `/api/v1/state`): dwa wpisy → dwie pozycje alfabetycznie, ✔ z wersją i ✘ z datą w czasie lokalnym; `extensions: {}` → `[]`; `health` ze statusem `stale` → `[]`; HTTP 500 i brak serwera → `[]`; `run_checks` z atrapami ma pozycje `rozszerzenie …` zaraz po `API daemona`.

- [ ] **Krok 1:** Napisz testy akceptacyjne; uruchom: nie przechodzą z powodu braku parametrów i funkcji.
- [ ] **Krok 2:** Zaimplementuj zmiany w `app.py`, `health.py`, `chrome.py`, `opener.py`, `doctor.py`, `make_daemon`.
- [ ] **Krok 3:** Dopisz sekcję do `docs/verification.md`.
- [ ] **Krok 4:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 5:** Commit: `feat(hubs): huby w daemonie, health.extensions, doctor i UrlOpener z match`.

---

### Zadanie 3: Moduł JS `daemon_link` (wspólny dla rozszerzeń)

Czysta logika połączenia rozszerzenia z daemonem, bez API przeglądarki (`chrome.*`, `browser.*`, `messenger.*`): `WebSocket`, timery i odczyt ustawień są wstrzykiwane. M4 kopiuje plik do `extensions/chrome/lib/daemon_link.js`, M5 do `extensions/thunderbird/lib/daemon_link.js`. Zmiany zawsze w kopii kanonicznej, potem kopiowanie. Równolegle z zadaniem 1.

**Files:**
- Create: `extensions/package.json`, `extensions/common/daemon_link.js`, `extensions/tests/common/daemon_link.test.js`, `tests/test_extensions_shared.py`

**Interfaces:**
- Produces (`extensions/common/daemon_link.js`, ES module):
  - stałe: `PROTOCOL_VERSION = 1`, `PING_INTERVAL_MS = 20000`, `BACKOFF_MIN_MS = 1000`, `BACKOFF_MAX_MS = 30000`, `DEFAULT_DAEMON_URL = "ws://127.0.0.1:8765"`, `SETTINGS_KEYS = { daemonUrl: "daemon_url", token: "token" }`, `CLOSE_REPLACED = 4002`, `CLOSE_BAD_HELLO = 4400`;
  - `backoffDelay(attempt)`: `Math.min(BACKOFF_MIN_MS * 2 ** attempt, BACKOFF_MAX_MS)`;
  - `normalizeSettings(stored)` → `{ daemonUrl, token }` (z obiektu `storage.local` o kluczach `SETTINGS_KEYS`);
  - `endpointUrl(daemonUrl, ext, token)` → `` `${daemonUrl}/ext/${ext}?token=${encodeURIComponent(token)}` ``;
  - `class DaemonLink` z konstruktorem `new DaemonLink({ ext, version, loadSettings, onMessage, onStatus = () => {}, WebSocketImpl = globalThis.WebSocket, timers = globalThis })`, metodami `start()`, `restart()`, `stop()`, `send(message) -> boolean` i getterem `status` (`"stopped" | "no_token" | "bad_url" | "connecting" | "connected" | "waiting"`).

**Wymagania:**
1. Nagłówek pliku: komentarz, że to kopia kanoniczna, a `extensions/<ext>/lib/daemon_link.js` muszą być z nią identyczne bajt w bajt (pilnuje `tests/test_extensions_shared.py`).
2. `normalizeSettings`: `daemonUrl` z `stored.daemon_url`, przycięty, bez końcowych `/`, domyślnie `DEFAULT_DAEMON_URL` (decyzja 5); `token` z `stored.token`, przycięty, domyślnie `""`.
3. `start()` (idempotentne): `loadSettings()` (Promise ze zwykłym obiektem z `storage.local`) i `normalizeSettings`. Pusty token → status `no_token`, bez połączenia i bez ponowień do `restart()`. `daemonUrl` niezaczynający się od `ws://` albo `wss://` → status `bad_url`, tak samo.
4. Połączenie: `new WebSocketImpl(endpointUrl(…))`, status `connecting`. Po `open`: wysłanie `{"v":1,"type":"hello","ext":ext,"version":version}`, potem `{"v":1,"type":"ping"}` co `PING_INTERVAL_MS`, tylko przy otwartym gnieździe.
5. Odbiór: `JSON.parse(event.data)`; nie-obiekt, `v !== 1` albo brak napisu `type` → pominięcie. `config` → status `connected`, licznik prób zerowany, potem `onMessage(msg)`. Każdy inny typ → `onMessage(msg)`. Wyjątek z `onMessage` jest łapany, a połączenie zostaje. Do konsoli trafia najwyżej `type`, bez treści.
6. Zamknięcie albo błąd gniazda: koniec pingów; gdy link nie jest zatrzymany: status `waiting` i jedno ponowienie po `backoffDelay(próby)`, potem `próby += 1`. Po kodzie `CLOSE_REPLACED` albo `CLOSE_BAD_HELLO` ponowienie po `BACKOFF_MAX_MS` (decyzja 1). Nigdy dwa gniazda ani dwa zaplanowane ponowienia naraz.
7. `restart()`: anuluje zaplanowane ponowienie, zamyka bieżące gniazdo (kod 1000), zeruje licznik prób i zaczyna jak `start()` z nowym odczytem ustawień. Rozszerzenia wołają je po zmianie ustawień w opcjach.
8. `send(message)`: `false`, gdy gniazdo nie jest otwarte; inaczej wysyła `JSON.stringify({ ...message, v: 1 })` i zwraca `true`.
9. `stop()`: anuluje timery, zamyka gniazdo (kod 1000), status `stopped`, bez ponowień.
10. `tests/test_extensions_shared.py`: kopia kanoniczna istnieje; dla każdego pliku z `glob("extensions/*/lib/daemon_link.js")` treść jest identyczna z kanoniczną (parametryzacja; bez kopii test parametryzowany jest pomijany).

**Testy akceptacyjne** (`node --test` z `extensions/`; atrapa `FakeWebSocket` zapisuje wysłane ramki i pozwala wywołać `open`, `message`, `close`; atrapa timerów z ręcznym przesuwaniem czasu, bez prawdziwego czekania):
- `backoffDelay`: 0 → 1000, 1 → 2000, 4 → 16000, 5 → 30000, 10 → 30000.
- `normalizeSettings({})` → `{daemonUrl: "ws://127.0.0.1:8765", token: ""}`; `{daemon_url: " ws://127.0.0.1:9000/ ", token: " t "}` → `ws://127.0.0.1:9000` i `t`; `endpointUrl("ws://h:1", "chrome", "a&b=c d")` → `ws://h:1/ext/chrome?token=a%26b%3Dc%20d`.
- Bez tokenu → status `no_token`, żadnego `FakeWebSocket`; `restart()` po zapisaniu tokenu → jedno połączenie. `daemon_url: "http://x"` → `bad_url`.
- Po `open` pierwsza ramka to `hello` z `ext` i `version`; po 20 s `ping`, po 40 s drugi `ping`; po zamknięciu żadnych pingów.
- Backoff: zamknięcie → nowe gniazdo po 1 s; kolejne zamknięcie → po 2 s; `config`, potem zamknięcie → znowu po 1 s; zamknięcie kodem 4002 albo 4400 → po 30 s.
- **Review Focus 5:** `restart()` w stanie `waiting` → dokładnie jedno nowe gniazdo i żadnego drugiego po upływie starego opóźnienia; dwa szybkie `start()` → jedno gniazdo; `stop()`, potem zamknięcie gniazda → bez ponowienia.
- Ramki `"{zly"`, `"[1]"`, `{"type":"config"}` (bez `v`) i `{"v":2,"type":"config"}` → pominięte (status bez zmian, `onMessage` niewywołane); `onMessage` rzucające wyjątek → kolejne wiadomości dalej dochodzą.
- `send({type: "tabs", v: 7})` przy otwartym gnieździe → wysłane `{"type":"tabs","v":1}`, wynik `true`; przy zamkniętym → `false`, nic nie wysłane.
- `uv run pytest tests/test_extensions_shared.py`: przechodzi z samą kopią kanoniczną; tymczasowa kopia różniąca się jednym bajtem (w `tmp_path` przez podmianę katalogu bazowego w teście) → test wykrywa różnicę.

- [ ] **Krok 1:** Napisz testy JS i test pytest; uruchom `(cd extensions && node --test)`: nie przechodzą z powodu braku modułu.
- [ ] **Krok 2:** Zaimplementuj `extensions/package.json` i `extensions/common/daemon_link.js`.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check, `(cd extensions && node --test)`).
- [ ] **Krok 4:** Commit: `feat(ext): wspólny moduł połączenia rozszerzeń z daemonem`.

---

## Jak M4 i M5 korzystają z fundamentu

Wiąże plany M4 i M5. Zmiana tego kontraktu wymaga zmiany planu fundamentu.

- **Hub:** podklasa `ExtensionHub` w `hubs/browser.py` (`BrowserHub`, `name="chrome"`, `label="Chrome"`) albo `hubs/mail.py` (`MailHub`, `name="thunderbird"`, `label="Thunderbird"`). `config_payload()` zwraca pola `config` z §8 (Chrome: `watch`, `meet`; TB: `{}`). `on_message` waliduje własny typ stanu (`tabs`, `mail_state`) własnym modelem, zapisuje ostatni stan i woła `notify()`. Błąd walidacji → wpis bez treści (wzór z zadania 1), stan bez zmian. Stan z rozszerzenia czyści się w `on_connected` i `on_disconnected`, żeby po ponownym połączeniu temat nie dostał starych danych jako świeżych.
- **Źródło tematu** (`messengers`, `mail`): `EventSource` w pętli `await subscription.wait()`; bez połączenia `ctx.fail(ErrorKind.UNAVAILABLE, "<Etykieta> niepołączony")` (temat `stale` z ostatnimi danymi, spec §7.6, §7.10); po połączeniu, ale przed pierwszym stanem, nic nie publikuje; z nowym stanem `ctx.publish(model)`.
- **Akcje i komendy:** `await hub.request(…, timeout_s=…)`, a `ExtensionError` zamieniany przez `to_action_error`. Otwieranie adresów zawsze przez `UrlOpener.open(url, match=…)`, nigdy wprost przez hub.
- **Daemon:** w bloku etapu `self.extensions[hub.name] = hub` przed utworzeniem `ApiServer`. Trasa, `health.extensions`, `doctor` i zamykanie przy zatrzymaniu działają wtedy bez dalszych zmian.
- **JS:** kopia `extensions/common/daemon_link.js` w `extensions/<ext>/lib/daemon_link.js` (identyczna), ustawienia w `storage.local` pod kluczami `SETTINGS_KEYS`, testy JS w `extensions/tests/<ext>/`.
- **Testy:** `tests.helpers.extension.connect_extension` i `next_json` jako atrapa rozszerzenia po stronie daemona.

## Kontrola po scaleniu

Fundament nie ma części widocznej dla użytkownika (żadnego konkretnego rozszerzenia), więc wystarcza krótka kontrola usługi. Wykonuje ją użytkownik na każdej maszynie po scaleniu do `main` (agent nie restartuje usługi). Wyniki w `docs/verification.md`.

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | `git pull`, `uv sync`, `systemctl --user restart deskstation`, po 10 s `uv run deskstation doctor` | te same pozycje co przed scaleniem, bez pozycji `rozszerzenie …` (żaden hub nie jest jeszcze zarejestrowany) |
| 2 | `systemctl --user restart deskstation`, potem `journalctl --user -u deskstation --since "-1 min" \| grep -E "daemon_stopped\|shutdown_timeout\|extension_close_failed"` | jest `daemon_stopped`, nie ma `shutdown_timeout` ani `extension_close_failed` |

## Decyzje użytkownika (2026-10-02)

Wszystkie rekomendacje planu przyjęte. Miejsca w zadaniach, których dotyczą, mają dopisek „decyzja N”.

1. **Dwa połączenia tego samego rozszerzenia:** nowsze zastępuje starsze (stare dostaje 4002), a rozszerzenie po 4002 czeka 30 s przed ponowieniem. Przeładowanie rozszerzenia przejmuje połączenie od razu. Dwa profile Chrome z rozszerzeniem przejmowałyby je co 30 s; zakładamy jeden profil.
2. **Zgodność wersji:** nieznane pola w wiadomościach rozszerzeń są ignorowane, a nieznane typy logowane i pomijane. Rozszerzenie ładowane z repo może być nowsze albo starsze od daemona do czasu przeładowania.
3. **`health.extensions.<nazwa>`:** `since` to chwila ostatniej zmiany stanu połączenia (przed pierwszym połączeniem start daemona), `version` zostaje po rozłączeniu.
4. **`doctor` i niepołączone rozszerzenie:** ✘ (spec §4.4: `doctor` sprawdza połączenia rozszerzeń), także przez kilka sekund po restarcie usługi, zanim rozszerzenia połączą się ponownie (ponowienia co 1, 2, 4… s).
5. **Adres daemona w opcjach rozszerzenia:** pole z domyślnym `ws://127.0.0.1:8765` obok tokenu, bo `api.listen` można zmienić w configu.

## Sprzeczności i uwagi wobec specu

- §8 nie określa kodów zamknięcia przy złym `hello` i przy zastąpieniu połączenia. Plan ustala 4400 i 4002. To wewnętrzny protokół daemona i własnych rozszerzeń, bez wpływu na klientów z §5.
- §8 nie mówi, czy daemon odpowiada na `ping`. Plan: nie odpowiada. `ping` służy aktywności service workera Chrome (§8.1), a żywotność połączenia sprawdza `heartbeat` WS (pong odsyła sama przeglądarka).
- §4.1 wymienia `request(cmd, params, timeout)`. Plan ma `request(cmd, params, *, timeout_s)`: ta sama semantyka, nazwa jak w reszcie kodu.

## Pokrycie specu

| Spec | Zadanie |
|---|---|
| §4.1 `hubs/`, RPC `request`, ostatni stan | 1 (baza), M4/M5 (podklasy) |
| §5.1 token na każdym endpoincie, 401 przed uzgodnieniem | 1, 2 |
| §5.4 `health.extensions` | 1 (`health()`), 2 (temat) |
| §6 wejścia przy blokadzie, bramka jako jedyne wyjście | 1, 2 |
| §8 protokół: `hello`, `ping`, `cmd`, `cmd_result`, `event`, `config`, token w `?token=`, ping co 20 s, backoff 1→30 s | 1 (daemon), 3 (JS) |
| §11 zatrzymanie w 5 s | 2 |
| §12 bez treści w logach, komunikaty ze stałych | 1, 2 |
| §15 `node --test` | 3 |
