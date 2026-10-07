# Deskstation v2: daemon, projekt

- **Data:** 2026-09-29
- **Status:** zatwierdzony w brainstormingu, czeka na przegląd spisanej wersji
- **Zakres dokumentu:** daemon hosta (zbieranie danych, akcje, makra) oraz dwa rozszerzenia (Chrome, Thunderbird), które są jego czujnikami i wykonawcami. Warstwa prezentacji jest poza zakresem.

## 1. Cel

Daemon działający w tle na Ubuntu, który:

1. zbiera dane z pracy: Jira, Bitbucket, poczta (4 skrzynki), Google Chat, Kalendarz/Meet, Google Tasks, Claude (limity, statystyki, sesje), Messenger, WhatsApp, pogoda, czas;
2. wie, czy komputer jest zablokowany, uśpiony albo użytkownik się wylogowuje, i na tej podstawie ukrywa treści przed klientami;
3. wykonuje akcje na elementach (otwórz ticket, PR, mail, wiadomość; dołącz do spotkania; odhacz zadanie; zmień status ticketu) i makra (Startup, Standup, media, mikrofon, ticket/PR z bieżącej gałęzi);
4. udostępnia wszystko przez jedno API. Najpierw skorzysta z niego interfejs web/desktop, docelowo panel Waveshare ESP32-S3-Touch-LCD-7.

**Kryteria sukcesu:**
- każde źródło zweryfikowane na żywo na docelowej maszynie;
- blokada Super+L widoczna w API w ≤ 1 s;
- `deskstation doctor` przechodzi bez błędów;
- daemon przeżywa bez interwencji utratę sieci, uśpienie, restart i awarie pojedynczych źródeł.

**Poza zakresem:** warstwa prezentacji (web, desktop, firmware ESP).

## 2. Środowisko docelowe (zweryfikowane 2026-09-29)

| Element | Stan | Konsekwencja |
|---|---|---|
| System | Ubuntu 22.04.5, GNOME Shell 42.9, sesja **Wayland** | brak odczytu tytułów okien przez X11 |
| Chrome | 152, natywnie pod Waylandem (`xprop` go nie widzi) | stan kart tylko przez rozszerzenie |
| Thunderbird | 140.7.1esr, bez skonfigurowanych kont | agregator poczty + rozszerzenie |
| Python | systemowy 3.10.12, `uv` dostępne | Python 3.12 zarządzany przez `uv` |
| Node | 20.20.2 przez nvm (`claude`, `ccusage`) | poza `PATH` usług systemd, więc w configu ścieżki bezwzględne do `node` i skryptu |
| logind | proces spoza sesji (terminal, usługa `systemd --user`) dostaje *„Caller does not belong to any known session”* | sesję graficzną trzeba wyszukać jawnie przez `User.Display` |
| systemd (user) | 249, `graphical-session.target` aktywny | usługa `PartOf=graphical-session.target` |
| Audio | PulseAudio, `pactl get-source-mute @DEFAULT_SOURCE@` działa | mikrofon przez `pactl` |
| Terminal | GNOME Terminal 3.44 | makro terminala |
| Aplikacje | `discord`, `spotify` (snap), `keepass2`, `google-chrome` | makro Startup |
| Claude | plan Team, miejsce Max 5x, extra usage włączone | limity: okno 5h, tydzień, miesięczny extra usage |
| Jira | `https://wfirma.atlassian.net`, cloudId `96696ad9-9908-44b8-9aa6-01b3952ff26d`. Statusy: `Draft`, `To Dev`, `In Dev`, `To Test`, `To Review`, `In Test`, `Closed` | dokładne nazwy **ze spacjami**; zła nazwa (`ToDev`) po cichu zwraca pustą listę |
| Repo dev | `/var/www/wfirma.pl` → `bitbucket.org:wfirma/wfirma`, gałęzie `WF-NNNNN-slug`, autor `jakub.dudek@wfirma.pl` | makra gałęzi, standup |

Tabela wyżej opisuje maszynę pc30. Drugą maszyną docelową jest maszyna deweloperska `jdud-Latitude-5420` (sprawdzone 2026-10-01). Tam agenci piszą kod i uruchamiają testy. Różnice wobec pc30:

| Element | Stan |
|---|---|
| System | Ubuntu 24.04.4 LTS, GNOME Shell 46.0, sesja Wayland; logind `LockedHint` oraz `org.gnome.ScreenSaver` (`ActiveChanged`, `GetActive`) dostępne |
| systemd (user) | 255 |
| Python | systemowy 3.12.3 |
| Node | v22.23.2 przez nvm (`/home/jdud/.nvm/versions/node/v22.23.2/bin/node`), `ccusage` niezainstalowany |
| Claude Code | natywnie w `~/.local/bin/claude` |
| Aplikacje | `google-chrome`, `thunderbird`, `keepass2`; `discord` i `spotify` poza `PATH` |
| Repo dev | `/var/www/wfirma.pl` → `bitbucket.org:wfirma/wfirma` |
| Repo daemona | `~/Pulpit/deskstation-daemon`, użytkownik `jdud` |

Ścieżki zależne od maszyny (np. `claude.ccusage_command`, `dev_repo`) ustawia config każdej maszyny; przykład w §13 ma wartości pc30. Sonda z Załącznika A pochodzi z pc30 (GNOME 42). Na GNOME 46 są te same interfejsy, a działanie przy prawdziwym Super+L potwierdza lista kontrolna M1 wykonana na tej maszynie.

## 3. Decyzje

| # | Decyzja | Uzasadnienie |
|---|---|---|
| D1 | Daemon w Pythonie 3.12 + asyncio. Biblioteki: `aiohttp` (serwer HTTP/WS), `httpx` (klient REST), `pydantic` v2 (modele, JSON Schema), `dbus-fast` (DBus), `google-auth` + `google-auth-oauthlib` (OAuth), `structlog`, `PyYAML`. Narzędzia: `uv`, `pytest`, `pytest-asyncio`, `respx`, `mypy --strict`, `ruff`. | dojrzałe biblioteki dla każdej integracji, asynchroniczny DBus, schemat protokołu generowany z modeli, szybka iteracja |
| D2 | Rozszerzenie Chrome (MV3) jako czujnik kart i wykonawca akcji w przeglądarce | Wayland wyklucza X11. Rozszerzenie daje liczniki z tytułów wszystkich kart, przełączanie na istniejącą kartę, grupy kart i auto-dołączanie w Meet. |
| D3 | Wszystkie 4 skrzynki w Thunderbirdzie, czytane przez rozszerzenie (MailExtension) | Thunderbird sam obsługuje OAuth Gmaila i Outlooka oraz IMAP o2, więc jest jedna ścieżka kodu. Pliki Thunderbirda (Mork) są zbyt kruche do bezpośredniego czytania. |
| D4 | Google: konto firmowe dla Kalendarza i Chatu, konto prywatne dla Tasks | wybór użytkownika |
| D5 | Google Chat przez Chat API ze `spaceReadState` | prawdziwe „nieprzeczytane” zamiast „ostatnie” |
| D6 | Bitbucket przez REST per repo (lista w configu) | darmowe i stabilne. Rovo MCP odrzucone: wspólny limit wywołań organizacji i nieudokumentowany wpływ na kredyty Rovo. Publiczne REST nie ma zapytania o review dla całego workspace'u. |
| D7 | Jira przez REST v3 | stabilne, wersjonowane API |
| D8 | Limity Claude z endpointu, z którego korzysta `/usage` w Claude Code (token tylko do odczytu). Statystyki z `ccusage`. | dokładne procenty zamiast szacunku z liczby tokenów |
| D9 | Sesje Claude Code przez hooki wysyłające HTTP do daemona | zdarzenia natychmiastowe, bez parsowania logów |
| D10 | Prywatność egzekwowana w daemonie: poza stanem `active` klienci nie dostają treści, a akcje są odrzucane | panel na biurku nie może pokazać maili ani uruchomić akcji pod nieobecność użytkownika |
| D11 | Blokada: `LockedHint` z logind jako źródło główne, `org.gnome.ScreenSaver.ActiveChanged` jako zapasowe, odpytywanie obu co 2 s | potwierdzone sondą na tej maszynie (Załącznik A) |
| D12 | Aplikacje z makr uruchamiane przez `systemd-run --user --scope` | inaczej żyłyby w cgroupie usługi daemona i ginęły przy jego restarcie |
| D13 | Daemon wysyła zawsze pełny stan tematu, nigdy różnice | idempotentne, po ponownym połączeniu nic nie trzeba naprawiać |

## 4. Architektura

```
                     ┌──────────── deskstation (systemd --user, PartOf=graphical-session.target) ───────────┐
 Jira, Bitbucket,    │  sources/ (pollery)  ──┐                                                               │
 Google, Anthropic, ─┤                        ├──► StateStore ──► PrivacyGate ──► api/ (aiohttp)              │
 Open-Meteo          │  sources/ (zdarzenia) ─┘     (tematy,        (stan sesji)    ├ WS   /api/v1/ws     ◄── klienci (web, ESP)
 DBus: logind,      ─┤                              SQLite)                         ├ HTTP /api/v1/*      ◄── CLI, curl
 GNOME, MPRIS        │  hubs/BrowserHub ◄═ WS /ext/chrome ═════ rozszerzenie Chrome  ├ POST /hooks/claude  ◄── hooki Claude Code
 pactl, git         ─┤  hubs/MailHub    ◄═ WS /ext/thunderbird ═ rozszerzenie TB     │                                │
                     │  EventBus (zdarzenia chwilowe) ──► PrivacyGate ──► klienci    │                                │
                     │  ActionRegistry ◄── akcje klientów (odrzucane poza `active`)                                  │
                     │   └ actions/, macros/ (z configu), integrations/launcher (systemd-run)                        │
                     └──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### 4.1 Moduły i interfejsy

- **`core/`**
  - `TopicState`: model stanu tematu (§5.3).
  - `StateStore`: najnowszy pełny stan każdego tematu. `set(topic, data)`, `set_error(topic, error)`, `get_all()`, `subscribe()`. Zapisuje ostatni dobry stan w SQLite, żeby po restarcie dane były od razu dostępne jako `stale`.
  - `SeenStore`: trwały zbiór widzianych ID na temat. `diff(topic, ids) -> nowe_ids` (§5.5).
  - `EventBus`: zdarzenia chwilowe (§5.5).
  - `Supervisor`: uruchamia źródła, izoluje wyjątki, stosuje backoff, obsługuje żądania odświeżenia (§11).
  - `PrivacyGate`: `project_topic(state, session) -> TopicState`, `project_event(event, session) -> Event` (§6).
  - `ActionRegistry`: `register(name, params_model, handler)`. Walidacja parametrów, odrzucanie poza stanem `active`, mapowanie wyjątków na kody błędów (§9).
- **`sources/`**: jeden moduł na temat. Dwa kształty:
  - `PollingSource`: `async poll() -> Model` i `interval() -> float`. Harmonogramem zarządza `Supervisor`.
  - `EventSource`: `async run(ctx)` działa ciągle i publikuje przez `ctx.publish(model)` oraz `ctx.emit(event)`.
  Źródło nie zna API ani prywatności. Zna tylko swojego klienta z `integrations/` i swój model.
- **`integrations/`**: cienkie, bezstanowe klienty: Jira, Bitbucket, Google (auth, Calendar, Chat, Tasks), Anthropic usage, ccusage, Open-Meteo, logind, GNOME ScreenSaver, MPRIS, pactl, git, launcher (`systemd-run`).
- **`hubs/`**: `BrowserHub` i `MailHub`. Utrzymują połączenia z rozszerzeniami, trzymają ich ostatni stan i udostępniają RPC `request(cmd, params, timeout)`. `BrowserHub` ma awaryjne otwieranie przez `google-chrome URL`.
- **`actions/`**, **`macros/`**: handlery akcji i silnik makr (§9, §10).
- **`api/`**: serwer, uwierzytelnianie, protokół klientów, protokół rozszerzeń, endpoint hooków.
- **`cli.py`**: polecenia z §4.4.

### 4.2 Układ repozytorium

Katalog główny git to `deskstationv2/daemon`.

```
pyproject.toml, uv.lock, .python-version (3.12)
src/deskstation/{core,sources,integrations,hubs,actions,macros,api}/, cli.py, config.py, secrets.py
                          (szablon unitu systemd w service_unit.py)
extensions/chrome/        rozszerzenie MV3 (JS, bez kroku budowania)
extensions/thunderbird/   MailExtension (JS, bez kroku budowania)
protocol/schema.json      JSON Schema protokołu, generowany
docs/setup.md, docs/verification.md, docs/superpowers/{specs,plans}/
tests/
```

### 4.3 Pliki w systemie

| Ścieżka | Zawartość | Tryb |
|---|---|---|
| `~/.config/deskstation/config.yaml` | konfiguracja (§13) | 0644 |
| `~/.config/deskstation/secrets.yaml` | tokeny Atlassian | **0600**, inaczej daemon nie wystartuje |
| `~/.config/deskstation/api_token` | token API, generowany przy pierwszym starcie (32 bajty, urlsafe) | 0600 |
| `~/.config/deskstation/google/{client,token}-{work,private}.json` | klient i tokeny OAuth Google | 0600, inaczej błąd `auth` tematów tego konta (§11) |
| `~/.config/deskstation/claude-hook.sh` | skrypt hooka Claude Code | 0700 |
| `~/.local/state/deskstation/state.db` | SQLite: ostatni dobry stan, zbiory widzianych ID, sesje Claude | 0600 |
| logi | JSON na stdout, zbierane przez journald (`journalctl --user -u deskstation`) | |

### 4.4 CLI

| Polecenie | Działanie |
|---|---|
| `deskstation run` | uruchamia daemona na pierwszym planie (tak startuje go unit systemd) |
| `deskstation doctor [--discover-repos]` | sprawdza każdą integrację: config, uprawnienia plików, poświadczenia, łączność, nazwy statusów Jiry, połączenia rozszerzeń, wykrywanie blokady. Z `--discover-repos` wypisuje repo Bitbucketa, w których użytkownik był recenzentem w ostatnich 30 dniach, i porównuje je z configiem. |
| `deskstation watch [temat…]` | podgląd strumienia WS na żywo |
| `deskstation state [temat]` | jednorazowy zrzut stanu |
| `deskstation action <nazwa> '<json>'` | wywołanie akcji |
| `deskstation schema` | wypisuje JSON Schema protokołu |
| `deskstation auth google --account work\|private` | jednorazowa zgoda OAuth (przekierowanie loopback) |
| `deskstation claude-hooks install\|uninstall` | instaluje lub usuwa hooki w `~/.claude/settings.json` (§7.12) |
| `deskstation install-service` | instaluje i włącza unit `systemd --user` |

### 4.5 Usługa systemd

```ini
[Unit]
Description=Deskstation daemon
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart=%h/Desktop/deskstationv2/daemon/.venv/bin/deskstation run
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=2
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
```

Błąd configu albo pliku tokenu API (kod wyjścia 2) nie jest ponawiany: usługa zostaje `failed` do `systemctl --user restart deskstation` po poprawce. Inne błędy startu (kod 1, np. zajęty port) są ponawiane co 3 s.

`install-service` wpisuje w `ExecStart` bezwzględną ścieżkę do `.venv` projektu, z którego zostało wywołane (powyżej wartość dla obecnego położenia repo).

Wylogowanie zatrzymuje `graphical-session.target`, a z nim daemona. Dostaje on SIGTERM i wysyła `logging_out` (§6). `DISPLAY`, `WAYLAND_DISPLAY` i `DBUS_SESSION_BUS_ADDRESS` są w środowisku menedżera użytkownika (sprawdzone), więc makra mogą uruchamiać aplikacje graficzne.

## 5. Protokół klientów

### 5.1 Transport i uwierzytelnianie

- WebSocket pod adresem `ws://127.0.0.1:8765/api/v1/ws`. Adres nasłuchu to `api.listen`. Bindowanie na adres inny niż pętla zwrotna wymaga jawnego `api.allow_lan: true`.
- Token jest wymagany na **każdym** endpoincie (klienci, rozszerzenia, hooki, HTTP): nagłówek `Authorization: Bearer <token>` albo parametr `?token=<token>`, bo przeglądarka nie ustawi nagłówka przy WS. Brak lub zły token daje HTTP 401 przed uzgodnieniem połączenia.
- Serwer wysyła ramkę WS ping co 15 s. Klient, który nie odpowie pongiem w ciągu 7,5 s, jest rozłączany (semantyka `heartbeat` w aiohttp).
- HTTP pod `/api/v1/state` (GET) i `/api/v1/actions/{nazwa}` (POST) daje ten sam stan i te same akcje co WS, po tej samej bramce prywatności.

### 5.2 Wiadomości

Każda wiadomość to obiekt JSON `{"v": 1, "type": "<typ>", …}`.

| Kierunek | `type` | Pola | Kiedy |
|---|---|---|---|
| daemon → klient | `hello` | `protocol`, `daemon`, `topics[]` | zaraz po połączeniu |
| | `snapshot` | `topics: {nazwa: TopicState}` | po `hello`, po każdej zmianie stanu sesji, po `subscribe` |
| | `topic` | `name`, `state: TopicState` | po każdej zmianie tematu (pełny stan) |
| | `event` | `kind`, `at`, `data` | zdarzenia chwilowe (§5.5) |
| | `action_result` | `id`, `ok`, `result` albo `error {code, message}` | odpowiedź na `action` |
| | `error` | `code`, `message` | wiadomość nieczytelna lub nieznana |
| klient → daemon | `action` | `id`, `name`, `params` | wywołanie akcji |
| | `subscribe` | `topics[]` | opcjonalne zawężenie tematów (domyślnie wszystkie) |

Przykład:

```json
{"v":1,"type":"action","id":"c-17","name":"jira.open","params":{"key":"WF-40005"}}
{"v":1,"type":"action_result","id":"c-17","ok":true,"result":{}}
```

### 5.3 Stan tematu

```json
{"status": "ok", "updated_at": "2026-09-29T10:21:00+02:00", "error": null, "data": { }}
```

| `status` | Znaczenie |
|---|---|
| `ok` | świeże dane |
| `stale` | `data` to ostatni dobry stan, `error` mówi, co się stało |
| `error` | nigdy nie było danych (`data: null`), `error` wypełnione |
| `disabled` | wyłączone w configu |
| `redacted` | ukryte przez bramkę prywatności (§6) |

`error = {kind, message, since}`, gdzie `kind` to jedno z: `auth`, `network`, `rate_limit`, `config`, `unavailable` (np. rozszerzenie niepołączone), `internal`.

### 5.4 Tematy

Czasy w ISO 8601 ze strefą. ID są ciągami znaków. Listy są przycięte do `api.max_items` (domyślnie 20). Podglądy tekstu są obcięte do 140 znaków.

| Temat | `data` |
|---|---|
| `clock` | `{iso, date, time, weekday, epoch, tz}`; `weekday` po polsku z tabeli w kodzie, niezależnie od locale |
| `session` | `{state: active\|locked\|suspending\|logging_out\|unknown, since}` |
| `weather` | `{temp_c, apparent_c, weather_code, description, is_day, wind_kmh, today: {min_c, max_c, precip_prob_pct, sunrise, sunset}, hours: [{time, temp_c, weather_code, precip_prob_pct}] (następne 12 h)}` |
| `jira` | `{issues: [{key, summary, status, type, priority, project, url, updated_at}], counts: {<status>: n}}` |
| `bitbucket` | `{reviews: [{id: "<repo>#<nr>", repo, number, title, author, source_branch, destination_branch, url, created_at, updated_at, draft, my_state: none\|approved\|changes_requested, approvals, reviewers_count, comment_count}]}` |
| `mail` | `{unread_total, accounts: [{id, label, email, unread}], messages: [{id, account_id, from, subject, received_at, url}]}` |
| `chat` | `{unread_total, spaces: [{id, name, kind: dm\|group\|space, unread, last: {sender, text, at}, url}]}` |
| `calendar` | `{events: [{id, title, start, end, meet_url, organizer, my_response, ongoing}], next_id}`; `next_id` to pierwsze trwające albo przyszłe spotkanie (decyzja 2026-10-06) |
| `tasks` | `{tasks: [{id: "<lista>/<zadanie>", list_id, list_title, title, due, notes_preview}]}` |
| `messengers` | `{messenger: {unread, open}, whatsapp: {unread, open}}` |
| `discord` | `{running, unread, conversations: [{id, name, kind: dm\|group\|channel, unread, last: {sender, text, at}}]}`; `unread` to ostatni licznik z `LauncherEntry`, bez niego suma `unread` rozmów (§7.17) |
| `claude_usage` | `{session_5h: {used_pct, resets_at}, weekly: {used_pct, resets_at}, stats: {today: {tokens, cost_usd}, month: {tokens, cost_usd}}}`; każde pole może być `null`, jeśli endpoint go nie zwraca |
| `claude_sessions` | `{sessions: [{id, project, cwd, state: idle\|working\|waiting_input\|done, since}]}` |
| `media` | `{available, player, status: playing\|paused\|stopped, title, artist, album, art_url}` |
| `mic` | `{muted, source}` |
| `system` | `{cpu: {pct, history}, memory: {pct, used_bytes, total_bytes, swap_used_bytes, swap_total_bytes, history}, temperature: {celsius, history}, network: {down_bytes_per_s, up_bytes_per_s, down_history, up_history}, disk: {path, pct, used_bytes, total_bytes}, processes: {top_cpu: [{name, cpu_pct}], top_memory: [{name, memory_bytes}]}}`; historie od najstarszej, do 60 punktów co 2 s, `null` w historii to brak próbki; `temperature` i `disk` mogą być `null` (§7.16) |
| `macros` | `{macros: [{id, label, icon, color, running, last_run}], favorites: [id, …]}` |
| `health` | `{daemon: {version, started_at}, session_detection: {logind, gnome}, extensions: {chrome: {connected, version, since}, thunderbird: {…}}, sources: {<nazwa>: {status, last_ok_at, error}}}` |

Cel rozmiaru: pojedynczy temat w JSON ≤ 16 KB, ze względu na pamięć ESP.

### 5.5 Zdarzenia

| `kind` | `data` | Źródło |
|---|---|---|
| `new_item` | `{topic, id, title}` albo zbiorczo `{topic, count}` | pojawienie się nowego ID w `jira`, `bitbucket`, `mail`, `chat`; wzrost licznika w `messengers` (`id` = `messenger`/`whatsapp`); każde powiadomienie Discorda (`discord`, `id` rozmowy, `title` = nazwa rozmowy, bez `SeenStore`) |
| `claude.finished` | `{session_id, project}` | hook `Stop` |
| `claude.needs_input` | `{session_id, project}` | hook `Notification` (typy z §7.12) |
| `meeting.soon` | `{event_id, title, starts_in_s}` | lokalne timery (§7.8) |
| `meet.autojoin_failed` | `{event_id, reason}` | rozszerzenie Chrome; daemon, gdy wyniku nie ma w 60 s (`reason: no_result`, decyzja 2026-10-02) |
| `session.changed` | `{state}` | §7.1 |
| `macro.finished` | `{id, ok, result}` | silnik makr |

Reguły `new_item`:
- ID elementów:
  - `jira`: klucz ticketu;
  - `bitbucket`: `<repo>#<nr>`;
  - `mail`: ID wiadomości;
  - `chat`: ID nieprzeczytanych wiadomości (do 25 na przestrzeń).
- ID porównywane ze `SeenStore`, który jest zapisywany w SQLite.
- Gdy zbiór danego tematu jest pusty (pierwsze uruchomienie w ogóle), pierwszy odczyt tylko go wypełnia i nie generuje zdarzeń.
- Ponad 5 nowych elementów jednego tematu naraz (np. rano po włączeniu komputera) daje jedno zdarzenie zbiorcze `{topic, count}`.

### 5.6 Schemat

`deskstation schema` generuje JSON Schema wszystkich wiadomości i tematów z modeli pydantic do `protocol/schema.json`. Test pilnuje, żeby plik w repo był aktualny. Przyszłe klienty (web, ESP) biorą typy z tego pliku.

## 6. Bramka prywatności

- Treść trafia do klientów tylko w stanie sesji `active`.
- Stany `locked`, `suspending`, `logging_out` i `unknown` są traktowane jak blokada. `unknown` oznacza, że wykrywanie blokady jest niedostępne. Zasada: fail-closed.

| Temat | Poza `active` |
|---|---|
| `clock`, `session`, `weather`, `health` | bez zmian |
| `jira`, `bitbucket`, `mail`, `chat`, `discord`, `calendar`, `tasks`, `messengers`, `claude_sessions` | `status: redacted`, `data: {count: N}`; przy `privacy.show_counts: false` `data: null` |
| `claude_usage`, `media`, `mic`, `system`, `macros` | `status: redacted`, `data: null` |

`N` w `{count: N}`:
- `jira`: liczba ticketów;
- `bitbucket`: liczba PR-ów;
- `mail`, `chat`: `unread_total`;
- `discord`: `unread`;
- `calendar`: liczba spotkań w temacie (po przycięciu do `api.max_items`);
- `tasks`: liczba zadań w temacie (po przycięciu do `api.max_items`);
- `messengers`: suma nieprzeczytanych z obu komunikatorów;
- `claude_sessions`: liczba sesji.

Zasady:
- Zdarzenia tracą treść: `new_item` przychodzi jako `{topic, count}`, `claude.*` bez `session_id` i `project`, `meeting.soon` jako samo `{starts_in_s}`, `macro.finished` jako `{id, ok}`.
- Każda zmiana stanu sesji wysyła wszystkim klientom nowy `snapshot`, już po projekcji.
- Każda akcja poza `active` dostaje `error.code = "locked"`. Wyjątków nie ma.
- Przy wylogowaniu i wyłączeniu daemon wysyła `session: logging_out`, snapshot z ukrytą treścią, a potem zamyka WS z kodem **4001**.
- **Kontrakt dla klientów:** rozłączenie oznacza natychmiastowe wyczyszczenie treści z ekranu.
- Bramka jest jedynym wyjściem na zewnątrz. Warstwa API dostaje wyłącznie stan i zdarzenia po projekcji, nigdy bezpośrednio ze `StateStore`.
- Wejścia (rozszerzenia, hooki) przyjmują dane także przy blokadzie, bo to są dane do daemona, a nie od niego.

## 7. Źródła danych

### 7.1 `session` (blokada, uśpienie, wylogowanie)

Start:
1. Szyna systemowa: `org.freedesktop.login1.Manager.GetUser(getuid())`, potem właściwość `User.Display`, która daje `(id, ścieżka sesji)`. Gdy jest pusta: `ListSessions` i pierwsza sesja z tym UID, `Type ∈ {wayland, x11}`, `Class = user`, `Active = yes`. Gdy nie ma żadnej, logind jest niedostępnym źródłem (stan liczony z samego GNOME, a bez niego `unknown`) i co 5 s następuje ponowna próba.
2. Subskrypcje na szynie systemowej:
   - `PropertiesChanged` na ścieżce sesji (interfejs `org.freedesktop.login1.Session`, pole `LockedHint`);
   - `Manager.PrepareForSleep(b)`, `Manager.PrepareForShutdown(b)`, `Manager.SessionRemoved(so)`.
3. Szyna sesji: `org.gnome.ScreenSaver.ActiveChanged(b)` na `/org/gnome/ScreenSaver`.
4. Odpytywanie co 2 s: `LockedHint` (`Properties.Get`) oraz `org.gnome.ScreenSaver.GetActive()`.
5. Odczyt właściwości `Manager.PreparingForSleep` i `Manager.PreparingForShutdown`, na wypadek gdyby sygnał przepadł podczas restartu.

Każde wywołanie DBus ma limit 2 s. Błąd albo brak odpowiedzi w limicie to utrata źródła.

Reguły:
- **Blokada:** `locked = LockedHint OR ScreenSaverActive`.
- **Powrót do `active`:** tylko gdy dostępne źródła zgłaszają `false`. Niedostępne źródło jest pomijane, a gdy niedostępne są oba, stan to `unknown`.
- **Utrata źródła z blokadą:** źródło, które zgłosiło blokadę, a potem stało się niedostępne (błąd, limit czasu, zerwana szyna, restart źródła), dalej ją trzyma. Zdjąć ją może tylko jawne `false` od tego samego źródła. Jeśli źródło nie wróci, blokada zostaje do restartu daemona.
- **Uśpienie:** `PrepareForSleep(true)` daje `suspending`. `PrepareForSleep(false)` przelicza stan i odświeża wszystkie źródła.
- **Wylogowanie:** `PrepareForShutdown(true)`, SIGTERM albo `SessionRemoved` naszej sesji dają `logging_out`.
- **Odblokowanie:** przejście z `locked` albo `suspending` do `active` odświeża wszystkie źródła. Przejście z `unknown` (np. po starcie) tego nie robi.

Każda zmiana stanu emituje `session.changed`. `health.session_detection` pokazuje, które z dwóch źródeł działa.

### 7.2 `clock`

Timer na każdej pełnej minucie, dodatkowo przy starcie i po wybudzeniu. Strefa `Europe/Warsaw`.

### 7.3 `weather`

- Zapytanie: `GET https://api.open-meteo.com/v1/forecast` z parametrami:
  - `latitude`, `longitude` z configu;
  - `current=temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m`;
  - `hourly=temperature_2m,weather_code,precipitation_probability`;
  - `daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset`;
  - `timezone=Europe/Warsaw`, `forecast_days=2`.
- Co 15 min. Kody WMO tłumaczone na opisy po polsku z tabeli w kodzie. Bez klucza API.

### 7.4 `jira`

- Uwierzytelnianie: Basic `email:api_token` (`secrets.jira`).
- Adresy: `jira.site` służy do linków (`{site}/browse/{key}`). `jira.api_base` to adres API: domyślnie `site`, a dla tokenu z zakresami `https://api.atlassian.com/ex/jira/<cloudId>`.
- Co 60 s: `POST {api_base}/rest/api/3/search/jql`
  - body: `{"jql": "assignee = currentUser() AND status IN (<jira.statuses>) ORDER BY updated DESC", "fields": ["summary","status","issuetype","priority","project","updated"], "maxResults": 50}`;
  - kolejne strony przez `nextPageToken`.
- **Walidacja nazw statusów:** przy starcie i w `doctor` pobieramy `GET {api_base}/rest/api/3/status`. Każda nazwa z `jira.statuses` i `standup.{from,to}_status` musi istnieć dokładnie. W przeciwnym razie temat dostaje `error{kind: config}` z listą nieznanych nazw i najbliższymi istniejącymi. Powód: zła nazwa po cichu zwraca pustą listę (sprawdzone na `ToDev` zamiast `To Dev`).

### 7.5 `bitbucket`

- Uwierzytelnianie: Basic `email:api_token` (`secrets.bitbucket`, token API z zakresami Bitbucketa).
- Przy starcie: `GET https://api.bitbucket.org/2.0/user` daje `uuid` (w pamięci podręcznej).
- Co 120 s, dla każdego repo z `bitbucket.repos`:
  - `GET /2.0/repositories/{workspace}/{repo}/pullrequests?q=reviewers.uuid="{uuid}" AND state="OPEN"&fields=+values.participants,+values.reviewers&pagelen=50`;
  - kolejne strony przez `next`;
  - `fields=` (partial response) dołącza uczestników do listy, żeby nie robić osobnego zapytania na każdy PR.
- Repo z `bitbucket.repos`, które odpowiada 404 (literówka, brak dostępu), daje `error{kind: config}`: cały temat stoi do restartu (§11), a `doctor` wskazuje repo.
- `my_state` z `participants`, gdzie `user.uuid` jest nasze:
  - `approved: true` daje `approved`;
  - `state: "changes_requested"` daje `changes_requested`;
  - w pozostałych przypadkach `none`.
- `doctor --discover-repos`:
  - `GET /2.0/repositories/{workspace}?pagelen=100&fields=values.slug,next`;
  - dla każdego repo `pullrequests?q=reviewers.uuid="{uuid}" AND updated_on > <teraz−30 dni>&state=OPEN&state=MERGED&state=DECLINED&pagelen=1`, data w UTC bez cudzysłowów (np. `updated_on > 2026-09-01T12:00:00+00:00`);
  - wypisuje repo z trafieniem, których nie ma w configu.

### 7.6 `mail` (Thunderbird, przez `MailHub`)

Rozszerzenie (§8.2) wysyła `mail_state` z pełnym stanem:
- `accounts: [{id, name, email}]`;
- nieprzeczytane w folderze odebranych każdego konta (folder ze `specialUse` zawierającym `inbox`): `unread_counts`;
- lista nieprzeczytanych, od najnowszych, do 50 pozycji, każda jako `{tb_id, message_id, account_id, from, subject, date}`.

`message_id` to nagłówek `Message-ID` bez nawiasów `<>`.

Daemon:
- buduje temat, dopasowując konta po adresie do `mail.accounts` (etykieta i rodzaj webmaila) i generując `url`:
  - `webmail: gmail` daje `https://mail.google.com/mail/u/?authuser={email}#search/rfc822msgid%3A{urlencode(message_id)}`, czyli wynik wyszukiwania z dokładnie tym mailem (trwałego adresu samej wiadomości nie da się zbudować z danych Thunderbirda; decyzja 2026-10-02);
  - `webmail: {url: …}` daje stały adres skrzynki (Outlook, o2), bo te weby nie mają linków do pojedynczej wiadomości;
- gdy rozszerzenie jest niepołączone: `stale` z `error{kind: unavailable, message: "Thunderbird niepołączony"}`.

### 7.7 `chat` (Google Chat, konto firmowe)

- Zakresy tokenu `work`: `chat.spaces.readonly`, `chat.messages.readonly`, `chat.users.readstate.readonly`, `chat.memberships.readonly` (lista członków), `chat.users.spacesettings` (ustawienia powiadomień przestrzeni, decyzja 2026-10-07; po aktualizacji trzeba ponownie uruchomić `deskstation auth google --account work`, a do tego czasu temat ma błąd `auth` z poleceniem naprawy), `calendar.readonly`, `openid`, `email`. `sub` z tokenu ID to nasz identyfikator użytkownika Chat (`users/{sub}`).
- Co 60 s:
  1. `GET https://chat.googleapis.com/v1/spaces?pageSize=1000` z paginacją, pola `name`, `displayName`, `spaceType`, `lastActiveTime`.
  2. `spaceReadState` (`GET /v1/users/me/spaces/{id}/spaceReadState`) sprawdzamy tylko dla przestrzeni, które:
     - zmieniły `lastActiveTime` od poprzedniego odczytu,
     - albo mają teraz `unread > 0` (żeby wyzerować licznik po przeczytaniu),
     - albo, przy pierwszym odczycie, były aktywne w ciągu `chat.lookback_days` (domyślnie 7) dni.
  3. Gdy `lastActiveTime > lastReadTime` (albo brak `lastActiveTime`), przed pobraniem wiadomości: `GET /v1/users/me/spaces/{id}/spaceNotificationSetting`. `muteSetting: MUTED` oznacza przestrzeń bez nieprzeczytanych (bez wiadomości, wiersza, liczby i `new_item`), także przy wzmiance. HTTP 403/404, brak pola i inna wartość to przestrzeń niewyciszona. Wyciszona przestrzeń nie jest sprawdzana ponownie bez zmiany `lastActiveTime`, więc odciszenie widać przy następnej wiadomości w niej albo po restarcie usługi.
  4. Gdy przestrzeń nie jest wyciszona: `GET /v1/spaces/{id}/messages?filter=createTime > "{lastReadTime}"&orderBy=createTime desc&pageSize=25`, bez wiadomości od `users/{sub}`. Z tego liczymy `unread` i `last`.
- `spaces` to tylko rozmowy z `unread > 0`, od najnowszej wiadomości, przycięte do `api.max_items`. `unread_total` to suma ze wszystkich rozmów.
- Nazwy:
  - przestrzeń: `displayName`, dla DM nazwa drugiej osoby, a dla grupy bez `displayName` nazwy pozostałych członków;
  - nadawca: `sender.displayName`, a gdy puste, lista członków (`GET /v1/spaces/{id}/members`, pamięć podręczna na 24 h); gdy nadal pusto: „Nieznany”.
  - Pierwszy krok M3 nagrywa prawdziwe odpowiedzi jako fixture'y i potwierdza, które pola są wypełnione.
- URL-e z szablonów w configu: domyślnie `https://chat.google.com/app/chat/{id}` dla przestrzeni i grup, `https://chat.google.com/app/chat/{id}` dla DM.
- Wymaga konfiguracji Chat App w GCP (§14).

### 7.8 `calendar` (konto firmowe)

- Zapytanie: `GET https://www.googleapis.com/calendar/v3/calendars/primary/events?timeMin=<teraz−1h>&timeMax=<teraz+24h>&singleEvents=true&orderBy=startTime&maxResults=50`.
- Filtr:
  - wydarzenie ma link Meet (`hangoutLink` albo `conferenceData.entryPoints[]` z `entryPointType: "video"`);
  - ma `start.dateTime`, czyli nie jest całodniowe;
  - nasz uczestnik (`self: true`) nie ma `responseStatus: declined`;
  - `end > teraz`.
- Częstotliwość: co 60 s, gdy jakieś wydarzenie zaczyna się w ciągu 30 min albo trwa; w przeciwnym razie co 5 min.
- `meeting.soon`: lokalne timery na T−`calendar.remind_minutes` (domyślnie `[5, 1]`), jedno zdarzenie na parę (wydarzenie, próg), przeliczane po każdym odczycie.
  - Po starcie albo wybudzeniu, gdy chwila progu już minęła, a spotkanie się jeszcze nie zaczęło: jedno zdarzenie dla najbliższego minionego progu, z prawdziwym `starts_in_s`.
  - Wysłane pary są tylko w pamięci (restart daemona w oknie przypomnienia je powtórzy).
  - Spotkanie przeniesione na inną godzinę dostaje przypomnienia od nowa.

### 7.9 `tasks` (Google Tasks, konto służbowe)

- Zakres tokenu konta z `tasks.account` (domyślnie `work`, decyzja 2026-10-02): `https://www.googleapis.com/auth/tasks`.
- Co 5 min i od razu po akcji na zadaniu:
  - `GET https://tasks.googleapis.com/tasks/v1/users/@me/lists`;
  - listy z `tasks.lists` (tytuły list, domyślnie `all`); nieznany tytuł daje `error{kind: config}` (źródło stoi do restartu), a `doctor` wypisuje nieznane i dostępne listy;
  - dla każdej `GET /tasks/v1/lists/{list}/tasks?showCompleted=false&showHidden=false&maxResults=100`.
- Kolejność: po terminie rosnąco (zadania bez terminu na końcu), potem po `position`.

### 7.10 `messengers` (Chrome, przez `BrowserHub`)

- Rozszerzenie wysyła tylko karty pasujące do wzorców z `browser.watch` (§8.1). Reszta przeglądania nie wychodzi z przeglądarki.
- `unread` to maksimum z `browser.unread_regex` (domyślnie `\((\d+)\)`) po tytułach pasujących kart, 0 gdy brak dopasowania. `open` znaczy, że jest przynajmniej jedna taka karta.
- Wzrost licznika emituje `new_item` z `id` równym `messenger` albo `whatsapp`.
- Rozszerzenie niepołączone: `stale` z `error{kind: unavailable}`.

### 7.11 `claude_usage`

- **Token:** przy każdym odczycie czytamy na nowo `claude.credentials_file` (`~/.claude/.credentials.json`), pola `claudeAiOauth.accessToken` i `expiresAt` (ms), bo Claude Code rotuje tokeny. Daemon **nigdy** nie odświeża tokenu i nigdy nie zapisuje tego pliku.
- **Limity:** co 120 s `GET https://api.anthropic.com/api/oauth/usage` z nagłówkami `Authorization: Bearer <token>` i `anthropic-beta: oauth-2025-04-20`.
- Adapter jest tolerancyjny:
  - brakujące pola dają `null`;
  - nierozpoznany kształt daje `error{kind: internal}` i zostaje ostatni dobry stan;
  - pierwszy krok M6 nagrywa prawdziwą odpowiedź jako fixture i ustala mapowanie na `session_5h` (`five_hour`) i `weekly` (`seven_day`, „All models”); limity per model i extra usage pomijane (decyzja 2026-10-02).
- **Wygasły token** (`expiresAt < teraz`): `stale` z `error{kind: auth, message: "Token Claude Code wygasł, uruchom Claude Code"}`.
- **Statystyki:** co 10 min `claude.ccusage_command` + `claude daily --json --since <pierwszy dzień miesiąca> --timezone Europe/Warsaw` (dni w tej samej strefie, w której daemon liczy „dziś”). Z tego sumy na dziś i od początku miesiąca (`tokens`, `cost_usd`). Koszt to szacunek po cenach API, a nie rozliczenie planu.
- **Błąd ccusage** przy działających limitach: temat zostaje `ok`, `stats` pochodzą z ostatniego udanego odczytu (albo `null`), w logu `claude_stats_failed`, a `doctor` pokazuje ✘.

### 7.12 `claude_sessions` (hooki Claude Code)

- Endpoint `POST /hooks/claude` (wymaga tokenu). Ciało to JSON hooka ze stdin Claude Code. Daemon używa pól `hook_event_name`, `session_id` i `cwd` oraz dwóch pól ze stałą wartością, a nie treścią: `source` w `SessionStart` i typu powiadomienia (`notification_type`) w `Notification`. Pola `prompt` i `message` **odrzuca**: nie zapisuje ich ani nie przekazuje dalej.
- Automat stanów:

| Hook | Przejście |
|---|---|
| `SessionStart` | → `idle`; znana sesja z `source: "compact"` (auto-kompakcja) zostaje w swoim stanie |
| `UserPromptSubmit` | → `working` |
| `Notification` | → `waiting_input` + `claude.needs_input`, tylko dla typów `permission_prompt` i `elicitation_dialog` (pozostałe ignorowane) |
| `PostToolUse` | `waiting_input` → `working` (w innych stanach ignorowany) |
| `Stop` | → `done`; `claude.finished` tylko gdy poprzedni stan to `working` albo `waiting_input` |
| `SessionEnd` | sesja usuwana |

- `Notification` daje `waiting_input` tylko wtedy, gdy Claude czeka na decyzję użytkownika: prośba o zgodę na narzędzie (`permission_prompt`) albo pytanie lub okno dialogowe (`elicitation_dialog`). `idle_prompt` (ok. 60 s po odpowiedzi), `auth_success`, pozostałe typy oraz nieznany albo brakujący typ są ignorowane: stan bez zmian, bez zdarzenia.
- Hook dla nieznanej sesji (np. daemon nie działał przy `SessionStart`) tworzy ją w stanie docelowym: `PostToolUse` → `working`, `Notification` → `waiting_input` ze zdarzeniem (tylko dla typów, które dają `waiting_input`), `Stop` → `done` bez zdarzenia. `SessionEnd` nieznanej sesji nic nie robi.
- Przerwanie odpowiedzi (Esc) nie wywołuje `Stop`: sesja zostaje `working` do następnego zdarzenia.
- `project` to nazwa katalogu głównego repo git zawierającego `cwd` (w worktree git nazwa katalogu worktree, jak w `git rev-parse --show-toplevel`), a poza repo nazwa samego `cwd`.
- Sesje są zapisywane w SQLite. Sesja bez zdarzeń przez 12 h jest usuwana.
- `claude-hook.sh`: `curl -q --noproxy '*' -s -m 1 -X POST -H "Authorization: Bearer $(cat ~/.config/deskstation/api_token 2>/dev/null)" -H 'Content-Type: application/json' --data-binary @- http://127.0.0.1:8765/hooks/claude >/dev/null 2>&1; exit 0`. Ścieżka tokenu i adres pochodzą z bieżącej konfiguracji (powyżej wartości domyślne). `2>/dev/null` przy `cat`: brak pliku tokenu nie wypisuje błędu do Claude Code. `-q --noproxy '*'` trzyma ciało hooka (prompt, wyjście narzędzi) i token z dala od proxy i `~/.curlrc`. Hook nigdy nie blokuje Claude i nigdy nie zwraca błędu.
- `claude-hooks install`:
  - kopia `~/.claude/settings.json` do `settings.json.bak-<znacznik czasu>`;
  - dopisanie wpisów dla sześciu hooków z tabeli;
  - operacja idempotentna: wpis rozpoznawany po ścieżce skryptu.
  `uninstall` usuwa tylko nasze wpisy.

### 7.13 `media`

- MPRIS: nazwa `org.mpris.MediaPlayer2.<media.player>` (domyślnie `spotify`), ścieżka `/org/mpris/MediaPlayer2`, interfejs `org.mpris.MediaPlayer2.Player`.
- Odczytywane: `PlaybackStatus` oraz `Metadata` (`xesam:title`, `xesam:artist`, `xesam:album`, `mpris:artUrl`).
- Zdarzenia `PropertiesChanged` i `NameOwnerChanged`. Odtwarzacz niedostępny: `available: false` przy statusie `ok`.

### 7.14 `mic`

- `pactl subscribe` działa jako proces długotrwały. Po każdym zdarzeniu dotyczącym `source` albo `server` daemon czyta `pactl get-source-mute @DEFAULT_SOURCE@` i `pactl get-default-source`.
- Dodatkowa kontrola co 30 s. Po zakończeniu się procesu `subscribe` następuje restart z backoffem.

### 7.15 `health`

Agregat stanu źródeł, rozszerzeń i wykrywania blokady. Aktualizowany przy każdej zmianie, a do tego co 30 s. Wyjątek: temat ulotny (`system`, §7.16) przebudowuje `health` tylko przy zmianie pary (`status`, `error`), nie przy każdej zmianie danych; jego `last_ok_at` trafia do `health` przy najbliższej przebudowie.

### 7.16 `system` (statystyki komputera, od 2026-10-07)

- Odczyt co 2 s wprost z `/proc` i `/sys` (bez `psutil`), w wątku. Różnice (CPU, sieć, procesy) liczone względem poprzedniej udanej próbki. Historia ostatnich 60 punktów (2 minuty) tylko w pamięci; każdy udany odczyt dopisuje jeden punkt do każdej historii.
- Pierwszy odczyt nie ma różnic: CPU i sieć to `null` (także w historii), `top_cpu` jest pusta.
- Definicje:
  - CPU: udział czasu zajętego wszystkich rdzeni między próbkami. Z `/proc/stat` zajęty to `user + nice + system + irq + softirq + steal`, a całość to zajęty plus `idle + iowait` (`guest` jest już wliczony w `user`).
  - RAM: zajęte = `MemTotal − MemAvailable` (jak „used” w `free` z procps 4); swap = `SwapTotal − SwapFree`.
  - Sieć: suma interfejsów fizycznych (z wpisem `device` w `/sys/class/net/<if>/`), bez `lo`, mostków, `veth`, VPN i sieci minikube. Licznik mniejszy niż w poprzedniej próbce daje 0, interfejs obecny tylko w jednej próbce jest pomijany.
  - Dysk: system plików `/`, procent jak w `df` (zajęte wobec zajętego plus dostępnego dla użytkownika, zaokrąglone w górę).
  - Procesy: top 3 według CPU (udział w całej maszynie, 0–100%) i top 3 według RAM (pamięć prywatna, `resident − shared` ze `statm`), grupowane po nazwie (`comm`).
- Czujnik temperatury: tylko pakiet CPU, w kolejności `coretemp` „Package id 0”; `k10temp` „Tdie”, a bez niego „Tctl”; `zenpower` „Tdie”, a bez niego „Tctl”; strefa `x86_pkg_temp` z `/sys/class/thermal`. Wejść innych układów hwmon (m.in. `dell_smm`, którego odczyt idzie przez SMM i potrafi na chwilę zatrzymać system) daemon nie czyta nigdy. Bez czujnika `temperature: null`; czujnik jest szukany ponownie przy każdym odczycie bez czujnika i po nieudanym odczycie.
- Skala sieci na ekranie: stopnie 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000 MiB/s, najmniejszy nie mniejszy niż maksimum z historii i bieżących wartości.
- Temat ulotny: nie trafia do SQLite i nie wraca po restarcie (wykresy zaczynają od pustych); `health` nie przebudowuje się po samej zmianie jego danych (§7.15).
- Błąd tematu tylko przy braku odczytu `/proc/stat` albo `/proc/meminfo` (`unavailable`, komunikat `Brak odczytu /proc/stat` albo `Brak odczytu /proc/meminfo`); historia zostaje i biegnie dalej po powrocie. Błędy pozostałych części dają `null` albo pustą listę. Nazwy procesów nie trafiają do logów.
- Bez sekcji w `config.yaml`: temat jest zawsze włączony. `doctor` pokazuje czujnik, interfejsy i zajętość dysku.

### 7.17 `discord` (aplikacja Discord ze snapa, od 2026-10-07)

Spec etapu: `docs/superpowers/specs/2026-10-07-discord-design.md`, plan `docs/superpowers/plans/2026-10-07-discord.md` (ustalenia 1–9). Źródło czyta powiadomienia i licznik Discorda z szyny sesji, bez tokena i bez API Discorda.

- **Dwa połączenia z szyną sesji:**
  - monitor (`org.freedesktop.DBus.Monitoring.BecomeMonitor`) z regułami tylko na: wywołania `Notify` i `CloseNotification` (interfejs `org.freedesktop.Notifications`), odpowiedzi od `org.freedesktop.Notifications`, sygnał `com.canonical.Unity.LauncherEntry.Update` i `NameOwnerChanged` od samej szyny. Monitor niczego nie wysyła (szyna rozłącza monitor, który coś wyśle): handler przepuszcza tylko odpowiedzi adresowane do samego monitora, a każdą inną wiadomość bierze do kolejki;
  - zwykłe połączenie do zapytań (`ListNames`, `GetConnectionUnixProcessID`).
- **Rozpoznanie Discorda:** połączenie, którego proces ma `/proc/<pid>/comm` równe `Discord` (Discord ma kilka połączeń). `running` = co najmniej jedno takie połączenie na szynie. Połączenie, którego pid nie da się odczytać (zniknęło przed zapytaniem), nie jest Discordem. Wiadomości od innych nadawców (także kopie `Notify` od pośrednika powiadomień) są pomijane.
- **Kolejność startu** (bez zgubionych wiadomości): oba połączenia, handler monitora, `BecomeMonitor`, `ListNames` i rozpoznanie każdej nazwy unikalnej, pierwsza publikacja, potem kolejka po kolei. Nowe połączenie z `NameOwnerChanged` jest rozpoznane przed następną wiadomością, więc pierwsze powiadomienie świeżo uruchomionego Discorda nie ginie.
- **Automat:**
  - `Notify` od Discorda: `summary` rozkładany na nadawcę i rozmowę (`⁨nadawca⁩ (⁨rozmowa⁩)`; bez nawiasu rozmowa = nadawca i `kind: dm`, z nawiasem `group`, rozmowa od `#` daje `channel`); `id` rozmowy to pierwsze 16 znaków szesnastkowych SHA-256 pełnej nazwy; wiersz dostaje `unread + 1` i `last = {sender, text, at}` (czas odebrania, teksty obcięte przez `preview`); każde powiadomienie emituje `new_item`;
  - identyfikator powiadomienia z odpowiedzi serwera powiadomień (para: adresat odpowiedzi i `reply_serial`) i z niezerowego `replaces_id` wskazuje rozmowę z ostatniego `Notify`, który go dostał (limity: 64 oczekujące odpowiedzi, 256 identyfikatorów, najstarsze wypadają);
  - `CloseNotification(id)` od Discorda usuwa wiersz rozmowy tego identyfikatora; nieznany identyfikator jest pomijany;
  - `LauncherEntry.Update` od Discorda z `application://discord_discord`: zapamiętany `count` (`count-visible: false` = 0); 0 usuwa wszystkie wiersze;
  - zniknięcie ostatniego połączenia Discorda zeruje wiersze, licznik i identyfikatory (`running: false`).
- **Wiersze:** od ostatnio zaktualizowanej rozmowy, najwyżej `api.max_items` (nowa rozmowa ponad limit usuwa najdawniej zaktualizowaną).
- **Publikacja** tylko przy zmianie danych. Restart monitora (błąd, ponowne połączenie) zaczyna od pustego stanu.
- **Błędy** (komunikaty tylko ze stałych): brak szyny `DBus: brak szyny sesji`; odmowa monitora `DBus: odmowa monitora szyny (<nazwa błędu DBus>)`; zerwanie któregokolwiek połączenia `DBus: rozłączono szynę sesji`; wszystkie `unavailable`, ponawiane jak inne źródła zdarzeń (§11). Przed pierwszą publikacją temat ma status `error`, po niej `stale` z ostatnimi danymi. Wyjątek przy obsłudze pojedynczej wiadomości jest logowany samą nazwą klasy (`discord_message_failed`), źródło działa dalej.
- **Prywatność:** nazwy rozmów, nadawcy i teksty nie trafiają do logów ani komunikatów błędów; logi niosą tylko liczby i stałe (`discord_monitor_started` z liczbą połączeń, `discord_running`). Awatar (`image-data`) i inne hinty są pomijane.
- **Temat ulotny** (`volatile`, jak `system`): bez zapisu w SQLite i bez odtwarzania po restarcie.
- Bez sekcji `discord` temat jest `disabled`; akcja `discord.open` jest zarejestrowana zawsze (§9). `doctor` (pozycja „Discord”, tylko z sekcją): ✔ „Discord uruchomiony” albo „Discord nie działa”, ✘ przy odmowie monitora albo braku szyny sesji.
- **Znane ograniczenia:**
  - po restarcie daemona lista jest pusta do następnej wiadomości, a licznik do następnej zmiany w Discordzie (sygnał `LauncherEntry` przychodzi tylko przy zmianie);
  - Discord nie wysyła powiadomień przy aktywnym oknie i w trybie „Nie przeszkadzać”, więc takie wiadomości nie trafiają do tematu;
  - jeśli Discord używa jednego identyfikatora powiadomienia dla wszystkich rozmów, `CloseNotification` usuwa tylko wiersz rozmowy z ostatniego powiadomienia, a pozostałe znikają przy `count` 0.

## 8. Rozszerzenia

Wspólny protokół: `{"v": 1, "type": …}` przez WS z tokenem w `?token=`. Token wpisuje się na stronie opcji rozszerzenia. Rozszerzenie wysyła `ping` co 20 s. Po zerwaniu łączy się ponownie z backoffem 1→30 s.

| Kierunek | `type` | Pola |
|---|---|---|
| rozszerzenie → daemon | `hello` | `ext: chrome\|thunderbird`, `version` |
| | `tabs` (Chrome) | `tabs: [{id, window_id, url, title, active, group_id}]` (pełna lista obserwowanych kart) |
| | `mail_state` (TB) | §7.6 |
| | `cmd_result` | `id`, `ok`, `result` albo `error` |
| | `event` | `kind`, `data` |
| daemon → rozszerzenie | `config` | Chrome: `watch`, `meet`; TB: brak pól |
| | `cmd` | `id`, `name`, `params` |

### 8.1 Chrome (`extensions/chrome/`)

- MV3, service worker. Uprawnienia `tabs`, `tabGroups`, `storage` oraz `host_permissions` na `http://127.0.0.1/*` i `http://localhost/*` (Local Network Access obejmuje WebSocket od Chrome 147). Stały `key` w manifeście, więc ID rozszerzenia nie zależy od katalogu (decyzje 2026-10-02). Content script tylko na `https://meet.google.com/*`.
- Aktywność WS co 20 s utrzymuje service worker przy życiu (Chrome ≥ 116). Połączenie nawiązywane przy `runtime.onStartup` i `runtime.onInstalled`.
- Po `config` rozszerzenie wysyła `tabs`. Wysyła je ponownie po `tabs.onCreated`, `onUpdated` (zmiana `title`, `url` albo `status`), `onRemoved` i `onReplaced`, z opóźnieniem zbiorczym 300 ms.
- Komendy:
  - `open_or_focus {url, match}`: szuka karty pasującej do `match` (domyślnie początek adresu: pochodzenie + ścieżka). Karta pasuje, gdy jej adres jest równy `match` albo zaczyna się od niego, a następny znak to `/`, `?`, `#` lub `&` (albo `match` kończy się na `/`), więc `…/browse/WF-1` nie trafia w `…/browse/WF-12` (decyzja 2026-10-02). Jeśli jest, `tabs.update({active: true})` i `windows.update({focused: true})`. Jeśli nie, `tabs.create({url})` w ostatnio aktywnym oknie albo w nowym, gdy żadnego nie ma.
  - `tab_group {title, color, urls}`: `tabGroups.query({title})`. Brakujące karty są dokładane, grupowane (`tabs.group`) i opisywane (`tabGroups.update`). Na końcu aktywna jest pierwsza karta grupy. Komenda jest idempotentna.
  - `meet_join {url}`: `open_or_focus` na `url` z dopiskiem `#deskstation-autojoin`. Content script wykrywa znacznik i czeka do 20 s na ekran przed dołączeniem. Ustawia mikrofon i kamerę według `browser.meet` (klika przełącznik, gdy stan się różni). Klika przycisk dołączenia rozpoznany po tekście: „Dołącz teraz”, „Join now”, „Poproś o dołączenie”, „Ask to join”. Wynik trafia do daemona jako `event` `meet_joined` albo `meet_autojoin_failed {reason}`. Porażkę daemon publikuje klientom jako zdarzenie `meet.autojoin_failed` (§5.5).
- Czysta logika (dopasowywanie URL-i, rozpoznawanie przycisków) siedzi w osobnych modułach ES, testowanych przez `node --test`. Logika content scriptu Meet jest skryptem klasycznym ładowanym z manifestu (content scripty nie obsługują `import`), testowanym przez `node:vm` (decyzja 2026-10-02).

### 8.2 Thunderbird (`extensions/thunderbird/`)

- MailExtension, manifest v2 z trwałym skryptem tła. Uprawnienia `accountsRead`, `messagesRead`, `storage`.
- `mail_state` (pełny stan) jest wysyłany:
  - po połączeniu;
  - po `messages.onNewMailReceived`, `messages.onUpdated` (flaga przeczytania) i `folders.onFolderInfoChanged`, z opóźnieniem zbiorczym 500 ms;
  - co 5 min jako pełna resynchronizacja.
- Instalowane z pliku XPI spakowanego z katalogu, więc zostaje po restarcie Thunderbirda.
- Brak komend w zakresie.

## 9. Akcje

**Zasada:** klient przysyła wyłącznie nazwę akcji i ID elementu. URL-e i komendy daemon wyszukuje we własnym stanie i configu.

| Akcja | Parametry | Działanie | Wynik |
|---|---|---|---|
| `jira.open` | `key` | `open_or_focus({site}/browse/{key})` | `{}` |
| `bitbucket.open` | `id` | URL PR-a z tematu | `{}` |
| `mail.open` | `id` | `url` wiadomości z tematu | `{}` |
| `chat.open` | `id` | `url` przestrzeni z tematu | `{}` |
| `discord.open` | — | `discord.command` przez `Launcher` (`bash -lc`), bez sekcji `unavailable` | `{}` |
| `messengers.open` | `app: messenger\|whatsapp` | `open_or_focus` z dopasowaniem po adresie (`https://www.facebook.com/messages/`, `https://web.whatsapp.com/`) | `{}` |
| `meet.join` | `event_id` | `meet_join` z `meet_url` i dopiskiem `authuser=<email konta work>` | `{autojoin: bool}` |
| `tasks.complete` | `id` | `PATCH /tasks/v1/lists/{list}/tasks/{task}` z `{"status": "completed"}`. Temat aktualizowany od razu; przy błędzie zmiana jest wycofywana. | `{}` |
| `tasks.uncomplete` | `id` | `PATCH` z `{"status": "needsAction", "completed": null}`. Zadanie nie musi być w temacie (odhaczone z niego znika), ale jego lista musi być znana ze stanu, a `id` mieć postać `<lista>/<zadanie>`. 404 z Google daje `not_found`. | `{}` |
| `jira.transitions` | `key` (albo `"@branch"`) | `GET /rest/api/3/issue/{key}/transitions`, opcjonalnie filtrowane przez `jira.transitions_allowed` (porównanie z nazwą przejścia, `name`) | `{key, transitions: [{id, name, to_status}]}` |
| `jira.transition` | `key` (albo `"@branch"`), `transition_id` | `POST /rest/api/3/issue/{key}/transitions` z `{"transition": {"id": …}}`, potem odświeżenie `jira`. Przejście spoza listy z `jira.transitions` (po filtrze) daje `not_found`. | `{key, status}` |
| `media.play_pause`, `media.next`, `media.previous` | — | metody MPRIS `PlayPause`, `Next`, `Previous` | `{}` |
| `mic.toggle_mute` | — | `pactl set-source-mute @DEFAULT_SOURCE@ toggle` | `{muted}` |
| `mic.set_mute` | `muted` | `pactl set-source-mute @DEFAULT_SOURCE@ 1\|0` | `{muted}` |
| `source.refresh` | `topic` | wybudza źródło, maksymalnie raz na 5 s | `{}` |
| `macro.run` | `id` | §10 | wynik makra |

`"@branch"` oznacza ticket z bieżącej gałęzi `dev_repo` (§10.3).

Po `jira.transition` temat `jira` może pokazać nowy status dopiero przy następnym odczycie (do 60 s), bo wyszukiwanie Jiry jest ostatecznie spójne.

Brak rozszerzenia Chrome:
- `open_or_focus` otwiera stronę przez `browser.chrome_command` + URL, uruchamiane jak `launch`;
- `meet.join` robi to samo i zwraca `{autojoin: false}`;
- `tab_group` uruchamia Chrome i czeka do 20 s na rozszerzenie, a potem zwraca `unavailable`.

Przy połączonym rozszerzeniu błąd albo brak odpowiedzi na `open_or_focus` to błąd akcji (`failed`, `timeout`, `unavailable`), bez awaryjnego otwarcia przez `browser.chrome_command`, które mogłoby dać drugą kartę. `meet.join` przy otwartej już karcie tego spotkania tylko ją przełącza i zwraca `{autojoin: false}` (decyzje 2026-10-02).

Kody błędów: `locked`, `unknown_action`, `invalid_params`, `not_found` (brak ID w stanie), `unavailable`, `failed` (błąd zewnętrznego wywołania), `busy` (makro już działa), `timeout`, `no_ticket_in_branch`.

**Znane ograniczenie:** pod Waylandem GNOME może zamiast wyciągnąć okno Chrome na wierzch pokazać powiadomienie „Chrome jest gotowy” (ochrona przed przejmowaniem fokusu). Karta zostaje przełączona, okno może nie wyskoczyć.

## 10. Makra

### 10.1 Silnik

- Makra pochodzą wyłącznie z configu, wczytywanego przy starcie. Klient wywołuje je tylko po `id`.
- Komendy to listy argv, bez powłoki.
- Kroki wykonują się po kolei. Każdy ma timeout (domyślnie 30 s; `launch` kończy się zaraz po uruchomieniu procesu). Pierwszy błąd przerywa makro, chyba że krok ma `continue_on_error: true`.
- Przed każdym krokiem daemon sprawdza stan sesji. Poza `active` krok kończy się błędem `locked` i makro staje, także przy `continue_on_error` (decyzja 2026-10-05).
- Jedna instancja danego makra naraz: kolejne wywołanie dostaje błąd `busy`.
- Wynik: `{ok, steps: [{index, ok, skipped, error}]}`, zwracany w `action_result` i w zdarzeniu `macro.finished`.

| Krok | Parametry | Działanie |
|---|---|---|
| `launch` | `argv`, `skip_if_running` (nazwa procesu dla `pgrep -x`), `env` | `systemd-run --user --scope --collect --unit=deskstation-app-<nazwa>-<losowe> -- bash -lc 'exec "$@"' bash <argv>`: argv bez parsowania przez powłokę, a PATH i środowisko jak w terminalu, np. `/snap/bin` dla Spotify ze snapa (decyzja 2026-10-05) |
| `browser.tab_group` | `title`, `color`, `urls` | komenda `tab_group` (§8.1); gdy Chrome nie działa: najpierw `launch` `browser.chrome_command` i czekanie na rozszerzenie |
| `terminal` | `tabs: [{cwd, command}]` | okno GNOME Terminal z kartami; `command` uruchamiane w `bash -ic`, ze skryptem `<command>`, nowa linia, `exec bash` (nowa linia, a nie `; `, żeby `exec bash` działało też po `&`, `;` i komentarzu), żeby nvm załadował `claude`, a powłoka została po jego zamknięciu. Każda karta ma w środowisku znacznik `DESKSTATION_TAB=<makro>/<krok>/<karta>`. Przy powtórzeniu daemon szuka znaczników w `/proc` i otwiera w nowym oknie tylko brakujące karty, a gdy są wszystkie, krok jest pomijany. Liczy się tylko znacznik powłoki karty (proces, którego rodzicem jest `gnome-terminal-server`), więc program, który przeżył zamkniętą kartę, nie blokuje jej przywrócenia. Po uruchomieniu krok czeka do 5 s (nie dłużej niż połowa limitu kroku), aż znaczniki nowych kart pojawią się w `/proc`; po tym czasie tylko ostrzeżenie w logu (decyzje 2026-10-05). Dokładne wywołanie `gnome-terminal` dla wielu kart potwierdzane na maszynie docelowej w M7. |
| `action` | `name`, `params` | dowolna akcja z §9 |
| `wait` | `seconds` | pauza |

### 10.2 Startup

```yaml
- id: startup
  label: Start dnia
  steps:
    - browser.tab_group:
        title: komunikacja
        color: blue
        urls:
          - https://mail.google.com/mail/u/?authuser=jakub.dudek@wfirma.pl
          - https://chat.google.com/
          - https://www.facebook.com/messages/
          - https://web.whatsapp.com/
    - launch: {argv: [discord], skip_if_running: Discord}
    - launch: {argv: [spotify, --audio-api=pulseaudio], skip_if_running: spotify}
    - launch: {argv: [keepass2], skip_if_running: cli}   # KeePass2 pod Mono to proces cli (decyzja 2026-10-05)
    - terminal:
        tabs:
          - {cwd: /var/www/wfirma.pl}
          - {cwd: /var/www/wfirma.pl, command: claude}
```

Nazwy procesów w `skip_if_running` są weryfikowane przez `doctor` względem działających aplikacji.

### 10.3 Makra wbudowane

Są zarejestrowane pod stałymi `id` i parametryzowane configiem.

**`standup`:**
1. `since` to 00:00 czasu lokalnego poprzedniego dnia roboczego (`standup.workdays`, domyślnie pn–pt). W poniedziałek to piątek, we wtorek–piątek wczoraj, w sobotę i niedzielę piątek.
2. **Zrobione:** `status CHANGED FROM "<standup.from_status>" TO "<standup.to_status>" AFTER "<since: yyyy/MM/dd HH:mm>" AND (assignee = currentUser() OR assignee WAS currentUser()) ORDER BY updated DESC`. Domyślnie `In Dev` → `To Test`. Takie bezpośrednie przejście występuje w workflow WF, co sprawdzono na ticketach z ostatnich 30 dni.
3. **W toku:** `assignee = currentUser() AND status = "<standup.from_status>"`.
4. **Pushe:** dla każdego repo z `standup.repos`:
   - `git fetch --prune --quiet` (timeout 20 s; przy błędzie ostrzeżenie w wyniku i dalsza praca na lokalnych refach);
   - `git log --source --exclude=<każdy wzorzec z standup.exclude_branches> --remotes --no-merges --author=<standup.author_email> --since=<since> --format=%H%x1f%S%x1f%s%x1f%aI` (`%S` to gałąź z `--source`; bez niego przy własnym formacie `--source` nic nie wypisuje);
   - pogrupowane po gałęzi z `--source`, bez prefiksu `origin/`; klucz ticketu wyciągany z nazwy gałęzi.
5. **Błąd Jiry** nie przerywa standupu: sekcje „Zrobione” i „W toku” są puste, a komunikat błędu trafia do `warnings` (decyzja 2026-10-05). Niepuste `warnings` (także z `git fetch`) dają na końcu `text` sekcję „Uwagi:” z punktem na ostrzeżenie.
6. **Wynik:** `{since, done: [{key, summary, url}], in_progress: [{key, summary, url}], pushes: [{repo, branch, ticket, commits: [{sha, subject, at}]}], warnings: [], text}`. `text` to gotowy tekst po polsku:

```
Standup (od pt 26.09)
Zrobione (In Dev → To Test):
• WF-40092 Smart Lista zmiana reguły „Zweryfikuj ważność badań lekarskich” + dodanie daty
W toku (In Dev):
• WF-40106 Błędny zapis w „Informacji o warunkach zatrudnienia”…
Pushe:
• WF-40076-zbiorcze-mniejsze-poprawki-do-s: 3 commity (ostatni: „WF-40076: Scalenie WF-40092…”)
Blokery: —
```

`branch.open_ticket` i `branch.open_pr` są też akcjami o tych nazwach (od M2, bez parametrów, wywoływane jak każda akcja z §9). Makra wbudowane o tych `id` mają po jednym kroku `action`, który woła tę akcję.

**`branch.open_ticket`:** `git -C <dev_repo> branch --show-current`, potem `branch.ticket_regex` (domyślnie `^([A-Z][A-Z0-9]+-\d+)`), potem `jira.open`. Brak klucza daje `no_ticket_in_branch`. Wynik `{key}`.

**`branch.open_pr`:**
- `workspace` i `repo` z `git remote get-url origin` (wzorzec `bitbucket.org[:/]<ws>/<repo>(.git)?`);
- zapytanie `GET /2.0/repositories/{ws}/{repo}/pullrequests?q=source.branch.name="<gałąź>" AND state="OPEN"`;
- jest PR: otwarcie PR-a;
- nie ma: `https://bitbucket.org/{ws}/{repo}/pull-requests/new?source=<gałąź>`;
- wynik `{id}`: `<repo>#<nr>` otwartego PR-a albo `null` przy stronie nowego PR-a.

## 11. Obsługa błędów

- **Izolacja:** każde źródło działa we własnym zadaniu pod `Supervisor`. Wyjątek zatrzymuje wyłącznie to źródło.
- **Backoff (pollery):** następny odczyt po `min(interval × 2^błędy, 600 s)` z losowym rozrzutem ±10%. Po pierwszym sukcesie wraca do normy.
  - `auth` (401/403, `invalid_grant`): stałe 900 s i komunikat, jak to naprawić;
  - `rate_limit` (429): `Retry-After`, a bez niego 300 s;
  - `config`: źródło zatrzymane z komunikatem do czasu restartu;
  - nieoczekiwany wyjątek: `internal`, pełny traceback w logu.
- **Źródła zdarzeniowe:** restart po awarii z backoffem 1→60 s.
- **Odświeżenie na żądanie** (akcja, odblokowanie, wybudzenie): budzi pętlę natychmiast, nie częściej niż raz na 5 s na źródło.
- **Timeouty:** HTTP 5 s na połączenie i 10 s łącznie, jeden `httpx.AsyncClient` na integrację. Podprocesy mają własne timeouty, `git fetch` 20 s.
- **Tokeny Google:** odświeżane przez `google-auth` w `asyncio.to_thread`. `invalid_grant` daje `auth` z komunikatem `deskstation auth google --account <konto>`.
  - Brak pliku tokenu, zły tryb, uszkodzony plik albo token innego konta też dają błąd `auth` tematów tego konta z tą podpowiedzią. Daemon działa dalej.
  - Nowy token z `auth google` jest brany przy następnym odczycie, bez restartu daemona.
- **Start:**
  1. config (błąd oznacza wyjście z kodem 2 i czytelnym komunikatem), sprawdzenie trybu plików z sekretami;
  2. SQLite; uszkodzony `state.db` jest odkładany jako `state.db.corrupt-<czas>` (bez sprzątania starszych kopii) i zakładany od nowa, w logu `state_db_corrupt`;
  3. przywrócenie ostatniego dobrego stanu jako `stale` (przed API, żeby pierwszy klient od razu dostał dane);
  4. API;
  5. `session`;
  6. pozostałe źródła.
- **Zatrzymanie** (SIGTERM/SIGINT):
  1. `session: logging_out`, snapshot z ukrytą treścią, zamknięcie WS kodem 4001;
  2. anulowanie źródeł i zamknięcie klientów;
  3. zamknięcie SQLite.
  Całość w maksymalnie 5 s.
- **Logi:** `structlog` wypisuje JSON na stdout. Procesor maskuje tokeny, nagłówki `Authorization` i wartości z `secrets.yaml`. Poziom ustawiany w configu.

## 12. Bezpieczeństwo

- Nasłuch na localhost i token na każdym endpoincie. Dowolna strona WWW otwarta w przeglądarce nie połączy się z `ws://127.0.0.1:8765`.
- Sekrety w plikach 0600. Nigdy nie trafiają do logów ani do klientów.
- Bramka prywatności to jedyne wyjście danych (§6). Akcje poza `active` są odrzucane.
- Hooki Claude nie przekazują treści promptów ani powiadomień.
- Rozszerzenie Chrome raportuje wyłącznie karty z `browser.watch`.
- Makra tylko z configu, komendy jako argv bez powłoki. Klient nie może przekazać URL-a ani komendy.

## 13. Konfiguracja

`~/.config/deskstation/config.yaml`. Przykład w repo jako `config.example.yaml`. Wartości w `<…>` uzupełnia się w setupie.

```yaml
api:
  listen: 127.0.0.1:8765
  allow_lan: false
  max_items: 20

privacy:
  show_counts: true

logging:
  level: INFO

weather:
  latitude: <szerokość>
  longitude: <długość>
  interval_s: 900

jira:
  site: https://wfirma.atlassian.net
  api_base: https://wfirma.atlassian.net   # dla tokenu z zakresami: https://api.atlassian.com/ex/jira/96696ad9-9908-44b8-9aa6-01b3952ff26d
  statuses: ["Draft", "To Dev", "In Dev"]
  interval_s: 60
  transitions_allowed: []                  # pusta lista = wszystkie dostępne przejścia

bitbucket:
  workspace: wfirma
  repos: [wfirma, wikrost]
  interval_s: 120

google:
  accounts:
    work: {email: jakub.dudek@wfirma.pl}

calendar:
  account: work
  remind_minutes: [5, 1]

chat:
  account: work
  interval_s: 60
  lookback_days: 7
  url_space: "https://chat.google.com/app/chat/{id}"
  url_dm: "https://chat.google.com/app/chat/{id}"

tasks:
  account: work
  lists: all
  interval_s: 300

# Discord (snap): powiadomienia i licznik z szyny sesji, instrukcja w docs/setup.md.
discord:
  command: [discord]                       # argv akcji discord.open, przez bash -lc jak kroki launch makr

mail:
  accounts:
    - {email: jakub.dudek@wfirma.pl, label: wFirma, webmail: gmail}
    - {email: <prywatny Gmail>, label: Prywatny, webmail: gmail}
    - {email: <adres o2>, label: o2, webmail: {url: "https://poczta.o2.pl/"}}
    - {email: <adres Outlook>, label: Outlook, webmail: {url: "https://outlook.live.com/mail/0/"}}

browser:
  chrome_command: [google-chrome]
  watch:
    messenger: ["https://www.facebook.com/messages/*"]
    whatsapp: ["https://web.whatsapp.com/*"]
  unread_regex: '\((\d+)\)'
  meet: {microphone: false, camera: false}

claude:
  credentials_file: ~/.claude/.credentials.json
  usage_interval_s: 120
  ccusage_command:
    - /home/pc30/.nvm/versions/node/v20.20.2/bin/node
    - /home/pc30/.nvm/versions/node/v20.20.2/bin/ccusage
  stats_interval_s: 600

media:
  player: spotify

dev_repo: /var/www/wfirma.pl

branch:
  ticket_regex: '^([A-Z][A-Z0-9]+-\d+)'

standup:
  repos: [/var/www/wfirma.pl]
  author_email: jakub.dudek@wfirma.pl
  from_status: In Dev
  to_status: To Test
  exclude_branches: ["origin/HEAD", "origin/master", "origin/main", "origin/develop", "origin/stable*", "origin/release*"]
  workdays: [mon, tue, wed, thu, fri]

macros:
  - id: startup
    # … jak w §10.2
```

`~/.config/deskstation/secrets.yaml` (0600):

```yaml
jira:
  email: jakub.dudek@wfirma.pl
  api_token: <token Jira>
bitbucket:
  email: jakub.dudek@wfirma.pl
  api_token: <token Bitbucket z zakresami>
```

`doctor` sprawdza, czy wzorce `standup.exclude_branches` pasują do istniejących gałęzi głównych w `standup.repos`, i wypisuje zdalne gałęzie wyglądające na główne (bez klucza ticketu w nazwie), których lista nie obejmuje.

## 14. Kroki ręczne (opisane w `docs/setup.md`)

1. **Atlassian:**
   - token API dla Jiry (z zakresami `read:jira-work`, `write:jira-work`, `read:jira-user` albo klasyczny) do `secrets.jira`;
   - token API z zakresami Bitbucketa (`read:repository:bitbucket`, `read:pullrequest:bitbucket`, `read:user:bitbucket`) do `secrets.bitbucket`;
   - przy tokenie Jiry z zakresami ustaw `jira.api_base` na bramkę `api.atlassian.com`.
2. **Google Cloud:**
   - włącz Calendar API, Google Chat API i Tasks API;
   - skonfiguruj ekran zgody OAuth i klienta typu „Desktop”;
   - jeden projekt w organizacji wfirma z ekranem zgody typu Internal (bez publikacji, token nie wygasa po 7 dniach); wszystkie tematy Google na koncie służbowym (decyzja 2026-10-02). Konto `private` zostaje w kodzie jako opcja i wymagałoby projektu External opublikowanego jako aplikacja niezweryfikowana.
3. **Chat App:** w GCP, Google Chat API → Configuration: nazwa, awatar, opis, funkcje interaktywne wyłączone. Bez tego wywołania Chat API z uwierzytelnieniem użytkownika nie działają.
4. `deskstation auth google --account work`.
5. **Thunderbird:**
   - dodaj 4 konta;
   - dla kont Gmail sprawdzanie nowych wiadomości co 1 min oraz `use_condstore` i `force_select_imap` ustawione na `true` (Gmail nie wysyła zmian flag przez IDLE; decyzja 2026-10-02);
   - zainstaluj XPI z `extensions/thunderbird` i wpisz token w opcjach;
   - dodaj wpis autostartu GNOME (`~/.config/autostart/thunderbird.desktop`).
6. **Chrome:** `chrome://extensions` → tryb dewelopera → „Załaduj rozpakowane” z `extensions/chrome`, potem token w opcjach.
7. `deskstation claude-hooks install`.
8. Uzupełnij `config.yaml` (współrzędne, adresy skrzynek), potem `deskstation install-service`.
9. `deskstation doctor`: wszystko zielone.

## 15. Testy i weryfikacja

**Automatyczne** (`uv run pytest`, `mypy --strict`, `ruff`, pre-commit):

- **Parsery i klienci** na nagranych fixture'ach (`respx`): Jira, Bitbucket, Calendar, Chat, Tasks, Anthropic usage, Open-Meteo, ccusage. Do tego buildery JQL i URL-i (Gmail `rfc822msgid`, Chat, Bitbucket „nowy PR”).
- **Logika:**
  - regex licznika z tytułów kart i regex klucza z gałęzi;
  - daty standupu (poniedziałek → piątek, weekend);
  - walidacja nazw statusów Jiry;
  - `my_state` Bitbucketa;
  - automat stanów sesji Claude;
  - reguły `new_item`: zasiewanie przy pierwszym uruchomieniu, zdarzenie zbiorcze;
  - timery `meeting.soon`.
- **Rdzeń:**
  - backoff i klasy błędów na fałszywym zegarze;
  - izolacja awarii źródeł;
  - trwałość ostatniego dobrego stanu;
  - projekcja prywatności: test, że w każdym temacie w stanie `redacted` nie ma żadnego pola z treścią, oraz że zdarzenia są odzierane z treści;
  - odrzucanie akcji poza `active`;
  - traktowanie `unknown` jak blokady.
- **Blokada na prywatnej szynie DBus:** `dbus-daemon` uruchamiany w teście z atrapami usług `org.freedesktop.login1` i `org.gnome.ScreenSaver`. Test odtwarza sekwencję z Załącznika A: `LockedHint → true`, po 0,8 s `ActiveChanged(true)`, potem `Unlock`, `ActiveChanged(false)`, `LockedHint → false`. Sprawdza stan `locked` po pierwszym sygnale, powrót do `active` dopiero po obu i działanie przy braku jednego ze źródeł.
- **API** (klient testowy aiohttp):
  - odrzucenie bez tokenu;
  - `hello` + `snapshot`, `topic` po zmianie;
  - akcja w obie strony;
  - blokada: snapshot z ukrytą treścią i odrzucane akcje;
  - kod 4001 przy zatrzymaniu;
  - endpoint hooków i protokół rozszerzeń.
- **Schemat:** `protocol/schema.json` jest aktualny.
- **Rozszerzenia:** czysta logika JS przez `node --test`.

**Ręczne** (lista kontrolna w `docs/verification.md`, obowiązkowa na koniec każdego etapu):
- `doctor` zielony, `watch` pokazuje świeże dane;
- dla każdego źródła porównanie z interfejsem usługi (Jira, Bitbucket „Reviewing”, Gmail, Chat, Kalendarz, Tasks, claude.ai/settings/usage);
- **blokada prawdziwym Super+L**, nie `dbus-send`: `session: locked` w ≤ 1 s, snapshot z ukrytą treścią, odrzucana akcja, po odblokowaniu `active` i odświeżenie źródeł;
- uśpienie i wybudzenie;
- wylogowanie: kod 4001 u klienta.

## 16. Etapy

| Etap | Zawartość | Kryterium ukończenia |
|---|---|---|
| **M1 Rdzeń + blokada** | config i sekrety, StateStore z SQLite, SeenStore, EventBus, Supervisor, PrivacyGate, ActionRegistry, API z tokenem, CLI (`run`, `watch`, `state`, `action`, `schema`, `doctor`, `install-service`), unit systemd; źródła `clock`, `session`, `weather`, `health` | usługa działa pod systemd; Super+L daje `locked` w ≤ 1 s i snapshot z ukrytą treścią; wylogowanie daje 4001; testy zielone |
| **M2 Atlassian** | `jira` (z walidacją statusów), `bitbucket`, `doctor --discover-repos`, akcje `jira.*` i `bitbucket.open` (na razie przez `google-chrome URL`), `branch.open_ticket`, `branch.open_pr` | listy zgodne z Jirą i z „Reviewing” w Bitbuckecie dla repo z configu; przejście statusu widoczne w Jirze |
| **M3 Google** | `auth google` (konto służbowe; decyzja 2026-10-02), `calendar` z `meeting.soon`, `chat`, `tasks`, `tasks.complete` i `tasks.uncomplete`, `chat.open` | liczby nieprzeczytanych zgodne z Chatem; odhaczenie widoczne w tasks.google.com |
| **M4 Rozszerzenie Chrome** | BrowserHub, `messengers`, `open_or_focus` dla wszystkich akcji otwierania, `messengers.open`, `meet.join` z auto-dołączeniem, `tab_group` | liczniki zgodne z tytułami kart; ponowne otwarcie przełącza na istniejącą kartę; dołączenie do testowego spotkania jednym dotknięciem |
| **M5 Rozszerzenie Thunderbirda** | MailHub, `mail`, `mail.open` | 4 konta widoczne; przeczytanie w Gmailu webowym usuwa mail z listy w ≤ 1 min; `mail.open` otwiera w Gmailu wynik wyszukiwania z dokładnie tym mailem |
| **M6 Claude** | `claude_usage` (limity + ccusage), `/hooks/claude`, `claude-hooks install/uninstall`, `claude_sessions` | procenty zgodne z claude.ai/settings/usage (±1 pp); `claude.finished` w ≤ 1 s po zakończeniu odpowiedzi |
| **M7 Pulpit** | `media`, `mic` i ich akcje, silnik makr (`launch`, `terminal`, `browser.tab_group`, `action`, `wait`), `startup`, `standup`, temat `macros` | Startup od zera otwiera wszystko, a przy powtórzeniu niczego nie dubluje; standup zgodny z Jirą i `git log`; aplikacje przeżywają restart daemona |

## 17. Ograniczenia i ryzyka

| Ryzyko | Skutek | Łagodzenie |
|---|---|---|
| Wayland i ochrona fokusu w GNOME | okno Chrome może nie wyskoczyć na wierzch | karta i tak zostaje przełączona; akceptujemy |
| Endpoint limitów Claude jest nieudokumentowany | może zmienić kształt albo zniknąć | izolowany adapter, tolerancyjne parsowanie, `stale` zamiast awarii |
| DOM Meet się zmienia | auto-dołączenie przestaje działać | strona i tak się otwiera, zdarzenie `meet.autojoin_failed`, tekst przycisków w jednym module |
| Bitbucket per repo | PR z repo spoza listy nie wyskoczy | `doctor --discover-repos` |
| Thunderbird musi działać | bez niego `mail` jest `stale` | autostart, stan widoczny w `health` |
| Outlook i o2 bez linków do pojedynczej wiadomości | `mail.open` otwiera skrzynkę | akceptujemy |
| Chat API może nie zwracać nazw nadawców | brak nazwy w podglądzie | łańcuch zapasowy (§7.7), weryfikacja na nagraniach w M3 |
| Nazwy statusów Jiry | zła nazwa daje pustą listę | walidacja przy starcie i w `doctor` |
| Koszt z `ccusage` | szacunek po cenach API, nie rozliczenie planu | opisane w danych i w dokumentacji |
| Standup: gałąź feature usunięta po merge'u | jej commity nie pojawią się w „Pushe” | akceptujemy |
| Format tytułów Messengera/WhatsAppa | licznik przestaje się czytać | `browser.unread_regex` w configu |

## Załącznik A: sonda blokady (2026-09-29, prawdziwe Super+L)

Nasłuch równoległy na trzech interfejsach plus odpytywanie co 0,5 s. Blokada o 10:20:06, odblokowanie o 10:20:19.

| Czas | Źródło | Sygnał |
|---|---|---|
| 10:20:06.400 | logind, `/org/freedesktop/login1/session/_32` | `PropertiesChanged {LockedHint: true}` (pierwszy) |
| 10:20:07.216 | `org.gnome.ScreenSaver` | `ActiveChanged(true)` |
| 10:20:07.216 | logind | `PropertiesChanged {IdleHint: true}` |
| 10:20:15.822 | logind | `PropertiesChanged {IdleHint: false}` |
| 10:20:19.800 | logind | sygnał `Session.Unlock()` |
| 10:20:19.856 | `org.gnome.ScreenSaver` | `WakeUpScreen()` |
| 10:20:20.040 | `org.gnome.ScreenSaver` | `ActiveChanged(false)` |
| 10:20:20.042 | logind | `PropertiesChanged {LockedHint: false}` |
| cały test | `org.freedesktop.ScreenSaver` | brak sygnałów |

Wnioski:
- `LockedHint` przychodzi około 0,8 s przed sygnałem GNOME, więc jest źródłem głównym.
- `org.freedesktop.ScreenSaver` na GNOME 42 nie emituje sygnałów i nie jest używany.
- Proces spoza sesji musi wyszukać ścieżkę sesji przez `User.Display` (tu sesja `2`, czyli `/org/freedesktop/login1/session/_32`).
