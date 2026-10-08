# Deskstation M5 (rozszerzenie Thunderbirda): plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Temat `mail` z czterech skrzynek w Thunderbirdzie (`MailHub` i rozszerzenie MailExtension), zdarzenia `new_item` dla nowych maili i akcja `mail.open`. Kryterium z §16: 4 konta widoczne; przeczytanie w Gmailu webowym usuwa mail z listy w ≤ 1 min; `mail.open` otwiera dokładnie ten mail w Gmailu (decyzja 1).

**Architecture:** Rozszerzenie Thunderbirda (`extensions/thunderbird/`, manifest v2 z trwałym tłem) łączy się z daemonem przez `daemon_link.js` z fundamentu. Zbiera konta, liczniki nieprzeczytanych w folderach Odebrane i do 50 najnowszych nieprzeczytanych, po czym wysyła pełny `mail_state`: po `config` od daemona, po zdarzeniach z opóźnieniem zbiorczym 500 ms i co 5 min. `MailHub` (podklasa `ExtensionHub`) waliduje `mail_state` i trzyma ostatni stan bieżącego połączenia. `MailSource` (`EventSource`) czeka na zmiany huba i buduje temat `mail`: konta dopasowane po adresie do `mail.accounts`, linki webmaila, podglądy. Nowe wiadomości ogłasza przez `SeenStore` i `announce_new_items`. `mail.open` otwiera `url` z tematu przez `UrlOpener` z `match`. Do klientów wszystko idzie przez `PrivacyGate`.

**Tech Stack:** Python 3.12, `aiohttp` 3.14, `pydantic` 2.13 (`serialize_by_alias` od 2.11), `structlog`; testy `pytest`, `pytest-asyncio`, `pytest-aiohttp`. JS: ES modules, `node --test` (Node ≥ 20), bez npm i bez kroku budowania. Thunderbird MailExtension MV2 (TB ≥ 128; na pc30 TB 140.7.1esr z pakietu deb). Archiwum XPI: `python3 -m zipfile`.

**Spec:** `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md`, wiersz M5 w §16 oraz §2, §3 (D3), §4.1 (`MailHub`), §4.2, §5.4 (`mail`), §5.5 (`new_item`), §6, §7.6, §8, §8.2, §9 (`mail.open`), §11, §12, §13 (`mail`), §14 krok 5, §15, §17.

**Wymaga w `main`:**
- **Fundament rozszerzeń** (`docs/superpowers/plans/2026-10-02-fundament-rozszerzen.md`):
  - `deskstation.hubs.protocol` (`VERSION_PATTERN`, `MAX_MESSAGE_BYTES`);
  - `deskstation.hubs.base` (`ExtensionHub`, `HubSubscription`);
  - `Daemon.extensions`, trasy hubów w `extra_routes`, `health.extensions`, `check_extensions` w `doctor`, zamykanie hubów w `Daemon.stop()`;
  - `UrlOpener.open(url, *, match=None)`, `RecordingOpener.matches`;
  - `tests/helpers/extension.py` (`connect_extension`, `next_json`);
  - `extensions/package.json`, `extensions/common/daemon_link.js` (`DaemonLink`, `SETTINGS_KEYS`, `normalizeSettings`, `DEFAULT_DAEMON_URL`), atrapy w `extensions/tests/common/daemon_link.test.js`, `tests/test_extensions_shared.py`.
- **M3** (w `main` od 2026-10-02): `sources/preview.py` (`preview`, `PREVIEW_CHARS`), `_EMAIL_RE` w `config.py`, wzór akcji `chat.open` (`actions/chat.py`) i tematu z `new_item` (`sources/chat.py`).
- **M6** (w `main` od 2026-10-02): `ApiServer(…, extra_routes=…)`, blok Claude w `Daemon.__init__` (blok M5 idzie za nim, przed `daemon_info = DaemonHealth(...)`), `make_daemon` z domyślną sekcją `claude` (`fake_claude()`: atrapa ccusage).
- **Wcześniejsze etapy:** `sources/new_items.py` (`announce_new_items`), `core/seen.py` (`SeenStore`, `new_item_payloads`, `BULK_THRESHOLD`), `core/supervisor.py` (`EventSource`, `SourceContext`), `core/privacy.py` (`COUNTERS`).

Gałąź `feat/m5-thunderbird`, worktree `.worktrees/m5-thunderbird`. Zadanie 4 w osobnym worktree `.worktrees/m5-thunderbird-ext` (gałąź `feat/m5-thunderbird-ext` od `feat/m5-thunderbird`).

---

## Global Constraints

Każde zadanie spełnia też wszystko z tej sekcji.

**Narzędzia i styl**
- Po każdym zadaniu zielone: `uv run pytest`, `uv run mypy --strict src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`. Zadania, które dotykają `extensions/`, dodatkowo `(cd extensions && node --test)` (Node z nvm w `PATH`: pc30 v20, `jdud-Latitude-5420` v22).
- Komentarze, docstringi, komunikaty i dokumenty po polsku, identyfikatory po angielsku, styl jak w kodzie M1–M3.
- Commity po polsku (`feat(mail): …`, `feat(ext): …`), `git add` z jawnymi ścieżkami, z liniami atrybucji wymaganymi w danej sesji.
- Bez kodu w planie: implementer pisze kod sam w TDD (najpierw test, który nie przechodzi z właściwego powodu). Dosłowne wartości w planie (ścieżki, nazwy pól, komunikaty, kształty JSON, sygnatury, stałe) są wiążące.
- Bez nowych zależności Pythona. JS bez zależności npm: w testach tylko `node:test`, `node:assert/strict`, `node:fs`.
- Przeglądy w trybie lżejszym (`CLAUDE.md`): implementer, potem jeden łączony przegląd zgodności i jakości. Zadania 1 i 3 (treść poczty w logach, prywatność przy blokadzie) dostają przegląd głęboki.
- API Thunderbirda: źródłem prawdy dla TB 140.7.1 są schematy w `/usr/lib/thunderbird/omni.ja` na pc30 (pakiet deb, odczyt `unzip -p /usr/lib/thunderbird/omni.ja chrome/messenger/content/messenger/schemas/messages.json`, tak samo `folders.json`, `accounts.json`, `identities.json`). Na snapie ten sam plik leży w katalogu snapa (`find /snap/thunderbird/current -name omni.ja`). Strony webextension-api.thunderbird.net/en/esr-mv2/ opisują już częściowo nowsze wydanie (inne sygnatury). Rozszerzenie używa wyłącznie: `accounts.list`, `folders.query`, `folders.getFolderInfo`, `messages.query`, `messages.continueList`, `messages.onNewMailReceived`, `messages.onUpdated`, `folders.onFolderInfoChanged`, `storage.local.get`/`set`, `storage.onChanged`, `runtime.getManifest`. Wszystkie są w TB 128 i nie wymagają uprawnień poza `accountsRead`, `messagesRead`, `storage`.

**Bezpieczeństwo i dane**
- Agenci nie czytają `~/.config/deskstation/` (także `api_token`), `~/.config/deskstation-v1/`, `~/.claude/.credentials.json`, `~/deskstation-nagrania/` ani profili Thunderbirda (`~/.thunderbird/`, `~/snap/thunderbird/`). Nie uruchamiają Thunderbirda, nie instalują w nim rozszerzenia, nie otwierają Gmaila ani przeglądarki użytkownika, nie uruchamiają `deskstation run`/`doctor` na prawdziwym configu i nie restartują usługi. Testy działają na `tmp_path`, prywatnej szynie DBus (`tests/helpers/fake_dbus.py`) i atrapach.
- Fixture'y są syntetyczne: adresy `@example.invalid`, nadawca „Nadawca Testowy”, tematy „Temat testowy N”, Message-ID w postaci `<coś>@example.invalid`, identyfikatory kont Thunderbirda `account1`…`account5`. Wyjątek: adresy z §13 (`jakub.dudek@wfirma.pl`) w `config.example.yaml` i w testach linków. Bez prawdziwych maili, nazwisk i adresów.
- Temat, nadawca, adres i Message-ID to treść poczty. Nie trafiają do logów w żadnej postaci, także przy błędzie walidacji (`ValidationError` pydantic zawiera `input_value`, więc nigdy `str(exc)`, `exc.errors()` ani `exc_info`). W logu wolno zapisać tylko pola z kontraktu fundamentu: nazwę zdarzenia, `ext`, `type`, `reason`, `error` (nazwa klasy), oraz `topic`.
- `health` jest widoczny przy blokadzie i przekazuje `error.message` tematu bez zmian. Komunikat tematu `mail` to wyłącznie stała `Thunderbird niepołączony`. Komunikaty akcji składają się ze stałych i komunikatu `LaunchError` (stałe i nazwa programu); nigdy nie powtarzają `id` od klienta.
- Bramka (§6): `mail` poza `active` daje `status: redacted`, `data: {count: unread_total}` (przy `privacy.show_counts: false` `data: null`); `new_item` traci treść (`{topic, count}`); `mail.open` dostaje `locked`. `mail_state` jest przyjmowany także przy blokadzie (§6, ostatni punkt).
- Na maszynie działa minikube: nic pamięciożernego, bez testów obciążeniowych. Duże stany w testach wysyłamy pojedynczo.
- Test, który buduje `Daemon` albo woła `doctor` z configiem, podaje `claude.ccusage_command` z atrapą: domyślne ścieżki pc30 uruchomiłyby prawdziwy ccusage (uwaga ze scalenia M6). `make_daemon` robi to sam przez `fake_claude()`.

**Pliki wspólne z równoległym M4 i późniejszym M7**
- `config.py`, `config.example.yaml`, `app.py`, `core/privacy.py`, `api/schema.py`, `protocol/schema.json`, `docs/setup.md`, `docs/verification.md`, `tests/test_app.py`: zmiany jako zwarte bloki (nowe klasy configu, jeden wpis w słowniku, jeden blok w `Daemon.__init__`, nowa sekcja dokumentu), testy w nowych plikach. M5 nie zmienia `doctor.py` ani `cli.py`.
- `protocol/schema.json` jest generowany (`uv run deskstation schema > protocol/schema.json`). Po scaleniu z M4 generuje się go ponownie, a nie scala ręcznie.
- Lista tematów w `hello` w `tests/test_app.py` zmienia się w M4 i M5 (dokładna lista w `test_daemon_end_to_end` i sprawdzenie ostatnich tematów w `test_claude_hooks_reach_ws_client_through_the_privacy_gate`): przy scaleniu zostają oba wpisy.
- Linii „Obecny zakres” w `docs/setup.md` nie zmieniaj, poprawia ją kontroler po scaleniu.

**Wartości ze specu (dosłownie)**
- §7.6: „Rozszerzenie (§8.2) wysyła `mail_state` z pełnym stanem: `accounts: [{id, name, email}]`; nieprzeczytane w folderze odebranych każdego konta (folder ze `specialUse` zawierającym `inbox`): `unread_counts`; lista nieprzeczytanych, od najnowszych, do 50 pozycji, każda jako `{tb_id, message_id, account_id, from, subject, date}`. `message_id` to nagłówek `Message-ID` bez nawiasów `<>`.”
- §7.6, daemon: dopasowanie kont po adresie do `mail.accounts` (etykieta i rodzaj webmaila); `webmail: gmail` daje `https://mail.google.com/mail/u/?authuser={email}#search/rfc822msgid%3A{urlencode(message_id)}`; `webmail: {url: …}` daje stały adres skrzynki (Outlook, o2); rozszerzenie niepołączone daje `stale` z `error{kind: unavailable, message: "Thunderbird niepołączony"}`.
- §5.4: `mail` = `{unread_total, accounts: [{id, label, email, unread}], messages: [{id, account_id, from, subject, received_at, url}]}`. „Czasy w ISO 8601 ze strefą. ID są ciągami znaków. Listy są przycięte do `api.max_items` (domyślnie 20). Podglądy tekstu są obcięte do 140 znaków.” Cel: temat w JSON ≤ 16 KB.
- §5.5: `new_item` = `{topic, id, title}` albo zbiorczo `{topic, count}`; dla `mail` ID to „ID wiadomości”, porównywane ze `SeenStore` (SQLite); pierwszy odczyt w ogóle tylko zasiewa; ponad 5 nowych naraz to jedno zdarzenie zbiorcze.
- §6: `N` dla `mail` to `unread_total`.
- §8: `{"v": 1, "type": …}` przez WS z tokenem w `?token=`; token na stronie opcji; `ping` co 20 s; backoff 1→30 s; `hello` z `ext: thunderbird`; daemon → rozszerzenie `config`, dla TB bez pól.
- §8.2: „MailExtension, manifest v2 z trwałym skryptem tła. Uprawnienia `accountsRead`, `messagesRead`, `storage`. `mail_state` (pełny stan) jest wysyłany: po połączeniu; po `messages.onNewMailReceived`, `messages.onUpdated` (flaga przeczytania) i `folders.onFolderInfoChanged`, z opóźnieniem zbiorczym 500 ms; co 5 min jako pełna resynchronizacja. Instalowane z pliku XPI spakowanego z katalogu, więc zostaje po restarcie Thunderbirda. Brak komend w zakresie.”
- §9: `mail.open`, parametr `id`, „`url` wiadomości z tematu”, wynik `{}`. Kody: `locked`, `invalid_params`, `not_found` (brak ID w stanie), `failed`.
- §13:
  ```yaml
  mail:
    accounts:
      - {email: jakub.dudek@wfirma.pl, label: wFirma, webmail: gmail}
      - {email: <prywatny Gmail>, label: Prywatny, webmail: gmail}
      - {email: <adres o2>, label: o2, webmail: {url: "https://poczta.o2.pl/"}}
      - {email: <adres Outlook>, label: Outlook, webmail: {url: "https://outlook.live.com/mail/0/"}}
  ```
- §14 krok 5: „dodaj 4 konta; zainstaluj XPI z `extensions/thunderbird` i wpisz token w opcjach; dodaj wpis autostartu GNOME (`~/.config/autostart/thunderbird.desktop`).”
- §17: „Thunderbird musi działać: bez niego `mail` jest `stale`” (autostart, stan w `health`); „Outlook i o2 bez linków do pojedynczej wiadomości: `mail.open` otwiera skrzynkę”.

## Review Focus

1. **Treść poczty w logach i komunikatach:** `mail_state` z `SEKRET` w temacie, nadawcy, adresie i Message-ID, także niepoprawny (zły typ, za długi napis, niespójne konta), nie zostawia `SEKRET` w logach. `error.message` tematu to tylko `Thunderbird niepołączony`, komunikaty `mail.open` są stałe. Testy: zadanie 1 (hub), zadanie 2 (źródło), zadanie 3 (akcja).
2. **Prywatność przy blokadzie:** `mail` jako `redacted` z `{count: unread_total}`, `new_item` jako `{topic, count}`, `mail.open` daje `locked`, a `mail_state` przysłany przy blokadzie zmienia licznik bez treści. Testy: zadanie 2 (bramka), zadanie 3 (cały daemon, pięć przebiegów).
3. **Stałe ID i `new_item`:** restart Thunderbirda (nowe `tb_id`), restart daemona, pusty pierwszy stan i starsze nieprzeczytane wchodzące do listy 50 po przeczytaniu nowszych nie dają fałszywych `new_item`. Test: zadanie 2.
4. **Link Gmaila i `match`:** Message-ID z `+`, `/`, `=`, `@`, `%`, `#` zakodowany przez `quote(…, safe="")`, `authuser` z configu, `md5:…` daje adres skrzynki; `match` to pełny link dla Gmaila i `None` dla stałych adresów. Testy: zadanie 2 (linki), zadanie 3 (akcja).
5. **Napisy z poczty:** samotny surogat z JSON-a (`"\ud83d"`) rzuca `PydanticSerializationError` przy `model_dump_json` (wysyłka do klientów) oraz `UnicodeEncodeError` przy zapisie tematu do SQLite i w `quote` (sprawdzone na `.venv` projektu), więc `parse_frame` z fundamentu zamienia go na U+FFFD, a test `MailHub` to potwierdza. Za długie napisy i ponad 50 wiadomości są odrzucane bez ruszania poprzedniego stanu, a rozszerzenie ucina napisy, więc ramka jest zawsze mniejsza niż `MAX_MESSAGE_BYTES` (1 MiB). Testy: zadanie 1, zadanie 4.
6. **Rozszerzenie:** najwyżej jedno zbieranie stanu naraz; opóźnienie zbiorcze 500 ms liczone od pierwszego zdarzenia (kolejne go nie przesuwają); resynchronizacja co 5 min; bez połączenia nic nie jest zbierane; liczą się tylko zdarzenia folderów Odebrane. Test: zadanie 4.

---

## Kolejność i równoległość

```
Z1 (config mail, MailHub) ──► Z2 (temat mail, new_item) ──► Z3 (mail.open, daemon) ──┐
Z4 (rozszerzenie TB i XPI, worktree m5-thunderbird-ext) ─────────────────────────────┴──► Z5 (kontrakt, dokumentacja) ──► K3 ──► weryfikacja ręczna
K1 (wersje TB) i K2 (konta i ustawienia TB): użytkownik, obie maszyny, od razu, bez kodu M5
```

- **Z1 → Z2 → Z3** po kolei w gałęzi etapu (`.worktrees/m5-thunderbird`).
- **Z4 równolegle z Z1–Z3** w `.worktrees/m5-thunderbird-ext`. Nie ma wspólnych plików z Z1–Z3 (tylko `extensions/**` i `tests/test_thunderbird_extension.py`), a kontrakt z daemonem to kształt `mail_state` z tego planu. Po zakończeniu scalany do `feat/m5-thunderbird`.
- **Z5** po Z3 i scaleniu Z4. W nim kroki użytkownika K3 i weryfikacja ręczna.
- K1 i K2 można zacząć od razu na obu maszynach. K1 zmienia zadanie 4 tylko wtedy, gdy któraś maszyna ma Thunderbirda starszego niż 128.

## File Structure

| Plik | Zadanie | Odpowiedzialność |
|---|---|---|
| `src/deskstation/config.py` | 1 | `WebmailUrlConfig`, `MailAccountConfig`, `MailConfig`, pole `Config.mail` |
| `config.example.yaml` | 1 | sekcja `mail` na końcu pliku |
| `src/deskstation/hubs/mail.py` (nowy) | 1 | `MailHub`, modele i limity `mail_state` |
| `tests/helpers/mail.py` (nowy) | 1 | syntetyczny config, konta i `mail_state`, serwer testowy huba |
| `tests/test_config_m5.py`, `tests/hubs/test_mail_hub.py` (nowe) | 1 | testy zadania 1 |
| `src/deskstation/sources/new_items.py` | 2 | opcjonalny parametr `announce` |
| `src/deskstation/sources/mail.py` (nowy) | 2 | modele tematu, linki webmaila, `sender_name`, `build_mail_view`, `new_mail_filter`, `MailSource` |
| `src/deskstation/core/privacy.py` | 2 | `COUNTERS["mail"]` |
| `src/deskstation/api/schema.py`, `protocol/schema.json` | 2 | `TOPIC_MODELS["mail"]`, schemat wygenerowany ponownie |
| `tests/sources/test_mail.py`, `tests/sources/test_mail_source.py`, `tests/sources/test_new_items_announce.py`, `tests/core/test_privacy_mail.py` (nowe) | 2 | testy zadania 2 |
| `src/deskstation/actions/mail.py` (nowy) | 3 | akcja `mail.open` |
| `src/deskstation/app.py` | 3 | blok M5: hub, źródło i akcja albo temat `disabled` |
| `tests/test_app.py` | 3 | `"mail"` w asercjach listy tematów `hello` |
| `tests/actions/test_mail_actions.py`, `tests/test_app_mail.py` (nowe) | 3 | testy zadania 3 |
| `extensions/thunderbird/manifest.json`, `background.js`, `options.html`, `options.js` (nowe) | 4 | MailExtension |
| `extensions/thunderbird/lib/daemon_link.js` (kopia), `lib/mail_state.js`, `lib/sync.js`, `lib/app.js`, `lib/options_logic.js` (nowe) | 4 | czysta logika rozszerzenia |
| `extensions/tests/thunderbird/fakes.js`, `mail_state.test.js`, `sync.test.js`, `app.test.js`, `options_logic.test.js`, `fixtures/mail_state.json` (nowe) | 4 | testy JS i wzorcowy `mail_state` |
| `tests/test_thunderbird_extension.py` (nowy) | 4 | manifest i układ archiwum XPI |
| `tests/test_thunderbird_contract.py` (nowy) | 5 | wzorcowy `mail_state` w modelach daemona, stałe JS i Pythona |
| `docs/setup.md`, `docs/verification.md` | 5 | sekcja „Thunderbird (M5)”, lista weryfikacji M5 |

---

### Zadanie 1: Sekcja `mail` w configu i `MailHub` z walidacją `mail_state`

Config kont pocztowych (§13) i hub Thunderbirda: przyjmuje `mail_state`, waliduje go i trzyma ostatni stan połączenia. Hub nie ma komend (§8.2). Przegląd głęboki: treść poczty w logach.

**Files:**
- Create: `src/deskstation/hubs/mail.py`, `tests/helpers/mail.py`, `tests/test_config_m5.py`, `tests/hubs/test_mail_hub.py`
- Modify: `src/deskstation/config.py` (nowe klasy pod `TasksConfig`, pole na końcu `Config`), `config.example.yaml` (sekcja na końcu pliku)

**Interfaces:**
- Consumes: fundament: `deskstation.hubs.base.ExtensionHub` (`ExtensionHub(*, name: str, label: str, clock: Clock)`, `name`, `connected`, `health()`, `routes()`, `subscribe()`, `notify()`, metody dla podklas `on_message(type, payload)`, `on_connected()`, `on_disconnected()`, domyślne `config_payload()` → `{}`), `tests.helpers.extension.connect_extension`, `next_json`; `deskstation.api.auth.auth_middleware`; M3: `deskstation.config._Strict`, `_EMAIL_RE`, `load_config`, `ConfigError`; `deskstation.core.clock.Clock`; `tests.helpers.clock.FakeClock`, `tests.helpers.wait.wait_until`; przechwytywanie logów jak w `tests/test_logging.py` (`configure_logging` i `capsys`).
- Produces:
  - `deskstation.config.WebmailUrlConfig(_Strict)`: `url: str`.
  - `deskstation.config.MailAccountConfig(_Strict)`: `email: str`, `label: str`, `webmail: Literal["gmail"] | WebmailUrlConfig`.
  - `deskstation.config.MailConfig(_Strict)`: `accounts: list[MailAccountConfig]`; metoda `account_for(email: str) -> MailAccountConfig | None`.
  - `Config.mail: MailConfig | None = None`.
  - `deskstation.hubs.mail`:
    - stałe: `MAIL_STATE_TYPE = "mail_state"`, `MAX_STATE_ACCOUNTS = 100`, `MAX_STATE_MESSAGES = 50`, `MAX_TEXT_CHARS = 300`, `MAX_MESSAGE_ID_CHARS = 998`, `MAX_EMAIL_CHARS = 320`, `ACCOUNT_ID_PATTERN = r"^[A-Za-z0-9_.-]{1,64}$"`, `MIN_DATE_YEAR = 1`, `MAX_DATE_YEAR = 9998` (rok UTC);
    - `MailStateAccount(BaseModel)`: `id: str`, `name: str`, `email: str`;
    - `MailStateMessage(BaseModel)`: `tb_id: int`, `message_id: str`, `account_id: str`, `sender: str` (klucz JSON `from`), `subject: str`, `date: datetime`;
    - `MailState(BaseModel)`: `accounts: list[MailStateAccount]`, `unread_counts: dict[str, int]`, `messages: list[MailStateMessage]`;
    - `class MailHub(ExtensionHub)` z konstruktorem `MailHub(clock: Clock)` i właściwością `mail_state: MailState | None`.
  - `tests.helpers.mail`: `TOKEN = "t" * 40`; adresy `WORK_EMAIL = "praca@example.invalid"`, `PRIVATE_EMAIL = "prywatny@example.invalid"`, `O2_EMAIL = "o2@example.invalid"`, `OUTLOOK_EMAIL = "outlook@example.invalid"`, `OTHER_EMAIL = "inne@example.invalid"` (konto spoza configu); `O2_URL = "https://poczta.o2.pl/"`, `OUTLOOK_URL = "https://outlook.live.com/mail/0/"`; `mail_config(*accounts: MailAccountConfig) -> MailConfig` (bez argumentów cztery konta: `Praca` gmail, `Prywatny` gmail, `o2` z `O2_URL`, `Outlook` z `OUTLOOK_URL`); `tb_account(id: str, email: str, *, name: str | None = None) -> dict[str, Any]`; `tb_message(account_id: str, message_id: str, *, date: str = "2026-10-02T08:15:00.000Z", tb_id: int = 1, sender: str = "Nadawca Testowy <nadawca@example.invalid>", subject: str = "Temat testowy") -> dict[str, Any]` (nadawca pod kluczem `from`); `mail_state(*, accounts: list[dict[str, Any]] | None = None, unread_counts: dict[str, int] | None = None, messages: list[dict[str, Any]] | None = None) -> dict[str, Any]` (domyślnie konta `account1`…`account4` z czterema adresami configu, liczniki 0, bez wiadomości); `async serve_hub(aiohttp_client: AiohttpClient, hub: ExtensionHub) -> TestClient` (aplikacja `web.Application(middlewares=[auth_middleware(TOKEN)])` z `hub.routes()`).

**Wymagania:**
1. `MailAccountConfig.email`: `_EMAIL_RE` z M3, błąd `niepoprawny adres e-mail: {value!r}`. `label`: niepusty po `strip()`, błąd `label nie może być pusty`.
2. `webmail`: napis `gmail` albo mapa `{url: …}`. `WebmailUrlConfig.url` zaczyna się od `https://`, ma niepusty host (`urlsplit(url).hostname`), jest drukowalny i bez spacji. Błąd: `adres webmaila musi zaczynać się od https:// i mieć nazwę hosta: {value!r}`. Adres zostaje bez zmian (końcowy `/` zostaje, więc `_https_base_url` z M2 się nie nadaje).
3. `MailConfig.accounts`: co najmniej jeden wpis; adresy bez powtórzeń bez rozróżniania wielkości liter (`casefold()`), błąd `adres e-mail powtarza się na liście: {email!r}` z drugim wystąpieniem. `account_for(email)` zwraca pierwsze konto o adresie równym po `casefold()`, inaczej `None`. Nieznany klucz to błąd (`_Strict`).
4. `config.example.yaml`, na końcu pliku (za sekcją `claude` z M6), dosłownie (adresy prywatne jako nieistniejące przykłady w domenie `example.invalid`, przechodzą `_EMAIL_RE`, więc plik dalej się wczytuje):
   ```yaml

   # Poczta (M5): konta w Thunderbirdzie z rozszerzeniem Deskstation, instrukcja w docs/setup.md.
   # Adres jak w Thunderbirdzie (wielkość liter bez znaczenia); webmail: gmail albo {url: …}.
   mail:
     accounts:
       - {email: jakub.dudek@wfirma.pl, label: wFirma, webmail: gmail}
       - {email: prywatny@example.invalid, label: Prywatny, webmail: gmail}            # ustaw swój adres
       - {email: o2@example.invalid, label: o2, webmail: {url: "https://poczta.o2.pl/"}}       # ustaw swój adres
       - {email: outlook@example.invalid, label: Outlook, webmail: {url: "https://outlook.live.com/mail/0/"}}   # ustaw swój adres
   ```
5. `MailHub(clock)` to `ExtensionHub` z `name="thunderbird"`, `label="Thunderbird"`. `config_payload()` zostaje domyślne, więc `config` do rozszerzenia to dokładnie `{"v": 1, "type": "config"}` (§8: TB bez pól).
6. Modele `mail_state` (wszystkie z `extra="ignore"`: nieznane pola są ignorowane, jak w modelach fundamentu), bez rzutowania typów:
   - napisy (`id`, `name`, `email`, `message_id`, `account_id`, `from`, `subject`) tylko jako `str`; klucz JSON `from` trafia do atrybutu `sender`: `sender: str = Field(validation_alias="from", serialization_alias="from")` z `ConfigDict(validate_by_name=True, validate_by_alias=True, serialize_by_alias=True)` (samo `alias="from"` bez wtyczki mypy dla pydantic odrzuca `MailStateMessage(sender=…)` w `mypy --strict`);
   - `tb_id`: liczba całkowita ≥ 1, `bool` odrzucany;
   - wartości `unread_counts`: liczby całkowite ≥ 0, `bool` i napisy odrzucane;
   - `date`: wyłącznie napis ISO 8601 ze strefą (`Z` albo przesunięcie), np. `2026-10-02T08:15:00.000Z`; napis bez strefy, liczba i inny typ to błąd; rok po przeliczeniu na UTC w zakresie `MIN_DATE_YEAR`…`MAX_DATE_YEAR`, inaczej błąd (`9999-12-31T23:30:00.000Z` przechodzi parsowanie, a `astimezone(TZ)` rzuca na nim `OverflowError`);
   - wskazówka: napisy jako `StrictStr`, `tb_id` i wartości `unread_counts` jako `StrictInt` z `ge`; `date` jako `AwareDatetime` w trybie lax z walidatorem `mode="before"`, który przepuszcza wyłącznie `str`; bez `strict=True` na poziomie modelu (w trybie Python odrzuca napis ISO dla `datetime`, a lax `AwareDatetime` bez walidatora przyjmuje liczbę);
   - limity: `accounts` ≤ `MAX_STATE_ACCOUNTS`; `messages` ≤ `MAX_STATE_MESSAGES`; `accounts[].id` i `messages[].account_id` pasują do `ACCOUNT_ID_PATTERN`; `name` ≤ `MAX_TEXT_CHARS`; `email` 1…`MAX_EMAIL_CHARS`; `message_id` 1…`MAX_MESSAGE_ID_CHARS`; `from` i `subject` ≤ `MAX_TEXT_CHARS` (znaki Pythona, czyli punkty kodowe);
   - spójność: `accounts[].id` bez powtórzeń; każde `accounts[].id` ma wpis w `unread_counts` (nadmiarowe klucze ignorowane); każde `messages[].account_id` jest wśród `accounts[].id`;
   - samotne surogaty (U+D800–U+DFFF) zamienia na U+FFFD już `parse_frame` z fundamentu, więc `MailHub` nie ma własnej zamiany; test niżej sprawdza to na pełnej ścieżce ramki.
7. `MailHub.on_message(type, payload)`: dla `MAIL_STATE_TYPE` `MailState.model_validate(payload)`. Sukces: zapis jako `mail_state`, potem `notify()`. `ValidationError`: wpis `ext_bad_frame` z `ext="thunderbird"`, `type="mail_state"`, `reason="fields"` (wzór z zadania 1 fundamentu), stan bez zmian, bez `notify()`. Inne typy: `super().on_message(type, payload)` (wpis `ext_message_ignored` z fundamentu).
8. `on_connected()` i `on_disconnected()` czyszczą `mail_state` do `None` (kontrakt fundamentu: stare dane nie wracają jako świeże). `notify()` po nich woła już baza.
9. Hub nie loguje nic poza wpisem z wymagania 7 i nie ma komend.

**Testy akceptacyjne:**
- Config: sekcja z wymagania 4 (z adresami `@example.invalid`) się wczytuje; `webmail: gmail` daje `"gmail"`; `{url: "https://poczta.o2.pl/"}` daje `WebmailUrlConfig(url="https://poczta.o2.pl/")` z końcowym `/`. Błędy z kluczem: `accounts: []` → `mail.accounts`; `email: "bez-małpy"` → `mail.accounts.0.email` z `niepoprawny adres e-mail`; `label: "  "` → `label nie może być pusty`; `webmail: outlook` → `mail.accounts.0.webmail`; `{url: "http://x/"}`, `{url: "https://"}`, `{url: "https://a b/"}` → komunikat z wymagania 2; `A@example.invalid` i `a@EXAMPLE.invalid` w jednej liście → `adres e-mail powtarza się na liście: 'a@EXAMPLE.invalid'`; nieznany klucz w koncie → błąd. `account_for("PRACA@example.invalid")` zwraca konto `praca@example.invalid`, nieznany adres daje `None`. `load_config(REPO / "config.example.yaml").mail` ma cztery konta z etykietami `wFirma`, `Prywatny`, `o2`, `Outlook`.
- Hub, poprawny stan: `hub.on_message("mail_state", mail_state(messages=[tb_message("account1", "1.test@example.invalid")], unread_counts={"account1": 1, "account2": 0, "account3": 0, "account4": 0}))` → `hub.mail_state.messages[0].sender == "Nadawca Testowy <nadawca@example.invalid>"`, `date == datetime(2026, 10, 2, 8, 15, tzinfo=UTC)`; subskrypcja huba (po pierwszym `wait()`, które wraca od razu) budzi się raz.
- Pola nadmiarowe (`{"x": "SEKRET"}` na górze, w koncie i w wiadomości) → stan przyjęty.
- **Review Focus 1 i 5:** każdy z poniższych stanów, osobno, z `SEKRET` w `subject`, `from`, `email` i `message_id` → `mail_state` bez zmian (wcześniejszy poprawny stan zostaje), jeden wpis `ext_bad_frame` z `reason="fields"` i `type="mail_state"`, w całym przechwyconym wyjściu logów (poziom DEBUG) brak `SEKRET`: `unread_counts` z `-1`, `true` i `"3"`; 51 wiadomości; `message_id` z 999 znaków i pusty; `subject` z 301 znaków; `date` `"2026-10-02T08:15:00"` (bez strefy), `1696230000` (liczba) i `"9999-12-31T23:30:00.000Z"` (poza zakresem lat); `tb_id` 0 i `true`; `account_id` `"a/b"`; dwa konta o tym samym `id`; konto bez wpisu w `unread_counts`; wiadomość z `account_id` spoza `accounts`; wiadomość bez `from`; `accounts` jako napis.
- Surogaty: `subject` `"a\ud83db"` w ramce wysłanej przez `connect_extension` (pełna ścieżka `parse_frame` z fundamentu i `on_message`) → `"a\ufffdb"` (U+FFFD w miejscu surogatu); `"😀"` bez zmian; ten sam stan przechodzi potem `json.dumps(..., ensure_ascii=False)` i zapis do SQLite bez wyjątku.
- `on_connected()` i `on_disconnected()` po poprawnym stanie → `mail_state is None`; `on_message("tabs", {"tabs": []})` → wpis `ext_message_ignored`, stan bez zmian.
- Przez WS (`serve_hub`, `connect_extension(…, "thunderbird", token=TOKEN)`): pierwsza wiadomość od daemona to dokładnie `{"v": 1, "type": "config"}`; `ws.send_json({"v": 1, "type": "mail_state", **mail_state()})` → `wait_until(lambda: hub.mail_state is not None)`; po zamknięciu gniazda `hub.mail_state is None` i `hub.health().connected is False`.

- [ ] **Krok 1:** Napisz `tests/helpers/mail.py` i testy akceptacyjne; uruchom: nie przechodzą z powodu braku modułu i pól.
- [ ] **Krok 2:** Zaimplementuj klasy configu, `config.example.yaml`, `hubs/mail.py`.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `feat(mail): sekcja mail w configu i MailHub z walidacją mail_state`.

---

### Zadanie 2: Temat `mail`, linki webmaila i `new_item`

Źródło zdarzeniowe zasilane przez `MailHub` (wzór: kontrakt fundamentu „Źródło tematu”), budowa tematu, bramka i schemat. Po zadaniu 1.

**Files:**
- Create: `src/deskstation/sources/mail.py`, `tests/sources/test_mail.py`, `tests/sources/test_mail_source.py`, `tests/sources/test_new_items_announce.py`, `tests/core/test_privacy_mail.py`
- Modify: `src/deskstation/sources/new_items.py` (parametr `announce`), `src/deskstation/core/privacy.py` (jeden wpis w `COUNTERS`), `src/deskstation/api/schema.py` (blok `# M5 (Thunderbird)` w `TOPIC_MODELS`), `protocol/schema.json` (wygenerowany), `tests/helpers/mail.py` (ewentualne dodatkowe pomocniki)

**Interfaces:**
- Consumes: zadanie 1 (`MailHub`, `MailState`, `MailStateMessage`, `MAX_STATE_MESSAGES`, `MailConfig`, `MailAccountConfig`, `WebmailUrlConfig`, pomocniki z `tests/helpers/mail.py`); M3 `deskstation.sources.preview.preview`; `deskstation.core.clock.TZ`; `SeenStore`, `EventBus`, `new_item_payloads`; `EventSource`, `SourceContext` (`publish`, `fail`), `ErrorKind`; fundament `HubSubscription`, `connect_extension`; `Supervisor`, `StateStore`, `Database`; pomocnik `delivered` z `tests/sources/test_new_items.py`.
- Produces:
  - `deskstation.sources.new_items.announce_new_items(seen: SeenStore, events: EventBus, topic: str, items: Sequence[tuple[str, str]], *, announce: Callable[[str], bool] | None = None) -> None`.
  - `deskstation.sources.mail`:
    - stałe: `TOPIC = "mail"`, `NOT_CONNECTED = "Thunderbird niepołączony"`, `GMAIL_BASE = "https://mail.google.com/mail/u/"`, `MAIL_ID_MAX_CHARS = 1063` (64 + 1 + 998);
    - `MailAccount(BaseModel)`: `id: str`, `label: str`, `email: str`, `unread: int`;
    - `MailMessage(BaseModel)`: `id: str`, `account_id: str`, `sender: str` (klucz JSON `from`), `subject: str`, `received_at: datetime`, `url: str`;
    - `MailData(BaseModel)`: `unread_total: int`, `accounts: list[MailAccount]`, `messages: list[MailMessage]`;
    - `@dataclass(frozen=True) class MailView`: `data: MailData`, `messages: list[MailMessage]` (wszystkie, przed przycięciem);
    - `message_topic_id(account_id: str, message_id: str) -> str`;
    - `gmail_inbox_url(email: str) -> str`, `gmail_message_url(email: str, message_id: str) -> str`, `message_url(account: MailAccountConfig, message_id: str) -> str`;
    - `sender_name(author: str) -> str`;
    - `build_mail_view(state: MailState, config: MailConfig, *, max_items: int) -> MailView`;
    - `new_mail_filter(previous: MailState | None, current: Sequence[MailMessage]) -> Callable[[str], bool]`;
    - `class MailSource(EventSource)` z `topic = TOPIC` i konstruktorem `MailSource(hub: MailHub, config: MailConfig, *, seen: SeenStore, events: EventBus, max_items: int)`.

**Wymagania:**
1. `message_topic_id` → `f"{account_id}/{message_id}"`. ID w temacie opiera się na Message-ID, bo `tb_id` (`MessageHeader.id`) „nie przetrwa restartu” Thunderbirda ani przeniesienia maila (schemat `messages.json`). Prefiks konta rozdziela ten sam mail w dwóch skrzynkach. `account_id` z `/` jest wykluczony przez `ACCOUNT_ID_PATTERN`, więc pierwszy `/` zawsze kończy identyfikator konta.
2. Linki (§7.6):
   - `gmail_inbox_url(email)` = `f"{GMAIL_BASE}?authuser={quote(email, safe='@')}"`; dla zwykłych adresów to adres bez zmian, np. `https://mail.google.com/mail/u/?authuser=jakub.dudek@wfirma.pl` (ten sam co w makrze z §10.2);
   - `gmail_message_url(email, message_id)` = `gmail_inbox_url(email) + "#search/rfc822msgid%3A" + quote(message_id, safe="")`. `/` musi być `%2F` (we fragmencie Gmaila rozdziela segmenty), `+` musi być `%2B` (w wyszukiwaniu Gmaila to spacja). Link otwiera wynik wyszukiwania z tym jednym mailem (decyzja 1);
   - `message_url(account, message_id)`: przy `webmail == "gmail"` Message-ID zaczynający się od `md5:` (Thunderbird wpisuje go zamiast brakującego nagłówka, Gmail go nie zna) daje `gmail_inbox_url(account.email)` (decyzja 6), inny `gmail_message_url(account.email, message_id)`; przy `webmail: {url}` wynik to `account.webmail.url` bez zmian (§17).
3. `sender_name(author)` (decyzja 4):
   - `text = author.strip()`;
   - gdy `text` kończy się na `>` i zawiera `<`: nazwa to tekst przed ostatnim `<` bez skrajnych białych znaków i bez jednej pary otaczających cudzysłowów (`"…"`), adres to tekst między ostatnim `<` a końcowym `>` bez skrajnych białych znaków; wynik to nazwa albo, gdy pusta, adres;
   - w pozostałych przypadkach wynik to `text`;
   - na końcu `preview()`.
   `email.utils.parseaddr` się nie nadaje: dla `Kowalski, Jan <jan@x>` (taki napis daje dekodowanie RFC 2047) zwraca `('', '')`.
4. `build_mail_view(state, config, *, max_items)` (decyzja 3):
   - dopasowanie: dla każdego konta configu, w kolejności configu, pierwsze konto z `state.accounts` o adresie równym po `casefold()`; konto configu bez odpowiednika jest pomijane; konta Thunderbirda spoza configu i kolejne konta o tym samym adresie są ignorowane;
   - `accounts` = `MailAccount(id=<id z TB>, label=<label z configu>, email=<email z configu>, unread=state.unread_counts[<id z TB>])` w kolejności configu, nieprzycinane (najwyżej tyle, ile `mail.accounts`);
   - `unread_total` = suma `unread` tych kont, czyli liczniki folderów Odebrane, a nie długość listy (§6, Review Focus 2);
   - wiadomości tylko z dopasowanych kont: `id = message_topic_id(...)`, `account_id`, `sender = sender_name(msg.sender)`, `subject = preview(msg.subject)`, `received_at = msg.date.astimezone(TZ)`, `url = message_url(<konto configu>, msg.message_id)`; posortowane po `received_at` malejąco, przy remisie po `id` rosnąco; powtórzone `id` usunięte (zostaje pierwsze po sortowaniu);
   - `MailView.messages` to wszystkie, a `data.messages` pierwsze `max_items` (§5.4);
   - dla stanu, który przeszedł walidację z zadania 1, funkcja nie rzuca (test: najmniejsza i największa dozwolona data, `0001-01-01T00:00:00.000Z` i `9998-12-31T23:59:59.999Z`, dają `received_at` w Europe/Warsaw bez wyjątku).
5. `new_mail_filter(previous, current)` (decyzja 7): gdy `previous is None` albo `len(previous.messages) < MAX_STATE_MESSAGES`, predykat zawsze daje `True`. Inaczej `cutoff = min(m.date for m in previous.messages)` i predykat daje `True` tylko dla `id` z `current` o `received_at > cutoff`. Starsza nieprzeczytana, która weszła do listy 50 po przeczytaniu nowszych, jest wtedy zapamiętana bez zdarzenia.
6. `announce_new_items(…, announce=None)`: nowe ID, dla których `announce(id)` daje `False`, `SeenStore` zapamiętuje jak dotąd (przez `diff`), ale bez zdarzenia. Zdarzenia (i próg zbiorczy `BULK_THRESHOLD`) liczone są po filtrze. `None` to zachowanie bez zmian, więc wywołania M2 i M3 zostają nietknięte.
7. `MailSource.run(ctx)`:
   - `subscription = hub.subscribe()`, w `try`/`finally` z `subscription.close()`;
   - w pętli `await subscription.wait()`, potem:
     - hub niepołączony → `ctx.fail(ErrorKind.UNAVAILABLE, NOT_CONNECTED)` (§7.6: `stale` z ostatnimi danymi, bez danych `error`);
     - połączony, a `hub.mail_state` to `None` albo ten sam obiekt co ostatnio przetworzony w tym wywołaniu `run()` → nic (kontrakt fundamentu, decyzja 9); znacznik „ten sam obiekt” jest zmienną lokalną `run()`, więc po restarcie źródła przez `Supervisor` (ten sam obiekt źródła) pierwszy obieg przetwarza bieżący stan od nowa (ponowne `announce_new_items` jest bezpieczne, bo `SeenStore` zna te ID);
     - nowy stan → `view = build_mail_view(...)`, `ctx.publish(view.data)`, zaraz potem, bez `await` po drodze, ogłoszenie nowych;
   - ogłoszenie: gdy `view.messages` jest niepuste, `announce_new_items(seen, events, TOPIC, [(m.id, m.subject) for m in view.messages], announce=new_mail_filter(previous, view.messages))`. `title` to temat wiadomości po `preview` (decyzja 5). Pusta lista nie woła `SeenStore`, więc nie zasiewa tematu pustym zbiorem: Thunderbird tuż po starcie albo przed pierwszą synchronizacją kont może wysłać pusty stan (decyzja 7);
   - `previous` to ostatni przetworzony `MailState` (pełna lista z rozszerzenia, ze wszystkich kont), pamiętany w źródle także przez rozłączenia i ponowne połączenia; nowy obiekt źródła (restart daemona) zaczyna od `None`;
   - źródło nie loguje treści; błąd SQLite obsługuje `announce_new_items` (`seen_store_failed`).
8. `core/privacy.py`: `COUNTERS["mail"] = lambda data: data["unread_total"]` (§6).
9. `api/schema.py`: `TOPIC_MODELS["mail"] = MailData`; `protocol/schema.json` wygenerowany ponownie. Klucz JSON to `from`, i w schemacie, i w danych tematu. `StateStore.publish` woła `model_dump(mode="json")` bez `by_alias`, więc `MailMessage` (i `MailStateMessage` przy walidacji) mają `ConfigDict(serialize_by_alias=True, validate_by_name=True, validate_by_alias=True)` i pole `sender: str = Field(validation_alias="from", serialization_alias="from")` (jak w zadaniu 1, żeby `MailMessage(sender=…)` przechodziło `mypy --strict`).

**Testy akceptacyjne:**
- **Review Focus 4 (linki):** `gmail_inbox_url("jakub.dudek@wfirma.pl") == "https://mail.google.com/mail/u/?authuser=jakub.dudek@wfirma.pl"`; `gmail_message_url("jakub.dudek@wfirma.pl", "CAF+ab/cd=ef@mail.example.invalid") == "https://mail.google.com/mail/u/?authuser=jakub.dudek@wfirma.pl#search/rfc822msgid%3ACAF%2Bab%2Fcd%3Def%40mail.example.invalid"`; `gmail_message_url("a+b@example.invalid", "x%y#z?w&v@example.invalid") == "https://mail.google.com/mail/u/?authuser=a%2Bb@example.invalid#search/rfc822msgid%3Ax%25y%23z%3Fw%26v%40example.invalid"`; `message_url` dla konta gmail i `md5:Zm9v+YmFy/w==` daje adres skrzynki; dla konta o2 daje `https://poczta.o2.pl/` niezależnie od Message-ID.
- `sender_name`: `Jan Kowalski <jan@example.invalid>` → `Jan Kowalski`; `"Kowalski, Jan" <jan@example.invalid>` → `Kowalski, Jan`; `Kowalski, Jan <jan@example.invalid>` → `Kowalski, Jan`; `<jan@example.invalid>` → `jan@example.invalid`; `jan@example.invalid` → `jan@example.invalid`; `""` → `""`; `Zażółć Gęślą <z@example.invalid>` → `Zażółć Gęślą`; `  Jan   Kowalski   <jan@example.invalid> ` → `Jan Kowalski`; nazwa z 200 znaków → 140 znaków kończących się `…`.
- `build_mail_view` z `mail_config()` i stanem z pięcioma kontami Thunderbirda (`account1`…`account4` z adresami configu, przy czym `account2` jako `PRYWATNY@example.invalid`, oraz `account5` z `OTHER_EMAIL`), licznikami `{account1: 120, account2: 3, account3: 0, account4: 7, account5: 9}` i czterema wiadomościami (po jednej z `account1`, `account2`, `account3`, `account5`):
  - `accounts` w kolejności configu z etykietami i adresami z configu oraz `id` z Thunderbirda;
  - `unread_total == 130` (bez `account5`, choć lista ma tylko trzy wiadomości);
  - wiadomości `account5` brak w `messages`;
  - `received_at` z `2026-10-02T08:15:00.000Z` to `2026-10-02T10:15:00+02:00`.
- Dalsze warianty `build_mail_view`: konto configu nieobecne w stanie → brak w `accounts`; drugie konto Thunderbirda o adresie `praca@example.invalid` → jego wiadomości pominięte; ta sama wiadomość dwa razy → jedna pozycja; dwie wiadomości o tej samej dacie → kolejność po `id`; 25 wiadomości i `max_items=20` → 20 w `data.messages`, 25 w `view.messages`.
- Rozmiar (§5.4): 20 wiadomości z `from` i `subject` po 140 znaków ASCII i Message-ID po 60 znaków, cztery konta → `TopicState(status=ok, updated_at=…, data=…)` w `model_dump_json()` ma najwyżej 16 384 bajtów. Przy znakach wielobajtowych cel może zostać przekroczony, jak w `chat` (decyzja z przeglądu M3).
- Schemat: w `build_schema()["topics"]["mail"]` model wiadomości ma pole `from`, a nie ma `sender`; dane po `StateStore.publish` mają klucz `from`; `test_schema_file_is_current` przechodzi po regeneracji.
- **Review Focus 2 (bramka, `tests/core/test_privacy_mail.py`):** dane z `SEKRET` w `label`, `email`, `id`, `account_id`, `from`, `subject`, `url` i `unread_total == 37` przy dwóch pozycjach w `messages` → `project_topic("mail", …, active=False)` daje `status: redacted`, `data == {"count": 37}`, brak `SEKRET` w `model_dump_json()`; `show_counts=False` → `data is None`; `unread_total: "7"` → `data is None`; zdarzenie `new_item` `{topic: "mail", id: "account1/SEKRET@example.invalid", title: "SEKRET"}` → `{"topic": "mail", "count": 1}`.
- `announce_new_items` z `announce` (`tests/sources/test_new_items_announce.py`): po zasianiu `a`, nowe `b`, `c`, `d` z `announce=lambda i: i != "c"` → zdarzenia dla `b` i `d`; następne wywołanie z `b`, `c`, `d` → brak zdarzeń (`c` zapamiętane); sześć nowych, z czego jedno odfiltrowane → pięć zdarzeń pojedynczych, bez zbiorczego; bez `announce` zachowanie jak w `tests/sources/test_new_items.py`.
- `new_mail_filter`: `previous=None` i stan z 49 wiadomościami → zawsze `True`; stan z 50 wiadomościami o najstarszej dacie D → `True` dla `received_at` > D, `False` dla równej D i wcześniejszej.
- `MailSource` (`tests/sources/test_mail_source.py`: `Supervisor`, `StateStore` na `Database` w `tmp_path`, prawdziwy `MailHub` przez `serve_hub` i `connect_extension`):
  - bez połączenia temat ma `error` z `kind: unavailable` i komunikatem `Thunderbird niepołączony`; z przywróconymi danymi (`store.restore()` po zapisie w bazie) `stale` z tym komunikatem i starymi danymi;
  - po połączeniu, przed `mail_state`, temat bez zmian, choć `hub.health().connected is True`;
  - po `mail_state` → `ok` z danymi; po zamknięciu gniazda → `stale` z `Thunderbird niepołączony` i danymi; po ponownym połączeniu i nowym stanie → `ok`;
  - wyjątek z `ctx.publish` przy pierwszym stanie (temat `stale` z błędem `internal`) → po restarcie źródła przez `Supervisor` temat wraca do `ok` bez nowego `mail_state`.
- **Review Focus 3 (`new_item`, `EventBus.subscribe()` i pomocnik `delivered`):**
  - pierwszy niepusty stan na pustej bazie → brak zdarzeń; drugi z jedną nową wiadomością → dokładnie `{"topic": "mail", "id": "account1/2.test@example.invalid", "title": "Temat testowy 2"}`; w chwili odebrania zdarzenia `store.get("mail").data["messages"]` zawiera już to `id`;
  - sześć nowych naraz → `{"topic": "mail", "count": 6}`;
  - pierwszy stan pusty, potem trzy wiadomości → brak zdarzeń (zasiew dopiero teraz), potem jedna nowa → jedno zdarzenie;
  - restart Thunderbirda: zamknięcie gniazda, nowe połączenie i ten sam zestaw wiadomości z innymi `tb_id` → brak zdarzeń;
  - restart daemona: nowa `Database` na tym samym pliku, nowy hub i nowe źródło, ten sam zestaw → brak zdarzeń;
  - okno 50: stan A z wiadomościami m1…m50 (m1 najnowsza, daty co minutę), potem stan B z m4…m53 (m1–m3 przeczytane, m51–m53 starsze niż m50) → brak zdarzeń; potem stan z nową wiadomością n0 nowszą od wszystkich i m4…m52 → jedno zdarzenie dla n0;
  - poprzedni stan z 49 wiadomościami, następny z dodatkową starszą → jedno zdarzenie;
  - `seen.diff` podmienione na rzucające `sqlite3.OperationalError` → brak zdarzeń, temat opublikowany, wpis `seen_store_failed` z `topic="mail"`;
  - **Review Focus 1:** przy `SEKRET` w tematach i nadawcach wszystkich stanów w przechwyconym wyjściu logów brak `SEKRET`.

- [ ] **Krok 1:** Napisz testy akceptacyjne; uruchom: nie przechodzą z powodu braku modułu, parametru i wpisów.
- [ ] **Krok 2:** Zaimplementuj `announce`, `sources/mail.py`, licznik w bramce, model w schemacie.
- [ ] **Krok 3:** `uv run deskstation schema > protocol/schema.json`.
- [ ] **Krok 4:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 5:** Commit: `feat(mail): temat mail z linkami webmaila i new_item`.

---

### Zadanie 3: Akcja `mail.open` i temat `mail` w daemonie

Akcja otwierania (wzór `chat.open` z M3) i złożenie w `Daemon` według kontraktu fundamentu. Po zadaniu 2. Przegląd głęboki: prywatność przy blokadzie.

**Files:**
- Create: `src/deskstation/actions/mail.py`, `tests/actions/test_mail_actions.py`, `tests/test_app_mail.py`
- Modify: `src/deskstation/app.py` (blok M5 tuż przed `daemon_info = DaemonHealth(...)`), `tests/test_app.py` (tylko dwie asercje listy tematów `hello`, wymaganie 6)

**Interfaces:**
- Consumes: zadania 1 i 2 (`MailHub`, `MailConfig.account_for`, `MailSource`, `TOPIC`, `MAIL_ID_MAX_CHARS`, `build_mail_view`, pomocniki z `tests/helpers/mail.py`); fundament: `Daemon.extensions`, `UrlOpener.open(url, *, match=None)`, `RecordingOpener` z `matches`, `connect_extension`, `next_json`; `ActionRegistry.register`, `ActionError`, `LaunchError`, `StateStore.get`; `tests.test_app.make_daemon`, `AUTH`, `TOKEN`, `status`; `tests.test_app_atlassian.receive_text_until`, `post_action`; `tests.helpers.fake_dbus.export_desktop`; `tests.helpers.wait.wait_until`.
- Produces:
  - `deskstation.actions.mail`: `NOT_FOUND = "mail.open: brak wiadomości o tym id w temacie mail"`, `NO_ACCOUNT = "mail.open: konto tej wiadomości nie ma wpisu w mail.accounts"`, `MailOpenParams(BaseModel)` (`extra="forbid"`, `id: str = Field(min_length=1, max_length=MAIL_ID_MAX_CHARS)`), `register_mail_actions(registry: ActionRegistry, *, store: StateStore, opener: UrlOpener, config: MailConfig) -> None` (rejestruje `mail.open`).
  - Atrybut `Daemon.mail_hub: MailHub | None`.

**Wymagania:**
1. `mail.open {id}` (§9): wpis o tym `id` w `store.get("mail").data["messages"]`, także przy stanie `stale` (np. po restarcie, gdy Thunderbird jeszcze się nie połączył). Brak tematu, danych albo wpisu → `ActionError("not_found", NOT_FOUND)`.
2. Konto wiadomości: wpis `data["accounts"]` o `id == account_id` wiadomości, jego `email`, potem `config.account_for(email)`. Brak (temat z poprzedniego configu) → `ActionError("not_found", NO_ACCOUNT)`.
3. `match` (decyzja 8): `webmail == "gmail"` → `match=url` (pełny link, bo pochodzenie i ścieżka `https://mail.google.com/mail/u/` są wspólne dla kart Gmaila każdego konta); `webmail: {url}` → `match=None` (reguła domyślna z §8.1). `await opener.open(url, match=match)`, wynik `{}`.
4. `LaunchError` → `ActionError("failed", f"mail.open: {exc}")`. Komunikaty błędów nie powtarzają `id`.
5. `app.py`, zwarty blok przed `HealthSource`:
   - z `config.mail`: `self.mail_hub = MailHub(self.clock)`; `self.extensions[self.mail_hub.name] = self.mail_hub`; `self.supervisor.add(MailSource(self.mail_hub, config.mail, seen=self.seen, events=self.events, max_items=config.api.max_items))`; `register_mail_actions(self.registry, store=self.store, opener=self.opener, config=config.mail)`;
   - bez sekcji: `self.mail_hub = None`, `self.store.register("mail", disabled_reason="Brak sekcji mail w config.yaml")`; huba, trasy i akcji nie ma (wzór Jira i Bitbucket: `/ext/thunderbird` daje 404, `mail.open` daje `unknown_action`);
   - trasa `/ext/thunderbird`, `health.extensions.thunderbird`, pozycja `rozszerzenie thunderbird` w `doctor` i zamykanie połączenia przy zatrzymaniu działają z fundamentu bez dalszych zmian.
6. `tests/test_app.py`: temat `mail` jest w `hello` także jako `disabled`, tuż przed `health`. W `test_daemon_end_to_end` `"mail"` dopisane przed `"health"` w dokładnej liście. W `test_claude_hooks_reach_ws_client_through_the_privacy_gate` asercja `hello["topics"][-3:] == ["claude_sessions", "claude_usage", "health"]` (M6) przestałaby przechodzić, więc zmienia się na niezależną od kolejności: `{"claude_sessions", "claude_usage"} <= set(hello["topics"])` i `hello["topics"][-1] == "health"` (sens testu M6 zostaje, a kolejne tematy z M4 i M7 jej nie ruszą).

**Testy akceptacyjne:**
- Akcja (`RecordingOpener`, `ActionRegistry` z `active=True`, `StateStore` z danymi z `build_mail_view` i `mail_config()`):
  - wiadomość z konta Gmail → `opener.urls == [<link z tematu>]`, `opener.matches == [<ten sam link>]`, wynik `{}`;
  - wiadomość o2 → `urls == ["https://poczta.o2.pl/"]`, `matches == [None]`; Outlook analogicznie z `https://outlook.live.com/mail/0/`;
  - wiadomość `md5:…` z konta Gmail → adres skrzynki i `match` równy temu adresowi;
  - nieznane `id` → `not_found` z `NOT_FOUND`, nic nie otwarte; temat `error` bez danych → `not_found`; temat `stale` z danymi → działa;
  - config bez konta o2, dane z wiadomością o2 → `not_found` z `NO_ACCOUNT`;
  - `RecordingOpener.error = LaunchError("Nie udało się wywołać systemd-run dla google-chrome")` → `failed` z `mail.open: Nie udało się wywołać systemd-run dla google-chrome`;
  - `active=False` → `locked`, nic nie otwarte;
  - `{"id": ""}`, `id` z 1064 znaków, `{"id": 5}` i `{"id": "x", "url": "https://evil.example/"}` → `invalid_params`, nic nie otwarte.
- Daemon bez sekcji `mail` (`make_daemon(private_bus, tmp_path / "state.db")`): temat `mail` ma `disabled` z `Brak sekcji mail w config.yaml`; `"mail.open" not in daemon.registry.names()`; `"thunderbird" not in daemon.extensions`; `GET /ext/thunderbird` z nagłówkiem `AUTH` → 404; `health.data.extensions` bez klucza `thunderbird`.
- Daemon z sekcją (`make_daemon(…, mail=mail_config())`): `daemon.extensions["thunderbird"] is daemon.mail_hub`; `mail.open` zarejestrowane; `hello` ma `"mail"` przed `"health"`.
- **Review Focus 2, cały daemon** (`tests/test_app_mail.py`; `ChromeOpener` w `deskstation.app` podmieniony przez `monkeypatch` przed utworzeniem `Daemon` na fabrykę zwracającą jeden `RecordingOpener`, wzór `tests/test_app_atlassian.py`):
  - `connect_extension(http, f"ws://127.0.0.1:{port}", "thunderbird", token=TOKEN)` → `config == {"v": 1, "type": "config"}`;
  - stan: cztery konta z configu i `account5` (`OTHER_EMAIL`), liczniki `3, 1, 1, 1, 5`, dwie wiadomości z `account1`, jedna z `account3`, jedna z `account5`, w każdym `subject` i `from` znacznik `SEKRET` → temat `ok` z `unread_total == 6` i trzema wiadomościami (bez `account5`);
  - po `desktop.session.set_locked(True)` surowy tekst snapshotu `locked` (`receive_text_until`) ma `mail` = `{"status": "redacted", …, "data": {"count": 6}}`, nie zawiera `SEKRET`, a `health.data.extensions.thunderbird.connected` to `true`;
  - przy blokadzie rozszerzenie wysyła stan z jedną nową wiadomością `account1` i licznikiem `4` → klient dostaje `topic` `mail` z `data: {"count": 7}` i `event` `new_item` z `data: {"topic": "mail", "count": 1}`; żadna wiadomość odebrana przy blokadzie nie zawiera `SEKRET`;
  - `post_action(…, "mail.open", {"id": <id nowej wiadomości>})` przy blokadzie → HTTP 423 z `code: "locked"`, `opener.urls == []`;
  - po odblokowaniu ta sama akcja → HTTP 200 `{}`, `opener.urls` i `opener.matches` z linkiem Gmaila tej wiadomości;
  - zamknięcie gniazda rozszerzenia → temat `stale` z `error.message == "Thunderbird niepołączony"`, `health.extensions.thunderbird.connected` to `false`;
  - test przechodzi pięć razy pod rząd: `for i in 1 2 3 4 5; do uv run pytest tests/test_app_mail.py -q || break; done`.

- [ ] **Krok 1:** Napisz testy akceptacyjne i popraw dwie asercje w `tests/test_app.py`; uruchom: nie przechodzą z powodu braku akcji i bloku w daemonie.
- [ ] **Krok 2:** Zaimplementuj `actions/mail.py` i blok w `app.py`.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check) i pięć przebiegów `tests/test_app_mail.py`.
- [ ] **Krok 4:** Commit: `feat(mail): akcja mail.open i temat mail w daemonie`.

---

### Zadanie 4: Rozszerzenie Thunderbirda i pakowanie XPI

MailExtension w `extensions/thunderbird/` bez kroku budowania: czysta logika w `lib/` z wstrzykiwanym `messenger` i timerami, `background.js` tylko ją uruchamia. Równolegle z zadaniami 1–3, w `.worktrees/m5-thunderbird-ext`.

**Files:**
- Create: `extensions/thunderbird/manifest.json`, `extensions/thunderbird/background.js`, `extensions/thunderbird/options.html`, `extensions/thunderbird/options.js`, `extensions/thunderbird/lib/daemon_link.js` (kopia bajt w bajt `extensions/common/daemon_link.js`), `extensions/thunderbird/lib/mail_state.js`, `extensions/thunderbird/lib/sync.js`, `extensions/thunderbird/lib/app.js`, `extensions/thunderbird/lib/options_logic.js`, `extensions/tests/thunderbird/fakes.js`, `extensions/tests/thunderbird/mail_state.test.js`, `extensions/tests/thunderbird/sync.test.js`, `extensions/tests/thunderbird/app.test.js`, `extensions/tests/thunderbird/options_logic.test.js`, `extensions/tests/thunderbird/fixtures/mail_state.json`, `tests/test_thunderbird_extension.py`

**Interfaces:**
- Consumes: fundament: `extensions/common/daemon_link.js` (`DaemonLink` z `start()`, `restart()`, `send(message) -> boolean`, `status`; `SETTINGS_KEYS`, `normalizeSettings`), kształt atrap `FakeWebSocket` i timerów z `extensions/tests/common/daemon_link.test.js`, `tests/test_extensions_shared.py` (pilnuje kopii), `deskstation.hubs.protocol.VERSION_PATTERN`; kształt `mail_state` z zadania 1 (limity: 100 kont, 50 wiadomości, napisy do 300 znaków, Message-ID do 998, adres do 320, `^[A-Za-z0-9_.-]{1,64}$`, rok daty UTC 1…9998).
- Produces:
  - `lib/mail_state.js`: `MAX_ACCOUNTS = 100`, `MAX_MESSAGES = 50`, `MAX_TEXT_CHARS = 300`, `MAX_MESSAGE_ID_CHARS = 998`, `MAX_EMAIL_CHARS = 320`, `ACCOUNT_ID_PATTERN = /^[A-Za-z0-9_.-]{1,64}$/`, `MIN_DATE_YEAR = 1`, `MAX_DATE_YEAR = 9998` (każda stała jako osobna linia `export const NAZWA = <literał>;`, `ACCOUNT_ID_PATTERN` jako literał wyrażenia regularnego bez flag; tę postać czyta test kontraktu z zadania 5), `truncateText(text, max = MAX_TEXT_CHARS)`, `isInbox(folder)`, `async collectMailState(messenger)` → `{accounts, unread_counts, messages}`.
  - `lib/sync.js`: `BATCH_DELAY_MS = 500`, `RESYNC_INTERVAL_MS = 300000`, `class StateSync` z konstruktorem `new StateSync({ collect, send, isConnected, timers = globalThis, onError = () => {} })` i metodami `start()`, `stop()`, `schedule()`, `runNow()`.
  - `lib/app.js`: `EXT_NAME = "thunderbird"`, `startExtension({ messenger, WebSocketImpl = globalThis.WebSocket, timers = globalThis })` → `{ link, sync }`.
  - `lib/options_logic.js`: `async loadOptions(storage)` → `{ daemonUrl, token }` (`normalizeSettings` z `storage.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token])`), `async saveOptions(storage, { daemonUrl, token })` (`storage.set` pod kluczami `SETTINGS_KEYS` z wartościami po `trim()`); `storage` to wstrzykiwany `storage.local`.
  - `extensions/tests/thunderbird/fixtures/mail_state.json`: wzorcowy stan (wymaganie 9), czytany też przez zadanie 5.

**Wymagania:**
1. `manifest.json` dokładnie (decyzja 10; `persistent` jest domyślnie `true` w MV2, wpisane jawnie, bo §8.2 wymaga trwałego tła):
   ```json
   {
     "manifest_version": 2,
     "name": "Deskstation",
     "description": "Stan poczty dla daemona Deskstation",
     "version": "0.1.0",
     "browser_specific_settings": {
       "gecko": {
         "id": "thunderbird@deskstation.invalid",
         "strict_min_version": "128.0"
       }
     },
     "background": {
       "scripts": ["background.js"],
       "type": "module",
       "persistent": true
     },
     "options_ui": {
       "page": "options.html"
     },
     "permissions": ["accountsRead", "messagesRead", "storage"]
   }
   ```
   Bez `gecko.id` Thunderbird odrzuca plik („Cannot find id for addon”). Podpis nie jest wymagany (`xpinstall.signatures.required=false` w TB).
2. `background.js` zawiera wyłącznie import `startExtension` z `./lib/app.js` i jego wywołanie z globalnym `messenger`.
3. `lib/daemon_link.js` to kopia kanoniczna bajt w bajt (`tests/test_extensions_shared.py`).
4. `collectMailState(messenger)`:
   - `messenger.accounts.list(false)` (bez drzewa podfolderów); konta po kolei, najwyżej `MAX_ACCOUNTS` pierwszych dopisanych;
   - `email = account.identities?.[0]?.email` po `trim()`; konto pomijane, gdy adres jest pusty (np. „Local Folders”, RSS), dłuższy niż `MAX_EMAIL_CHARS` albo `account.id` nie pasuje do `ACCOUNT_ID_PATTERN`;
   - folder odebranych: pierwszy z `messenger.folders.query({ accountId: account.id, specialUse: ["inbox"] })`; brak → konto pominięte;
   - licznik: `messenger.folders.getFolderInfo(inbox.id)`, `unreadMessageCount`; wartość, która nie jest liczbą całkowitą ≥ 0 (np. `-1` przed odczytem folderu albo brak pola), daje `0`;
   - wpis konta `{ id: account.id, name: truncateText(account.name ?? ""), email }` i `unread_counts[account.id] = licznik`;
   - przy liczniku > 0: `messenger.messages.query({ folderId: inbox.id, unread: true })`, potem `messenger.messages.continueList(page.id)`, dopóki `page.id` jest niepuste; wiadomości ze wszystkich stron, także z pierwszej (pierwsza strona może być pusta przy niepustym `id`). Przy liczniku 0 zapytania nie ma, bo `messages.query` przechodzi cały folder;
   - `message_id` = `headerMessageId` po zdjęciu jednej otaczającej pary `<`…`>` (gdy jest; §7.6: nagłówek bez nawiasów), dopiero potem kontrola długości;
   - wiadomość pominięta, gdy tak uzyskany `message_id` nie jest niepustym napisem, ma więcej niż `MAX_MESSAGE_ID_CHARS` znaków, `date` nie jest poprawnym `Date` albo `date.getUTCFullYear()` jest poza `MIN_DATE_YEAR`…`MAX_DATE_YEAR` (`toISOString()` daje wtedy `+010000-…` albo `0000-…`, a daemon odrzuciłby cały stan);
   - pozycja: `{ tb_id: header.id, message_id, account_id: account.id, from: truncateText(header.author ?? ""), subject: truncateText(header.subject ?? ""), date: header.date.toISOString() }`;
   - jedna lista ze wszystkich kont: `date` malejąco, przy remisie `account_id`, potem `message_id` rosnąco; pierwsze `MAX_MESSAGES` (`messages.query` nie sortuje i nie ma limitu);
   - błąd któregokolwiek wywołania `messenger.*` przerywa zbieranie (odrzucona obietnica), bez częściowego stanu.
5. `truncateText(text, max)`: napis przycięty do `max` punktów kodowych (`Array.from`), więc nigdy nie rozcina pary surogatów; nie-napis daje `""`. `isInbox(folder)`: `true` tylko, gdy `folder.specialUse` jest tablicą zawierającą `"inbox"`.
6. `StateSync`:
   - `schedule()`: bez zaplanowanego i bez trwającego zbierania planuje je za `BATCH_DELAY_MS`; przy zaplanowanym nic (kolejne zdarzenia nie przesuwają terminu); przy trwającym zaznacza potrzebę kolejnego;
   - `runNow()`: odwołuje zaplanowane i zbiera od razu; przy trwającym zaznacza potrzebę kolejnego;
   - zbieranie: gdy `isConnected()` daje `false`, nic; inaczej `await collect()`, potem `send(stan)` tylko, gdy `isConnected()` dalej daje `true` i synchronizacja nie jest zatrzymana; odrzucenie → `onError(error)`. Po zakończeniu, przy zaznaczonej potrzebie, `schedule()`;
   - najwyżej jedno zbieranie naraz;
   - `start()` (idempotentne): co `RESYNC_INTERVAL_MS` `runNow()` (pełna resynchronizacja, §8.2); `stop()`: odwołuje timery, potem `schedule()` i `runNow()` nic nie robią;
   - timery tylko przez wstrzyknięte `timers.setTimeout`/`timers.clearTimeout`.
7. `startExtension({ messenger, WebSocketImpl, timers })`:
   - `link = new DaemonLink({ ext: EXT_NAME, version: messenger.runtime.getManifest().version, loadSettings: () => messenger.storage.local.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]), onMessage, WebSocketImpl, timers })`; `onMessage` przy `type === "config"` woła `sync.runNow()` (wysyłka po połączeniu, §8.2), inne typy pomija (brak komend);
   - `sync = new StateSync({ collect: () => collectMailState(messenger), send: (state) => link.send({ type: "mail_state", ...state }), isConnected: () => link.status === "connected", timers, onError })`, gdzie `onError` woła `console.warn` ze stałym tekstem i `error.name` (nigdy `error.message`);
   - nasłuchy rejestrowane synchronicznie, przed pierwszym `await`: `messages.onNewMailReceived` z folderem odebranych → `sync.schedule()`; `messages.onUpdated` z `"read" in changedProperties` i `isInbox(message.folder)` → `sync.schedule()`; `folders.onFolderInfoChanged` z `isInbox(folder)` i `"unreadMessageCount" in folderInfo` → `sync.schedule()`; `storage.onChanged` w obszarze `"local"` ze zmianą `SETTINGS_KEYS.daemonUrl` albo `SETTINGS_KEYS.token` → `link.restart()`. Inne zdarzenia (spam, wysłane, etykiety Gmaila, flaga gwiazdki) nic nie robią;
   - na końcu `link.start()` i `sync.start()`.
8. `options.html` i `options.js` (ES module, logika w `./lib/options_logic.js`, `options.js` tylko łączy ją z formularzem): pola `<input id="daemon-url">` z etykietą „Adres daemona” i `<input id="token" type="password">` z etykietą „Token API”, przycisk `<button id="save">Zapisz</button>`, `<span id="status">`. Przy otwarciu wartości z `loadOptions(messenger.storage.local)` (pusty adres pokazuje `ws://127.0.0.1:8765`). Zapis: `saveOptions(messenger.storage.local, …)`, potem w `#status` tekst „Zapisano”. Sam formularz sprawdza ręcznie K3 (token w opcjach) i weryfikacja (kroki 1 i 14). Tło reaguje przez `storage.onChanged`.
9. `fixtures/mail_state.json` dokładnie (ten JSON daje `collectMailState` dla scenariusza atrapy z testów):
   ```json
   {
     "accounts": [
       {"id": "account1", "name": "Praca", "email": "praca@example.invalid"},
       {"id": "account2", "name": "o2", "email": "o2@example.invalid"}
     ],
     "unread_counts": {"account1": 2, "account2": 1},
     "messages": [
       {"tb_id": 12, "message_id": "CAF+ab/cd=ef@mail.example.invalid", "account_id": "account1", "from": "Nadawca Testowy <nadawca@example.invalid>", "subject": "Temat testowy 1", "date": "2026-10-02T08:15:00.000Z"},
       {"tb_id": 31, "message_id": "20261002.2@example.invalid", "account_id": "account2", "from": "\"Kowalski, Jan\" <jan@example.invalid>", "subject": "Temat testowy 2", "date": "2026-10-02T07:00:00.000Z"},
       {"tb_id": 11, "message_id": "md5:Zm9v+YmFy/w==", "account_id": "account1", "from": "", "subject": "", "date": "2026-10-01T22:30:00.000Z"}
     ]
   }
   ```
10. Pakowanie (decyzja 10): z katalogu repo `mkdir -p dist && (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/deskstation-thunderbird.xpi *)`. Glob `*` pomija pliki ukryte tylko na najwyższym poziomie: `python3 -m zipfile -c` dodaje podkatalogi (`lib/`) rekurencyjnie razem z plikami ukrytymi (np. `lib/.app.js.swp`), więc pakować z czystego drzewa (`git status --short --ignored extensions/thunderbird` bez wpisów). `manifest.json` ląduje w korzeniu archiwum, a `dist/` jest w `.gitignore`. `python3` systemowy (pc30: 3.10, Latitude: 3.12) ma ten interfejs `zipfile`, więc `zip` nie jest potrzebny. Rozszerzenie nie zawiera testów ani `package.json` (leżą w `extensions/`).
11. Rozszerzenie nie wysyła niczego poza `hello`, `ping` (z `DaemonLink`) i `mail_state`, nie używa `fetch` ani innych połączeń i nie zapisuje treści poczty w `storage`.

**Testy akceptacyjne** (`(cd extensions && node --test)`; atrapa `messenger` w `fakes.js` z funkcjami async i zdarzeniami `{addListener, fire}`; daty jako obiekty `Date`; atrapy `FakeWebSocket` i timerów w kształcie z fundamentu, bez prawdziwego czekania):
- `mail_state.test.js`:
  - scenariusz wzorcowy: `accounts.list(false)` zwraca `account1` (`Praca`, tożsamość `praca@example.invalid`), `account3` („Local Folders”, bez tożsamości) i `account2` (`o2`, tożsamość ` o2@example.invalid `); foldery `account1://INBOX` i `account2://INBOX` z licznikami 2 i 1; zapytanie dla `account1` zwraca stronę `{id: "list-1", messages: [tb 11]}`, a `continueList("list-1")` stronę `{id: null, messages: [tb 12]}`; dla `account2` `{id: null, messages: [tb 31]}`. Wynik `collectMailState` jest `deepEqual` z `fixtures/mail_state.json`. `folders.query` wywołane tylko z `{accountId: "account1", specialUse: ["inbox"]}` i `{accountId: "account2", specialUse: ["inbox"]}`, `messages.query` wywołane dokładnie dwa razy: z `{folderId: "account1://INBOX", unread: true}` i z `{folderId: "account2://INBOX", unread: true}`; `continueList` raz, z `"list-1"`;
  - 60 nieprzeczytanych w jednym koncie → 50 najnowszych malejąco; dwie wiadomości o tej samej dacie w dwóch kontach → kolejność po `account_id`;
  - `headerMessageId` `""` i z 999 znaków oraz `date` `new Date("x")`, `new Date(Date.UTC(9999, 11, 31, 23, 30))` i `new Date(253402300800000)` → pominięte; Message-ID z 998 znaków → jest;
  - `headerMessageId` `"<a@example.invalid>"` → `message_id` `"a@example.invalid"`; `"a@example.invalid"` bez zmian;
  - `subject` z 301 znaków ASCII → 300; 299 znaków ASCII, potem `😀` i `x` → wynik z całym `😀`, bez samotnego surogatu (`isWellFormed()`);
  - licznik 0 → bez `messages.query`; `-1` i brak pola → `unread_counts` 0, bez zapytania;
  - konto z adresem z 321 znaków albo z `id` `a/b` → pominięte; 101 kont → 100;
  - `messages.query` odrzucone → `collectMailState` odrzucone;
  - **Review Focus 5:** 100 kont z nazwami z 300 znaków `\u0001` i adresami z 320 znaków oraz 50 wiadomości z `from` i `subject` z 300 znaków `\u0001` i Message-ID z 998 znaków → `Buffer.byteLength(JSON.stringify({ v: 1, type: "mail_state", ...stan }))` < 1048576.
- **Review Focus 6, `sync.test.js`** (atrapa `collect` z obietnicą rozstrzyganą ręcznie):
  - `schedule()` → przy 499 ms brak zbierania, przy 500 ms jedno zbieranie i jedno `send` z jego wynikiem;
  - `schedule()` przy 0, 100 i 400 ms → jedno zbieranie przy 500 ms;
  - `runNow()` przy zaplanowanym → zbieranie od razu, przy 500 ms drugiego nie ma;
  - w trakcie zbierania dwa `schedule()` i `runNow()` → po rozstrzygnięciu dokładnie jedno kolejne zbieranie 500 ms później; licznik trwających wywołań `collect` nigdy nie przekracza 1;
  - `isConnected()` `false` → ani `schedule()`, ani `runNow()` nie wołają `collect`; `true` na starcie zbierania i `false` przy wyniku → bez `send`;
  - `start()` dwa razy → zbieranie przy 300 000 ms i przy 600 000 ms, po jednym;
  - `stop()` → potem żadnego zbierania, wynik trwającego zbierania niewysłany;
  - `collect` odrzucone → `onError` z tym błędem, następne `schedule()` działa.
- `app.test.js` (scenariusz wzorcowy, `FakeWebSocket`, atrapa timerów):
  - po `startExtension` każde z czterech `addListener` wywołane raz, zanim minie pierwszy tik pętli;
  - po `open` pierwsza ramka to `{"v":1,"type":"hello","ext":"thunderbird","version":"0.1.0"}` (wersja z `runtime.getManifest()`);
  - po `config` od daemona ramka `mail_state` równa `{...fixture, type: "mail_state", v: 1}`;
  - `onUpdated` (wiadomość w folderze z `specialUse: ["inbox"]`, `{read: true}`) → po 500 ms nowa ramka `mail_state`; ta sama zmiana w folderze `["junk"]` i `{flagged: true}` w odebranych → bez ramki;
  - `onFolderInfoChanged` (odebrane, `{unreadMessageCount: 5}`) → ramka po 500 ms; `{totalMessageCount: 9}` i folder bez `specialUse` → bez ramki;
  - `onNewMailReceived` (odebrane) → ramka po 500 ms; inny folder → bez ramki;
  - przed `config` (status inny niż `connected`) zdarzenia nie wołają `messages.query`;
  - `storage.onChanged({token: {newValue: "t2"}}, "local")` → bieżące gniazdo zamknięte, nowe utworzone; zmiana innego klucza w `"local"` i zmiana tokenu w `"sync"` → bez restartu;
  - **Review Focus 1:** `messages.query` odrzucone z `new Error("SEKRET")` → szpiedzy na wszystkich metodach konsoli: `console.warn` wywołane dokładnie raz, w argumentach żadnej metody brak `SEKRET`, połączenie działa.
- `options_logic.test.js` (atrapa `storage.local`): `saveOptions(storage, {daemonUrl: " ws://x:1/ ", token: " t "})` zapisuje dokładnie `{daemon_url: "ws://x:1/", token: "t"}`; `loadOptions` na pustym storage daje `{daemonUrl: "ws://127.0.0.1:8765", token: ""}`.
- `tests/test_thunderbird_extension.py`:
  - `manifest.json` równy dokładnie JSON-owi z wymagania 1; `version` pasuje do `VERSION_PATTERN`;
  - archiwum zbudowane jak w wymaganiu 10 (`subprocess.run([sys.executable, "-m", "zipfile", "-c", <xpi w tmp_path>, *<nieukryte wpisy katalogu posortowane>], cwd=extensions/thunderbird, check=True)`) zawiera w korzeniu `manifest.json`, `background.js`, `options.html`, `options.js`, a w `lib/` `daemon_link.js`, `mail_state.js`, `sync.js`, `app.js`, `options_logic.js`; nie zawiera wpisów z członem zaczynającym się od `.`, `package.json` ani plików `*.test.js`;
  - każdy względny import (`from "./…"`, `from "../…"`) w plikach `.js` archiwum wskazuje plik z archiwum, a `options.html` wczytuje `options.js` jako `type="module"`.

Zadanie ma dwie części, wykonywane po kolei w tym samym worktree (kontroler może je zlecić jako dwa osobne przebiegi implementera, każda z własnym przeglądem i commitem).

- [ ] **Krok 1 (część 4a):** Napisz `fakes.js`, fixture i `mail_state.test.js`; uruchom: nie przechodzą z powodu braku modułu. Zaimplementuj `lib/mail_state.js`. Pełny zestaw. Commit: `feat(ext): zbieranie mail_state w rozszerzeniu Thunderbirda`.
- [ ] **Krok 2 (część 4b):** Skopiuj `extensions/common/daemon_link.js` do `extensions/thunderbird/lib/daemon_link.js`; napisz `sync.test.js`, `app.test.js`, `options_logic.test.js` i `tests/test_thunderbird_extension.py`; uruchom: nie przechodzą z powodu braku modułów.
- [ ] **Krok 3 (część 4b):** Zaimplementuj `lib/sync.js`, `lib/app.js`, `lib/options_logic.js`, `background.js`, `manifest.json`, `options.html`, `options.js`.
- [ ] **Krok 4 (część 4b):** Pełny zestaw (pytest, mypy, ruff check, ruff format --check, `(cd extensions && node --test)`). Commit: `feat(ext): rozszerzenie Thunderbirda z mail_state i pakowanie XPI`.
- [ ] **Krok 5:** Po zatwierdzeniu zadania 3 kontroler w `.worktrees/m5-thunderbird`: `git merge --no-ff feat/m5-thunderbird-ext -m "Merge branch 'feat/m5-thunderbird-ext' into feat/m5-thunderbird"`, potem pełny zestaw z `(cd extensions && node --test)`.

---

### Zadanie 5: Kontrakt rozszerzenie–daemon, dokumentacja i weryfikacja ręczna

Po zadaniu 3 i scaleniu zadania 4. Test łączy wynik JS z modelami daemona, potem instrukcja dla użytkownika i weryfikacja na obu maszynach.

**Files:**
- Create: `tests/test_thunderbird_contract.py`
- Modify: `docs/setup.md` (sekcja `## Thunderbird (M5)` zaraz za `## Google (M3)`, przed `## Na co dzień`, w stylu nagłówków M2 i M3; wiersze w „Na co dzień”, „Pliki”, „Rozwiązywanie problemów”), `docs/verification.md` (sekcja `## M5: Thunderbird` na końcu pliku, za `## M6: Claude`), `protocol/schema.json` (tylko gdy scalenie go zmieniło: wygenerowany ponownie)

**Interfaces:**
- Consumes: `MailState`, stałe z `deskstation.hubs.mail` (zadanie 1); `build_mail_view`, `MailConfig`, `MailAccountConfig`, `WebmailUrlConfig` (zadania 1 i 2); `extensions/tests/thunderbird/fixtures/mail_state.json` i stałe z `extensions/thunderbird/lib/mail_state.js` (zadanie 4); kroki K1–K3.
- Produces: brak nowych interfejsów.

**Wymagania:**
1. `tests/test_thunderbird_contract.py`:
   - fixture przechodzi `MailState.model_validate`;
   - `build_mail_view(stan, MailConfig(accounts=[MailAccountConfig(email="praca@example.invalid", label="Praca", webmail="gmail"), MailAccountConfig(email="o2@example.invalid", label="o2", webmail=WebmailUrlConfig(url="https://poczta.o2.pl/"))]), max_items=20).data.model_dump(mode="json")` jest równe dokładnie:
     ```json
     {
       "unread_total": 3,
       "accounts": [
         {"id": "account1", "label": "Praca", "email": "praca@example.invalid", "unread": 2},
         {"id": "account2", "label": "o2", "email": "o2@example.invalid", "unread": 1}
       ],
       "messages": [
         {"id": "account1/CAF+ab/cd=ef@mail.example.invalid", "account_id": "account1", "from": "Nadawca Testowy", "subject": "Temat testowy 1", "received_at": "2026-10-02T10:15:00+02:00", "url": "https://mail.google.com/mail/u/?authuser=praca@example.invalid#search/rfc822msgid%3ACAF%2Bab%2Fcd%3Def%40mail.example.invalid"},
         {"id": "account2/20261002.2@example.invalid", "account_id": "account2", "from": "Kowalski, Jan", "subject": "Temat testowy 2", "received_at": "2026-10-02T09:00:00+02:00", "url": "https://poczta.o2.pl/"},
         {"id": "account1/md5:Zm9v+YmFy/w==", "account_id": "account1", "from": "", "subject": "", "received_at": "2026-10-02T00:30:00+02:00", "url": "https://mail.google.com/mail/u/?authuser=praca@example.invalid"}
       ]
     }
     ```
   - stałe `export const NAZWA = liczba;` z `lib/mail_state.js` są równe stałym Pythona: `MAX_ACCOUNTS` ↔ `MAX_STATE_ACCOUNTS`, `MAX_MESSAGES` ↔ `MAX_STATE_MESSAGES`, `MAX_TEXT_CHARS`, `MAX_MESSAGE_ID_CHARS`, `MAX_EMAIL_CHARS`, `MIN_DATE_YEAR`, `MAX_DATE_YEAR`; źródło wyrażenia `ACCOUNT_ID_PATTERN` w JS jest równe `ACCOUNT_ID_PATTERN` w Pythonie.
2. `docs/setup.md`, nowa sekcja „## Thunderbird (M5)” z krokami (nazwy menu w języku interfejsu z K1; przy polskim interfejsie dokładne napisy potwierdza użytkownik w K3, a agent je wpisuje):
   1. **Konta w Thunderbirdzie** (każda maszyna osobno): Gmail służbowy i prywatny przez OAuth2 (okno logowania Google; gdy administrator Workspace wyłączył IMAP albo blokuje aplikację, np. `Error 400: access_not_configured`, konto służbowe wymaga administratora); o2 po włączeniu IMAP na https://poczta.o2.pl („Opcje” → „IMAP/POP” → „Włącz IMAP”, przy logowaniu dwustopniowym „hasło do programu pocztowego”), IMAP `poczta.o2.pl`, 993, SSL/TLS, SMTP `poczta.o2.pl`, 465, SSL/TLS; Outlook.com po włączeniu IMAP w Outlooku w przeglądarce („Settings → Mail → Forwarding and IMAP → Let devices and apps use IMAP” → „Save”), IMAP `outlook.office365.com`, 993, SSL/TLS, uwierzytelnianie OAuth2.
   2. **Szybkie odświeżanie przeczytanych w Gmailu** (decyzja 2), dla każdego konta Gmail: „Account Settings → Server Settings” → „Check for new messages every 1 minutes”, zaznaczone „Allow immediate server notifications when new messages arrive”; „Settings → General → Config Editor…” → wyszukaj `mail.server.server*.hostname` (edytor filtruje tylko po nazwie preferencji, gwiazdka działa jako wieloznacznik; wyszukanie `imap.gmail.com` nic nie znajdzie i proponuje utworzenie śmieciowego wpisu) i odczytaj N z wierszy o wartości `imap.gmail.com`; dla każdego takiego N wyszukaj `mail.server.serverN.use_condstore` i `mail.server.serverN.force_select_imap` i ustaw je na `true` (brakujący wpis dodaj jako Boolean przyciskiem +); restart Thunderbirda. Uzasadnienie w jednym zdaniu: bez tego przeczytanie w Gmailu webowym może dotrzeć do Thunderbirda po godzinach.
   3. **Spakowanie i instalacja rozszerzenia** (z katalogu repo tej maszyny):
      ```bash
      mkdir -p dist
      (cd extensions/thunderbird && python3 -m zipfile -c ../../dist/deskstation-thunderbird.xpi *)
      cp dist/deskstation-thunderbird.xpi "$(xdg-user-dir DOWNLOAD)/"
      ```
      Przed spakowaniem `git status --short --ignored extensions/thunderbird` ma nic nie wypisać (ukryte pliki z podkatalogów, np. kopie robocze edytora, trafiłyby do XPI).
      W Thunderbirdzie „Add-ons and Themes” → zębatka → „Install Add-on From File…” → `deskstation-thunderbird.xpi` z katalogu pobranych → „Add”. Rozszerzenie zostaje po restarcie Thunderbirda. Aktualizacja: spakuj i zainstaluj tak samo, bez odinstalowywania (odinstalowanie kasuje token z opcji).
   4. **Token w opcjach rozszerzenia:** „Add-ons and Themes” → Deskstation → opcje: adres daemona `ws://127.0.0.1:8765` (zmień tylko przy innym `api.listen`) i token, czyli zawartość `~/.config/deskstation/api_token` (`cat ~/.config/deskstation/api_token`), potem „Zapisz”.
   5. **`config.yaml`:** dopisz z `config.example.yaml` sekcję `mail` z adresami i etykietami swoich kont (adres jak w Thunderbirdzie, wielkość liter bez znaczenia), potem `systemctl --user restart deskstation`.
   6. **Autostart Thunderbirda** (nie nadpisuje istniejącego pliku):
      ```bash
      mkdir -p ~/.config/autostart
      (set -C; cat > ~/.config/autostart/thunderbird.desktop) <<'EOF'
      [Desktop Entry]
      Type=Application
      Name=Thunderbird
      Exec=thunderbird
      X-GNOME-Autostart-enabled=true
      EOF
      ```
      `Exec=thunderbird` działa dla pakietu deb i dla snapa (`/snap/bin` jest w `PATH` sesji).
   7. **Kontrola:** `uv run deskstation doctor` (✔ `rozszerzenie thunderbird: połączone, wersja 0.1.0`), `uv run deskstation state mail` (konta z `mail.accounts`).
   W „Na co dzień” wiersze: `uv run deskstation state mail`; `uv run deskstation action mail.open '{"id": "<id ze state mail>"}'`; spakowanie rozszerzenia (polecenie z kroku 3). W „Pliki” wiersz `~/.config/autostart/thunderbird.desktop` (autostart Thunderbirda w GNOME, zakładany ręcznie, 0644). W „Rozwiązywanie problemów” punkty:
   - `mail` `stale` z „Thunderbird niepołączony” i ✘ `rozszerzenie thunderbird` w `doctor`: Thunderbird nie działa, rozszerzenie niezainstalowane, zły token w opcjach albo brak sekcji `mail` (daemon nie przyjmuje wtedy połączenia rozszerzenia); po restarcie usługi rozszerzenie łączy się samo w ciągu 30 s;
   - Thunderbird odrzuca plik („Cannot find id for addon” albo plik uszkodzony): archiwum spakowane nie z wnętrza `extensions/thunderbird` (manifest musi być w korzeniu); spakuj poleceniem z kroku 3;
   - liczba nieprzeczytanych inna niż w Gmailu webowym: Gmail liczy wątki z karty „Główne”, Thunderbird wiadomości ze wszystkich kategorii w Odebranych; porównuj z licznikiem folderu Odebrane w Thunderbirdzie (decyzja 11);
   - przeczytany w Gmailu mail długo zostaje na liście: ustawienia z kroku 2 dla tego konta;
   - konta nie ma w `state mail`: adres w `mail.accounts` inny niż w Thunderbirdzie albo Thunderbird nie ma jeszcze folderu Odebrane tego konta (pierwsza synchronizacja);
   - `mail.open` otwiera Gmail innego konta albo pusty wynik: konto z `authuser` musi być zalogowane w tym profilu Chrome.
3. `docs/verification.md`: sekcja „## M5: Thunderbird” z akapitem przygotowania i tabelą z sekcji „Weryfikacja ręczna” tego planu (kolumny „Wynik (pc30)” i „Wynik (jdud-Latitude-5420)” puste).
4. Weryfikacja ręczna z użytkownikiem: agent prosi o K3 i o kroki listy, czeka na wyniki, nie wykonuje ich sam, nie czyta `~/.config/deskstation/` i wpisuje wyniki do `docs/verification.md` bez treści poczty (tylko liczby, czasy, ✔/✘ i etykiety kont z configu; bez tematów, nadawców, adresów spoza configu, Message-ID i fragmentów wyjścia `state mail` czy `watch`). Rozbieżność albo przekroczenie 60 s w kroku 4 wpisuje do „Wyniku” i zgłasza użytkownikowi jako pytanie (decyzja 2), bez dopisywania nowej logiki.

**Testy akceptacyjne:**
- `tests/test_thunderbird_contract.py` przechodzi; zmiana jednej stałej po jednej stronie albo jednego pola fixture'u go wywraca.
- `test_schema_file_is_current` przechodzi po scaleniu.
- `docs/verification.md`: każdy krok M5 ma na obu maszynach datę i ✔ albo opis problemu.

- [ ] **Krok 1:** Upewnij się, że gałąź etapu ma zadania 1–4; scal aktualny `main` do `feat/m5-thunderbird` (gdy M4 jest już w `main`, `protocol/schema.json` wygeneruj ponownie); pełny zestaw z `(cd extensions && node --test)`.
- [ ] **Krok 2:** Napisz `tests/test_thunderbird_contract.py`; uruchom.
- [ ] **Krok 3:** Uzupełnij `docs/setup.md` i `docs/verification.md`.
- [ ] **Krok 4:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check, `(cd extensions && node --test)`).
- [ ] **Krok 5:** Commit: `docs(mail): kontrakt mail_state, instalacja rozszerzenia Thunderbirda i lista weryfikacji M5`.
- [ ] **Krok 6:** Krok użytkownika K3 na maszynie z worktree, potem weryfikacja ręczna (lista niżej); wyniki w `docs/verification.md`.
- [ ] **Krok 7:** Popraw nazwy menu w `docs/setup.md` według K3 i commit razem z wynikami: `docs(verification): wyniki weryfikacji M5` (po drugiej maszynie osobny commit z jej kolumną).

---

## Kroki użytkownika

Wykonuje je wyłącznie użytkownik. Agent prosi o każdy w podanym momencie i czeka na wynik. M5 nie ma nagrań: protokół rozszerzenia jest własny, a pola `MessageHeader` pochodzą ze schematów Thunderbirda.

**Maszyny:** pc30 i `jdud-Latitude-5420` są deweloperskie i docelowe. Agenci pracują na maszynie z sesją, w worktree w `.worktrees/`. K1 i K2 na każdej maszynie osobno. K3 i weryfikacja: najpierw na maszynie z worktree etapu (usługa z worktree), potem na drugiej maszynie po scaleniu M5 do `main`. Każda maszyna ma własne konta w Thunderbirdzie, własną instalację rozszerzenia (token tej maszyny) i własny `config.yaml`. Repo: pc30 `~/Desktop/deskstationv2/daemon`, Latitude `~/Pulpit/deskstation-daemon`.

### K1. Wersja Thunderbirda (obie maszyny, od razu)

```bash
thunderbird --version
snap list thunderbird 2>/dev/null || dpkg -l thunderbird | tail -1
```

Zgłoś agentowi dla każdej maszyny: wersję, deb czy snap i język interfejsu Thunderbirda (nazwy menu w `docs/setup.md`). Wersja starsza niż 128 wstrzymuje zadanie 4 do decyzji (decyzja 10).

### K2. Konta i ustawienia w Thunderbirdzie (obie maszyny, od razu, ok. 30–45 min na maszynę)

Bez kodu M5, według kroków 1 i 2 sekcji „Thunderbird (M5)” w `docs/setup.md` (do czasu zadania 5 według tej listy):
1. Konto wFirma (Gmail, OAuth2). Komunikat o wyłączonym IMAP albo `Error 400: access_not_configured` zgłoś: konto wymaga wtedy administratora Workspace.
2. Konto prywatne Gmail (OAuth2).
3. o2: najpierw na https://poczta.o2.pl „Opcje” → „IMAP/POP” → „Włącz IMAP” (przy logowaniu dwustopniowym utwórz „hasło do programu pocztowego”), potem w Thunderbirdzie IMAP `poczta.o2.pl`, 993, SSL/TLS, SMTP `poczta.o2.pl`, 465, SSL/TLS.
4. Outlook.com: najpierw w Outlooku w przeglądarce „Settings → Mail → Forwarding and IMAP → Let devices and apps use IMAP” → „Save”, potem w Thunderbirdzie IMAP `outlook.office365.com`, 993, SSL/TLS, OAuth2.
5. Dla obu kont Gmail ustawienia z decyzji 2: sprawdzanie co 1 minutę; w „Settings → General → Config Editor…” wyszukaj `mail.server.server*.hostname` (gwiazdka jako wieloznacznik; edytor nie szuka po wartości) i odczytaj N z wierszy o wartości `imap.gmail.com`; dla każdego takiego N wyszukaj `mail.server.serverN.use_condstore` i `mail.server.serverN.force_select_imap` i ustaw na `true` (brakujący wpis dodaj jako Boolean przyciskiem +); potem restart Thunderbirda.

Zgłoś: które z czterech kont pokazują folder Odebrane w Thunderbirdzie i ewentualne komunikaty błędów (bez treści maili).

### K3. Rozszerzenie, config i autostart (gdy agent poprosi w zadaniu 5)

Maszyna z worktree, po zadaniu 5 krok 5:

```bash
cd <katalog worktree gałęzi feat/m5-thunderbird>
uv sync
uv run deskstation install-service
```

Potem kroki 3–7 sekcji „Thunderbird (M5)” w `docs/setup.md` tego worktree: spakowanie i instalacja XPI, token w opcjach, sekcja `mail` w `~/.config/deskstation/config.yaml` i restart usługi, autostart, kontrola. Sekcję `mail` dopisz dopiero po `install-service` z worktree: usługa na kodzie bez M5 odrzuciłaby ją jako nieznany klucz i została `failed`. Gdy na tej maszynie trwa weryfikacja M4 z jej worktree, najpierw ją zakończ. Jeśli to niemożliwe, przed `install-service` z worktree M5 usuń z `config.yaml` klucze, których gałąź M5 nie zna (np. nowe pola `browser` z M4; sekcje configu odrzucają nieznane klucze i usługa kończy się kodem 2); wracają po scaleniu obu etapów. Przed krokiem 5 weryfikacji oba konta Gmail mają być zalogowane w profilu Chrome, którego używa daemon.

Po weryfikacji i scaleniu M5 do `main`, na maszynie z worktree usługa wraca do głównego checkoutu: `cd <repo tej maszyny> && git pull && uv sync && uv run deskstation install-service`. Druga maszyna:

```bash
git -C <repo tej maszyny> pull
cd <repo tej maszyny> && uv sync && uv run deskstation install-service
```

Potem kroki 3–7 sekcji „Thunderbird (M5)” na tej maszynie (XPI z jej repo, jej token) i lista weryfikacji.

## Weryfikacja ręczna

Na obu maszynach: najpierw na maszynie z worktree etapu (po K3), potem na drugiej po scaleniu M5 do `main`. Agent prosi o kroki i wpisuje wyniki do `docs/verification.md` (sekcja „M5: Thunderbird”). Plik jest commitowany, więc wyniki zgłaszane i wpisywane są bez treści poczty: tylko liczby, czasy, ✔/✘ i etykiety kont z configu, bez tematów, nadawców, adresów spoza configu i Message-ID; agent nie przepisuje fragmentów wyjścia `state mail` ani `watch`. Przygotowanie: w osobnym terminalu `uv run deskstation watch mail health`.

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | `uv run deskstation doctor` | ✔ `rozszerzenie thunderbird: połączone, wersja 0.1.0`, pozostałe pozycje bez zmian względem stanu sprzed M5 (✘ niezwiązane z M5 zanotować) |
| 2 | `uv run deskstation state mail` | `status: ok`; w `accounts` cztery konta z `mail.accounts` z etykietami z configu, w kolejności configu (kryterium „4 konta widoczne”); `unread` każdego równe licznikowi folderu Odebrane tego konta w Thunderbirdzie, `unread_total` to ich suma (decyzja 11) |
| 3 | Dla każdego konta Gmail w przeglądarce wyszukiwanie `in:inbox is:unread`, dla o2 i Outlooka ich skrzynka | każda pozycja `messages` to nieprzeczytany mail z Odebranych swojego konta (ten sam nadawca i temat), w kolejności dat; najnowszy nieprzeczytany każdego konta jest na liście, o ile mieści się w 20 najnowszych łącznie (`api.max_items`) |
| 4 | W Gmailu webowym otwórz nieprzeczytany mail z listy, stoper od otwarcia do zniknięcia z `messages` w `watch` (i spadku `unread`); po 3 próby na konto wFirma i prywatne | każdy czas ≤ 60 s (kryterium M5); zanotuj czasy; dłużej: wynik do użytkownika jako pytanie (decyzja 2) |
| 5 | `uv run deskstation action mail.open '{"id": "<id maila Gmail ze state mail>"}'` | `{}`; Chrome otwiera Gmail właściwego konta z wynikiem wyszukiwania z dokładnie tym jednym mailem, kliknięcie otwiera ten mail (kryterium M5, decyzja 1); gdy Gmail gubi wyszukiwanie albo otwiera inne konto mimo zalogowania, wynik do `docs/verification.md` i do użytkownika jako pytanie, bez nowej logiki |
| 6 | `mail.open` dla maila z o2 i z Outlooka | otwiera się skrzynka webmaila tego konta (§17) |
| 7 | Z jednego konta na inne mail z tematem `DS-ZNACZNIK-<4 losowe znaki>` | w `watch` w ciągu interwału sprawdzania Thunderbirda zdarzenie `new_item` z `topic: mail` i `title` równym temu tematowi; mail na górze `messages` |
| 8 | `journalctl --user -u deskstation --since -15min \| grep -c "DS-ZNACZNIK"` | `0` |
| 9 | `sleep 15; uv run deskstation action mail.open '{"id": "<id z kroku 5>"}' > /tmp/ds-m5-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-m5-locked.json` | w `watch` `mail` jako `redacted` z `{"count": <unread_total>}`, bez tematów i nadawców; akcja z `"code": "locked"`, nic się nie otworzyło; po odblokowaniu pełne dane |
| 10 | Zamknij Thunderbirda, po 30 s `uv run deskstation state mail` i `uv run deskstation doctor`; potem uruchom Thunderbirda | `mail` `stale` z `error.message` „Thunderbird niepołączony”, `health.extensions.thunderbird.connected: false`, w `doctor` ✘ `rozszerzenie thunderbird: niepołączone od …`; po uruchomieniu w ciągu minuty `ok`, bez `new_item` dla maili widocznych wcześniej |
| 11 | `systemctl --user restart deskstation`, od razu `uv run deskstation state mail` | `stale` z danymi sprzed restartu i komunikatem „Thunderbird niepołączony” (albo już `ok`, jeśli rozszerzenie zdążyło się połączyć); po ponownym połączeniu rozszerzenia (≤ 30 s) `ok`; w obu przypadkach bez `new_item` dla maili widocznych wcześniej |
| 12 | Wylogowanie i ponowne zalogowanie (albo restart komputera) | Thunderbird startuje sam (autostart), `mail` wraca do `ok` bez ręcznych kroków |
| 13 | `systemctl suspend`, wybudzenie, odblokowanie | `mail` wraca do `ok` (rozszerzenie łączy się ponownie) |
| 14 | Ponowna instalacja tego samego XPI (krok 3 w `docs/setup.md`) | rozszerzenie łączy się bez ponownego wpisywania tokenu |

## Decyzje użytkownika (2026-10-02)

Wszystkie rekomendacje planu przyjęte. Miejsca w zadaniach, których dotyczą, mają dopisek „decyzja N”.

1. **Link Gmaila a kryterium „dokładnie ten mail”.** Rekomendacja: przyjąć link ze specu, który otwiera wynik wyszukiwania `rfc822msgid` z tym jednym mailem (jeden wątek, kliknięcie otwiera mail). Poprawić spec §7.6 („czyli dokładnie ten mail” → „wynik wyszukiwania z dokładnie tym mailem”) i kryterium M5 w §16 tak samo. Alternatywa: brak lepszego linku. Trwałego adresu wiadomości (`#inbox/FMfcg…`) nie da się zbudować z danych IMAP ani Thunderbirda, nie zwraca go nawet Gmail API. Bez zgody kryterium w dosłownym brzmieniu nie jest spełnione. Niesprawdzone: czy fragment `#search/…` przeżywa przekierowanie `?authuser=` (przy niezalogowanym koncie Gmail otwiera pierwsze konto). Gdy krok 5 weryfikacji pokaże skrzynkę bez wyszukiwania albo inne konto mimo zalogowania, wynik trafia do `docs/verification.md` i do użytkownika jako pytanie, bez nowej logiki; zmiana linku z §7.6 wymaga decyzji użytkownika.
2. **Ustawienia kont Gmail w Thunderbirdzie (kryterium ≤ 1 min).** Rekomendacja: sprawdzanie co 1 minutę oraz `use_condstore` i `force_select_imap` na `true` dla każdego konta Gmail (K2, `docs/setup.md`), sprawdzone pomiarem w kroku 4 weryfikacji. Gdy pomiar przekroczy 60 s, wynik trafia do użytkownika jako pytanie (zmiana kryterium albo inne obejście), bez nowej logiki w daemonie. Alternatywa: ustawienia domyślne (sprawdzanie co 10 min, bez CONDSTORE), przy których przeczytanie w Gmailu webowym może dotrzeć po godzinach. Dlaczego: Gmail nie wysyła zmian flag przez IDLE (bug Mozilli 693204), a Thunderbird bez CONDSTORE nie pobiera ponownie flag starszych wiadomości. Obejście wynika z kodu `nsImapProtocol.cpp` i nie było testowane; minimum interwału to 1 min, więc wynik będzie blisko granicy.
3. **Konta w temacie.** Rekomendacja: temat pokazuje tylko konta z `mail.accounts` obecne w Thunderbirdzie, w kolejności configu. Konta Thunderbirda spoza configu (z ich nieprzeczytanymi) są pomijane, a konto z configu bez odpowiednika w Thunderbirdzie nie pojawia się w temacie. `doctor` bez osobnej kontroli kont (spec §4.4 wymienia tylko połączenia rozszerzeń); „4 konta widoczne” sprawdza krok 2 weryfikacji. Alternatywa: konta spoza configu z nazwą z Thunderbirda i bez linku; brakujące konto z `unread: 0`; pozycja `doctor` porównująca konta. Dlaczego: config to lista kont, które użytkownik chce widzieć, a `unread: 0` dla brakującego konta byłoby nieprawdą.
4. **Pole `from`.** Rekomendacja: nazwa wyświetlana nadawcy, a bez niej adres, wyciągnięte w daemonie z `author` Thunderbirda (`sender_name`, działa na każdej wersji Thunderbirda). Alternatywa: pełny `author` („Nazwa <adres>”) albo rozbiór w rozszerzeniu przez `messengerUtilities.parseMailboxString` (dopiero TB 140).
5. **`title` w `new_item`.** Rekomendacja: temat wiadomości (`subject` po `preview`), jak tytuł ticketu w `jira` i PR-a w `bitbucket`. Alternatywa: nadawca albo „nadawca: temat”.
6. **Wiadomość bez nagłówka Message-ID** (Thunderbird wpisuje wtedy `md5:<base64>`). Rekomendacja: zostaje w temacie z `id` `<account_id>/md5:…`, a `url` dla konta Gmail to adres skrzynki `https://mail.google.com/mail/u/?authuser={email}`. Alternatywa: pominąć takie wiadomości (lista przestaje zgadzać się z licznikiem).
7. **`new_item` przy liście do 50.** Rekomendacja: (a) stan z pustą listą nie zasiewa `SeenStore`; (b) gdy poprzedni stan w tym uruchomieniu daemona miał pełne 50 wiadomości, nowe ID z datą nie późniejszą niż najstarsza z poprzedniego stanu jest zapamiętywane bez zdarzenia (to starsza nieprzeczytana, która weszła do listy po przeczytaniu nowszych). Po restarcie daemona pierwszy stan nie ma poprzednika, więc takie wiadomości mogą wejść do zdarzenia zbiorczego. Alternatywa: każde nowe ID daje `new_item`. Przy ponad 50 nieprzeczytanych każde przeczytanie nowszego maila ogłaszałoby wtedy starszy jako nowy, a Odebrane w IMAP Gmaila zawierają wszystkie kategorie, więc taki stan jest częsty. Dlaczego: §5.5 chce zdarzeń o nowych mailach, a rozszerzenie wysyła tylko 50 najnowszych (§7.6). Koszty rekomendacji: (a) przy pustej skrzynce w pierwszym uruchomieniu w ogóle (brak nieprzeczytanych w kontach) pierwszy naprawdę nowy mail tylko zasiewa `SeenStore` i nie daje `new_item`; (b) przy pełnej liście 50 nowy mail z nagłówkiem `Date` nie późniejszym niż najstarszy na poprzedniej liście nie daje zdarzenia (opóźnione doręczenie, mail przeniesiony z archiwum do Odebranych, zły zegar nadawcy).
8. **`match` dla Gmaila.** Rekomendacja: pełny link jako `match`. Po M4 każde kolejne `mail.open` tego samego maila otworzy nową kartę, bo Gmail po wczytaniu zmienia adres karty (`/mail/u/<n>/…`). Alternatywa: `match` `https://mail.google.com/mail/u/`, który skupiałby kartę Gmaila dowolnego konta. Kryterium M4 („ponowne otwarcie przełącza na istniejącą kartę”) nie obejmuje więc `mail.open` dla Gmaila.
9. **Temat po połączeniu, przed pierwszym `mail_state`.** Rekomendacja: zgodnie z kontraktem fundamentu temat zostaje z `Thunderbird niepołączony`, choć `health.extensions.thunderbird.connected` to już `true`. Okno trwa tyle, ile zbieranie stanu w Thunderbirdzie (zwykle ułamek sekundy, przy dużych skrzynkach sekundy). Alternatywa: osobny komunikat (np. „Thunderbird: czekam na stan poczty”), który wymaga zmiany kontraktu fundamentu.
10. **Identyfikator, wersja minimalna i plik rozszerzenia.** Rekomendacja: `gecko.id` `thunderbird@deskstation.invalid` (domena `.invalid` jest zarezerwowana, więc `id` nie zderzy się z dodatkiem z addons.thunderbird.net, który Thunderbird sprawdza po `id`), `strict_min_version` `128.0` (od tej wersji są `folders.query`, `specialUse` i `MailFolderId`), plik `dist/deskstation-thunderbird.xpi` (katalog ignorowany przez git). Alternatywa: inny `id`; `140.0`, jeśli K1 pokaże TB ≥ 140 na obu maszynach.
11. **Porównanie z interfejsem usługi (§15).** Rekomendacja: `accounts[].unread` porównywać z licznikiem folderu Odebrane w Thunderbirdzie (ma być identyczny), a listę z wyszukiwaniem `in:inbox is:unread` w Gmailu (te same najnowsze maile). Licznik Gmaila webowego liczy wątki tylko z karty „Główne”, a IMAP widzi w Odebranych wszystkie kategorie. Alternatywa: porównanie z licznikiem Gmaila, który się rozjedzie.

## Sprzeczności i uwagi wobec specu i kodu

- §7.6 i §16: „czyli dokładnie ten mail” opisuje wynik wyszukiwania (decyzja 1).
- §7.6 nie określa kształtu `unread_counts`, formatu `date`, limitu 50 (łączny czy na konto) ani `id` wiadomości w temacie. Plan ustala: mapa `{account_id: liczba}`, napis ISO 8601 ze strefą (`Date.toISOString()`), jedna lista ze wszystkich kont (jak `account_id` w każdej pozycji §7.6) i `id` `<account_id>/<message_id>`. `tb_id` nie przetrwa restartu Thunderbirda ani przeniesienia maila, a ten sam Message-ID bywa w dwóch kontach. To wewnętrzny protokół daemona i własnego rozszerzenia.
- §5.4 `received_at`: Thunderbird podaje `MessageHeader.date`, czyli datę z nagłówka `Date` (czas nadawcy), a nie chwilę odbioru. Pole zostaje pod nazwą ze specu.
- §5.4 „Listy są przycięte do `api.max_items`”: przycinane jest `messages`; `accounts` ma najwyżej tyle pozycji, ile `mail.accounts`.
- §5.4, cel 16 KB: test na tekstach ASCII; przy znakach wielobajtowych temat może go przekroczyć, jak `chat` (decyzja z przeglądu M3).
- §5.5 „pierwszy odczyt tylko zasiewa”: dla `mail` zasiewa pierwszy stan z niepustą listą (decyzja 7). Przy pustej skrzynce w pierwszym uruchomieniu w ogóle pierwszy naprawdę nowy mail tylko zasiewa i nie daje `new_item`.
- §7.6 `authuser={email}`: `{email}` jest kodowany procentowo poza `@` (`+` → `%2B`, `#` → `%23`), bo `+` w zapytaniu oznacza spację, a `#` zacząłby fragment. Dla zwykłych adresów wynik jest bez zmian, ten sam co w makrze z §10.2.
- §7.6 i §5.4 nie określają zakresu dat: plan przyjmuje rok UTC 1…9998 po obu stronach (`MIN_DATE_YEAR`, `MAX_DATE_YEAR`); nagłówek `Date` ustawia nadawca, a rok 9999 wywraca `astimezone`, rok ≥ 10000 daje w JS napis `+010000-…`.
- §6: `N` = `unread_total` z liczników folderów kont z configu; może być większe niż liczba pozycji w `messages`.
- §8.2 „Brak komend w zakresie”: `source.refresh` dla `mail` niczego nie odświeża (źródło nie śpi przez `ctx.sleep`). Świeży stan daje rozszerzenie po zdarzeniach i co 5 min.
- Limit 50 wiadomości w `mail_state` obejmuje też konta Thunderbirda spoza configu: ich nowsze nieprzeczytane mogą wypchnąć z listy maile kont z configu.
- Samotne surogaty: `parse_frame` z fundamentu przepuszcza `"\ud83d"` z JSON-a (`json.loads` go akceptuje), a `model_dump_json` (wysyłka do klientów, `ClientConnection.send`) rzuca na nim `PydanticSerializationError` (wtedy `_guard` zamyka połączenie klienta WS), zaś zapis tematu do SQLite i `quote` rzucają `UnicodeEncodeError` (nie `sqlite3.Error`, więc `StateStore.publish` go nie łapie). Poprawione w fundamencie (2026-10-02): `parse_frame` zamienia je na U+FFFD dla wszystkich rozszerzeń.
- `sources/new_items.py` ze wcześniejszego fundamentu dostaje opcjonalny parametr `announce`; wywołania M2 i M3 bez zmian.
- Bez sekcji `mail` daemon nie ma trasy `/ext/thunderbird` (404), a zainstalowane rozszerzenie ponawia połączenie co 30 s.
- §14 krok 5 „zainstaluj XPI z `extensions/thunderbird`”: archiwum ZIP powstaje poleceniem z `docs/setup.md` w `dist/`, bez kroku budowania kodu.
- §2: Thunderbird na pc30 nie ma kont, a wersję na `jdud-Latitude-5420` (zapewne snap) sprawdza K1.
- Dokumentacja webextension-api.thunderbird.net/en/esr-mv2/ opisuje już częściowo nowsze wydanie niż 140 (np. `parseMailboxString(mailboxString, [options])` zamiast `preserveGroups`). Źródłem prawdy są schematy w `omni.ja` (Global Constraints).

## Pokrycie specu

| Spec | Zadanie |
|---|---|
| §2 Thunderbird na obu maszynach | K1, K2 |
| §3 D3: 4 skrzynki w Thunderbirdzie, MailExtension | 4, K2 |
| §4.1 `MailHub` | 1 |
| §4.2 `extensions/thunderbird/` bez kroku budowania | 4 |
| §5.4 `mail`: kształt, `max_items`, podglądy 140 znaków, czasy ze strefą, cel 16 KB | 2 |
| §5.5 `new_item` dla `mail`: ID wiadomości, `SeenStore`, zasiewanie, zbiorcze | 2 |
| §6 `mail` poza `active`, zdarzenia bez treści, `locked`, wejścia przy blokadzie | 2, 3 |
| §7.6 `mail_state`, dopasowanie kont po adresie, linki webmaila, `stale` „Thunderbird niepołączony” | 1, 2, 4 |
| §8 protokół: `hello`, `config` bez pól, `ping` co 20 s, backoff 1→30 s, token w opcjach | fundament, 1, 4 |
| §8.2 MV2 z trwałym tłem, uprawnienia, wysyłka po połączeniu, po zdarzeniach (500 ms) i co 5 min, XPI, brak komend | 4, 5 |
| §9 `mail.open` | 3 |
| §11 źródło zdarzeniowe pod `Supervisor`, zatrzymanie (fundament) | 2, 3 |
| §12 bez treści w logach, token tylko w opcjach | 1, 2, 4 |
| §13 `mail.accounts` | 1 |
| §14 krok 5: konta, XPI, token, autostart | K2, K3, 5 |
| §15 builder linku Gmaila `rfc822msgid`, reguły `new_item`, prywatność, `node --test`, weryfikacja ręczna | 2, 3, 4, 5 |
| §16 kryterium M5 | weryfikacja ręczna (kroki 2, 4, 5) |
| §17 „Thunderbird musi działać”, „Outlook i o2 bez linków do pojedynczej wiadomości” | 2, 3, 5, K3 |
