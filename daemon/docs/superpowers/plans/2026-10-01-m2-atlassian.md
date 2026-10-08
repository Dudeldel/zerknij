# Deskstation M2 (Atlassian): plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Tematy `jira` (z walidacją nazw statusów) i `bitbucket`, akcje `jira.open`, `jira.transitions`, `jira.transition`, `bitbucket.open`, `branch.open_ticket`, `branch.open_pr` oraz `doctor --discover-repos`, z tokenami Atlassian z `secrets.yaml` (0600).

**Architecture:** `secrets.py` wczytuje `secrets.yaml` przy starcie (zły tryb albo brak wymaganej sekcji: wyjście z kodem 2) i rejestruje jego wartości w `logging_setup.masker`. Każda integracja dostaje własny `httpx.AsyncClient` z `Daemon.new_http_client()` i wspólny pomocnik zapytań Atlassian (Basic auth, limity §11, klasyfikacja błędów). `JiraSource` i `BitbucketSource` to `PollingSource` pod `Supervisor`, które na końcu `poll()` ogłaszają nowe elementy przez `SeenStore` i `EventBus`. Akcje otwierania wołają `UrlOpener` z fundamentu, akcje gałęzi czytają `dev_repo` przez `git` uruchamiany jako podproces z limitem czasu.

**Tech Stack:** Python 3.12, asyncio, `httpx` (klient), `pydantic` v2 (config, sekrety, modele tematów), `PyYAML`, `git` jako podproces (`asyncio.create_subprocess_exec`), testy: `pytest`, `pytest-asyncio`, `respx`, prawdziwy `git` na repo w `tmp_path`.

**Spec:** `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md`, etap M2 w §16. Sekcje: §4.3, §4.4, §5.4 (`jira`, `bitbucket`), §5.5 (`new_item`), §6, §7.4, §7.5, §9, §10.3 (`branch.*`), §11, §12, §13 (`jira`, `bitbucket`, `dev_repo`, `branch`, `secrets.yaml`), §14 krok 1, §15, §17.

**Wymaga w `main`:** fundament (gałąź `feat/fundament`): `integrations/http_client.py` (`make_http_client`, `TIMEOUT`, `TOTAL_TIMEOUT_S`), `Daemon.new_http_client()` i parametr `http_factory`, `integrations/launcher.py` (`Launcher`, `LaunchError`), `integrations/chrome.py` (`UrlOpener`, `ChromeOpener`), `Daemon.opener`, `Config.browser.chrome_command`, `sources/new_items.py` (`announce_new_items`), `tests/helpers/opener.py` (`RecordingOpener`), `make_daemon(…, **sections)` w `tests/test_app.py`, autouse strażnik `HOME` w `tests/conftest.py`. Etap M2 zaczyna się na nowej gałęzi od `main` po scaleniu fundamentu.

---

## Global Constraints

Każde zadanie zawiera te wymagania, także gdy ich nie powtarza.

**Narzędzia i styl**
- Po każdym zadaniu zielone: `uv run pytest`, `uv run mypy --strict src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`.
- Komentarze, docstringi, komunikaty i dokumenty po polsku, identyfikatory po angielsku, styl jak w kodzie M1.
- Commity po polsku w stylu `feat(jira): …`, każdy z linią `Co-Authored-By: Claude Opus 5.5 (1M context) <noreply@anthropic.com>`. `git add` z jawnymi ścieżkami, nigdy `git add -A`.
- Bez kodu w planie: implementer pisze kod sam w TDD (najpierw test, który nie przechodzi z właściwego powodu).

**Bezpieczeństwo i dane**
- Agenci nigdy nie czytają `~/.config/deskstation/`, `~/.config/deskstation-v1/` ani `~/.claude/.credentials.json` i nie uruchamiają `deskstation run`/`doctor` na prawdziwym configu. Testy ustawiają `DESKSTATION_CONFIG_DIR` i `DESKSTATION_STATE_DIR` na `tmp_path`.
- Żadnych wywołań prawdziwych API. Testy HTTP przez `respx` (domyślne `assert_all_mocked`, więc niezamockowane zapytanie to błąd testu). Testy gita na repo zakładanych w `tmp_path`, nigdy na `/var/www/wfirma.pl`.
- Fixture'y w repo są syntetyczne, w kształcie z dokumentacji API i specu: site `https://demo.atlassian.net`, cloudId `00000000-0000-0000-0000-000000000000`, klucze `DEMO-101`, workspace `demo-ws`, repo `alpha`, `beta`, UUID-y `{11111111-1111-1111-1111-111111111111}`, autorzy „Autor Testowy”, adresy `@example.invalid`, tokeny `test-token-…`. Bez prawdziwych ticketów, nazwisk, adresów i tokenów. Nazwy statusów ze specu (`Draft`, `To Dev`, `In Dev`, …) wolno używać.
- Sekrety (`api_token`, `email` z `secrets.yaml` i ich postać Basic `base64(email:api_token)`) trafiają do `logging_setup.masker` i nigdy do logów, `error.message`, komunikatów CLI, klientów ani repo.
- `health` jest widoczny przy blokadzie i przekazuje `error.message` każdego źródła bez zmian. Komunikaty błędów integracji budowane tylko ze stałych: nazwa usługi, kod HTTP, nazwa klasy wyjątku, klucze i wartości z configu (np. slug repo). Każda integracja ma test, że w `error.message` nie ma treści odpowiedzi (wzór: `integrations/http_errors.py` i testy pogody). Jedyny wyjątek wymagany przez spec §7.4: komunikat walidacji statusów zawiera nazwy z configu i najbliższe nazwy statusów z `GET /status` (nazwy workflow, nie treść ticketów).
- Bramka prywatności (§6): `jira` i `bitbucket` poza `active` dają `status: redacted`, `data: {count: N}` (przy `privacy.show_counts: false` `data: null`), gdzie `N` dla `jira` to liczba ticketów, a dla `bitbucket` liczba PR-ów. Każdy temat ma test, że w stanie `redacted` nie ma żadnego pola z treścią. Zdarzenia `new_item` tracą treść (robi to już `PrivacyGate.project_event`).
- Na maszynie działa minikube: nic pamięciożernego, bez testów obciążeniowych.

**Pliki wspólne z równoległymi etapami M3 i M6**
- `config.py`, `config.example.yaml`, `app.py`, `protocol/schema.json`, `doctor.py`, `cli.py`, `docs/setup.md`, `docs/verification.md`, `core/privacy.py`, `api/schema.py`, `api/server.py`, `paths.py`, `tests/test_app.py`: zmiany jako osobne, zwarte bloki (nowa klasa configu, nowa sekcja dokumentu, nowa linia rejestracji), żeby scalenie było mechaniczne. Testy nowych części w nowych plikach testów, nie w istniejących.
- `protocol/schema.json` jest generowany (`uv run deskstation schema > protocol/schema.json`). Po scaleniu gałęzi generuje się go ponownie, nie scala ręcznie.

**Wartości ze specu (dosłownie)**
- Jira, uwierzytelnianie: Basic `email:api_token` (`secrets.jira`). `jira.site` do linków `{site}/browse/{key}`. `jira.api_base` to adres API: domyślnie `site`, dla tokenu z zakresami `https://api.atlassian.com/ex/jira/<cloudId>`.
- Jira, co `jira.interval_s` (domyślnie 60 s): `POST {api_base}/rest/api/3/search/jql`, body `{"jql": "assignee = currentUser() AND status IN (<jira.statuses>) ORDER BY updated DESC", "fields": ["summary","status","issuetype","priority","project","updated"], "maxResults": 50}`, kolejne strony przez `nextPageToken`.
- Jira, walidacja: przy starcie i w `doctor` `GET {api_base}/rest/api/3/status`. Każda nazwa z `jira.statuses` musi istnieć dokładnie, inaczej temat dostaje `error{kind: config}` z listą nieznanych nazw i najbliższymi istniejącymi.
- Jira, akcje: `GET {api_base}/rest/api/3/issue/{key}/transitions` (opcjonalnie filtrowane przez `jira.transitions_allowed`, pusta lista = wszystkie) z wynikiem `{key, transitions: [{id, name, to_status}]}`; `POST {api_base}/rest/api/3/issue/{key}/transitions` z `{"transition": {"id": …}}`, potem odświeżenie `jira`, wynik `{key, status}`. `jira.open` z parametrem `key`, wynik `{}`. `"@branch"` = ticket z bieżącej gałęzi `dev_repo`.
- Bitbucket, uwierzytelnianie: Basic `email:api_token` (`secrets.bitbucket`, token API z zakresami Bitbucketa). Przy starcie `GET https://api.bitbucket.org/2.0/user` daje `uuid` (w pamięci).
- Bitbucket, co `bitbucket.interval_s` (domyślnie 120 s), dla każdego repo z `bitbucket.repos`: `GET /2.0/repositories/{workspace}/{repo}/pullrequests?q=reviewers.uuid="{uuid}" AND state="OPEN"&fields=+values.participants,+values.reviewers&pagelen=50`, kolejne strony przez `next`.
- `my_state` z `participants`, gdzie `user.uuid` jest nasze: `approved: true` → `approved`; `state: "changes_requested"` → `changes_requested`; w pozostałych przypadkach `none`.
- `doctor --discover-repos`: `GET /2.0/repositories/{workspace}?pagelen=100&fields=values.slug,next`; dla każdego repo `pullrequests?q=reviewers.uuid="{uuid}" AND updated_on > <teraz−30 dni>&state=OPEN&state=MERGED&state=DECLINED&pagelen=1`; wypisuje repo z trafieniem, których nie ma w configu (data bez cudzysłowów: decyzja 4).
- `branch.open_ticket`: `git -C <dev_repo> branch --show-current`, potem `branch.ticket_regex` (domyślnie `^([A-Z][A-Z0-9]+-\d+)`), potem `jira.open`. Brak klucza daje `no_ticket_in_branch`.
- `branch.open_pr`: `workspace` i `repo` z `git remote get-url origin` (wzorzec `bitbucket.org[:/]<ws>/<repo>(.git)?`); `GET /2.0/repositories/{ws}/{repo}/pullrequests?q=source.branch.name="<gałąź>" AND state="OPEN"`; jest PR: otwarcie PR-a; nie ma: `https://bitbucket.org/{ws}/{repo}/pull-requests/new?source=<gałąź>`.
- Tematy (§5.4): `jira` = `{issues: [{key, summary, status, type, priority, project, url, updated_at}], counts: {<status>: n}}`; `bitbucket` = `{reviews: [{id: "<repo>#<nr>", repo, number, title, author, source_branch, destination_branch, url, created_at, updated_at, draft, my_state: none|approved|changes_requested, approvals, reviewers_count, comment_count}]}`. Czasy w ISO 8601 ze strefą, ID jako ciągi znaków, listy przycięte do `api.max_items` (domyślnie 20).
- `new_item` (§5.5): ID `jira` to klucz ticketu, ID `bitbucket` to `<repo>#<nr>`; porównanie ze `SeenStore`; pierwszy odczyt w ogóle tylko zasiewa; ponad 5 nowych naraz to jedno zdarzenie `{topic, count}`.
- Kody błędów akcji (§9): `locked`, `unknown_action`, `invalid_params`, `not_found`, `unavailable`, `failed`, `busy`, `timeout`, `no_ticket_in_branch`. Klient przysyła wyłącznie nazwę akcji i ID elementu; URL-e daemon buduje z configu albo bierze z własnego stanu.
- Błędy (§11): `auth` (401/403) → stałe 900 s i komunikat, jak to naprawić; `rate_limit` (429) → `Retry-After`, bez niego 300 s; `config` → źródło zatrzymane do restartu; HTTP 5 s na połączenie i 10 s łącznie; jeden `httpx.AsyncClient` na integrację; podprocesy z własnymi timeoutami.
- Start (§11, §4.3): config (błąd: kod wyjścia 2), sprawdzenie trybu plików z sekretami: `secrets.yaml` **0600, inaczej daemon nie wystartuje**. Logi maskują tokeny, nagłówki `Authorization` i wartości z `secrets.yaml`.
- `secrets.yaml` (§13): `jira: {email, api_token}`, `bitbucket: {email, api_token}`.
- Config (§13): `jira: {site, api_base, statuses, interval_s: 60, transitions_allowed: []}`, `bitbucket: {workspace, repos, interval_s: 120}`, `dev_repo: /var/www/wfirma.pl`, `branch: {ticket_regex: '^([A-Z][A-Z0-9]+-\d+)'}`.

## Review Focus

1. Błąd składni albo walidacji `secrets.yaml`: komunikat na stderr i w `doctor` bez fragmentu pliku (PyYAML wkleja do `str(exc)` linię z tokenem, pydantic dokleja `input_value`). Test: Zadanie 1.
2. `next` z Bitbucketa spoza `https://api.bitbucket.org/2.0/`: zapytanie nie wychodzi (Basic auth poleciałby do obcego hosta), temat dostaje `internal`. Test: Zadanie 2 (pomocnik) i Zadanie 5 (źródło).
3. `fields=+values.participants,+values.reviewers` musi wyjść z `+` zakodowanym jako `%2B`. Ręcznie sklejony URL daje spację, Bitbucket nie zwraca `participants`, a `my_state` jest wtedy po cichu zawsze `none`. Test: Zadanie 5.
4. `jira` przy blokadzie, gdy lista jest przycięta do `api.max_items`: `N` to liczba wszystkich ticketów (suma `counts`), a nie długość `issues`. Test: Zadanie 3.
5. Klucz ticketu z parametru albo z nazwy gałęzi trafia do ścieżki URL-a (`/browse/{key}`, `/issue/{key}/transitions`): `DEMO-1/../x`, `DEMO-1?x=1`, `demo-1` dają `invalid_params` (parametr) albo `no_ticket_in_branch` (gałąź), bez zapytania HTTP i bez otwierania przeglądarki. Test: Zadanie 2 (gałąź) i Zadanie 4 (parametr).

---

## Kolejność i równoległość

```
Zadanie 1 (sekrety, config, docs) ─┐
Zadanie 2 (wspólne klocki)         ─┴─► scalenie ─┬─► Zadanie 3 (Jira: temat) ──► Zadanie 4 (Jira: akcje) ────────┐
                                                  └─► Zadanie 5 (Bitbucket: temat) ─► Zadanie 6 (Bitbucket: akcje) ─┴─► Zadanie 7 (złożenie)
```

- **Zadania 1 i 2 równolegle** (osobne worktree): nie mają wspólnych plików. Zadanie 2 nie zależy od typów z Zadania 1 (przyjmuje `httpx.Auth`, `Path | None`, `re.Pattern[str]`).
- **Ścieżka Jira (3 → 4) i ścieżka Bitbucket (5 → 6) równolegle** w dwóch worktree, każda od gałęzi z Zadaniami 1 i 2. Wspólne pliki obu ścieżek (`app.py`, `core/privacy.py`, `api/schema.py`, `doctor.py`, `protocol/schema.json`) dostają w każdej ścieżce osobne bloki. Konflikty przy scaleniu są sąsiednimi liniami: zachowaj oba bloki, `protocol/schema.json` wygeneruj ponownie.
- **Zadanie 7** po scaleniu obu ścieżek.

## File Structure

| Plik | Zadanie | Odpowiedzialność |
|---|---|---|
| `src/deskstation/secrets.py` (nowy) | 1 | `secrets.yaml`: tryb 0600, modele `AtlassianCredentials`, `Secrets`, `load_secrets`, wartości do maskowania |
| `src/deskstation/paths.py` | 1 | `secrets_file()` |
| `src/deskstation/config.py` | 1 | `JiraConfig`, `BitbucketConfig`, `BranchConfig`, pola `Config.jira`, `Config.bitbucket`, `Config.dev_repo`, `Config.branch` |
| `config.example.yaml` | 1 | sekcje `jira`, `bitbucket`, `dev_repo`, `branch` |
| `src/deskstation/cli.py` | 1, 6 | `run`: wczytanie sekretów, kod 2, maskowanie; `doctor --discover-repos` |
| `src/deskstation/app.py` | 1, 3, 4, 5, 6 | `Daemon(…, secrets=…)`, `run_daemon(…, secrets=…)`; rejestracja źródeł i akcji Jiry i Bitbucketa |
| `src/deskstation/doctor.py` | 1, 3, 4, 5, 6 | `check_secrets`, `check_jira`, `check_dev_repo`, `check_bitbucket`, `check_repo_discovery`, `run_checks(discover_repos=…)` |
| `docs/setup.md`, `docs/verification.md` | 1, 7 | sekcja M2 (tokeny, `secrets.yaml`, config, `api_base`, rozwiązywanie problemów); lista kontrolna M2 (wyniki w Zadaniu 7) |
| `src/deskstation/integrations/atlassian.py` (nowy) | 2 | `request_json` (Basic auth, limity §11, klasyfikacja błędów, podpowiedź przy `auth`), `ResourceNotFound`, `next_page_url` |
| `src/deskstation/integrations/git.py` (nowy) | 2 | `current_branch`, `remote_url`: `git` jako podproces z limitem czasu, `GitError` |
| `src/deskstation/actions/branch.py` (nowy) | 2 | klucz ticketu z gałęzi, `"@branch"`, remote Bitbucketa z `origin`, błędy `ActionError` |
| `src/deskstation/api/server.py` | 2 | `no_ticket_in_branch` → HTTP 404 |
| `src/deskstation/integrations/jira.py` (nowy) | 3, 4 | `JiraClient` (search z paginacją, statusy, przejścia), `build_jql`, `issue_url` |
| `src/deskstation/sources/jira.py` (nowy) | 3 | modele tematu, walidacja nazw statusów, parser, `JiraSource` |
| `src/deskstation/actions/jira.py` (nowy) | 4 | `jira.open`, `jira.transitions`, `jira.transition`, `branch.open_ticket` |
| `src/deskstation/integrations/bitbucket.py` (nowy) | 5, 6 | `BitbucketClient` (uuid, PR-y do review, PR-y gałęzi, repo workspace'u, trafienia z 30 dni), `bbql_string`, `pr_url`, `new_pr_url` |
| `src/deskstation/sources/bitbucket.py` (nowy) | 5 | modele tematu, `my_state`, parser, `BitbucketSource` |
| `src/deskstation/actions/bitbucket.py` (nowy) | 6 | `bitbucket.open`, `branch.open_pr` |
| `src/deskstation/core/privacy.py` | 3, 5 | `COUNTERS["jira"]`, `COUNTERS["bitbucket"]` |
| `src/deskstation/api/schema.py`, `protocol/schema.json` | 3, 5, 7 | `TOPIC_MODELS["jira"]`, `TOPIC_MODELS["bitbucket"]`, schemat wygenerowany ponownie |
| `tests/helpers/jira_fixtures.py`, `tests/helpers/bitbucket_fixtures.py` (nowe) | 3, 5 (rozszerzane w 4, 6) | syntetyczne odpowiedzi API i stałe testowe |
| `tests/test_secrets.py`, `tests/test_config_m2.py`, `tests/test_cli_secrets.py`, `tests/test_doctor_secrets.py` (nowe) | 1 | testy Zadania 1 |
| `tests/integrations/test_atlassian.py`, `tests/integrations/test_git.py`, `tests/actions/test_branch.py` (nowe) | 2 | testy Zadania 2 |
| `tests/integrations/test_jira.py`, `tests/sources/test_jira.py`, `tests/test_doctor_jira.py` (nowe) | 3 | testy Zadania 3 |
| `tests/actions/test_jira_actions.py` (nowy) | 4 | testy Zadania 4 (z `check_dev_repo`) |
| `tests/integrations/test_bitbucket.py`, `tests/sources/test_bitbucket.py`, `tests/test_doctor_bitbucket.py` (nowe) | 5 | testy Zadania 5 |
| `tests/actions/test_bitbucket_actions.py`, `tests/test_discover_repos.py` (nowe) | 6 | testy Zadania 6 |
| `tests/test_app_atlassian.py` (nowy) | 7 | cały daemon z Jirą i Bitbucketem |

---

### Zadanie 1: Sekrety Atlassian i config M2

Fundament etapu: `secrets.yaml` (0600, inaczej start z kodem 2), nowe sekcje configu, przekazanie sekretów do daemona, maskowanie w logach, pozycja `sekrety` w `doctor` i dokumentacja M2. Równolegle z Zadaniem 2.

**Files:**
- Create: `src/deskstation/secrets.py`, `tests/test_secrets.py`, `tests/test_config_m2.py`, `tests/test_cli_secrets.py`, `tests/test_doctor_secrets.py`
- Modify: `src/deskstation/paths.py`, `src/deskstation/config.py`, `config.example.yaml`, `src/deskstation/cli.py` (`_run`), `src/deskstation/app.py` (`Daemon.__init__`, `run_daemon`), `src/deskstation/doctor.py` (`check_secrets`, `run_checks`), `tests/test_app.py` (tylko `make_daemon`), `docs/setup.md`, `docs/verification.md`

**Interfaces:**
- Consumes: `deskstation.config._Strict`, `ConfigError`, `load_config`; `deskstation.api.auth.TokenFileError` (wzór komunikatu o trybie pliku); `deskstation.logging_setup.masker`; fundament: `Daemon(…, http_factory=…)`, `make_daemon(…, http_factory=…)`.
- Produces:
  - `deskstation.paths.secrets_file() -> Path` (`config_dir() / "secrets.yaml"`).
  - `deskstation.secrets.SecretsError(Exception)`.
  - `deskstation.secrets.AtlassianCredentials` (pydantic, `extra="forbid"`, frozen): `email: str`, `api_token: pydantic.SecretStr`; metoda `basic_auth() -> httpx.BasicAuth`.
  - `deskstation.secrets.Secrets` (pydantic, `extra="forbid"`, frozen): `jira: AtlassianCredentials | None = None`, `bitbucket: AtlassianCredentials | None = None`; metoda `mask_values() -> list[str]`.
  - `deskstation.secrets.load_secrets(path: Path, config: Config) -> Secrets` (rzuca `SecretsError`).
  - `deskstation.config.JiraConfig`: `site: str`, `api_base: str | None = None`, `statuses: list[str]`, `interval_s: float = 60`, `transitions_allowed: list[str] = []`; właściwość `api_url -> str` (`api_base` albo `site`, bez końcowego `/`).
  - `deskstation.config.BitbucketConfig`: `workspace: str`, `repos: list[str]`, `interval_s: float = 120`.
  - `deskstation.config.BranchConfig`: `ticket_regex: str = r"^([A-Z][A-Z0-9]+-\d+)"`; właściwość `pattern -> re.Pattern[str]`.
  - `Config.jira: JiraConfig | None = None`, `Config.bitbucket: BitbucketConfig | None = None`, `Config.dev_repo: Path | None = None`, `Config.branch: BranchConfig` (domyślna instancja).
  - `Daemon.__init__(config, *, token, db_path, secrets: Secrets | None = None, clock=None, session_source=None, http_factory=make_http_client)`; atrybut `Daemon.secrets: Secrets`.
  - `run_daemon(config: Config, *, token: str, secrets: Secrets, db_path: Path) -> None`.
  - `deskstation.doctor.check_secrets(config: Config | None) -> tuple[Check, Secrets | None]`.
  - `tests.test_app.make_daemon(…, secrets: Secrets | None = None, **sections: Any)`: nowy parametr `secrets` przekazywany do `Daemon`. Sekcje configu (`jira=…`, `bitbucket=…`, `dev_repo=…`) przechodzą do `Config(...)` przez `**sections` z fundamentu, więc Zadania 3–7 nie zmieniają już tej funkcji.

**Wymagania:**
1. `JiraConfig.site` i `api_base`: tylko `https://` z niepustym hostem, bez query i fragmentu; końcowy `/` obcinany (`https://demo.atlassian.net/` → `https://demo.atlassian.net`). Ścieżka dozwolona (bramka `https://api.atlassian.com/ex/jira/<cloudId>`). Inny schemat to błąd configu z kluczem pola.
2. `JiraConfig.statuses`: niepusta lista niepustych napisów. `interval_s` co najmniej 30. `transitions_allowed`: lista napisów.
3. `BitbucketConfig.workspace` i każdy element `repos`: slug `^[A-Za-z0-9][A-Za-z0-9_.-]*$` (trafia do ścieżki URL-a); `repos` niepusta, bez powtórzeń. `interval_s` co najmniej 60.
4. `BranchConfig.ticket_regex` musi się kompilować i mieć co najmniej jedną grupę (klucz to grupa 1). Błąd: komunikat configu z kluczem `branch.ticket_regex`.
5. `dev_repo`: ścieżka z rozwiniętym `~`; istnienie nie jest sprawdzane przy wczytaniu (sprawdza je `doctor` w Zadaniu 4 i akcje).
6. `config.example.yaml`: sekcje z §13 dosłownie (`jira` z `site`, `api_base` z komentarzem o bramce i cloudId `96696ad9-9908-44b8-9aa6-01b3952ff26d`, `statuses: ["Draft", "To Dev", "In Dev"]`, `interval_s: 60`, `transitions_allowed: []`; `bitbucket` z `workspace: wfirma`, `repos: [wfirma, wikrost]`, `interval_s: 120`; `dev_repo: /var/www/wfirma.pl`; `branch.ticket_regex`), krótkie komentarze w stylu pliku. Plik dalej się wczytuje (`test_example_config_is_valid`).
7. `load_secrets(path, config)`:
   - sekcja wymagana: `jira`, gdy `config.jira` jest ustawione; `bitbucket`, gdy `config.bitbucket`. Bez obu sekcji w configu brak pliku jest w porządku (`Secrets()`).
   - plik istnieje: tryb musi być bez bitów grupy i innych (`mode & 0o077 == 0`), także gdy żadna integracja nie jest włączona (§4.3). Sprawdzenie przed odczytem treści.
   - komunikaty `SecretsError` (dokładnie):
     - brak pliku przy wymaganej sekcji: `Brak pliku {path} z tokenami Atlassian (wymaga go sekcja {nazwa} w config.yaml; instrukcja w docs/setup.md)`, gdzie `{nazwa}` to `jira`, `bitbucket` albo `jira i bitbucket`;
     - zły tryb: `{path} ma uprawnienia {mode:o}; wymagane 600 (chmod 600 {path})`;
     - brak sekcji: `{path}: brak sekcji {nazwa} (wymaga jej config.yaml)`;
     - błąd YAML: `{path}: niepoprawny YAML (linia {n})`, gdzie `n` z `problem_mark` (bez znacznika: sam `niepoprawny YAML`); nigdy treść `str(exc)`;
     - nie-mapa na najwyższym poziomie: `{path}: oczekiwano mapy na najwyższym poziomie`;
     - błędy walidacji: `{path}: błędy w pliku sekretów:` i linie `  - {loc}: {msg}` jak w `load_config`, tylko z `loc` i `msg` (bez `input`);
     - błąd odczytu: `{path}: nie można odczytać pliku ({strerror})`.
   - `email`: niepusty, bez białych znaków; `api_token`: niepusty, bez białych znaków (`\S+`). Nieznany klucz to błąd.
8. `Secrets.mask_values()`: dla każdej obecnej sekcji `email`, `api_token` i `base64(email:api_token)` (dokładnie wartość z nagłówka `Authorization: Basic …`). `repr(Secrets)` i `str` nie zawierają tokenu (`SecretStr`).
9. `cli._run`: kolejno `load_config`, `load_secrets(paths.secrets_file(), config)`, `ensure_api_token`; `SecretsError` jak `ConfigError` daje komunikat na stderr i kod 2 (więc `RestartPreventExitStatus=2` działa także dla sekretów). Potem `masker.add(token, *secrets.mask_values())` i `run_daemon(config, token=…, secrets=…, db_path=…)`.
10. `Daemon` przechowuje `secrets` (domyślnie `Secrets()`). Na razie niczego z nich nie używa; Zadania 3 i 5 dodają sprawdzenie spójności z configiem.
11. `doctor.check_secrets(config)` (nazwa pozycji `sekrety`): błąd `load_secrets` → ✘ z komunikatem `SecretsError`; plik w porządku → ✔ z `{path} (0600, sekcje: jira, bitbucket)`; brak pliku bez wymaganych sekcji → ✔ `brak {path} (niepotrzebny: brak sekcji jira i bitbucket)`. `config is None` (zepsuty config) → ✘ `pominięto: błąd config.yaml`. `run_checks` dodaje tę pozycję zaraz po `token API`.
12. `docs/setup.md`: nagłówek „Obecny zakres: **M1**, **M2** (Jira, Bitbucket)”; nowa sekcja „Atlassian (M2)” z krokami użytkownika z sekcji „Weryfikacja ręczna” tego planu (U1–U4: tokeny i ich zakresy, `secrets.yaml` z trybem 0600 bez nadpisywania istniejącego pliku, sekcje configu, `api_base` dla tokenu z zakresami, restart); w tabeli „Na co dzień” wiersze z `doctor --discover-repos`, `action jira.open`, `action branch.open_ticket`; w tabeli „Pliki” `~/.config/deskstation/secrets.yaml` (tokeny Atlassian, 0600); w „Rozwiązywanie problemów” punkty: `secrets.yaml ma uprawnienia 644` (chmod 600 i restart, usługa zostaje `failed`), nieznane nazwy statusów (`jira.statuses` dokładnie, ze spacjami; podpowiedź „najbliższe”), `HTTP 401` w Jirze z tokenem z zakresami (ustaw `jira.api_base`), repo poza `bitbucket.repos` (`doctor --discover-repos`).
13. `docs/verification.md`: nowa sekcja „M2: Atlassian” z tabelą kroków 1–13 z sekcji „Weryfikacja ręczna” tego planu (kolumny „Wynik (deweloperska)” i „Wynik (pc30)” puste).

**Testy akceptacyjne:**
- Config: `jira` bez `api_base` → `api_url == site`; z `api_base: https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000000/` → `api_url` bez końcowego `/`; `site: http://demo.atlassian.net` → `ConfigError` z `jira.site`; `statuses: []` i `statuses: [""]` → błąd; `bitbucket.repos: ["../x"]` i `["alpha", "alpha"]` → błąd; `branch.ticket_regex: "("` i `"^[A-Z]+-\\d+"` (bez grupy) → błąd z `branch.ticket_regex`; `dev_repo: ~/repo` → ścieżka bez `~`; nieznany klucz w `jira` → błąd; `config.example.yaml` dalej się wczytuje.
- Sekrety: plik 0600 z obiema sekcjami → `Secrets` z poświadczeniami; plik 0644 → `SecretsError` z `ma uprawnienia 644` (także przy configu bez `jira` i `bitbucket`); brak pliku przy configu z `jira` → komunikat z „wymaga go sekcja jira”; przy configu bez obu sekcji → `Secrets()`; brak sekcji `bitbucket` przy configu z `bitbucket` → `brak sekcji bitbucket`.
- **Review Focus 1:** `secrets.yaml` z `api_token: test-token-SEKRET` i błędem składni w tej samej linii (np. `api_token: test-token-SEKRET: [`) → komunikat z numerem linii, bez `test-token-SEKRET`; `api_token: [test-token-SEKRET]` (lista zamiast napisu) → błąd walidacji z `jira.api_token`, bez `test-token-SEKRET`; to samo w `doctor` (`check_secrets(...).detail`) i w stderr `main(["run"])`.
- `mask_values()` zawiera `base64("ktos@example.invalid:test-token-abcdef123")`; po `configure_logging` i `masker.add(*mask_values())` log z tokenem, z jego postacią URL-encoded i z nagłówkiem `Basic <base64>` w treści daje `***` (wzór: `tests/test_logging.py`; po teście `masker.clear()`, bo `masker` jest globalny).
- CLI: `main(["run"])` z configiem z `jira` i plikiem 0644 → kod 2 i komunikat o uprawnieniach na stderr; z poprawnym plikiem atrapa `run_daemon` dostaje `secrets` z poświadczeniami, a `masker.mask_text(token) == "***"`.
- `Daemon(…, secrets=Secrets(jira=…))` ma `daemon.secrets.jira`; `make_daemon(..., jira=JiraConfig(...))` przekazuje sekcję do configu (sprawdzenie przez `daemon.config.jira`).
- Doctor: trzy warianty `check_secrets` z wymagania 11 (ok, brak niepotrzebnego pliku, zły tryb).

- [ ] **Krok 1:** Napisz testy akceptacyjne (nowe pliki testów) i uruchom je: mają nie przechodzić z powodu braku modułu albo pól.
- [ ] **Krok 2:** Zaimplementuj `paths.secrets_file`, klasy configu, `secrets.py`, zmiany `cli._run`, `Daemon`, `run_daemon`, `make_daemon`, `check_secrets`.
- [ ] **Krok 3:** Uzupełnij `config.example.yaml`, `docs/setup.md`, `docs/verification.md`.
- [ ] **Krok 4:** Pełny zestaw: `uv run pytest`, `uv run mypy --strict src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`.
- [ ] **Krok 5:** Commit: `feat(secrets): secrets.yaml (0600) i config Atlassian` (jawne ścieżki, linia `Co-Authored-By`).

---

### Zadanie 2: Wspólne klocki: zapytania Atlassian, git, gałąź

Kod używany przez obie ścieżki: jedno miejsce na zapytania z Basic auth i klasyfikację błędów, `git` z limitem czasu, rozpoznawanie ticketu i remote'u z `dev_repo`. Ogłaszanie nowych elementów (`announce_new_items`) i atrapa `RecordingOpener` są już w fundamencie. Równolegle z Zadaniem 1.

**Files:**
- Create: `src/deskstation/integrations/atlassian.py`, `src/deskstation/integrations/git.py`, `src/deskstation/actions/branch.py`, `tests/integrations/test_atlassian.py`, `tests/integrations/test_git.py`, `tests/actions/test_branch.py`
- Modify: `src/deskstation/api/server.py` (jedna pozycja w `HTTP_STATUS_BY_ERROR`)

**Interfaces:**
- Consumes: `deskstation.integrations.http_errors.check_response`, `transport_failure`, `json_body`; fundament: `deskstation.integrations.http_client.TIMEOUT`, `TOTAL_TIMEOUT_S`; `deskstation.integrations.chrome.UrlOpener`, `deskstation.integrations.launcher.LaunchError`; `deskstation.core.actions.ActionError`; `deskstation.core.errors.SourceFailure`.
- Produces:
  - `deskstation.integrations.atlassian.ResourceNotFound(SourceFailure)`: `kind=CONFIG`, komunikat `{service}: HTTP 404`.
  - `async deskstation.integrations.atlassian.request_json(http: httpx.AsyncClient, method: str, url: str, *, service: str, auth: httpx.Auth, auth_hint: str, params: Mapping[str, str | int] | Sequence[tuple[str, str | int]] | None = None, json: Any = None) -> Any` (dla 204 zwraca `None`).
  - `deskstation.integrations.atlassian.next_page_url(value: object, *, prefix: str, service: str) -> str | None`.
  - `deskstation.integrations.git.GIT_TIMEOUT_S = 5.0`, `GitError(Exception)`, `async current_branch(repo: Path) -> str` (`""` przy odłączonym HEAD), `async remote_url(repo: Path, remote: str = "origin") -> str`.
  - `deskstation.actions.branch.TICKET_KEY_PATTERN = r"^[A-Z][A-Z0-9_]+-\d+$"` (używany też przez parametry akcji Jiry w Zadaniu 4).
  - `deskstation.actions.branch.ticket_from_branch(branch: str, regex: re.Pattern[str]) -> str | None`.
  - `async deskstation.actions.branch.dev_branch(dev_repo: Path | None) -> str` (rzuca `ActionError`).
  - `async deskstation.actions.branch.branch_ticket(dev_repo: Path | None, regex: re.Pattern[str]) -> str` (rzuca `ActionError`).
  - `deskstation.actions.branch.BitbucketRemote` (frozen dataclass: `workspace: str`, `repo: str`), `parse_bitbucket_remote(url: str) -> BitbucketRemote | None`, `async dev_remote(dev_repo: Path | None) -> BitbucketRemote` (rzuca `ActionError`).

**Wymagania:**
1. `request_json`:
   - łączny limit `asyncio.timeout(TOTAL_TIMEOUT_S)`, na zapytaniu `timeout=TIMEOUT`, nagłówek `Accept: application/json`, `auth=` przekazany do zapytania, bez podążania za przekierowaniami;
   - `httpx.RequestError` i `TimeoutError` → `transport_failure(exc, service)`;
   - 404 → wpis w logu jak w `check_response` i `ResourceNotFound(service)`;
   - pozostałe kody → `check_response`; gdy wynik ma `kind == AUTH`, komunikat to `{komunikat}, {auth_hint}` (ten sam `kind`), np. `Jira: HTTP 401, sprawdź …`;
   - 204 → `None`, inaczej `json_body`.
2. `next_page_url`: `None` albo pusty napis → `None`; napis zaczynający się od `prefix` → ten napis; cokolwiek innego (inny host, `http://`, nie-napis) → `SourceFailure(INTERNAL, f"{service}: nieoczekiwany adres następnej strony")` i wpis w logu (bez wartości, bo może nieść treść: tylko typ i host, jeśli to napis).
3. `git`: argv `["git", "-C", str(repo), *args]` bez powłoki, stdin `DEVNULL`, stdout i stderr przechwycone, limit `GIT_TIMEOUT_S` (po przekroczeniu proces zabity i zebrany). Wynik to stdout bez końcowych białych znaków. Błędy `GitError` (dokładnie): brak programu → `git: brak programu git`; kod ≠ 0 → `git: kod wyjścia {n}` (stderr tylko do logu); przekroczony czas → `git: brak odpowiedzi w 5 s`. Nazwa programu w stałej modułu `GIT = "git"`, żeby testy mogły podstawić atrapę.
4. `ticket_from_branch`: `regex.search(branch)`, klucz z grupy 1; wynik, który nie pasuje do `TICKET_KEY_PATTERN` (np. własny regex wyciągnął `demo-1` albo `DEMO-1/../x`), to `None`. Pusta gałąź → `None`.
5. `dev_branch`: `dev_repo is None` → `ActionError("unavailable", "Brak dev_repo w config.yaml")`; `GitError` → `ActionError("failed", str(exc))`; pusta gałąź → `ActionError("unavailable", "dev_repo nie jest na żadnej gałęzi")`.
6. `branch_ticket`: jak `dev_branch` (te same błędy dla braku `dev_repo` i `GitError`), ale gałąź pusta albo bez klucza → `ActionError("no_ticket_in_branch", f"Gałąź {branch} nie zawiera klucza ticketu")` (dla pustej: `"dev_repo nie jest na żadnej gałęzi"` z tym samym kodem).
7. `parse_bitbucket_remote`: wzorzec `bitbucket.org[:/]<ws>/<repo>(.git)?` na całym końcu adresu; `ws` i `repo` muszą pasować do `^[A-Za-z0-9][A-Za-z0-9_.-]*$`, inaczej `None`. `dev_remote`: brak `dev_repo` i `GitError` jak w `dev_branch`; remote spoza Bitbucketa → `ActionError("unavailable", "Remote origin w dev_repo nie wskazuje na Bitbucket")`.
8. `api/server.py`: `HTTP_STATUS_BY_ERROR["no_ticket_in_branch"] = 404`.

**Testy akceptacyjne:**
- `request_json` (respx): 200 z JSON-em → dane, nagłówek `Authorization` to Basic z podanych danych; 204 → `None`; 404 → `ResourceNotFound`, `kind == CONFIG`, komunikat `Demo: HTTP 404`; 401 i 403 → `AUTH`, komunikat `Demo: HTTP 401, podpowiedź`; 429 z `Retry-After: 120` → `RATE_LIMIT`, `retry_after_s == 120`; 503 → `NETWORK`; `ConnectError("SEKRET")` → komunikat `Demo: błąd połączenia (ConnectError)`; ciało błędu `SEKRET` nigdy w komunikacie; odpowiedź 200 z HTML → `Demo: odpowiedź nie jest JSON-em`; zbyt wolna odpowiedź przy obniżonym limicie → `Demo: przekroczono czas odpowiedzi`.
- **Review Focus 2 (pomocnik):** `next_page_url("https://evil.example/2.0/x", prefix="https://api.bitbucket.org/2.0/", service="Bitbucket")` → `SourceFailure(INTERNAL)`; to samo dla `http://api.bitbucket.org/2.0/x`, `https://api.bitbucket.org.evil.example/2.0/x` i liczby `5`; `None` i `""` → `None`; poprawny adres → ten sam napis.
- `git` na repo w `tmp_path` (`git init -b DEMO-101-opis`): `current_branch` → `DEMO-101-opis`; po commicie (`git -c user.name=t -c user.email=t@example.invalid commit --allow-empty -m x`) i `git checkout --detach` → `""`; `remote_url` po `git remote add origin git@bitbucket.org:demo-ws/alpha.git` → ten adres; katalog bez repo → `GitError("git: kod wyjścia 128")`; brak remote'u → `GitError` z kodem; atrapa `GIT` (skrypt `sleep 30` w `tmp_path`) z obniżonym limitem → `GitError` z „brak odpowiedzi”, a proces atrapy nie żyje po wyjątku; nieistniejący `GIT` → `git: brak programu git`.
- `ticket_from_branch` z domyślnym wzorcem: `DEMO-101-opis` → `DEMO-101`; `DEMO-101` → `DEMO-101`; `feature/DEMO-101` → `None`; `main` → `None`; `""` → `None`.
- **Review Focus 5 (gałąź):** własny wzorzec `^(.+?)--` z gałęziami `DEMO-1/../x--a`, `DEMO-1?x=1--a`, `demo-1--a` → `None`; `branch_ticket` na repo z taką gałęzią → `ActionError("no_ticket_in_branch")`.
- `branch_ticket` / `dev_branch` / `dev_remote`: `dev_repo=None` → `unavailable` z `Brak dev_repo w config.yaml`; nieistniejący katalog → `failed` z `git: kod wyjścia 128`; odłączony HEAD → `no_ticket_in_branch` (ticket) i `unavailable` (gałąź).
- `parse_bitbucket_remote`: `git@bitbucket.org:demo-ws/alpha.git`, `https://ktos@bitbucket.org/demo-ws/alpha.git`, `https://bitbucket.org/demo-ws/alpha`, `ssh://git@bitbucket.org/demo-ws/alpha.git` → `BitbucketRemote("demo-ws", "alpha")`; `git@github.com:demo-ws/alpha.git` → `None`; `https://bitbucket.org/demo-ws/al pha.git` → `None`.
- `HTTP_STATUS_BY_ERROR["no_ticket_in_branch"] == 404`.

- [ ] **Krok 1:** Napisz testy akceptacyjne i uruchom je: nie przechodzą z powodu braku modułów.
- [ ] **Krok 2:** Zaimplementuj moduły.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `feat(atlassian): wspólne zapytania, git i gałąź dev_repo`.

---

### Zadanie 3: Temat `jira` z walidacją nazw statusów

Ścieżka Jira, część 1. Po Zadaniach 1 i 2. Równolegle z Zadaniem 5.

**Files:**
- Create: `src/deskstation/integrations/jira.py`, `src/deskstation/sources/jira.py`, `tests/helpers/jira_fixtures.py`, `tests/integrations/test_jira.py`, `tests/sources/test_jira.py`, `tests/test_doctor_jira.py`
- Modify: `src/deskstation/core/privacy.py` (`COUNTERS`), `src/deskstation/api/schema.py` (`TOPIC_MODELS`), `protocol/schema.json` (wygenerowany), `src/deskstation/app.py` (blok Jiry), `src/deskstation/doctor.py` (`check_jira`, linia w `run_checks`)

**Interfaces:**
- Consumes: `request_json`, `ResourceNotFound` (Zadanie 2); `announce_new_items` (fundament); `AtlassianCredentials.basic_auth()`, `Secrets`, `JiraConfig.api_url` (Zadanie 1); `PollingSource`, `SourceFailure`, `ErrorKind`; `Daemon.new_http_client()`, `Daemon.seen`, `Daemon.events`, `Config.api.max_items`.
- Produces:
  - `deskstation.integrations.jira`: `SERVICE = "Jira"`; `AUTH_HINT = "sprawdź jira w secrets.yaml; token z zakresami wymaga jira.api_base z api.atlassian.com"`; `SEARCH_FIELDS = ["summary", "status", "issuetype", "priority", "project", "updated"]`; `PAGE_SIZE = 50`; `MAX_PAGES = 20`; `build_jql(statuses: Sequence[str]) -> str`; `issue_url(site: str, key: str) -> str` (`f"{site}/browse/{key}"`); `class JiraClient` z konstruktorem `JiraClient(http: httpx.AsyncClient, *, api_url: str, credentials: AtlassianCredentials)` i metodami `async search(jql: str) -> list[dict[str, Any]]`, `async status_names() -> list[str]`.
  - `deskstation.sources.jira`: `JiraIssue(key: str, summary: str, status: str, type: str, priority: str | None, project: str, url: str, updated_at: datetime)`; `JiraData(issues: list[JiraIssue], counts: dict[str, int])`; `UnknownStatus` (frozen dataclass: `name: str`, `suggestions: list[str]`); `find_unknown_statuses(wanted: Sequence[str], known: Iterable[str]) -> list[UnknownStatus]`; `format_unknown_statuses(unknown: Sequence[UnknownStatus]) -> str`; `parse_issues(raw: list[dict[str, Any]], site: str) -> list[JiraIssue]`; `build_jira_data(issues: list[JiraIssue], statuses: Sequence[str], max_items: int) -> JiraData`; `class JiraSource(PollingSource)` z `topic = "jira"` i konstruktorem `JiraSource(client: JiraClient, config: JiraConfig, *, max_items: int, seen: SeenStore, events: EventBus)`.
  - `Daemon.jira_client: JiraClient | None` (Zadanie 4 rejestruje na nim akcje).
  - `async deskstation.doctor.check_jira(config: Config, secrets: Secrets | None) -> list[Check]`.
  - `tests.helpers.jira_fixtures`: `SITE = "https://demo.atlassian.net"`, `GATEWAY = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000000"`, `CREDENTIALS` (`AtlassianCredentials` z `ktos@example.invalid` i `test-token-jira-123`), `STATUSES = ["Draft", "To Dev", "In Dev"]`, `ALL_STATUSES` (siedem nazw z §2), `issue(key: str, *, summary: str = f"Opis ticketu {key}", status: str = "In Dev", issuetype: str = "Task", priority: str | None = "Medium", project: str = "DEMO", updated: str = "2026-09-29T10:21:00.000+0200") -> dict[str, Any]`, `search_page(issues: list[dict[str, Any]], next_token: str | None = None) -> dict[str, Any]`, `status_list(names: Iterable[str]) -> list[dict[str, Any]]`, `jira_config(**overrides: Any) -> JiraConfig`.

**Wymagania:**
1. `build_jql(statuses)`: dokładnie `assignee = currentUser() AND status IN ("Draft", "To Dev", "In Dev") ORDER BY updated DESC` dla `STATUSES`; każda nazwa w cudzysłowach, `\` i `"` w nazwie poprzedzone `\`.
2. `JiraClient.search(jql)`: `POST {api_url}/rest/api/3/search/jql` przez `request_json` z `service=SERVICE`, `auth=credentials.basic_auth()`, `auth_hint=AUTH_HINT`, body dokładnie `{"jql": jql, "fields": SEARCH_FIELDS, "maxResults": 50}`, na kolejnych stronach z dodanym `"nextPageToken": <token>`. Koniec, gdy brak `nextPageToken` (albo `None`/pusty) lub `isLast` jest `true`. Najwyżej `MAX_PAGES` stron (potem wpis w logu `jira_page_limit` i zwrot zebranych). Odpowiedź bez listy `issues` → `SourceFailure(INTERNAL, f"Jira: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})")`, np. `(KeyError)` przy braku pola, `(TypeError)` przy złym typie.
3. `JiraClient.status_names()`: `GET {api_url}/rest/api/3/status`; lista nazw z pola `name` (wpisy bez `name` pomijane), bez powtórzeń (Jira zwraca tę samą nazwę dla wielu projektów), w kolejności pierwszego wystąpienia. Odpowiedź nie-lista → `INTERNAL` jak wyżej.
4. `find_unknown_statuses(wanted, known)`: nazwa jest znana tylko przy dokładnej równości (wielkość liter i spacje się liczą, §7.4). Podpowiedzi dla nieznanej: najpierw nazwy równe po usunięciu białych znaków i zmianie na małe litery (`ToDev`, `to dev` → `To Dev`), potem `difflib.get_close_matches` na małych literach z `n=3`, `cutoff=0.6`, zamienione z powrotem na oryginalne nazwy; bez powtórzeń, najwyżej 3.
5. `format_unknown_statuses`: dokładnie `Jira: nieznane nazwy statusów: "ToDev" (najbliższe: "To Dev"); "Zzz" (brak podobnych)`: wpisy rozdzielone `; `, podpowiedzi rozdzielone `, `, każda w cudzysłowach.
6. `parse_issues(raw, site)`: `key`; `summary`; `status = fields.status.name`; `type = fields.issuetype.name`; `priority = fields.priority.name` albo `None`, gdy `priority` jest `null` albo brak pola; `project = fields.project.key` (klucz, nie nazwa: krótki i zgodny z prefiksem klucza ticketu, pod mały ekran); `url = issue_url(site, key)`; `updated_at` z `fields.updated` (format Jiry `2026-09-29T10:21:00.000+0200`) przeliczone na `Europe/Warsaw`. Brak wymaganego pola albo zły typ → `SourceFailure(INTERNAL, f"Jira: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})")`, szczegóły tylko do logu.
7. `build_jira_data(issues, statuses, max_items)`: `issues` w kolejności z wyszukiwania (`ORDER BY updated DESC`), przycięte do `max_items`; `counts` liczone ze **wszystkich** ticketów, z kluczem dla każdego statusu z `statuses` (0, gdy brak) w kolejności configu, plus ewentualne inne nazwy statusów, które przyszły w wynikach.
8. `JiraSource.poll()`:
   - dopóki walidacja nie przeszła w tym uruchomieniu: `status_names()` i `find_unknown_statuses(config.statuses, …)`; nieznane nazwy → `SourceFailure(CONFIG, format_unknown_statuses(...))` **przed** jakimkolwiek wyszukiwaniem (Supervisor zatrzymuje wtedy źródło do restartu, §11); błąd sieci albo `auth` przy pobieraniu statusów → ten błąd, walidacja ponowiona przy następnej próbie. Po udanej walidacji kolejne odczyty jej nie powtarzają;
   - `search(build_jql(config.statuses))`, `parse_issues`, `build_jira_data`;
   - na końcu, tuż przed zwrotem i bez `await` po drodze, `announce_new_items(seen, events, "jira", [(key, summary) …])` dla **wszystkich** ticketów z wyszukiwania (nie tylko przyciętych). Supervisor publikuje temat w tym samym kroku pętli;
   - `interval()` → `config.interval_s`.
9. `core/privacy.py`: `COUNTERS["jira"]` = suma wartości `counts` (liczba ticketów, §6).
10. `api/schema.py`: `TOPIC_MODELS["jira"] = JiraData`; `protocol/schema.json` wygenerowany ponownie.
11. `app.py` (zwarty blok): gdy `config.jira` jest ustawione: brak `secrets.jira` → `StartupError("Brak sekcji jira w secrets.yaml")` (obrona, zwykle łapie to już `load_secrets`); `self.jira_client = JiraClient(self.new_http_client(), api_url=config.jira.api_url, credentials=secrets.jira)`; `supervisor.add(JiraSource(self.jira_client, config.jira, max_items=config.api.max_items, seen=self.seen, events=self.events))`. Bez sekcji: `self.jira_client = None` i `store.register("jira", disabled_reason="Brak sekcji jira w config.yaml")`.
12. `doctor.check_jira(config, secrets)`: bez `config.jira` → `[Check("Jira", True, "wyłączona (brak sekcji jira)")]`; bez `secrets.jira` → `[Check("Jira", False, "pominięto: brak poświadczeń z secrets.yaml")]`. Inaczej, na własnym kliencie `make_http_client()` (zamkniętym po sprawdzeniu), dwie pozycje: `Jira: statusy` (✔ `{n} nazw z jira.statuses istnieje`, ✘ z komunikatem `format_unknown_statuses` albo `SourceFailure.message`) i `Jira` (✔ `{liczba ticketów} ticketów, API: {api_url}`, ✘ z `SourceFailure.message`). `run_checks` wywołuje ją po `check_weather`, gdy config się wczytał.

**Testy akceptacyjne:**
- `build_jql(["Draft", "To Dev", "In Dev"])` daje dokładny napis z wymagania 1; `build_jql(['A"B'])` zawiera `"A\"B"`.
- `search` (respx): jedna strona → lista; dwie strony (`nextPageToken: "t2"`, potem bez tokenu) → body drugiego zapytania ma `"nextPageToken": "t2"`, wynik z obu stron; ciało pierwszego zapytania dokładnie jak w wymaganiu 2; strona z `isLast: true` i tokenem → koniec; nieskończone tokeny → najwyżej `MAX_PAGES` zapytań.
- **`api_base` dla tokenu z zakresami:** `JiraClient` z `api_url=GATEWAY` wysyła `POST {GATEWAY}/rest/api/3/search/jql` i `GET {GATEWAY}/rest/api/3/status`; żadne zapytanie nie idzie na `SITE` (route'y tylko dla `GATEWAY`, `assert_all_mocked`); `url` ticketów w temacie to `https://demo.atlassian.net/browse/DEMO-101`; `check_jira` z takim configiem pokazuje `API: {GATEWAY}`. Bez `api_base` zapytania idą na `SITE`.
- Uwierzytelnianie: nagłówek `Authorization` to `Basic base64("ktos@example.invalid:test-token-jira-123")`; 401 → `AUTH`, komunikat `Jira: HTTP 401, sprawdź jira w secrets.yaml; token z zakresami wymaga jira.api_base z api.atlassian.com`; ciało odpowiedzi `SEKRET` nie trafia do komunikatu.
- `status_names` z listą, w której `To Dev` występuje dwa razy, i wpisem bez `name` → `To Dev` raz, wpis pominięty.
- **Walidacja nazw statusów:** `find_unknown_statuses(["Draft", "To Dev", "In Dev"], ALL_STATUSES) == []`; `["ToDev"]` → `[UnknownStatus("ToDev", ["To Dev"])]`; `["in dev"]` → nieznana z podpowiedzią `In Dev`; `["Zzz"]` → `suggestions == []`; `format_unknown_statuses` dla `ToDev` i `Zzz` daje dokładny napis z wymagania 5.
- `JiraSource` ze `statuses=["Draft", "ToDev"]`: `poll()` rzuca `SourceFailure(CONFIG)` z `"ToDev" (najbliższe: "To Dev")`, route wyszukiwania nie został wywołany (`route.called is False`); pod `Supervisor` (wzór `tests/core/test_supervisor.py`) temat ma `error.kind == "config"`, a zadanie źródła się kończy (bez ponowień; route `/status` wywołany raz). W komunikacie nie ma pól z odpowiedzi `/status` poza nazwami (np. `description: "SEKRET"` z fixture'a nie trafia do komunikatu).
- `JiraSource` z poprawnymi nazwami: pierwsze `poll()` wywołuje `/status` raz, drugie już nie; 503 na `/status` przy pierwszym `poll()` → `NETWORK`, a następne `poll()` znów pyta o statusy.
- Parser: ticket z `priority: null` → `priority is None`; `updated` `2026-09-29T10:21:00.000+0200` → `updated_at` `2026-09-29T10:21:00+02:00`; brak `fields.status` z wartością `SEKRET` w innym polu → `INTERNAL` z nazwą klasy, bez `SEKRET`.
- `build_jira_data` z 25 ticketami (10 `In Dev`, 15 `To Dev`) i `max_items=20` → 20 pozycji w `issues`, `counts == {"Draft": 0, "To Dev": 15, "In Dev": 10}`.
- **Review Focus 4:** te 25 ticketów jako stan tematu, `PrivacyGate(show_counts=True).project_topic("jira", …, active=False)` → `data == {"count": 25}`; z `show_counts=False` → `data is None`; dla stanu z `SEKRET` w `summary`, `key`, `project`, nazwie statusu (także jako klucz `counts`) i `url` po projekcji nie ma `SEKRET` w `model_dump_json()`.
- `new_item`: pierwszy `poll()` na pustym `SeenStore` → brak zdarzeń; drugi z jednym nowym ticketem → `new_item {topic: "jira", id: "DEMO-102", title: <summary>}`; nowy ticket spoza pierwszych `max_items` też ogłoszony; projekcja tego zdarzenia przy blokadzie → `{topic: "jira", count: 1}`.
- Daemon: `make_daemon(..., jira=jira_config(), secrets=Secrets(jira=CREDENTIALS), http_factory=licznik)` → fabryka wywołana raz (bez pogody), `daemon.jira_client` ustawiony, temat `jira` zarejestrowany; bez sekcji `jira` → temat `disabled`, `jira_client is None`; z sekcją `jira` i `Secrets()` → `StartupError`.
- Doctor (respx, `DESKSTATION_CONFIG_DIR` na `tmp_path`): poprawne statusy i wyniki → dwie pozycje ✔; `ToDev` → `Jira: statusy` ✘ z podpowiedzią; 401 → obie ✘ z komunikatem `auth`; bez sekcji → jedna pozycja ✔ „wyłączona”.

- [ ] **Krok 1:** Napisz fixture'y i testy akceptacyjne; uruchom: nie przechodzą z powodu braku modułów.
- [ ] **Krok 2:** Zaimplementuj klienta, źródło, licznik w bramce, model w schemacie, blok w `app.py`, `check_jira`.
- [ ] **Krok 3:** `uv run deskstation schema > protocol/schema.json`.
- [ ] **Krok 4:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 5:** Commit: `feat(jira): temat jira z walidacją nazw statusów`.

---

### Zadanie 4: Akcje Jiry i `branch.open_ticket`

Ścieżka Jira, część 2. Po Zadaniu 3. Równolegle z Zadaniem 6.

**Files:**
- Create: `src/deskstation/actions/jira.py`, `tests/actions/test_jira_actions.py`
- Modify: `src/deskstation/integrations/jira.py` (`transitions`, `transition`), `tests/helpers/jira_fixtures.py` (`transitions_body`), `src/deskstation/app.py` (rejestracja akcji w bloku Jiry), `src/deskstation/doctor.py` (`check_dev_repo`, linia w `run_checks`)

**Interfaces:**
- Consumes: `JiraClient`, `issue_url`, `SERVICE` (Zadanie 3); `ResourceNotFound` (Zadanie 2); `TICKET_KEY_PATTERN`, `branch_ticket`, `dev_branch`, `parse_bitbucket_remote` (Zadanie 2); `git.current_branch`, `git.remote_url`, `GitError` (Zadanie 2); `RecordingOpener` (fundament); `UrlOpener`, `LaunchError` (fundament); `ActionRegistry.register`, `ActionError`; `Supervisor.refresh`; `JiraConfig`, `BranchConfig.pattern`, `Config.dev_repo` (Zadanie 1).
- Produces:
  - `JiraClient.transitions(key: str) -> list[dict[str, Any]]` (surowe wpisy `transitions` z odpowiedzi), `JiraClient.transition(key: str, transition_id: str) -> None`.
  - `deskstation.actions.jira.register_jira_actions(registry: ActionRegistry, *, client: JiraClient, config: JiraConfig, branch: BranchConfig, dev_repo: Path | None, opener: UrlOpener, supervisor: Supervisor) -> None`; rejestruje `jira.open`, `jira.transitions`, `jira.transition`, `branch.open_ticket`.
  - `async deskstation.doctor.check_dev_repo(config: Config) -> Check`.
  - `tests.helpers.jira_fixtures.transitions_body(*items: tuple[str, str, str]) -> dict[str, Any]` (`(id, name, to_status)`).

**Wymagania:**
1. `JiraClient.transitions(key)`: `GET {api_url}/rest/api/3/issue/{key}/transitions` przez `request_json` (404 → `ResourceNotFound`). `JiraClient.transition(key, transition_id)`: `POST` na ten sam adres z body dokładnie `{"transition": {"id": transition_id}}` (Jira odpowiada 204).
2. Parametry (pydantic, `extra="forbid"`):
   - `jira.open`: `key` pasujący do `TICKET_KEY_PATTERN`, najwyżej 32 znaki;
   - `jira.transitions`: `key` pasujący do `TICKET_KEY_PATTERN` albo równy `"@branch"`;
   - `jira.transition`: `key` jak wyżej, `transition_id` pasujący do `^\d{1,10}$`;
   - `branch.open_ticket`: bez parametrów.
   Zły parametr → `invalid_params` z rejestru, zanim cokolwiek wyjdzie na zewnątrz.
3. `"@branch"` → `branch_ticket(dev_repo, branch.pattern)` (błędy `unavailable`, `failed`, `no_ticket_in_branch` z Zadania 2). Wynik zawiera rozwiązany klucz.
4. `jira.open {key}` → `opener.open(issue_url(config.site, key))`, wynik `{}`. Klucz nie musi być w temacie (URL powstaje z configu i zwalidowanego klucza, §9). `LaunchError` → `ActionError("failed", str(exc))`.
5. `jira.transitions {key}` → `client.transitions(key)`; gdy `config.transitions_allowed` niepuste, zostają tylko przejścia, których `name` jest na liście (decyzja 3). Wynik dokładnie `{"key": key, "transitions": [{"id": …, "name": …, "to_status": <to.name>} …]}` w kolejności z odpowiedzi.
6. `jira.transition {key, transition_id}`: pobiera przejścia jak w wymaganiu 5 (z filtrem); brak `transition_id` na tej liście → `ActionError("not_found", f"Jira: przejście {transition_id} nie jest dostępne dla {key}")` bez `POST`; inaczej `client.transition`, potem `supervisor.refresh("jira")`, wynik `{"key": key, "status": <to_status wybranego przejścia>}`.
7. Mapowanie błędów w akcjach Jiry: `ResourceNotFound` → `ActionError("not_found", f"Jira: nie ma ticketu {key} albo brak do niego dostępu")`; każdy inny `SourceFailure` → `ActionError("failed", exc.message)`. Żaden `SourceFailure` nie dochodzi do rejestru (inaczej klient dostałby „nieoczekiwany błąd”).
8. `branch.open_ticket` → `branch_ticket(...)`, potem to samo co `jira.open`; wynik `{"key": <klucz>}` (decyzja 1).
9. `app.py`: w bloku Jiry `register_jira_actions(self.registry, client=self.jira_client, config=config.jira, branch=config.branch, dev_repo=config.dev_repo, opener=self.opener, supervisor=self.supervisor)`. Bez sekcji `jira` akcje nie są rejestrowane (`unknown_action`, jak „Nieznany temat” dla wyłączonego tematu w M1).
10. `doctor.check_dev_repo(config)` (pozycja `dev_repo`): brak `dev_repo` → ✔ `brak dev_repo w config.yaml (akcje branch.* i "@branch" niedostępne)`; `GitError` → ✘ z komunikatem; inaczej ✔ z `gałąź {b}, ticket {klucz albo "brak"}, origin: {ws}/{repo}` (albo `origin poza Bitbucketem`). Gdy `config.bitbucket` jest ustawione, a origin jest poza Bitbucketem albo go brak → ✘ (bo `branch.open_pr` nie zadziała). Wywoływana w `run_checks` zaraz po `check_jira`.

**Testy akceptacyjne** (respx, `RecordingOpener`, prawdziwy `ActionRegistry` z `active=True`, repo gita w `tmp_path`):
- `jira.open {"key": "DEMO-101"}` → `opener.urls == ["https://demo.atlassian.net/browse/DEMO-101"]`, wynik `{}`; z `api_base=GATEWAY` adres nadal na `SITE`.
- **Review Focus 5 (parametr):** `jira.open` i `jira.transitions` z `DEMO-1/../x`, `DEMO-1?x=1`, `demo-1`, `""`, `@Branch` → `invalid_params`; żadnego zapytania (route'y niewywołane) i `opener.urls == []`.
- `jira.transitions {"key": "DEMO-101"}` z odpowiedzią z dwoma przejściami → dokładny wynik z wymagania 5; z `transitions_allowed=["To Test"]` zostaje tylko to przejście; ticket 404 → `not_found` z komunikatem z wymagania 7; 503 → `failed` z `Jira: HTTP 503`; ciało odpowiedzi `SEKRET` nie trafia do komunikatu.
- `jira.transitions {"key": "@branch"}` na repo z gałęzią `DEMO-101-opis` → `key == "DEMO-101"` i zapytanie na `/issue/DEMO-101/transitions`; na gałęzi `main` → `no_ticket_in_branch`; `dev_repo=None` → `unavailable`.
- `jira.transition {"key": "DEMO-101", "transition_id": "31"}` → `POST` z body dokładnie `{"transition": {"id": "31"}}`, wynik `{"key": "DEMO-101", "status": "To Test"}`, `supervisor.refresh` wywołane dla `jira` (atrapa albo sprawdzenie, że zdarzenie budzenia tematu jest ustawione); `transition_id` spoza listy albo odfiltrowany przez `transitions_allowed` → `not_found`, `POST` niewywołany; `transition_id: "abc"` → `invalid_params`.
- `branch.open_ticket` na gałęzi `DEMO-101-opis` → otwarty `https://demo.atlassian.net/browse/DEMO-101`, wynik `{"key": "DEMO-101"}`; na `main` → `no_ticket_in_branch`, nic nie otwarte; `RecordingOpener.error = LaunchError(...)` → `failed`.
- Przez `ClientHub`/HTTP: `POST /api/v1/actions/branch.open_ticket` na gałęzi bez klucza → HTTP 404 z `code: "no_ticket_in_branch"` (wzór testów `tests/api/test_server.py`).
- Daemon z sekcją `jira` → `registry.names()` zawiera cztery akcje; bez sekcji → żadnej z nich.
- `check_dev_repo`: trzy warianty z wymagania 10 (brak, repo z gałęzią i originem Bitbucketa, katalog bez repo) oraz ✘ dla originu GitHuba przy włączonym `bitbucket`.

- [ ] **Krok 1:** Napisz testy akceptacyjne; uruchom: nie przechodzą z powodu braku `register_jira_actions` i metod klienta.
- [ ] **Krok 2:** Zaimplementuj metody klienta, akcje, rejestrację w `app.py`, `check_dev_repo`.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `feat(jira): akcje jira.open, jira.transitions, jira.transition i branch.open_ticket`.

---

### Zadanie 5: Temat `bitbucket`

Ścieżka Bitbucket, część 1. Po Zadaniach 1 i 2. Równolegle z Zadaniem 3.

**Files:**
- Create: `src/deskstation/integrations/bitbucket.py`, `src/deskstation/sources/bitbucket.py`, `tests/helpers/bitbucket_fixtures.py`, `tests/integrations/test_bitbucket.py`, `tests/sources/test_bitbucket.py`, `tests/test_doctor_bitbucket.py`
- Modify: `src/deskstation/core/privacy.py` (`COUNTERS`), `src/deskstation/api/schema.py` (`TOPIC_MODELS`), `protocol/schema.json` (wygenerowany), `src/deskstation/app.py` (blok Bitbucketa), `src/deskstation/doctor.py` (`check_bitbucket`, linia w `run_checks`)

**Interfaces:**
- Consumes: `request_json`, `next_page_url`, `ResourceNotFound` (Zadanie 2); `announce_new_items` (fundament); `AtlassianCredentials.basic_auth()`, `Secrets`, `BitbucketConfig` (Zadanie 1); `PollingSource`, `SourceFailure`; `Daemon.new_http_client()`, `Daemon.seen`, `Daemon.events`, `Config.api.max_items`.
- Produces:
  - `deskstation.integrations.bitbucket`: `API = "https://api.bitbucket.org/2.0"`, `WEB = "https://bitbucket.org"`, `SERVICE = "Bitbucket"`, `AUTH_HINT = "sprawdź bitbucket w secrets.yaml (token API z zakresami Bitbucketa)"`, `REVIEW_FIELDS = "+values.participants,+values.reviewers"`, `MAX_PAGES = 20`; `bbql_string(value: str) -> str` (w cudzysłowach, `\` i `"` poprzedzone `\`); `pr_url(workspace: str, repo: str, number: int) -> str` (`f"{WEB}/{workspace}/{repo}/pull-requests/{number}"`); `new_pr_url(workspace: str, repo: str, branch: str) -> str`; `class BitbucketClient` z konstruktorem `BitbucketClient(http: httpx.AsyncClient, *, credentials: AtlassianCredentials)` i metodami `async user_uuid() -> str`, `async review_prs(workspace: str, repo: str, uuid: str) -> list[dict[str, Any]]`.
  - `deskstation.sources.bitbucket`: `MyState = Literal["none", "approved", "changes_requested"]`; `BitbucketReview(id: str, repo: str, number: int, title: str, author: str | None, source_branch: str, destination_branch: str, url: str, created_at: datetime, updated_at: datetime, draft: bool, my_state: MyState, approvals: int, reviewers_count: int, comment_count: int)`; `BitbucketData(reviews: list[BitbucketReview])`; `my_state(participants: list[dict[str, Any]], uuid: str) -> MyState`; `parse_reviews(raw: list[dict[str, Any]], *, workspace: str, repo: str, uuid: str) -> list[BitbucketReview]`; `class BitbucketSource(PollingSource)` z `topic = "bitbucket"` i konstruktorem `BitbucketSource(client: BitbucketClient, config: BitbucketConfig, *, max_items: int, seen: SeenStore, events: EventBus)`.
  - `Daemon.bitbucket_client: BitbucketClient | None` (Zadanie 6 rejestruje na nim akcje).
  - `async deskstation.doctor.check_bitbucket(config: Config, secrets: Secrets | None) -> list[Check]`.
  - `tests.helpers.bitbucket_fixtures`: `WORKSPACE = "demo-ws"`, `REPOS = ["alpha", "beta"]`, `MY_UUID = "{11111111-1111-1111-1111-111111111111}"`, `OTHER_UUID = "{22222222-2222-2222-2222-222222222222}"`, `CREDENTIALS` (`ktos@example.invalid`, `test-token-bb-123`), `user_body(uuid: str = MY_UUID) -> dict[str, Any]`, `pull_request(number: int, *, title: str = f"Tytuł PR {number}", participants: list[dict[str, Any]] | None = None, reviewers: int = 1, updated_on: str = "2026-09-29T08:00:00.123456+00:00", draft: bool = False, comment_count: int = 0) -> dict[str, Any]`, `participant(uuid: str, *, approved: bool = False, state: str | None = None) -> dict[str, Any]`, `pr_page(values: list[dict[str, Any]], next_url: str | None = None) -> dict[str, Any]`, `bitbucket_config(**overrides: Any) -> BitbucketConfig`.

**Wymagania:**
1. `user_uuid()`: `GET {API}/user`, pole `uuid` (napis z klamrami, jak zwraca API); brak albo zły typ → `SourceFailure(INTERNAL, f"Bitbucket: nieoczekiwany kształt odpowiedzi ({type(exc).__name__})")`.
2. `review_prs(workspace, repo, uuid)`: `GET {API}/repositories/{workspace}/{repo}/pullrequests` z parametrami przekazanymi jako parametry `httpx` (nie sklejanymi w napis): `q = f'reviewers.uuid={bbql_string(uuid)} AND state="OPEN"'` (dla `MY_UUID` dokładnie `reviewers.uuid="{11111111-1111-1111-1111-111111111111}" AND state="OPEN"`), `fields = REVIEW_FIELDS`, `pagelen = 50`. Kolejne strony: `next_page_url(body.get("next"), prefix=f"{API}/", service=SERVICE)`, adres użyty bez zmian, najwyżej `MAX_PAGES` stron. Wynik: połączone `values`. `request_json` z `service=f"Bitbucket {workspace}/{repo}"` (slug z configu w komunikacie błędu), `auth_hint=AUTH_HINT`.
3. `my_state`: dokładnie reguła z §7.5, sprawdzana w tej kolejności; tylko wpis, którego `user.uuid == uuid`; brak wpisu albo brak `participants` → `none`.
4. `parse_reviews`: `id = f"{repo}#{number}"` (slug z configu), `number = id` z odpowiedzi, `title`, `author = author.display_name` albo `None`, `source_branch = source.branch.name`, `destination_branch = destination.branch.name`, `url = pr_url(workspace, repo, number)` (budowany z configu, nie brany z `links` odpowiedzi), `created_at`/`updated_at` z `created_on`/`updated_on` przeliczone na `Europe/Warsaw`, `draft` (brak → `False`), `my_state`, `approvals` = liczba wpisów `participants` z `approved: true`, `reviewers_count = len(reviewers)` (brak → 0), `comment_count` (brak → 0). Brak wymaganego pola albo zły typ → `INTERNAL` z nazwą klasy, bez treści.
5. `BitbucketSource.poll()`:
   - `uuid` z `user_uuid()` przy pierwszym udanym odczycie, potem z pamięci;
   - repo po kolei z `config.repos`; błąd któregokolwiek repo przerywa cały odczyt tym błędem (temat zostaje `stale` z poprzednimi danymi, nigdy częściowa lista). 404 jednego repo to `ResourceNotFound` (`config`), więc źródło staje do restartu (decyzja 5);
   - `reviews` ze wszystkich repo posortowane po `updated_at` malejąco, przycięte do `max_items`;
   - na końcu, bez `await` po drodze, `announce_new_items(seen, events, "bitbucket", [(id, title) …])` dla wszystkich PR-ów (nie tylko przyciętych);
   - `interval()` → `config.interval_s`.
6. `core/privacy.py`: `COUNTERS["bitbucket"]` = `len(reviews)` (liczba PR-ów w temacie, §6).
7. `api/schema.py`: `TOPIC_MODELS["bitbucket"] = BitbucketData`; `protocol/schema.json` wygenerowany ponownie.
8. `app.py` (zwarty blok): gdy `config.bitbucket`: brak `secrets.bitbucket` → `StartupError("Brak sekcji bitbucket w secrets.yaml")`; `self.bitbucket_client = BitbucketClient(self.new_http_client(), credentials=secrets.bitbucket)`; `supervisor.add(BitbucketSource(...))`. Bez sekcji: `self.bitbucket_client = None`, `store.register("bitbucket", disabled_reason="Brak sekcji bitbucket w config.yaml")`.
9. `doctor.check_bitbucket(config, secrets)`: bez `config.bitbucket` → `[Check("Bitbucket", True, "wyłączony (brak sekcji bitbucket)")]`; bez `secrets.bitbucket` → `[Check("Bitbucket", False, "pominięto: brak poświadczeń z secrets.yaml")]`; inaczej jedna pozycja `Bitbucket`: ✔ `{n} PR do review w {m} repo` albo ✘ z `SourceFailure.message` (np. `Bitbucket demo-ws/beta: HTTP 404`). Na własnym kliencie `make_http_client()`, wywoływana w `run_checks` tuż przed `check_service` (po scaleniu ścieżek kolejność: Jira, `dev_repo`, Bitbucket).

**Testy akceptacyjne:**
- **Review Focus 3:** zapytanie z `review_prs` ma w surowym query `fields=%2Bvalues.participants%2C%2Bvalues.reviewers`, a `request.url.params["fields"] == "+values.participants,+values.reviewers"`; `params["q"]` dokładnie jak w wymaganiu 2; `params["pagelen"] == "50"`.
- Paginacja: strona 1 z `next` = `https://api.bitbucket.org/2.0/repositories/demo-ws/alpha/pullrequests?page=2&…` → drugie zapytanie dokładnie na ten adres, wynik z obu stron.
- **Review Focus 2 (źródło):** `next` = `https://evil.example/steal` → `SourceFailure(INTERNAL)`, route na `evil.example` niewywołany (zamockowany tylko po to, żeby to sprawdzić), temat bez częściowych danych.
- `my_state`: nasz uczestnik z `approved: true` → `approved`; z `state: "changes_requested"` → `changes_requested`; z `approved: true` i `state: "changes_requested"` → `approved` (kolejność reguł §7.5); tylko inny uczestnik z `approved: true` → `none`; `participants` brak → `none`.
- Parser: `id == "alpha#7"`, `url == "https://bitbucket.org/demo-ws/alpha/pull-requests/7"` także gdy `links.html.href` w odpowiedzi wskazuje gdzie indziej; `approvals` liczy wszystkich zatwierdzających; brak `draft` i `comment_count` → `False` i 0; `updated_on` z mikrosekundami i `+00:00` → czas w `Europe/Warsaw`; zły kształt z `SEKRET` → `INTERNAL` bez `SEKRET`.
- `BitbucketSource`: dwa repo, PR-y z różnymi `updated_on` → jedna lista posortowana malejąco; `max_items=1` → jeden PR w temacie, ale `new_item` dla nowego PR-a spoza przycięcia nadal emitowany; `/user` wywołany raz przy dwóch odczytach; `alpha` 200 i `beta` 503 → `NETWORK` z `Bitbucket demo-ws/beta: HTTP 503`; `beta` 404 → `CONFIG` z `Bitbucket demo-ws/beta: HTTP 404`; 401 → `AUTH` z podpowiedzią z `AUTH_HINT`; ciało odpowiedzi `SEKRET` nigdy w komunikacie.
- `new_item`: pierwszy odczyt → brak zdarzeń; nowy PR → `{topic: "bitbucket", id: "alpha#8", title: …}`; siedem nowych naraz → `{topic: "bitbucket", count: 7}`.
- Bramka: stan z trzema PR-ami z `SEKRET` w tytule, autorze, gałęziach i `url` → `project_topic("bitbucket", …, active=False)` daje `data == {"count": 3}` i brak `SEKRET`; `show_counts=False` → `data is None`.
- Daemon: sekcja `bitbucket` z sekretami → fabryka HTTP wywołana raz, `bitbucket_client` ustawiony, temat zarejestrowany; bez sekcji → `disabled`; bez `secrets.bitbucket` → `StartupError`.
- Doctor: ✔ z liczbą PR-ów; 404 repo → ✘ z nazwą repo; bez sekcji → ✔ „wyłączony”.

- [ ] **Krok 1:** Napisz fixture'y i testy akceptacyjne; uruchom: nie przechodzą z powodu braku modułów.
- [ ] **Krok 2:** Zaimplementuj klienta, źródło, licznik, model w schemacie, blok w `app.py`, `check_bitbucket`.
- [ ] **Krok 3:** `uv run deskstation schema > protocol/schema.json`.
- [ ] **Krok 4:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 5:** Commit: `feat(bitbucket): temat bitbucket z my_state`.

---

### Zadanie 6: `bitbucket.open`, `branch.open_pr` i `doctor --discover-repos`

Ścieżka Bitbucket, część 2. Po Zadaniu 5. Równolegle z Zadaniem 4.

**Files:**
- Create: `src/deskstation/actions/bitbucket.py`, `tests/actions/test_bitbucket_actions.py`, `tests/test_discover_repos.py`
- Modify: `src/deskstation/integrations/bitbucket.py` (`open_prs_for_branch`, `workspace_repos`, `reviewed_since`), `tests/helpers/bitbucket_fixtures.py` (strony listy repo), `src/deskstation/app.py` (rejestracja akcji w bloku Bitbucketa), `src/deskstation/doctor.py` (`check_repo_discovery`, parametr `run_checks`), `src/deskstation/cli.py` (flaga `doctor --discover-repos`)

**Interfaces:**
- Consumes: `BitbucketClient`, `API`, `pr_url`, `new_pr_url`, `bbql_string`, `SERVICE`, `AUTH_HINT` (Zadanie 5); `request_json`, `next_page_url` (Zadanie 2); `dev_branch`, `dev_remote`, `BitbucketRemote` (Zadanie 2); `RecordingOpener` (fundament); `UrlOpener`, `LaunchError` (fundament); `StateStore.get`; `ActionRegistry`, `ActionError`; `make_http_client` (fundament).
- Produces:
  - `BitbucketClient.open_prs_for_branch(workspace: str, repo: str, branch: str) -> list[int]`, `BitbucketClient.workspace_repos(workspace: str) -> list[str]`, `BitbucketClient.reviewed_since(workspace: str, repo: str, uuid: str, since: datetime) -> bool`.
  - `deskstation.actions.bitbucket.register_bitbucket_actions(registry: ActionRegistry, *, client: BitbucketClient, store: StateStore, dev_repo: Path | None, opener: UrlOpener) -> None`; rejestruje `bitbucket.open`, `branch.open_pr`.
  - `async deskstation.doctor.check_repo_discovery(config: Config, secrets: Secrets | None, *, now: datetime | None = None) -> Check` (nazwa inna niż parametr `discover_repos`, żeby go nie przesłaniać).
  - `async deskstation.doctor.run_checks(*, discover_repos: bool = False) -> list[Check]`; `deskstation doctor --discover-repos`.

**Wymagania:**
1. `bitbucket.open {id}`: `id` pasujący do `^[A-Za-z0-9][A-Za-z0-9_.-]*#\d{1,10}$`, inaczej `invalid_params`. Szuka w `store.get("bitbucket").data["reviews"]` (także przy stanie `stale`) wpisu o tym `id`; brak tematu, danych albo wpisu → `ActionError("not_found", f"Nie ma PR {id} w temacie bitbucket")`. Otwiera `url` z tematu przez `opener.open`, wynik `{}`. `LaunchError` → `failed`.
2. `open_prs_for_branch`: `GET {API}/repositories/{ws}/{repo}/pullrequests` z `q = f'source.branch.name={bbql_string(branch)} AND state="OPEN"'`; zwraca numery `id` z pierwszej strony w kolejności odpowiedzi. `service=f"Bitbucket {ws}/{repo}"`.
3. `branch.open_pr` (bez parametrów): `dev_branch(dev_repo)` i `dev_remote(dev_repo)` (błędy z Zadania 2); `open_prs_for_branch`; jest PR → otwiera `pr_url(ws, repo, pierwszy)`, wynik `{"id": f"{repo}#{nr}"}`; nie ma → otwiera `new_pr_url(ws, repo, branch)`, wynik `{"id": None}` (decyzja 1). `ResourceNotFound` (repo z originu nie istnieje albo brak dostępu) → `ActionError("not_found", f"Bitbucket: nie ma repo {ws}/{repo} albo brak do niego dostępu")`; inny `SourceFailure` → `failed` z `exc.message`.
4. `new_pr_url(ws, repo, branch)`: `f"{WEB}/{ws}/{repo}/pull-requests/new?" + urlencode({"source": branch})`, np. `("demo-ws", "alpha", "feature/DEMO-1-x")` → `https://bitbucket.org/demo-ws/alpha/pull-requests/new?source=feature%2FDEMO-1-x`.
5. `app.py`: w bloku Bitbucketa `register_bitbucket_actions(self.registry, client=self.bitbucket_client, store=self.store, dev_repo=config.dev_repo, opener=self.opener)`. Bez sekcji akcje nie są rejestrowane.
6. `workspace_repos(workspace)`: `GET {API}/repositories/{workspace}` z `pagelen=100`, `fields="values.slug,next"`; strony przez `next_page_url`; najwyżej 50 stron; wynik: slugi.
7. `reviewed_since(workspace, repo, uuid, since)`: `GET {API}/repositories/{workspace}/{repo}/pullrequests` z parametrami w tej kolejności: `("q", f'reviewers.uuid={bbql_string(uuid)} AND updated_on > {since:%Y-%m-%dT%H:%M:%S}+00:00')` (data w UTC, bez cudzysłowów: decyzja 4), `("state", "OPEN")`, `("state", "MERGED")`, `("state", "DECLINED")`, `("pagelen", 1)`; wynik `True`, gdy `values` niepuste.
8. `check_repo_discovery(config, secrets, now=…)` (pozycja `Bitbucket: repo z review (30 dni)`): bez sekcji `bitbucket` → ✘ `pominięto: brak sekcji bitbucket w config.yaml`; bez `secrets.bitbucket` → ✘ `pominięto: brak poświadczeń z secrets.yaml`; `uuid` z `user_uuid()`; `since = now − 30 dni` (UTC); `reviewed_since` dla każdego repo z `workspace_repos`, najwyżej 4 zapytania naraz (`asyncio.Semaphore`), wyniki w kolejności alfabetycznej. ✔ `repo z review: alpha, beta; wszystkie w bitbucket.repos` albo ✔ `brak repo z review w 30 dniach`; ✘ `repo z review: alpha, gamma; brak w bitbucket.repos: gamma`. Błąd któregokolwiek zapytania → ✘ z `SourceFailure.message` (bez częściowej listy). Własny klient `make_http_client()`.
9. `run_checks(*, discover_repos=False)`: przy `True` na końcu listy dodatkowa pozycja z `check_repo_discovery`. `cli`: `doctor` ma flagę `--discover-repos` (`action="store_true"`, pomoc po polsku); `main(["doctor", "--discover-repos"])` przekazuje ją dalej, kod wyjścia jak dotąd z `print_checks`.

**Testy akceptacyjne** (respx, `RecordingOpener`, `ActionRegistry` z `active=True`, repo gita w `tmp_path`):
- `bitbucket.open {"id": "alpha#7"}` przy temacie z tym PR-em → otwarty `https://bitbucket.org/demo-ws/alpha/pull-requests/7`, wynik `{}`; przy temacie `stale` z tym PR-em też; `alpha#999` → `not_found`; temat `error` bez danych → `not_found`; `id` `alpha#7/../x`, `../alpha#7`, `alpha` → `invalid_params`, nic nie otwarte.
- `branch.open_pr` na repo z gałęzią `DEMO-101-opis` i originem `git@bitbucket.org:demo-ws/alpha.git`: odpowiedź z PR-em 42 → otwarty `https://bitbucket.org/demo-ws/alpha/pull-requests/42`, wynik `{"id": "alpha#42"}`, `params["q"] == 'source.branch.name="DEMO-101-opis" AND state="OPEN"'`; pusta odpowiedź → otwarty `https://bitbucket.org/demo-ws/alpha/pull-requests/new?source=DEMO-101-opis`, wynik `{"id": None}`; gałąź `feature/DEMO-1-x` → `source=feature%2FDEMO-1-x`; gałąź z `"` (np. `DEMO-1-a"b`) → w `q` `"DEMO-1-a\"b"`; origin GitHuba → `unavailable`, żadnego zapytania; odłączony HEAD → `unavailable`; 404 → `not_found`; 503 → `failed`.
- Daemon z sekcją `bitbucket` → `registry.names()` zawiera `bitbucket.open` i `branch.open_pr`; bez sekcji → żadnej.
- `workspace_repos`: dwie strony (`next` na `api.bitbucket.org`) → slugi z obu; `params["fields"] == "values.slug,next"`, `params["pagelen"] == "100"`.
- `reviewed_since` z `since = 2026-09-01 10:00 UTC`: `params["q"] == 'reviewers.uuid="{11111111-1111-1111-1111-111111111111}" AND updated_on > 2026-09-01T10:00:00+00:00'`, `params.get_list("state") == ["OPEN", "MERGED", "DECLINED"]`, `params["pagelen"] == "1"`.
- `check_repo_discovery` z `now` = `2026-10-01 12:00 UTC`, workspace z `alpha`, `beta`, `gamma`, trafienia w `alpha` i `gamma`, config `repos: [alpha, beta]` → ✘ z `brak w bitbucket.repos: gamma`; trafienia tylko w `alpha` → ✔; brak trafień → ✔ `brak repo z review w 30 dniach`; 429 na jednym repo → ✘ z komunikatem `rate_limit`; data w zapytaniach to `2026-09-01T12:00:00+00:00`.
- CLI: `build_parser().parse_args(["doctor", "--discover-repos"]).discover_repos is True`; `main(["doctor", "--discover-repos"])` z atrapą `run_checks` przekazuje `discover_repos=True`.

- [ ] **Krok 1:** Napisz testy akceptacyjne; uruchom: nie przechodzą z powodu braku `register_bitbucket_actions` i metod klienta.
- [ ] **Krok 2:** Zaimplementuj metody klienta, akcje, rejestrację w `app.py`, `check_repo_discovery`, `run_checks`, flagę CLI.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `feat(bitbucket): bitbucket.open, branch.open_pr i doctor --discover-repos`.

---

### Zadanie 7: Złożenie M2 i weryfikacja ręczna

Po scaleniu ścieżek Jira i Bitbucket. Test całego daemona z obiema integracjami, potem weryfikacja na prawdziwych usługach z użytkownikiem (jak zadanie 22 w M1).

**Files:**
- Create: `tests/test_app_atlassian.py`
- Modify: `protocol/schema.json` (wygenerowany po scaleniu), `docs/verification.md` (kolumna „Wynik” sekcji M2)

**Interfaces:**
- Consumes: wszystko z Zadań 1–6; `tests.test_app.make_daemon`, `tests.helpers.fake_dbus.export_desktop`, `tests.helpers.wait.wait_until`, `jira_fixtures`, `bitbucket_fixtures`, `RecordingOpener`.
- Produces: brak nowych interfejsów.

**Wymagania:**
1. Scalenie: w `app.py`, `core/privacy.py`, `api/schema.py`, `doctor.py` zostają bloki obu ścieżek; `protocol/schema.json` wygenerowany ponownie (`uv run deskstation schema > protocol/schema.json`), nie scalany ręcznie.
2. Test całego daemona (`tests/test_app_atlassian.py`, prywatna szyna DBus jak w `tests/test_app.py`, respx dla Jiry i Bitbucketa, `ChromeOpener` w `deskstation.app` podmieniony przez `monkeypatch` przed utworzeniem `Daemon` na fabrykę, która niezależnie od argumentów zwraca jeden wspólny `RecordingOpener`, więc nic nie uruchamia przeglądarki; podmiana `daemon.opener` po utworzeniu nie działa, bo akcje dostają opener przy rejestracji):
   - `jira` i `bitbucket` przechodzą do `ok`; `health.data.sources` zawiera oba;
   - fabryka HTTP wywołana dwa razy (bez pogody): każda integracja ma własnego klienta, a po `stop()` oba klienty są zamknięte;
   - `registry.names()` zawiera `jira.open`, `jira.transitions`, `jira.transition`, `branch.open_ticket`, `bitbucket.open`, `branch.open_pr`, `source.refresh`;
   - po blokadzie w atrapie logind snapshot WS ma `jira` = `{status: redacted, data: {count: <liczba ticketów>}}` i `bitbucket` = `{status: redacted, data: {count: <liczba PR-ów>}}`, bez żadnego `summary`, `title` ani `url` w surowym tekście wiadomości; `POST /api/v1/actions/jira.open` daje HTTP 423 `locked`, a `RecordingOpener.urls` jest puste;
   - po odblokowaniu `POST /api/v1/actions/bitbucket.open` z `id` z tematu otwiera URL PR-a.
3. Weryfikacja ręczna z użytkownikiem według sekcji „Weryfikacja ręczna” niżej; agent prosi o kroki U1–U4 i 1–13, nie wykonuje ich sam, nie czyta `~/.config/deskstation/` i wpisuje wyniki do `docs/verification.md`.

**Testy akceptacyjne:**
- Test z wymagania 2 przechodzi pięć razy pod rząd (`for i in 1 2 3 4 5; do uv run pytest tests/test_app_atlassian.py -q || break; done`), bo dotyczy prywatności przy blokadzie.
- `test_schema_file_is_current` przechodzi po scaleniu.
- `docs/verification.md`: każdy krok M2 ma na obu maszynach datę i ✔ albo opis problemu.

- [ ] **Krok 1:** Scal ścieżki, wygeneruj `protocol/schema.json`, pełny zestaw.
- [ ] **Krok 2:** Napisz `tests/test_app_atlassian.py`, uruchom pięć razy.
- [ ] **Krok 3:** Pełny zestaw (pytest, mypy, ruff check, ruff format --check).
- [ ] **Krok 4:** Commit: `test(app): daemon z Jirą i Bitbucketem przy blokadzie`.
- [ ] **Krok 5:** Weryfikacja ręczna z użytkownikiem (U1–U4, 1–13), wyniki w `docs/verification.md`.
- [ ] **Krok 6:** Commit: `docs(verification): wyniki weryfikacji M2`.

---

## Weryfikacja ręczna

Wykonuje użytkownik na obu maszynach docelowych (spec §2): najpierw na maszynie deweloperskiej, potem na pc30 po scaleniu M2 do `main`. Agenci piszą kod i uruchamiają testy na maszynie deweloperskiej. Agent podaje polecenia i zapisuje wyniki; nie czyta plików z `~/.config/deskstation/`. U1 (strona tokenów Atlassian) można zrobić w dowolnej przeglądarce.

Maszyna deweloperska: usługa z worktree etapu na czas weryfikacji, config z sekcjami tylko etapów już w `main` i M2 (kod bez danego etapu odrzuca jego sekcje jako nieznane klucze). Jeśli usługi tam jeszcze nie ma, najpierw config M1 według `docs/setup.md`.
```bash
cd <worktree gałęzi M2>
uv sync
uv run deskstation install-service
```
Po scaleniu M2 usługę instaluje się ponownie z głównego checkoutu: `cd ~/Pulpit/deskstation-daemon && uv sync && uv run deskstation install-service`.

pc30, po scaleniu M2 do `main`, ta sama lista:
```bash
git -C ~/Desktop/deskstationv2/daemon pull
cd ~/Desktop/deskstationv2/daemon && uv sync
# U2 i U3 dla tej maszyny, potem U4 (restart)
```
Polecenia `uv run deskstation …` niżej uruchamia się w repo tej maszyny (na maszynie deweloperskiej w worktree M2 albo po scaleniu w głównym checkoucie). Każda maszyna ma własny `config.yaml` i własny `secrets.yaml`.

### Kroki użytkownika przed weryfikacją

**U1. Tokeny Atlassian** (https://id.atlassian.com/manage-profile/security/api-tokens, zalogowany jako właściciel konta):
- Jira: „Create API token” (klasyczny) albo „Create API token with scopes” → aplikacja Jira, zakresy `read:jira-work`, `write:jira-work`, `read:jira-user`.
- Bitbucket: „Create API token with scopes” → aplikacja Bitbucket, zakresy `read:repository:bitbucket`, `read:pullrequest:bitbucket`, `read:user:bitbucket`.

**U2. `secrets.yaml`** na każdej maszynie (nie nadpisuje istniejącego pliku; te same tokeny skopiowane albo osobne dla każdej maszyny, do Twojego wyboru):
```bash
(umask 077 && touch ~/.config/deskstation/secrets.yaml) && chmod 600 ~/.config/deskstation/secrets.yaml
nano ~/.config/deskstation/secrets.yaml
```
Treść:
```yaml
jira:
  email: jakub.dudek@wfirma.pl
  api_token: <token Jira>
bitbucket:
  email: jakub.dudek@wfirma.pl
  api_token: <token Bitbucket z zakresami>
```

**U3. `config.yaml`** na każdej maszynie: dopisz z `config.example.yaml` sekcje `jira`, `bitbucket`, `dev_repo` (ścieżka tej maszyny), `branch` (`nano ~/.config/deskstation/config.yaml`). Przy tokenie Jiry z zakresami: `jira.api_base: https://api.atlassian.com/ex/jira/96696ad9-9908-44b8-9aa6-01b3952ff26d`.

**U4. Restart i podgląd:**
```bash
systemctl --user restart deskstation
uv run deskstation watch jira bitbucket     # w osobnym terminalu, zostaje do końca
```

### Lista kontrolna (tabela M2 w `docs/verification.md`)

| # | Krok | Oczekiwane |
|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje ✔, w tym `sekrety`, `Jira: statusy`, `Jira`, `dev_repo`, `Bitbucket` |
| 2 | `uv run deskstation doctor --discover-repos` | pozycja `Bitbucket: repo z review (30 dni)`; repo spoza configu dopisane do `bitbucket.repos` albo świadomie pominięte (zanotuj które) |
| 3 | `uv run deskstation state jira` i w Jirze wyszukiwanie `assignee = currentUser() AND status IN ("Draft", "To Dev", "In Dev") ORDER BY updated DESC` | te same klucze w tej samej kolejności (pierwsze 20), te same statusy; `counts` zgodne z liczbą wyników w Jirze |
| 4 | `uv run deskstation state bitbucket` i w Bitbuckecie „Pull requests → Reviewing” | te same PR-y dla repo z `bitbucket.repos`; `my_state` zgodny z tym, czy PR jest przez Ciebie zatwierdzony albo ma „Request changes” |
| 5 | W `config.yaml` tymczasowo `statuses: ["Draft", "ToDev", "In Dev"]`, `systemctl --user restart deskstation`, `uv run deskstation state jira`, `uv run deskstation doctor`; potem przywróć nazwę i zrestartuj | `error.kind = "config"`, komunikat z `"ToDev" (najbliższe: "To Dev")`; w `doctor` ✘ `Jira: statusy` z tym samym komunikatem; po przywróceniu `ok` |
| 6 | `uv run deskstation action jira.open '{"key": "<klucz z kroku 3>"}'` | Chrome otwiera ten ticket |
| 7 | `uv run deskstation action bitbucket.open '{"id": "<id z kroku 4>"}'` | Chrome otwiera ten PR |
| 8 | W `dev_repo` na gałęzi z kluczem ticketu: `uv run deskstation action branch.open_ticket` i `uv run deskstation action branch.open_pr` | otwiera się ticket z gałęzi; PR tej gałęzi albo strona „nowy PR” z wybraną gałęzią |
| 9 | Na testowym tickecie: `uv run deskstation action jira.transitions '{"key": "<klucz>"}'`, potem `uv run deskstation action jira.transition '{"key": "<klucz>", "transition_id": "<id>"}'`; na koniec cofnij przejście w Jirze | nowy status widoczny w Jirze (kryterium M2); zanotuj, po ilu sekundach `watch` pokazał nowy status w temacie `jira` (decyzja 6: do 60 s jest w normie) |
| 10 | `sleep 15; uv run deskstation action jira.open '{"key": "<klucz>"}' > /tmp/ds-m2-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-m2-locked.json` | w `watch` `jira` i `bitbucket` jako `redacted` z `{"count": N}` (N = liczba ticketów i PR-ów); akcja z `"code": "locked"`; nic się nie otworzyło |
| 11 | `read -rs T` (wklej pierwsze 12 znaków tokenu Jiry, Enter), `journalctl --user -u deskstation --since today \| grep -cF "$T"`; to samo dla tokenu Bitbucketa; `unset T` | `0` dla obu |
| 12 | `chmod 644 ~/.config/deskstation/secrets.yaml && systemctl --user restart deskstation; sleep 2; systemctl --user status deskstation`, potem `chmod 600 ~/.config/deskstation/secrets.yaml && systemctl --user restart deskstation` | przy 644 usługa `failed`, w logu `ma uprawnienia 644; wymagane 600`; po 600 `active` |
| 13 | (gdy się zdarzy w trakcie weryfikacji) nowy ticket przypisany do Ciebie albo dodanie Cię jako recenzenta | w `watch` zdarzenie `new_item` z `topic: jira` albo `bitbucket` w ciągu jednego interwału (60 s / 120 s) |

**Gdy `doctor` albo temat pokaże „nieoczekiwany kształt odpowiedzi”:** na maszynie deweloperskiej (tam agent ma worktree, więc pliki nie przechodzą między maszynami) zapisz prawdziwą odpowiedź poza repo i daj agentowi tylko wersję zanonimizowaną, którą sam przejrzysz:
```bash
mkdir -p ~/deskstation-nagrania && chmod 700 ~/deskstation-nagrania
read -r E; read -rs T        # e-mail i token (Jira albo Bitbucket)
curl -s -u "$E:$T" -H 'Content-Type: application/json' -X POST \
  -d '{"jql":"assignee = currentUser() AND status IN (\"In Dev\") ORDER BY updated DESC","fields":["summary","status","issuetype","priority","project","updated"],"maxResults":2}' \
  https://wfirma.atlassian.net/rest/api/3/search/jql > ~/deskstation-nagrania/jira-search.json
curl -s -u "$E:$T" "https://api.bitbucket.org/2.0/repositories/wfirma/wfirma/pullrequests?pagelen=2&fields=%2Bvalues.participants%2C%2Bvalues.reviewers" > ~/deskstation-nagrania/bitbucket-prs.json
unset E T
```
(Przy tokenie Jiry z zakresami zamiast `https://wfirma.atlassian.net` użyj adresu z `jira.api_base`.) Zanonimizowana wersja (tytuły, nazwiska, adresy, UUID-y zamienione na wartości jak w fixture'ach) trafia do `tests/helpers/*_fixtures.py` dopiero po Twoim przejrzeniu.

---

## Decyzje użytkownika (2026-10-01)

Wszystkie rekomendacje planu przyjęte. Miejsca w zadaniach, których dotyczą, mają dopisek „decyzja N”.

1. **`branch.open_ticket` i `branch.open_pr`:** w M2 akcje o tych nazwach, bez parametrów, z wynikiem `{key}` i `{id}` (`null` przy stronie nowego PR-a); M7 rejestruje makra wbudowane o tych samych `id`, każde z jednym krokiem `action` (spec §10.3).
2. **Walidacja `standup.{from,to}_status`:** w M7; M2 waliduje tylko `jira.statuses`.
3. **`jira.transitions_allowed`:** porównanie z nazwą przejścia (`name`); filtr działa też w `jira.transition`, przejście spoza listy daje `not_found` (spec §9).
4. **Data w zapytaniu `--discover-repos`:** bez cudzysłowów (`updated_on > 2026-09-01T12:00:00+00:00`), poprawione w spec §7.5.
5. **Repo z `bitbucket.repos` odpowiadające 404:** błąd `config`, temat `bitbucket` stoi do restartu (użytkownik potwierdził wprost; spec §7.5).
6. **Status po `jira.transition`:** może być widoczny dopiero przy następnym odczycie (do 60 s); przyjęte, sprawdzane w kroku 9 weryfikacji (spec §9).

## Sprzeczności i uwagi wobec specu i kodu M1

- §16 w wierszu M1 wymienia „config i sekrety”, ale M1 nie wczytuje `secrets.yaml` (plan M1 przeniósł to do M2). M2 to uzupełnia (Zadanie 1); w specu bez zmian.
- §7.5: cudzysłowy wokół daty w BBQL (decyzja 4, spec poprawiony).
- `api/server.py` mapuje nieznane kody błędów akcji na HTTP 502. M2 dodaje tylko `no_ticket_in_branch` → 404 (Zadanie 2). `unavailable` i `failed` zostają przy 502 jak w M1.
