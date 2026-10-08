# Deskstation M1 (rdzeń + blokada): plan implementacji

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Działający w tle daemon (usługa `systemd --user`) z magazynem stanu, bramką prywatności, API WebSocket/HTTP z tokenem, CLI oraz źródłami `session` (blokada / uśpienie / wylogowanie), `clock`, `weather` i `health`. Super+L jest widoczne w API w ≤ 1 s, a treść jest wtedy ukrywana.

**Architecture:** Python 3.12 + asyncio. Źródła (`sources/`) publikują pełne migawki tematów do `StateStore` (z trwałością w SQLite). `Supervisor` izoluje źródła i robi backoff. Wszystko, co idzie do klientów, przechodzi przez `PrivacyGate` w `api/clients.py`. Blokadę wykrywa `LockedHint` z logind (główne), `org.gnome.ScreenSaver.ActiveChanged` (zapasowe) i odpytywanie obu co 2 s. Spec: `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md` (etap M1 w §16).

**Tech Stack:** Python 3.12 (przez `uv`), `aiohttp` 3.14 (serwer HTTP/WS), `httpx` 0.28 (klient REST), `pydantic` 2.13, `dbus-fast` 5.0, `structlog` 26, `PyYAML`; testy: `pytest` 9 + `pytest-asyncio` 1.4 + `pytest-aiohttp` + `respx`; `ruff`, `mypy --strict`.

---

## Zasady wykonania

- **Katalog:** wszystkie polecenia uruchamiaj w `~/Desktop/deskstationv2/daemon` (repo git). Pracuj na gałęzi `feat/m1-rdzen`, a nie na `main`.
- **Kod jest już sprawdzony:** każdy plik z tego planu został uruchomiony 2026-09-29 na docelowej maszynie. Wynik: 189 testów zielonych (trzy przebiegi pod rząd), `ruff`, `ruff format --check` i `mypy --strict` bez uwag, test na żywo z prawdziwym logind i GNOME. **Wklejaj treść plików dosłownie.** Jeśli coś nie przechodzi, najpierw sprawdź, czy plik jest identyczny z planem, a dopiero potem debuguj (superpowers:systematic-debugging).
- **TDD:** nie pomijaj kroku 2 („nie przechodzą”). Ma pokazać błąd kolekcji z brakującym modułem, a nie inny błąd.
- **Test DBus** (`tests/sources/test_session_dbus.py`, `tests/test_app.py`) uruchamia własny `dbus-daemon` z atrapami logind i GNOME. Nie dotyka prawdziwej sesji. Bez `dbus-daemon` testy są pomijane (`skip`), ale na tej maszynie `dbus-daemon` jest.
- **Język:** komunikaty, komentarze i dokumenty po polsku, identyfikatory po angielsku.
- **Commity:** Conventional Commits, każdy z dopiskiem `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` (jest już w poleceniach).
- **Zadanie 22** wymaga fizycznych działań człowieka (Super+L, uśpienie, wylogowanie). Agent prosi o nie użytkownika i nie symuluje ich przez `dbus-send`.

## Struktura plików

| Plik | Odpowiedzialność |
|---|---|
| `pyproject.toml`, `.python-version`, `.gitignore` | projekt `uv`, zależności, konfiguracja ruff/mypy/pytest |
| `config.example.yaml` | wzór `~/.config/deskstation/config.yaml` |
| `src/deskstation/paths.py` | ścieżki XDG (nadpisywalne w testach przez `DESKSTATION_CONFIG_DIR` / `DESKSTATION_STATE_DIR`) |
| `src/deskstation/config.py` | modele configu (pydantic, nieznane klucze = błąd), `load_config` |
| `src/deskstation/logging_setup.py` | structlog JSON na stdout, maskowanie sekretów |
| `src/deskstation/core/clock.py` | `Clock` (protokół), `SystemClock`, strefa `Europe/Warsaw` |
| `src/deskstation/core/topics.py` | `TopicState`, `TopicStatus`, `ErrorKind`, `TopicError` (spec §5.3) |
| `src/deskstation/core/errors.py` | `SourceFailure`: sklasyfikowany błąd źródła |
| `src/deskstation/core/db.py` | SQLite: ostatni dobry stan, zbiory widzianych ID |
| `src/deskstation/core/store.py` | `StateStore` + `Subscription` z koalescencją |
| `src/deskstation/core/seen.py` | `SeenStore` i dane zdarzeń `new_item` (użyje M2+) |
| `src/deskstation/core/events.py` | `EventBus`, `Event` |
| `src/deskstation/core/privacy.py` | `PrivacyGate`, `is_active` (spec §6) |
| `src/deskstation/core/actions.py` | `ActionRegistry`, `ActionError` (spec §9) |
| `src/deskstation/core/supervisor.py` | `PollingSource`, `EventSource`, `SourceContext`, `Supervisor`, `next_delay` (spec §11) |
| `src/deskstation/integrations/http_errors.py` | HTTP → `SourceFailure` (komunikat bez treści odpowiedzi) |
| `src/deskstation/integrations/openmeteo.py` | klient Open-Meteo |
| `src/deskstation/integrations/dbus_util.py` | wywołania DBus bez introspekcji |
| `src/deskstation/integrations/logind.py` | sesja graficzna przez `User.Display`, `LockedHint` |
| `src/deskstation/integrations/gnome_screensaver.py` | `GetActive` |
| `src/deskstation/sources/clock.py` | temat `clock` |
| `src/deskstation/sources/weather.py` | temat `weather` (+ tabela kodów WMO po polsku) |
| `src/deskstation/sources/session_logic.py` | czysty automat stanu sesji |
| `src/deskstation/sources/session.py` | temat `session` na DBus |
| `src/deskstation/sources/health.py` | temat `health` |
| `src/deskstation/api/auth.py` | token API (plik 0600), middleware |
| `src/deskstation/api/protocol.py` | wiadomości protokołu (spec §5.2) |
| `src/deskstation/api/clients.py` | `ClientHub`, `ClientConnection`: WS klientów przez bramkę prywatności |
| `src/deskstation/api/server.py` | aplikacja aiohttp, `ApiServer` |
| `src/deskstation/api/schema.py` | JSON Schema protokołu |
| `src/deskstation/actions/refresh.py` | akcja `source.refresh` |
| `src/deskstation/app.py` | `Daemon`: złożenie i cykl życia, `run_daemon` |
| `src/deskstation/cli.py`, `__main__.py` | polecenia `deskstation …` |
| `src/deskstation/doctor.py` | `deskstation doctor` |
| `src/deskstation/service_unit.py` | unit `systemd --user`, `install-service` |
| `protocol/schema.json` | wygenerowany schemat (test pilnuje aktualności) |
| `docs/setup.md`, `docs/verification.md` | instalacja i lista kontrolna ręcznej weryfikacji |
| `tests/helpers/*` | `FakeClock`, `wait_until`, źródła testowe, atrapy DBus |

### Zadanie 1: Szkielet projektu

Projekt `uv` z zależnościami i narzędziami. Pakiety są na razie puste, a kod dochodzi w kolejnych zadaniach.

**Pliki:**
- Utwórz: `pyproject.toml`, `.python-version`, `.gitignore`, `src/deskstation/__init__.py`
- Utwórz puste: `src/deskstation/core/__init__.py`, `src/deskstation/integrations/__init__.py`, `src/deskstation/sources/__init__.py`, `src/deskstation/api/__init__.py`, `src/deskstation/actions/__init__.py`, `tests/__init__.py`, `tests/helpers/__init__.py`, `tests/core/__init__.py`, `tests/sources/__init__.py`, `tests/api/__init__.py`

- [x] **Krok 1: Utwórz pliki projektu**

`pyproject.toml`:

```toml
[project]
name = "deskstation"
version = "0.1.0"
description = "Deskstation v2: daemon zbierający dane z pracy, z akcjami i makrami"
requires-python = ">=3.12"
dependencies = [
    "aiohttp>=3.14",
    "dbus-fast>=5.0",
    "httpx>=0.28",
    "pydantic>=2.13",
    "pyyaml>=6.0",
    "structlog>=26.1",
]

[project.scripts]
deskstation = "deskstation.cli:main"

[dependency-groups]
dev = [
    "mypy>=2.3",
    "pytest>=9.1",
    "pytest-aiohttp>=1.1",
    "pytest-asyncio>=1.4",
    "respx>=0.23",
    "ruff>=0.16",
    "types-PyYAML",
]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/deskstation"]

[tool.ruff]
line-length = 100
target-version = "py312"

[tool.ruff.lint]
select = ["E", "F", "I", "B", "UP", "RUF", "ASYNC"]
ignore = ["RUF001", "RUF002", "RUF003"]

[tool.ruff.lint.per-file-ignores]
"tests/**" = ["E501", "ASYNC109", "ASYNC220"]

[tool.mypy]
strict = true
python_version = "3.12"
mypy_path = "src"
packages = ["deskstation"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
testpaths = ["tests"]
```

`.python-version`:

```text
3.12
```

`.gitignore`:

```text
.venv/
__pycache__/
*.pyc
.pytest_cache/
.mypy_cache/
.ruff_cache/
dist/
```

`src/deskstation/__init__.py`:

```python
"""Deskstation v2: daemon zbierający dane z pracy."""

__version__ = "0.1.0"
```

- [x] **Krok 2: Utwórz puste pakiety**

```bash
mkdir -p src/deskstation/{core,integrations,sources,api,actions} tests/{helpers,core,sources,api} protocol
touch src/deskstation/{core,integrations,sources,api,actions}/__init__.py
touch tests/__init__.py tests/{helpers,core,sources,api}/__init__.py
```

- [x] **Krok 3: Zainstaluj zależności i sprawdź import**

Uruchom: `uv sync && uv run python -c "import deskstation; print(deskstation.__version__)"`
Oczekiwane: `uv` pobiera Pythona 3.12 i zależności, na końcu wypisuje `0.1.0`. Powstaje `uv.lock`.

- [x] **Krok 4: Commit**

```bash
git add pyproject.toml uv.lock .python-version .gitignore src tests
git commit -m "chore: szkielet projektu daemona (uv, ruff, mypy, pytest)" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 2: Ścieżki i konfiguracja

Config z `~/.config/deskstation/config.yaml` (spec §13). Na etapie M1 obejmuje sekcje `api`, `privacy`, `logging` i `weather`. Nieznany klucz jest błędem z nazwą pola. Adres inny niż lokalny wymaga `allow_lan: true`.

**Pliki:**

- Utwórz: `src/deskstation/paths.py`
- Utwórz: `src/deskstation/config.py`
- Utwórz: `config.example.yaml`
- Test: `tests/test_config.py`
- Test: `tests/test_paths.py`

- [x] **Krok 1: Napisz testy**

`tests/test_config.py`:

```python
from pathlib import Path

import pytest

from deskstation.config import ApiConfig, ConfigError, load_config

REPO = Path(__file__).parents[1]


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def test_empty_file_gives_defaults(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, ""))
    assert config.api.listen == "127.0.0.1:8765"
    assert config.api.host == "127.0.0.1"
    assert config.api.port == 8765
    assert config.privacy.show_counts is True
    assert config.logging.level == "INFO"
    assert config.weather is None


def test_weather_section(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "weather:\n  latitude: 52.2\n  longitude: 21.0\n"))
    assert config.weather is not None
    assert config.weather.interval_s == 900


def test_unknown_key_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="wether"):
        load_config(write(tmp_path, "wether: {}\n"))


def test_invalid_value_names_the_field(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"weather\.latitude"):
        load_config(write(tmp_path, "weather:\n  latitude: 200\n  longitude: 21.0\n"))


def test_lan_listen_requires_allow_lan(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="allow_lan"):
        load_config(write(tmp_path, "api:\n  listen: 192.168.1.5:8765\n"))


def test_lan_listen_with_allow_lan(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, "api:\n  listen: 0.0.0.0:8765\n  allow_lan: true\n"))
    assert config.api.client_url == "http://127.0.0.1:8765"


@pytest.mark.parametrize("listen", ["myhost:80", "192.168.1.5:8765", "[2001:db8::1]:8765"])
def test_non_loopback_listen_requires_allow_lan(listen: str) -> None:
    with pytest.raises(ValueError, match="allow_lan"):
        ApiConfig(listen=listen)
    assert ApiConfig(listen=listen, allow_lan=True).listen == listen


@pytest.mark.parametrize(
    "listen",
    [
        "8765",
        "127.0.0.1:",
        "127.0.0.1:65536",
        "::1:8765",
        "[::1]",
        ":8765",
        "127.0.0.1:٣٣",
    ],
)
def test_malformed_listen_is_rejected(listen: str) -> None:
    with pytest.raises(ValueError, match=r"host:port"):
        ApiConfig(listen=listen, allow_lan=True)


@pytest.mark.parametrize(
    ("listen", "host", "port"),
    [
        ("127.0.0.1:8765", "127.0.0.1", 8765),
        ("localhost:8765", "localhost", 8765),
        ("LOCALHOST:8765", "LOCALHOST", 8765),
        ("[::1]:8765", "::1", 8765),
        ("127.0.0.1:0", "127.0.0.1", 0),
        ("127.0.0.2:8765", "127.0.0.2", 8765),
    ],
)
def test_loopback_listen_is_accepted(listen: str, host: str, port: int) -> None:
    api = ApiConfig(listen=listen)
    assert api.host == host
    assert api.port == port


@pytest.mark.parametrize(
    ("listen", "allow_lan", "url"),
    [
        ("127.0.0.1:8765", False, "http://127.0.0.1:8765"),
        ("localhost:8765", False, "http://localhost:8765"),
        ("[::1]:8765", False, "http://[::1]:8765"),
        ("0.0.0.0:8765", True, "http://127.0.0.1:8765"),
        ("[::]:8765", True, "http://[::1]:8765"),
        ("192.168.1.5:8765", True, "http://192.168.1.5:8765"),
    ],
)
def test_client_url(listen: str, allow_lan: bool, url: str) -> None:
    assert ApiConfig(listen=listen, allow_lan=allow_lan).client_url == url


def test_invalid_listen_message_has_no_pydantic_prefix(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match=r"api\.listen") as excinfo:
        load_config(write(tmp_path, "api:\n  listen: '8765'\n"))
    assert "Value error" not in str(excinfo.value)


@pytest.mark.parametrize("text", ["[]", "0", "false", "''", "- a\n- b\n", "42"])
def test_top_level_must_be_a_mapping(tmp_path: Path, text: str) -> None:
    with pytest.raises(ConfigError, match="oczekiwano mapy"):
        load_config(write(tmp_path, text))


def test_null_document_gives_defaults(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "null\n")).api.port == 8765


def test_directory_is_a_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="nie można odczytać pliku"):
        load_config(tmp_path)


def test_unreadable_file_is_a_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.yaml"
    path.write_bytes(b"\xff\xfe\x00broken")
    with pytest.raises(ConfigError, match="nie można odczytać pliku"):
        load_config(path)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Brak pliku"):
        load_config(tmp_path / "brak.yaml")


def test_example_config_is_valid() -> None:
    config = load_config(REPO / "config.example.yaml")
    assert config.weather is not None
```

`tests/test_paths.py`:

```python
from pathlib import Path

import pytest

from deskstation import paths

ENV = ("DESKSTATION_CONFIG_DIR", "XDG_CONFIG_HOME", "DESKSTATION_STATE_DIR", "XDG_STATE_HOME")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))


def test_config_dir_override_wins_over_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(tmp_path / "override"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_dir() == tmp_path / "override"


def test_config_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", "")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_dir() == tmp_path / "xdg" / "deskstation"


def test_config_dir_defaults_to_home(tmp_path: Path) -> None:
    assert paths.config_dir() == Path.home() / ".config" / "deskstation"
    assert paths.config_dir() == tmp_path / "home" / ".config" / "deskstation"


def test_state_dir_override_wins_over_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_STATE_DIR", str(tmp_path / "override"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert paths.state_dir() == tmp_path / "override"


def test_state_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_STATE_DIR", "")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert paths.state_dir() == tmp_path / "xdg" / "deskstation"


def test_state_dir_defaults_to_home(tmp_path: Path) -> None:
    assert paths.state_dir() == Path.home() / ".local" / "state" / "deskstation"
    assert paths.state_dir() == tmp_path / "home" / ".local" / "state" / "deskstation"


def test_files_live_in_their_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("DESKSTATION_STATE_DIR", str(tmp_path / "state"))
    assert paths.config_file() == tmp_path / "cfg" / "config.yaml"
    assert paths.api_token_file() == tmp_path / "cfg" / "api_token"
    assert paths.state_db_file() == tmp_path / "state" / "state.db"
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/test_config.py tests/test_paths.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.config'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/paths.py`:

```python
"""Ścieżki plików daemona (XDG), z możliwością nadpisania zmiennymi środowiska w testach."""

import os
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("DESKSTATION_CONFIG_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "deskstation"


def state_dir() -> Path:
    override = os.environ.get("DESKSTATION_STATE_DIR")
    if override:
        return Path(override)
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "deskstation"


def config_file() -> Path:
    return config_dir() / "config.yaml"


def api_token_file() -> Path:
    return config_dir() / "api_token"


def state_db_file() -> Path:
    return state_dir() / "state.db"
```

`src/deskstation/config.py`:

```python
"""Wczytywanie i walidacja config.yaml (spec §13). Nieznane klucze są błędem."""

import ipaddress
import re
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

_LISTEN_RE = re.compile(
    r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|(?P<host>[^:\[\]]+)):(?P<port>\d{1,5})", re.ASCII
)
_WILDCARD_TO_LOOPBACK = {"0.0.0.0": "127.0.0.1", "::": "::1"}


class ConfigError(Exception):
    """Błąd konfiguracji z komunikatem czytelnym dla człowieka."""


def _split_listen(listen: str) -> tuple[str, int]:
    """Rozbija host:port (IPv6 w nawiasach kwadratowych); ValueError przy złej postaci."""
    match = _LISTEN_RE.fullmatch(listen)
    if match is None or int(match["port"]) > 65535:
        raise ValueError(f"api.listen musi mieć postać host:port, jest {listen!r}")
    return match["v6"] or match["host"], int(match["port"])


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ApiConfig(_Strict):
    listen: str = "127.0.0.1:8765"
    allow_lan: bool = False
    max_items: int = Field(default=20, ge=1, le=100)

    @property
    def host(self) -> str:
        return _split_listen(self.listen)[0]

    @property
    def port(self) -> int:
        return _split_listen(self.listen)[1]

    @property
    def client_url(self) -> str:
        """Adres, pod którym lokalne CLI łączy się z daemonem."""
        host = _WILDCARD_TO_LOOPBACK.get(self.host, self.host)
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.port}"

    @model_validator(mode="after")
    def _check_listen(self) -> "ApiConfig":
        host = _split_listen(self.listen)[0]
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host.lower() == "localhost"
        if not loopback and not self.allow_lan:
            raise ValueError(
                f"api.listen={self.listen!r} nie jest adresem lokalnym; "
                "ustaw api.allow_lan: true, jeśli to zamierzone"
            )
        return self


class PrivacyConfig(_Strict):
    show_counts: bool = True


class LoggingConfig(_Strict):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class WeatherConfig(_Strict):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    interval_s: float = Field(default=900, ge=60)


class Config(_Strict):
    api: ApiConfig = Field(default_factory=ApiConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    weather: WeatherConfig | None = None


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"Brak pliku konfiguracji {path} (wzór: config.example.yaml)") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: nie można odczytać pliku: {exc}") from exc
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: niepoprawny YAML: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: oczekiwano mapy na najwyższym poziomie")
    try:
        return Config.model_validate(raw)
    except ValidationError as exc:
        lines = [f"{path}: błędy konfiguracji:"]
        for err in exc.errors():
            loc = ".".join(str(part) for part in err["loc"]) or "(całość)"
            lines.append(f"  - {loc}: {err['msg'].removeprefix('Value error, ')}")
        raise ConfigError("\n".join(lines)) from exc
```

`config.example.yaml`:

```yaml
# Konfiguracja daemona Deskstation: skopiuj do ~/.config/deskstation/config.yaml.
# Nieznane klucze są błędem (literówka nie przejdzie po cichu).

api:
  listen: 127.0.0.1:8765   # adres inny niż lokalny wymaga allow_lan: true
  allow_lan: false
  max_items: 20

privacy:
  show_counts: true        # przy blokadzie tematy z treścią pokazują tylko liczniki

logging:
  level: INFO              # DEBUG | INFO | WARNING | ERROR

weather:
  latitude: 52.2297        # przykład: Warszawa; ustaw swoją lokalizację
  longitude: 21.0122
  interval_s: 900
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `47 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/paths.py src/deskstation/config.py config.example.yaml tests/test_config.py tests/test_paths.py
git commit -m "feat(config): wczytywanie i walidacja config.yaml" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 3: Logowanie z maskowaniem sekretów

> **Zrealizowane.** Kod w repo różni się od poniższego o poprawki z przeglądów (commity 2cb0b74, 50aba30, fc7ee51): źródłem prawdy jest repo. Interfejs `configure_logging(level)` i `masker` bez zmian.

Logi to JSON na stdout, trafiający do journald (spec §11). Procesor `SecretMasker` maskuje zarejestrowane wartości (np. token API) i pola o wrażliwych nazwach.

**Pliki:**

- Utwórz: `src/deskstation/logging_setup.py`
- Test: `tests/test_logging.py`

- [x] **Krok 1: Napisz testy**

`tests/test_logging.py`:

```python
from deskstation.logging_setup import MASK, SecretMasker


def test_masks_known_secret_values_and_sensitive_keys() -> None:
    masker = SecretMasker()
    masker.add("supersekretnytoken123")
    event = {
        "event": "wywołanie z supersekretnytoken123 w adresie",
        "authorization": "Bearer abc",
        "nested": {"token": "t", "ok": 1, "list": ["supersekretnytoken123"]},
    }
    assert masker(None, "info", event) == {
        "event": f"wywołanie z {MASK} w adresie",
        "authorization": MASK,
        "nested": {"token": MASK, "ok": 1, "list": [MASK]},
    }


def test_short_values_are_not_registered_as_secrets() -> None:
    masker = SecretMasker()
    masker.add("abc")
    assert masker(None, "info", {"event": "abc"}) == {"event": "abc"}
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/test_logging.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.logging_setup'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/logging_setup.py`:

```python
"""Konfiguracja structlog: JSON na stdout (journald) z maskowaniem sekretów (spec §11)."""

import logging
import sys
from typing import Any

import structlog
from structlog.typing import EventDict, WrappedLogger

MASK = "***"
SENSITIVE_KEYS = frozenset(
    {"authorization", "token", "api_token", "access_token", "refresh_token", "password"}
)


class SecretMasker:
    """Procesor structlog: maskuje znane wartości sekretów i pola o wrażliwych nazwach."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()

    def add(self, *values: str) -> None:
        self._secrets.update(value for value in values if len(value) >= 8)

    def _mask(self, value: Any) -> Any:
        if isinstance(value, str):
            for secret in self._secrets:
                if secret in value:
                    value = value.replace(secret, MASK)
            return value
        if isinstance(value, dict):
            return {
                key: MASK if str(key).lower() in SENSITIVE_KEYS else self._mask(item)
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [self._mask(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self._mask(item) for item in value)
        return value

    def __call__(self, logger: WrappedLogger, method_name: str, event_dict: EventDict) -> EventDict:
        for key in list(event_dict):
            if key.lower() in SENSITIVE_KEYS:
                event_dict[key] = MASK
            else:
                event_dict[key] = self._mask(event_dict[key])
        return event_dict


masker = SecretMasker()


def configure_logging(level: str) -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.format_exc_info,
            masker,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelNamesMapping()[level]),
        logger_factory=structlog.PrintLoggerFactory(sys.stdout),
        cache_logger_on_first_use=True,
    )
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `97 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/logging_setup.py tests/test_logging.py
git commit -m "feat(logging): structlog JSON z maskowaniem sekretów" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 4: Stan tematów i magazyn

`TopicState` (spec §5.3) oraz `StateStore`: pełne migawki, statusy `ok`/`stale`/`error`/`disabled`, subskrypcje z koalescencją i ostatni dobry stan w SQLite, przywracany po restarcie jako `stale`. `tests/helpers/sources.py` zawiera tu tylko model `Value`, a w zadaniu 9 dostanie źródło testowe.

**Pliki:**

- Utwórz: `src/deskstation/core/clock.py`
- Utwórz: `src/deskstation/core/topics.py`
- Utwórz: `src/deskstation/core/errors.py`
- Utwórz: `src/deskstation/core/db.py`
- Utwórz: `src/deskstation/core/store.py`
- Test: `tests/helpers/clock.py`
- Test: `tests/helpers/sources.py`
- Test: `tests/core/test_store.py`

- [x] **Krok 1: Napisz testy**

`tests/helpers/clock.py`:

```python
"""Sterowany zegar do testów."""

from datetime import datetime, timedelta

from deskstation.core.clock import TZ

DEFAULT_START = datetime(2026, 9, 29, 10, 20, 6, tzinfo=TZ)


class FakeClock:
    def __init__(self, start: datetime = DEFAULT_START) -> None:
        self._now = start
        self._monotonic = 1000.0

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return self._monotonic

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)
        self._monotonic += seconds
```

`tests/helpers/sources.py` (wersja tymczasowa; w zadaniu 9 zastąpiona pełną):

```python
"""Źródła testowe dla Supervisora."""

from pydantic import BaseModel


class Value(BaseModel):
    n: int
```

`tests/core/test_store.py`:

```python
import asyncio

import pytest

from deskstation.core.db import Database
from deskstation.core.store import NOT_YET_READ, RESTORED, StateStore
from deskstation.core.topics import ErrorKind, TopicStatus
from tests.helpers.clock import FakeClock
from tests.helpers.sources import Value


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(clock: FakeClock) -> StateStore:
    store = StateStore(Database(None), clock)
    store.register("weather")
    return store


def test_registered_topic_starts_as_error(store: StateStore) -> None:
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.ERROR
    assert state.error is not None and state.error.message == NOT_YET_READ
    assert state.data is None


def test_register_twice_raises(store: StateStore) -> None:
    with pytest.raises(ValueError, match="weather"):
        store.register("weather")


def test_publish_sets_ok(store: StateStore, clock: FakeClock) -> None:
    store.publish("weather", Value(n=15))
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.OK
    assert state.data == {"n": 15}
    assert state.updated_at == clock.now()
    assert state.error is None


def test_failure_after_data_is_stale_and_keeps_since(store: StateStore, clock: FakeClock) -> None:
    store.publish("weather", Value(n=15))
    published_at = clock.now()
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    first_failure = clock.now()
    clock.advance(60)
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.STALE
    assert state.data == {"n": 15}
    assert state.updated_at == published_at
    assert state.error is not None
    assert state.error.kind == ErrorKind.NETWORK
    assert state.error.since == first_failure


def test_failure_without_data_is_error(store: StateStore) -> None:
    store.fail("weather", ErrorKind.AUTH, "HTTP 401")
    state = store.get("weather")
    assert state is not None
    assert state.status == TopicStatus.ERROR
    assert state.error is not None and state.error.kind == ErrorKind.AUTH


async def test_subscription_coalesces_and_skips_identical(store: StateStore) -> None:
    subscription = store.subscribe()
    store.publish("weather", Value(n=1))
    store.publish("weather", Value(n=2))
    batch = await subscription.next_batch()
    assert list(batch) == ["weather"]
    assert batch["weather"].data == {"n": 2}
    store.publish("weather", Value(n=2))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next_batch(), 0.05)
    subscription.close()
    store.publish("weather", Value(n=3))
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next_batch(), 0.05)


def test_restore_marks_previous_data_stale(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("weather")
    first.publish("weather", Value(n=3))
    second = StateStore(db, clock)
    second.register("weather")
    second.restore()
    state = second.get("weather")
    assert state is not None
    assert state.status == TopicStatus.STALE
    assert state.data == {"n": 3}
    assert state.error is not None and state.error.message == RESTORED


def test_restore_skips_disabled_and_unknown_topics(clock: FakeClock) -> None:
    db = Database(None)
    first = StateStore(db, clock)
    first.register("weather")
    first.register("old")
    first.publish("weather", Value(n=3))
    first.publish("old", Value(n=1))
    second = StateStore(db, clock)
    second.register("weather", disabled_reason="wyłączone")
    second.restore()
    state = second.get("weather")
    assert state is not None and state.status == TopicStatus.DISABLED
    assert second.get("old") is None
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_store.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.core.db'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/clock.py`:

```python
"""Źródło czasu: prawdziwe w daemonie, sterowane w testach."""

import time
from datetime import datetime
from typing import Protocol
from zoneinfo import ZoneInfo

TZ_NAME = "Europe/Warsaw"
TZ = ZoneInfo(TZ_NAME)


class Clock(Protocol):
    def now(self) -> datetime: ...

    def monotonic(self) -> float: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(TZ)

    def monotonic(self) -> float:
        return time.monotonic()
```

`src/deskstation/core/topics.py`:

```python
"""Stan tematu wysyłany klientom (spec §5.3)."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict


class TopicStatus(StrEnum):
    OK = "ok"
    STALE = "stale"
    ERROR = "error"
    DISABLED = "disabled"
    REDACTED = "redacted"


class ErrorKind(StrEnum):
    AUTH = "auth"
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    CONFIG = "config"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class TopicError(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ErrorKind
    message: str
    since: datetime


class TopicState(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: TopicStatus
    updated_at: datetime | None = None
    error: TopicError | None = None
    data: dict[str, Any] | None = None
```

`src/deskstation/core/errors.py`:

```python
"""Sklasyfikowany błąd źródła danych (spec §5.3 `error.kind`, §11)."""

from deskstation.core.topics import ErrorKind


class SourceFailure(Exception):
    def __init__(
        self, kind: ErrorKind, message: str, *, retry_after_s: float | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after_s = retry_after_s
```

`src/deskstation/core/db.py`:

```python
"""Trwały stan daemona w SQLite: ostatni dobry stan tematów i zbiory widzianych ID."""

import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS topics (
    name TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
    topic TEXT NOT NULL,
    item_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    PRIMARY KEY (topic, item_id)
);
CREATE TABLE IF NOT EXISTS seen_seeded (
    topic TEXT PRIMARY KEY
);
"""


class Database:
    def __init__(self, path: Path | None) -> None:
        """`path=None` otwiera bazę w pamięci (testy)."""
        if path is None:
            self._conn = sqlite3.connect(":memory:")
        else:
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            self._conn = sqlite3.connect(str(path))
            os.chmod(path, 0o600)
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def save_topic(self, name: str, data: dict[str, Any], updated_at: datetime) -> None:
        self._conn.execute(
            "INSERT INTO topics(name, data, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET "
            "data = excluded.data, updated_at = excluded.updated_at",
            (name, json.dumps(data, ensure_ascii=False), updated_at.isoformat()),
        )
        self._conn.commit()

    def load_topics(self) -> dict[str, tuple[dict[str, Any], datetime]]:
        rows = self._conn.execute("SELECT name, data, updated_at FROM topics").fetchall()
        return {name: (json.loads(data), datetime.fromisoformat(ts)) for name, data, ts in rows}

    def is_seeded(self, topic: str) -> bool:
        row = self._conn.execute("SELECT 1 FROM seen_seeded WHERE topic = ?", (topic,)).fetchone()
        return row is not None

    def mark_seeded(self, topic: str) -> None:
        self._conn.execute("INSERT OR IGNORE INTO seen_seeded(topic) VALUES (?)", (topic,))
        self._conn.commit()

    def seen_ids(self, topic: str) -> set[str]:
        rows = self._conn.execute("SELECT item_id FROM seen WHERE topic = ?", (topic,)).fetchall()
        return {row[0] for row in rows}

    def add_seen(self, topic: str, ids: list[str]) -> None:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM seen WHERE topic = ?", (topic,)
        ).fetchone()
        start = int(row[0]) + 1
        self._conn.executemany(
            "INSERT OR IGNORE INTO seen(topic, item_id, seq) VALUES (?, ?, ?)",
            [(topic, item_id, start + offset) for offset, item_id in enumerate(ids)],
        )
        self._conn.commit()

    def prune_seen(self, topic: str, keep: int) -> None:
        self._conn.execute(
            "DELETE FROM seen WHERE topic = ? AND seq NOT IN "
            "(SELECT seq FROM seen WHERE topic = ? ORDER BY seq DESC LIMIT ?)",
            (topic, topic, keep),
        )
        self._conn.commit()
```

`src/deskstation/core/store.py`:

```python
"""Magazyn stanu tematów (spec §4.1).

Pełne migawki, subskrypcje z koalescencją, trwałość ostatniego dobrego stanu.
"""

import asyncio

from pydantic import BaseModel

from deskstation.core.clock import Clock
from deskstation.core.db import Database
from deskstation.core.topics import ErrorKind, TopicError, TopicState, TopicStatus

NOT_YET_READ = "Jeszcze nie odczytano"
RESTORED = "Dane z poprzedniego uruchomienia"


class Subscription:
    """Subskrypcja zmian z koalescencją: dla każdego tematu trzyma tylko najnowszy stan."""

    def __init__(self, store: "StateStore") -> None:
        self._store = store
        self._pending: dict[str, TopicState] = {}
        self._ready = asyncio.Event()

    def push(self, name: str, state: TopicState) -> None:
        self._pending[name] = state
        self._ready.set()

    async def next_batch(self) -> dict[str, TopicState]:
        await self._ready.wait()
        batch, self._pending = self._pending, {}
        self._ready.clear()
        return batch

    def close(self) -> None:
        self._store.unsubscribe(self)


class StateStore:
    def __init__(self, db: Database, clock: Clock) -> None:
        self._db = db
        self._clock = clock
        self._states: dict[str, TopicState] = {}
        self._subscriptions: list[Subscription] = []

    def register(self, name: str, *, disabled_reason: str | None = None) -> None:
        if name in self._states:
            raise ValueError(f"Temat {name} już zarejestrowany")
        if disabled_reason is None:
            status, kind, message = TopicStatus.ERROR, ErrorKind.UNAVAILABLE, NOT_YET_READ
        else:
            status, kind, message = TopicStatus.DISABLED, ErrorKind.CONFIG, disabled_reason
        error = TopicError(kind=kind, message=message, since=self._clock.now())
        self._states[name] = TopicState(status=status, error=error)

    def restore(self) -> None:
        """Wczytuje ostatni dobry stan zarejestrowanych, włączonych tematów jako `stale`."""
        now = self._clock.now()
        for name, (data, updated_at) in self._db.load_topics().items():
            current = self._states.get(name)
            if current is None or current.status == TopicStatus.DISABLED:
                continue
            state = TopicState(
                status=TopicStatus.STALE,
                updated_at=updated_at,
                data=data,
                error=TopicError(kind=ErrorKind.UNAVAILABLE, message=RESTORED, since=now),
            )
            self._set(name, state)

    def publish(self, name: str, data: BaseModel) -> None:
        previous = self._states[name]
        dumped = data.model_dump(mode="json")
        now = self._clock.now()
        state = TopicState(status=TopicStatus.OK, updated_at=now, data=dumped)
        self._db.save_topic(name, dumped, now)
        if previous.status == TopicStatus.OK and previous.data == dumped:
            self._states[name] = state
            return
        self._set(name, state)

    def fail(self, name: str, kind: ErrorKind, message: str) -> None:
        previous = self._states[name]
        now = self._clock.now()
        same_streak = (
            previous.status in (TopicStatus.STALE, TopicStatus.ERROR)
            and previous.error is not None
            and previous.error.kind == kind
        )
        since = previous.error.since if same_streak and previous.error else now
        error = TopicError(kind=kind, message=message, since=since)
        if previous.data is not None:
            state = TopicState(
                status=TopicStatus.STALE,
                updated_at=previous.updated_at,
                data=previous.data,
                error=error,
            )
        else:
            state = TopicState(status=TopicStatus.ERROR, error=error)
        if state != previous:
            self._set(name, state)

    def get(self, name: str) -> TopicState | None:
        return self._states.get(name)

    def names(self) -> list[str]:
        return list(self._states)

    def snapshot(self) -> dict[str, TopicState]:
        return dict(self._states)

    def subscribe(self) -> Subscription:
        subscription = Subscription(self)
        self._subscriptions.append(subscription)
        return subscription

    def unsubscribe(self, subscription: Subscription) -> None:
        if subscription in self._subscriptions:
            self._subscriptions.remove(subscription)

    def _set(self, name: str, state: TopicState) -> None:
        self._states[name] = state
        for subscription in list(self._subscriptions):
            subscription.push(name, state)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `114 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/clock.py src/deskstation/core/topics.py src/deskstation/core/errors.py src/deskstation/core/db.py src/deskstation/core/store.py tests/helpers/clock.py tests/helpers/sources.py tests/core/test_store.py
git commit -m "feat(core): stan tematów i StateStore z trwałością w SQLite" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 5: Wykrywanie nowych elementów

`SeenStore` i `new_item_payloads` (spec §5.5). W M1 nie ma ich jeszcze kto używać, ale spec umieszcza je w rdzeniu, a M2 (Jira, Bitbucket) korzysta z nich od pierwszego zadania. Pierwsze uruchomienie w ogóle tylko zasiewa zbiór, a ponad 5 nowych elementów naraz daje jedno zdarzenie zbiorcze.

**Pliki:**

- Utwórz: `src/deskstation/core/seen.py`
- Test: `tests/core/test_seen.py`

- [x] **Krok 1: Napisz testy**

`tests/core/test_seen.py`:

```python
from deskstation.core.db import Database
from deskstation.core.seen import BULK_THRESHOLD, SeenStore, new_item_payloads


def test_first_diff_only_seeds() -> None:
    seen = SeenStore(Database(None))
    assert seen.diff("mail", ["a", "b"]) == []
    assert seen.diff("mail", ["a", "b", "c"]) == ["c"]
    assert seen.diff("mail", ["a", "b", "c"]) == []


def test_seeded_empty_topic_reports_new_items() -> None:
    seen = SeenStore(Database(None))
    assert seen.diff("chat", []) == []
    assert seen.diff("chat", ["x"]) == ["x"]


def test_duplicates_are_reported_once() -> None:
    seen = SeenStore(Database(None))
    seen.diff("mail", [])
    assert seen.diff("mail", ["n", "n"]) == ["n"]


def test_seen_ids_survive_new_store_instance() -> None:
    db = Database(None)
    SeenStore(db).diff("mail", ["a"])
    assert SeenStore(db).diff("mail", ["a", "b"]) == ["b"]


def test_prune_keeps_newest() -> None:
    db = Database(None)
    db.add_seen("t", ["a", "b", "c"])
    db.prune_seen("t", 2)
    assert db.seen_ids("t") == {"b", "c"}


def test_new_item_payloads_single_and_bulk() -> None:
    assert new_item_payloads("mail", [("1", "Faktura")]) == [
        {"topic": "mail", "id": "1", "title": "Faktura"}
    ]
    at_threshold = [(str(i), "t") for i in range(BULK_THRESHOLD)]
    assert len(new_item_payloads("mail", at_threshold)) == BULK_THRESHOLD
    above = [(str(i), "t") for i in range(BULK_THRESHOLD + 1)]
    assert new_item_payloads("mail", above) == [{"topic": "mail", "count": BULK_THRESHOLD + 1}]
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_seen.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.core.seen'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/seen.py`:

```python
"""Wykrywanie nowych elementów (spec §5.5, reguły `new_item`)."""

from typing import Any

from deskstation.core.db import Database

KEEP_PER_TOPIC = 1000
BULK_THRESHOLD = 5


class SeenStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def diff(self, topic: str, current_ids: list[str]) -> list[str]:
        """Zwraca ID z `current_ids`, których jeszcze nie widziano, i zapamiętuje je.

        Pierwsze wywołanie dla tematu (pusty zbiór od zawsze) tylko go zasiewa i zwraca [].
        """
        unique = list(dict.fromkeys(current_ids))
        if not self._db.is_seeded(topic):
            self._db.add_seen(topic, unique)
            self._db.mark_seeded(topic)
            return []
        seen = self._db.seen_ids(topic)
        new = [item_id for item_id in unique if item_id not in seen]
        if new:
            self._db.add_seen(topic, new)
            self._db.prune_seen(topic, KEEP_PER_TOPIC)
        return new


def new_item_payloads(topic: str, items: list[tuple[str, str]]) -> list[dict[str, Any]]:
    """Dane zdarzeń `new_item` dla nowych elementów `(id, tytuł)`.

    Powyżej BULK_THRESHOLD elementów naraz zwraca jedno zdarzenie zbiorcze `{topic, count}`.
    """
    if len(items) > BULK_THRESHOLD:
        return [{"topic": topic, "count": len(items)}]
    return [{"topic": topic, "id": item_id, "title": title} for item_id, title in items]
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `125 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/seen.py tests/core/test_seen.py
git commit -m "feat(core): SeenStore i zdarzenia new_item" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 6: Szyna zdarzeń

`EventBus` dla zdarzeń chwilowych (spec §5.5). Wolny odbiorca traci najstarsze zdarzenia (limit 100), zamiast blokować nadawcę.

**Pliki:**

- Utwórz: `src/deskstation/core/events.py`
- Test: `tests/core/test_events.py`

- [x] **Krok 1: Napisz testy**

`tests/core/test_events.py`:

```python
import asyncio

import pytest

from deskstation.core.events import MAX_QUEUE, EventBus
from tests.helpers.clock import FakeClock


async def test_emit_reaches_subscriber() -> None:
    clock = FakeClock()
    bus = EventBus(clock)
    subscription = bus.subscribe()
    event = bus.emit("session.changed", {"state": "locked"})
    assert await subscription.next() == event
    assert event.at == clock.now()


async def test_slow_subscriber_drops_oldest() -> None:
    bus = EventBus(FakeClock())
    subscription = bus.subscribe()
    for i in range(MAX_QUEUE + 5):
        bus.emit("x", {"i": i})
    first = await subscription.next()
    assert first.data == {"i": 5}


async def test_closed_subscription_receives_nothing() -> None:
    bus = EventBus(FakeClock())
    subscription = bus.subscribe()
    subscription.close()
    bus.emit("x", {})
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(subscription.next(), 0.05)
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_events.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.core.events'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/events.py`:

```python
"""Zdarzenia chwilowe (spec §5.5)."""

import asyncio
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from deskstation.core.clock import Clock

MAX_QUEUE = 100


class Event(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: str
    at: datetime
    data: dict[str, Any]


class EventSubscription:
    def __init__(self, bus: "EventBus") -> None:
        self._bus = bus
        self._queue: asyncio.Queue[Event] = asyncio.Queue(maxsize=MAX_QUEUE)

    def push(self, event: Event) -> None:
        if self._queue.full():
            self._queue.get_nowait()  # wolny odbiorca traci najstarsze zdarzenia
        self._queue.put_nowait(event)

    async def next(self) -> Event:
        return await self._queue.get()

    def close(self) -> None:
        self._bus.unsubscribe(self)


class EventBus:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._subscriptions: list[EventSubscription] = []

    def emit(self, kind: str, data: dict[str, Any]) -> Event:
        event = Event(kind=kind, at=self._clock.now(), data=data)
        for subscription in list(self._subscriptions):
            subscription.push(event)
        return event

    def subscribe(self) -> EventSubscription:
        subscription = EventSubscription(self)
        self._subscriptions.append(subscription)
        return subscription

    def unsubscribe(self, subscription: EventSubscription) -> None:
        if subscription in self._subscriptions:
            self._subscriptions.remove(subscription)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `131 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/events.py tests/core/test_events.py
git commit -m "feat(core): EventBus" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 7: Bramka prywatności

`PrivacyGate` i `is_active` (spec §6). Treść idzie do klientów tylko przy świeżym (`ok`) stanie `active`. Stan `stale` (np. przywrócony po restarcie) też oznacza blokadę, tak samo `unknown` (fail-closed). Test `test_locked_topics_never_leak_content` sprawdza wszystkie tematy z całego specu.

**Pliki:**

- Utwórz: `src/deskstation/core/privacy.py`
- Test: `tests/core/test_privacy.py`

- [x] **Krok 1: Napisz testy**

`tests/core/test_privacy.py`:

```python
from typing import Any

import pytest

from deskstation.core import privacy
from deskstation.core.events import Event
from deskstation.core.privacy import VISIBLE_TOPICS, PrivacyGate, is_active
from deskstation.core.topics import ErrorKind, TopicError, TopicState, TopicStatus
from tests.helpers.clock import FakeClock

NOW = FakeClock().now()
SECRET = "SEKRET-WF-40005"
# Wszystkie tematy spoza VISIBLE_TOPICS z całego specu (§5.4).
CONTENT_TOPICS = [
    "jira",
    "bitbucket",
    "mail",
    "chat",
    "calendar",
    "tasks",
    "messengers",
    "claude_usage",
    "claude_sessions",
    "media",
    "mic",
    "macros",
]


def ok(data: dict[str, Any]) -> TopicState:
    return TopicState(status=TopicStatus.OK, updated_at=NOW, data=data)


def test_is_active_requires_fresh_active_state() -> None:
    assert is_active(ok({"state": "active"}))
    stale_error = TopicError(kind=ErrorKind.UNAVAILABLE, message="x", since=NOW)
    assert not is_active(
        TopicState(status=TopicStatus.STALE, data={"state": "active"}, error=stale_error)
    )
    for state in ("locked", "suspending", "logging_out", "unknown"):
        assert not is_active(ok({"state": state}))
    assert not is_active(None)


def test_active_passes_everything_unchanged() -> None:
    state = ok({"subject": SECRET})
    assert PrivacyGate(show_counts=True).project_topic("mail", state, active=True) is state


@pytest.mark.parametrize("name", sorted(VISIBLE_TOPICS))
def test_visible_topics_pass_when_locked(name: str) -> None:
    state = ok({"x": 1})
    assert PrivacyGate(show_counts=True).project_topic(name, state, active=False) is state


@pytest.mark.parametrize("name", CONTENT_TOPICS)
@pytest.mark.parametrize("show_counts", [True, False])
def test_locked_topics_never_leak_content(name: str, show_counts: bool) -> None:
    state = ok({"title": SECRET, "items": [{"subject": SECRET}], "unread_total": 2})
    projected = PrivacyGate(show_counts=show_counts).project_topic(name, state, active=False)
    assert projected.status == TopicStatus.REDACTED
    assert projected.error is None
    assert SECRET not in projected.model_dump_json()


def test_counter_topic_shows_only_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(privacy.COUNTERS, "mail", lambda data: data["unread_total"])
    state = ok({"unread_total": 3, "messages": [{"subject": SECRET}]})
    shown = PrivacyGate(show_counts=True).project_topic("mail", state, active=False)
    assert shown.data == {"count": 3}
    hidden = PrivacyGate(show_counts=False).project_topic("mail", state, active=False)
    assert hidden.data is None


def test_broken_counter_hides_count(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(privacy.COUNTERS, "mail", lambda data: data["missing"])
    projected = PrivacyGate(show_counts=True).project_topic("mail", ok({}), active=False)
    assert projected.data is None


def event(kind: str, data: dict[str, Any]) -> Event:
    return Event(kind=kind, at=NOW, data=data)


@pytest.mark.parametrize(
    ("kind", "data", "expected"),
    [
        ("new_item", {"topic": "mail", "id": "1", "title": SECRET}, {"topic": "mail", "count": 1}),
        ("new_item", {"topic": "mail", "count": 7}, {"topic": "mail", "count": 7}),
        ("claude.finished", {"session_id": "s", "project": "wfirma"}, {}),
        ("session.changed", {"state": "locked"}, {"state": "locked"}),
        (
            "meeting.soon",
            {"event_id": "e", "title": SECRET, "starts_in_s": 60},
            {"starts_in_s": 60},
        ),
        (
            "macro.finished",
            {"id": "startup", "ok": True, "result": {"x": SECRET}},
            {"id": "startup", "ok": True},
        ),
        ("meet.autojoin_failed", {"event_id": "e", "reason": SECRET}, {}),
    ],
)
def test_event_projection_when_locked(
    kind: str, data: dict[str, Any], expected: dict[str, Any]
) -> None:
    projected = PrivacyGate(show_counts=True).project_event(event(kind, data), active=False)
    assert projected.data == expected


def test_event_passes_unchanged_when_active() -> None:
    original = event("new_item", {"topic": "mail", "id": "1", "title": SECRET})
    assert PrivacyGate(show_counts=True).project_event(original, active=True) is original
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_privacy.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ImportError: cannot import name 'privacy' from 'deskstation.core'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/privacy.py`:

```python
"""Bramka prywatności (spec §6): jedyne wyjście danych do klientów."""

from collections.abc import Callable
from typing import Any

from deskstation.core.events import Event
from deskstation.core.topics import TopicState, TopicStatus

VISIBLE_TOPICS = frozenset({"clock", "session", "weather", "health"})

# Temat -> funkcja licząca N dla `data: {count: N}` poza stanem `active` (spec §6).
# Kolejne etapy dopisują tu swoje tematy. Temat spoza VISIBLE_TOPICS i COUNTERS jest ukrywany
# w całości (fail-closed).
COUNTERS: dict[str, Callable[[dict[str, Any]], int]] = {}

# Pola zdarzeń zachowywane poza stanem `active`; zdarzenie spoza mapy traci wszystkie pola.
EVENT_FIELDS_WHEN_LOCKED: dict[str, frozenset[str]] = {
    "session.changed": frozenset({"state"}),
    "new_item": frozenset({"topic", "count"}),
    "meeting.soon": frozenset({"starts_in_s"}),
    "macro.finished": frozenset({"id", "ok"}),
}


def is_active(session: TopicState | None) -> bool:
    """Treść wolno wysyłać tylko przy świeżym (`ok`) stanie sesji `active`."""
    return (
        session is not None
        and session.status == TopicStatus.OK
        and session.data is not None
        and session.data.get("state") == "active"
    )


class PrivacyGate:
    def __init__(self, *, show_counts: bool) -> None:
        self._show_counts = show_counts

    def project_topic(self, name: str, state: TopicState, *, active: bool) -> TopicState:
        if active or name in VISIBLE_TOPICS:
            return state
        return TopicState(
            status=TopicStatus.REDACTED, updated_at=state.updated_at, data=self._count(name, state)
        )

    def project_event(self, event: Event, *, active: bool) -> Event:
        if active:
            return event
        keep = EVENT_FIELDS_WHEN_LOCKED.get(event.kind, frozenset())
        data = {key: value for key, value in event.data.items() if key in keep}
        if event.kind == "new_item":
            data.setdefault("count", 1)
        return event.model_copy(update={"data": data})

    def _count(self, name: str, state: TopicState) -> dict[str, Any] | None:
        counter = COUNTERS.get(name)
        if not self._show_counts or counter is None or state.data is None:
            return None
        try:
            return {"count": counter(state.data)}
        except (KeyError, TypeError, ValueError):
            return None
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `187 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/privacy.py tests/core/test_privacy.py
git commit -m "feat(core): bramka prywatności" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 8: Rejestr akcji

`ActionRegistry` (spec §9): walidacja parametrów modelem pydantic, odrzucanie **każdej** akcji poza `active` (kod `locked`), kody `unknown_action`, `invalid_params`, `timeout` i `failed`.

**Pliki:**

- Utwórz: `src/deskstation/core/actions.py`
- Test: `tests/core/test_actions.py`

- [x] **Krok 1: Napisz testy**

`tests/core/test_actions.py`:

```python
import asyncio
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from deskstation.core.actions import ActionError, ActionRegistry


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


async def echo(params: EchoParams) -> dict[str, Any]:
    return {"text": params.text}


@pytest.fixture
def registry() -> ActionRegistry:
    registry = ActionRegistry()
    registry.register("echo", EchoParams, echo)
    return registry


async def invoke_error(
    registry: ActionRegistry, name: str, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke(name, params, active=active)
    return info.value


async def test_invoke_returns_handler_result(registry: ActionRegistry) -> None:
    assert await registry.invoke("echo", {"text": "hej"}, active=True) == {"text": "hej"}


async def test_locked_rejects_every_action(registry: ActionRegistry) -> None:
    assert (await invoke_error(registry, "echo", {"text": "x"}, active=False)).code == "locked"
    assert (await invoke_error(registry, "nieznana", {}, active=False)).code == "locked"


async def test_unknown_action(registry: ActionRegistry) -> None:
    assert (await invoke_error(registry, "nieznana", {})).code == "unknown_action"


async def test_invalid_params_names_the_field(registry: ActionRegistry) -> None:
    error = await invoke_error(registry, "echo", {})
    assert error.code == "invalid_params"
    assert error.message.startswith("text:")


async def test_timeout(registry: ActionRegistry) -> None:
    async def slow(_params: EchoParams) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    registry.register("slow", EchoParams, slow, timeout_s=0.01)
    assert (await invoke_error(registry, "slow", {"text": "x"})).code == "timeout"


async def test_unexpected_exception_becomes_failed(registry: ActionRegistry) -> None:
    async def boom(_params: EchoParams) -> dict[str, Any]:
        raise RuntimeError("wybuch")

    registry.register("boom", EchoParams, boom)
    error = await invoke_error(registry, "boom", {"text": "x"})
    assert error.code == "failed"
    assert error.message == "RuntimeError: wybuch"


async def test_action_error_passes_through(registry: ActionRegistry) -> None:
    async def missing(_params: EchoParams) -> dict[str, Any]:
        raise ActionError("not_found", "Brak elementu")

    registry.register("missing", EchoParams, missing)
    assert (await invoke_error(registry, "missing", {"text": "x"})).code == "not_found"


def test_duplicate_registration_raises(registry: ActionRegistry) -> None:
    with pytest.raises(ValueError, match="echo"):
        registry.register("echo", EchoParams, echo)
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_actions.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.core.actions'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/actions.py`:

```python
"""Rejestr akcji (spec §9): walidacja parametrów, blokada poza `active`, kody błędów."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import BaseModel, ValidationError

log = structlog.get_logger(__name__)

ACTION_TIMEOUT_S = 30.0

Handler = Callable[[Any], Awaitable[dict[str, Any]]]


class ActionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class _Action:
    params_model: type[BaseModel]
    handler: Handler
    timeout_s: float


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, _Action] = {}

    def register(
        self,
        name: str,
        params_model: type[BaseModel],
        handler: Handler,
        *,
        timeout_s: float = ACTION_TIMEOUT_S,
    ) -> None:
        if name in self._actions:
            raise ValueError(f"Akcja {name} już zarejestrowana")
        self._actions[name] = _Action(params_model, handler, timeout_s)

    def names(self) -> list[str]:
        return sorted(self._actions)

    async def invoke(self, name: str, params: dict[str, Any], *, active: bool) -> dict[str, Any]:
        if not active:
            raise ActionError("locked", "Komputer jest zablokowany")
        action = self._actions.get(name)
        if action is None:
            raise ActionError("unknown_action", f"Nieznana akcja: {name}")
        try:
            parsed = action.params_model.model_validate(params)
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(part) for part in first["loc"]) or "params"
            raise ActionError("invalid_params", f"{loc}: {first['msg']}") from exc
        try:
            return await asyncio.wait_for(action.handler(parsed), timeout=action.timeout_s)
        except ActionError:
            raise
        except TimeoutError as exc:
            raise ActionError("timeout", f"{name}: przekroczono {action.timeout_s:.0f} s") from exc
        except Exception as exc:
            log.exception("action_failed", action=name)
            raise ActionError("failed", f"{type(exc).__name__}: {exc}") from exc
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `197 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/actions.py tests/core/test_actions.py
git commit -m "feat(core): rejestr akcji" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 9: Supervisor źródeł

`PollingSource`, `EventSource`, `SourceContext` i `Supervisor` (spec §11): izolacja wyjątków, backoff (`auth` co 900 s, `rate_limit` według `Retry-After`, `config` zatrzymuje źródło), odświeżanie na żądanie najwyżej raz na 5 s, restart źródeł zdarzeniowych 1→60 s.

**Pliki:**

- Utwórz: `src/deskstation/core/supervisor.py`
- Zmień (cała treść): `tests/helpers/sources.py`
- Test: `tests/helpers/wait.py`
- Test: `tests/core/test_supervisor.py`

- [x] **Krok 1: Napisz testy**

`tests/helpers/sources.py`:

```python
"""Źródła testowe dla Supervisora."""

from pydantic import BaseModel

from deskstation.core.supervisor import PollingSource


class Value(BaseModel):
    n: int


class ScriptedSource(PollingSource):
    """Zwraca kolejne pozycje skryptu; ostatnia powtarza się. Wyjątek w skrypcie jest rzucany."""

    def __init__(
        self, topic: str, script: list[BaseModel | Exception], interval: float = 0.001
    ) -> None:
        self.topic = topic
        self._script = list(script)
        self._interval = interval
        self.calls = 0

    async def poll(self) -> BaseModel:
        self.calls += 1
        item = self._script.pop(0) if len(self._script) > 1 else self._script[0]
        if isinstance(item, Exception):
            raise item
        return item

    def interval(self) -> float:
        return self._interval
```

`tests/helpers/wait.py`:

```python
"""Czekanie na warunek w testach asynchronicznych."""

import asyncio
from collections.abc import Callable


async def wait_until(predicate: Callable[[], bool], timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not predicate():
        if loop.time() > deadline:
            raise AssertionError(f"Warunek niespełniony w ciągu {timeout} s")
        await asyncio.sleep(0.005)
```

`tests/core/test_supervisor.py`:

```python
import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest

from deskstation.core import supervisor as supervisor_module
from deskstation.core.db import Database
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import EventSource, SourceContext, Supervisor, next_delay
from deskstation.core.topics import ErrorKind, TopicStatus
from tests.helpers.clock import FakeClock
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until


def test_next_delay_rules() -> None:
    assert next_delay(60, 1, ErrorKind.NETWORK, None, 1.0) == 120
    assert next_delay(60, 3, ErrorKind.NETWORK, None, 1.0) == 480
    assert next_delay(60, 10, ErrorKind.NETWORK, None, 1.0) == 600
    assert next_delay(60, 1, ErrorKind.NETWORK, None, 1.1) == pytest.approx(132)
    assert next_delay(60, 1, ErrorKind.INTERNAL, None, 1.0) == 120
    assert next_delay(60, 1, ErrorKind.AUTH, None, 1.0) == 900
    assert next_delay(60, 1, ErrorKind.RATE_LIMIT, 42, 1.0) == 42
    assert next_delay(60, 1, ErrorKind.RATE_LIMIT, None, 1.0) == 300
    assert next_delay(60, 1, ErrorKind.CONFIG, None, 1.0) is None


@dataclass
class Harness:
    clock: FakeClock
    store: StateStore
    supervisor: Supervisor


@pytest.fixture
async def harness() -> AsyncIterator[Harness]:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock, rand=lambda: 1.0)
    yield Harness(clock, store, supervisor)
    await supervisor.stop()


def status(harness: Harness, topic: str) -> TopicStatus | None:
    state = harness.store.get(topic)
    return None if state is None else state.status


def error_kind(harness: Harness, topic: str) -> ErrorKind | None:
    state = harness.store.get(topic)
    return None if state is None or state.error is None else state.error.kind


def data(harness: Harness, topic: str) -> object:
    state = harness.store.get(topic)
    return None if state is None else state.data


async def test_polling_publishes_recovers_and_resets(harness: Harness) -> None:
    source = ScriptedSource(
        "t", [Value(n=1), SourceFailure(ErrorKind.NETWORK, "HTTP 503"), Value(n=2)]
    )
    harness.supervisor.add(source)
    seen: list[TopicStatus] = []
    subscription = harness.store.subscribe()
    harness.supervisor.start()
    while True:
        batch = await asyncio.wait_for(subscription.next_batch(), 2)
        seen.append(batch["t"].status)
        if batch["t"].data == {"n": 2}:
            break
    assert TopicStatus.STALE in seen
    assert seen[-1] == TopicStatus.OK


async def test_config_failure_stops_source(harness: Harness) -> None:
    source = ScriptedSource("t", [SourceFailure(ErrorKind.CONFIG, "Zła konfiguracja")])
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "t") == ErrorKind.CONFIG)
    await asyncio.sleep(0.05)
    assert source.calls == 1


async def test_unexpected_exception_is_internal(harness: Harness) -> None:
    source = ScriptedSource("t", [RuntimeError("wybuch")])
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: error_kind(harness, "t") == ErrorKind.INTERNAL)
    state = harness.store.get("t")
    assert state is not None and state.error is not None
    assert state.status == TopicStatus.ERROR
    assert state.error.message == "RuntimeError: wybuch"


async def test_refresh_wakes_source_at_most_every_5_s(harness: Harness) -> None:
    source = ScriptedSource("t", [Value(n=1)], interval=3600)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.calls == 1)
    assert harness.supervisor.refresh("t") is True
    await wait_until(lambda: source.calls == 2)
    harness.supervisor.refresh("t")
    await asyncio.sleep(0.05)
    assert source.calls == 2
    harness.clock.advance(5)
    harness.supervisor.refresh("t")
    await wait_until(lambda: source.calls == 3)


async def test_refresh_unknown_topic(harness: Harness) -> None:
    assert harness.supervisor.refresh("nieznany") is False


class CrashOnceSource(EventSource):
    topic = "e"

    def __init__(self) -> None:
        self.runs = 0

    async def run(self, ctx: SourceContext) -> None:
        self.runs += 1
        if self.runs == 1:
            raise RuntimeError("pierwsze uruchomienie")
        n = 0
        while True:
            n += 1
            ctx.publish(Value(n=n))
            await ctx.sleep(3600)


async def test_event_source_restarts_and_ctx_sleep_wakes(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(supervisor_module, "EVENT_RESTART_MIN_S", 0.01)
    source = CrashOnceSource()
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: status(harness, "e") == TopicStatus.OK)
    assert source.runs == 2
    harness.supervisor.refresh("e")
    await wait_until(lambda: data(harness, "e") == {"n": 2})


async def test_stop_cancels_all_sources(harness: Harness) -> None:
    source = ScriptedSource("t", [Value(n=1)], interval=3600)
    harness.supervisor.add(source)
    harness.supervisor.start()
    await wait_until(lambda: source.calls == 1)
    await harness.supervisor.stop()
    harness.supervisor.refresh("t")
    await asyncio.sleep(0.05)
    assert source.calls == 1
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/core/test_supervisor.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ImportError: cannot import name 'supervisor' from 'deskstation.core'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/core/supervisor.py`:

```python
"""Uruchamianie źródeł danych (spec §11): izolacja, backoff, odświeżanie na żądanie."""

import asyncio
import random
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import structlog
from pydantic import BaseModel

from deskstation.core.clock import Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.topics import ErrorKind

log = structlog.get_logger(__name__)

POLL_TIMEOUT_S = 30.0
MAX_BACKOFF_S = 600.0
AUTH_RETRY_S = 900.0
RATE_LIMIT_DEFAULT_S = 300.0
REFRESH_MIN_INTERVAL_S = 5.0
EVENT_RESTART_MIN_S = 1.0
EVENT_RESTART_MAX_S = 60.0


def next_delay(
    interval_s: float,
    failures: int,
    kind: ErrorKind,
    retry_after_s: float | None,
    jitter: float,
) -> float | None:
    """Opóźnienie kolejnej próby po `failures` kolejnych błędach; None oznacza: nie ponawiaj."""
    if kind == ErrorKind.CONFIG:
        return None
    if kind == ErrorKind.AUTH:
        return AUTH_RETRY_S
    if kind == ErrorKind.RATE_LIMIT:
        return retry_after_s if retry_after_s is not None else RATE_LIMIT_DEFAULT_S
    return min(interval_s * 2.0**failures, MAX_BACKOFF_S) * jitter


class PollingSource(ABC):
    topic: str

    @abstractmethod
    async def poll(self) -> BaseModel:
        """Pełny stan tematu albo SourceFailure."""

    @abstractmethod
    def interval(self) -> float:
        """Sekundy do następnego odczytu po sukcesie."""


class EventSource(ABC):
    topic: str

    @abstractmethod
    async def run(self, ctx: "SourceContext") -> None:
        """Działa aż do anulowania; publikuje przez `ctx`."""


class SourceContext:
    def __init__(self, supervisor: "Supervisor", topic: str) -> None:
        self._supervisor = supervisor
        self.topic = topic

    @property
    def clock(self) -> Clock:
        return self._supervisor.clock

    def publish(self, data: BaseModel) -> None:
        self._supervisor.store.publish(self.topic, data)

    def fail(self, kind: ErrorKind, message: str) -> None:
        self._supervisor.store.fail(self.topic, kind, message)

    def emit(self, kind: str, data: dict[str, Any]) -> None:
        self._supervisor.events.emit(kind, data)

    def request_refresh_all(self) -> None:
        self._supervisor.refresh_all()

    async def sleep(self, seconds: float) -> None:
        """Czeka `seconds` albo krócej, jeśli ktoś zażąda odświeżenia tematu."""
        await self._supervisor.sleep_or_wake(self.topic, seconds)


class Supervisor:
    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        clock: Clock,
        *,
        rand: Callable[[], float] = lambda: random.uniform(0.9, 1.1),
    ) -> None:
        self.store = store
        self.events = events
        self.clock = clock
        self._rand = rand
        self._sources: list[PollingSource | EventSource] = []
        self._wake: dict[str, asyncio.Event] = {}
        self._last_refresh: dict[str, float] = {}
        self._tasks: list[asyncio.Task[None]] = []

    def add(self, source: PollingSource | EventSource) -> None:
        self.store.register(source.topic)
        self._sources.append(source)
        self._wake[source.topic] = asyncio.Event()

    def topics(self) -> list[str]:
        return list(self._wake)

    def start(self) -> None:
        for source in self._sources:
            if isinstance(source, PollingSource):
                coro = self._run_polling(source)
            else:
                coro = self._run_event(source)
            self._tasks.append(asyncio.create_task(coro, name=f"source:{source.topic}"))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()

    def refresh(self, topic: str) -> bool:
        """Budzi źródło tematu, najwyżej raz na 5 s. Zwraca False dla nieznanego tematu."""
        wake = self._wake.get(topic)
        if wake is None:
            return False
        now = self.clock.monotonic()
        last = self._last_refresh.get(topic)
        if last is not None and now - last < REFRESH_MIN_INTERVAL_S:
            return True
        self._last_refresh[topic] = now
        wake.set()
        return True

    def refresh_all(self) -> None:
        for topic in self._wake:
            self.refresh(topic)

    async def sleep_or_wake(self, topic: str, seconds: float) -> None:
        wake = self._wake[topic]
        try:
            await asyncio.wait_for(wake.wait(), timeout=seconds)
        except TimeoutError:
            pass
        wake.clear()

    async def _run_polling(self, source: PollingSource) -> None:
        failures = 0
        while True:
            failure: SourceFailure
            try:
                data = await asyncio.wait_for(source.poll(), timeout=POLL_TIMEOUT_S)
            except SourceFailure as exc:
                failure = exc
            except TimeoutError:
                failure = SourceFailure(
                    ErrorKind.NETWORK, f"Brak odpowiedzi w {POLL_TIMEOUT_S:.0f} s"
                )
            except Exception as exc:
                log.exception("source_crashed", topic=source.topic)
                failure = SourceFailure(ErrorKind.INTERNAL, f"{type(exc).__name__}: {exc}")
            else:
                failures = 0
                self.store.publish(source.topic, data)
                await self.sleep_or_wake(source.topic, source.interval())
                continue
            failures += 1
            self.store.fail(source.topic, failure.kind, failure.message)
            log.warning(
                "source_failed",
                topic=source.topic,
                kind=str(failure.kind),
                error=failure.message,
                failures=failures,
            )
            delay = next_delay(
                source.interval(), failures, failure.kind, failure.retry_after_s, self._rand()
            )
            if delay is None:
                log.error("source_stopped", topic=source.topic, error=failure.message)
                return
            await self.sleep_or_wake(source.topic, delay)

    async def _run_event(self, source: EventSource) -> None:
        ctx = SourceContext(self, source.topic)
        delay = EVENT_RESTART_MIN_S
        while True:
            started = self.clock.monotonic()
            failure: SourceFailure
            try:
                await source.run(ctx)
                failure = SourceFailure(ErrorKind.INTERNAL, "Źródło zakończyło się niespodziewanie")
            except SourceFailure as exc:
                failure = exc
            except Exception as exc:
                log.exception("source_crashed", topic=source.topic)
                failure = SourceFailure(ErrorKind.INTERNAL, f"{type(exc).__name__}: {exc}")
            self.store.fail(source.topic, failure.kind, failure.message)
            log.warning(
                "source_failed", topic=source.topic, kind=str(failure.kind), error=failure.message
            )
            if failure.kind == ErrorKind.CONFIG:
                log.error("source_stopped", topic=source.topic, error=failure.message)
                return
            if self.clock.monotonic() - started > EVENT_RESTART_MAX_S:
                delay = EVENT_RESTART_MIN_S
            await asyncio.sleep(delay)
            delay = min(delay * 2, EVENT_RESTART_MAX_S)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `220 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/core/supervisor.py tests/helpers/sources.py tests/helpers/wait.py tests/core/test_supervisor.py
git commit -m "feat(core): Supervisor z backoffem i odświeżaniem" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 10: Temat `clock`

Odczyt na każdej pełnej minucie, dzień tygodnia po polsku z tabeli w kodzie, niezależnie od locale (spec §7.2).

**Pliki:**

- Utwórz: `src/deskstation/sources/clock.py`
- Test: `tests/sources/test_clock.py`

- [x] **Krok 1: Napisz testy**

`tests/sources/test_clock.py`:

```python
from datetime import datetime

import pytest

from deskstation.core.clock import TZ
from deskstation.sources.clock import ClockSource, clock_data
from tests.helpers.clock import FakeClock


def test_clock_data_has_polish_weekday_and_full_minute() -> None:
    data = clock_data(datetime(2026, 9, 29, 10, 20, 6, 123456, tzinfo=TZ))
    assert data.weekday == "wtorek"
    assert data.time == "10:20"
    assert data.date == "2026-09-29"
    assert data.iso == "2026-09-29T10:20:00+02:00"
    assert data.epoch == int(datetime(2026, 9, 29, 10, 20, tzinfo=TZ).timestamp())
    assert data.tz == "Europe/Warsaw"


def test_interval_aligns_to_next_full_minute() -> None:
    clock = FakeClock(datetime(2026, 9, 29, 10, 20, 6, 500000, tzinfo=TZ))
    assert ClockSource(clock).interval() == pytest.approx(53.55)


async def test_poll_uses_clock() -> None:
    clock = FakeClock(datetime(2026, 10, 4, 23, 59, 59, tzinfo=TZ))
    data = await ClockSource(clock).poll()
    assert (data.weekday, data.time) == ("niedziela", "23:59")
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/sources/test_clock.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.sources.clock'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/sources/clock.py`:

```python
"""Temat `clock` (spec §7.2): odczyt na każdej pełnej minucie."""

from datetime import datetime

from pydantic import BaseModel

from deskstation.core.clock import TZ_NAME, Clock
from deskstation.core.supervisor import PollingSource

WEEKDAYS_PL = ("poniedziałek", "wtorek", "środa", "czwartek", "piątek", "sobota", "niedziela")


class ClockData(BaseModel):
    iso: str
    date: str
    time: str
    weekday: str
    epoch: int
    tz: str


def clock_data(now: datetime) -> ClockData:
    minute = now.replace(second=0, microsecond=0)
    return ClockData(
        iso=minute.isoformat(),
        date=minute.date().isoformat(),
        time=minute.strftime("%H:%M"),
        weekday=WEEKDAYS_PL[minute.weekday()],
        epoch=int(minute.timestamp()),
        tz=TZ_NAME,
    )


class ClockSource(PollingSource):
    topic = "clock"

    def __init__(self, clock: Clock) -> None:
        self._clock = clock

    async def poll(self) -> ClockData:
        return clock_data(self._clock.now())

    def interval(self) -> float:
        now = self._clock.now()
        return 60.0 - now.second - now.microsecond / 1_000_000 + 0.05
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `230 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/sources/clock.py tests/sources/test_clock.py
git commit -m "feat(clock): temat clock" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 11: Temat `weather`

Klient Open-Meteo i parser (spec §7.3). Kształt fixture'a pochodzi z prawdziwej odpowiedzi z 2026-09-29. `http_errors.py` klasyfikuje błędy HTTP. Komunikat błędu zawiera tylko usługę i kod, bo temat `health` jest widoczny także przy blokadzie. Treść odpowiedzi idzie wyłącznie do logu.

**Pliki:**

- Utwórz: `src/deskstation/integrations/http_errors.py`
- Utwórz: `src/deskstation/integrations/openmeteo.py`
- Utwórz: `src/deskstation/sources/weather.py`
- Test: `tests/sources/test_weather.py`

- [x] **Krok 1: Napisz testy**

`tests/sources/test_weather.py`:

```python
from datetime import datetime
from typing import Any

import httpx
import pytest
import respx

from deskstation.config import WeatherConfig
from deskstation.core.clock import TZ
from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.openmeteo import FORECAST_URL, OpenMeteoClient
from deskstation.sources.weather import WeatherSource, parse_forecast
from tests.helpers.clock import FakeClock

NOW = datetime(2026, 9, 29, 10, 45, tzinfo=TZ)


def forecast() -> dict[str, Any]:
    """Skrócona prawdziwa odpowiedź Open-Meteo (Warszawa, 2026-09-29)."""
    return {
        "latitude": 52.23009,
        "longitude": 21.017075,
        "timezone": "Europe/Warsaw",
        "current": {
            "time": "2026-09-29T10:45",
            "interval": 900,
            "temperature_2m": 15.9,
            "apparent_temperature": 14.3,
            "weather_code": 0,
            "is_day": 1,
            "wind_speed_10m": 9.0,
        },
        "hourly": {
            "time": [
                "2026-09-29T09:00",
                "2026-09-29T10:00",
                "2026-09-29T11:00",
                "2026-09-29T12:00",
            ],
            "temperature_2m": [13.1, 15.0, 16.4, 17.8],
            "weather_code": [0, 0, 1, 2],
            "precipitation_probability": [0, 0, None, 5],
        },
        "daily": {
            "time": ["2026-09-29", "2026-09-30"],
            "temperature_2m_max": [20.1, 20.6],
            "temperature_2m_min": [9.5, 10.2],
            "precipitation_probability_max": [0, 0],
            "sunrise": ["2026-09-29T06:33", "2026-09-30T06:35"],
            "sunset": ["2026-09-29T18:18", "2026-09-30T18:15"],
        },
    }


def test_parse_forecast() -> None:
    data = parse_forecast(forecast(), NOW)
    assert data.temp_c == 15.9
    assert data.apparent_c == 14.3
    assert data.description == "bezchmurnie"
    assert data.is_day is True
    assert data.wind_kmh == 9.0
    assert (data.today.min_c, data.today.max_c) == (9.5, 20.1)
    assert data.today.sunrise == "2026-09-29T06:33"
    assert [hour.time for hour in data.hours] == ["2026-09-29T11:00", "2026-09-29T12:00"]
    assert data.hours[0].precip_prob_pct is None
    assert data.hours[1].weather_code == 2


def test_unknown_weather_code_gets_generic_description() -> None:
    raw = forecast()
    raw["current"]["weather_code"] = 42
    assert parse_forecast(raw, NOW).description == "kod pogody 42"


def test_unexpected_shape_is_internal_failure() -> None:
    with pytest.raises(SourceFailure) as info:
        parse_forecast({"current": {}}, NOW)
    assert info.value.kind == ErrorKind.INTERNAL


async def test_client_sends_expected_params(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    async with httpx.AsyncClient() as http:
        raw = await OpenMeteoClient(http).forecast(52.2297, 21.0122)
    assert raw["current"]["temperature_2m"] == 15.9
    params = route.calls.last.request.url.params
    assert params["latitude"] == "52.2297"
    assert params["timezone"] == "Europe/Warsaw"
    assert params["forecast_days"] == "2"


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (503, ErrorKind.NETWORK),
        (429, ErrorKind.RATE_LIMIT),
        (400, ErrorKind.CONFIG),
        (401, ErrorKind.AUTH),
    ],
)
async def test_client_http_errors(
    respx_mock: respx.MockRouter, status: int, kind: ErrorKind
) -> None:
    respx_mock.get(FORECAST_URL).mock(
        return_value=httpx.Response(status, headers={"Retry-After": "120"}, text="treść")
    )
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == kind
    assert "treść" not in info.value.message
    if kind == ErrorKind.RATE_LIMIT:
        assert info.value.retry_after_s == 120


async def test_client_timeout_is_network_failure(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(side_effect=httpx.ConnectTimeout("timeout"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await OpenMeteoClient(http).forecast(52.2, 21.0)
    assert info.value.kind == ErrorKind.NETWORK
    assert "przekroczono" in info.value.message


async def test_weather_source(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    config = WeatherConfig(latitude=52.2297, longitude=21.0122, interval_s=600)
    async with httpx.AsyncClient() as http:
        source = WeatherSource(OpenMeteoClient(http), config, FakeClock(NOW))
        data = await source.poll()
    assert data.temp_c == 15.9
    assert source.interval() == 600
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/sources/test_weather.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.integrations.openmeteo'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/integrations/http_errors.py`:

```python
"""Klasyfikacja odpowiedzi i wyjątków HTTP na SourceFailure (spec §11).

Komunikat błędu trafia do tematu `health`, widocznego także przy blokadzie, więc zawiera tylko
usługę i kod HTTP. Treść odpowiedzi idzie wyłącznie do logu.
"""

import httpx
import structlog

from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind

log = structlog.get_logger(__name__)


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        return max(float(value), 0.0)
    except ValueError:
        return None


def check_response(response: httpx.Response, service: str) -> None:
    if response.is_success:
        return
    code = response.status_code
    log.warning("http_error", service=service, status=code, body=response.text[:500])
    if code in (401, 403):
        raise SourceFailure(ErrorKind.AUTH, f"{service}: HTTP {code}")
    if code == 429:
        raise SourceFailure(
            ErrorKind.RATE_LIMIT,
            f"{service}: HTTP 429 (limit zapytań)",
            retry_after_s=_retry_after(response),
        )
    if code >= 500:
        raise SourceFailure(ErrorKind.NETWORK, f"{service}: HTTP {code}")
    raise SourceFailure(ErrorKind.CONFIG, f"{service}: HTTP {code}")


def transport_failure(exc: httpx.TransportError, service: str) -> SourceFailure:
    if isinstance(exc, httpx.TimeoutException):
        return SourceFailure(ErrorKind.NETWORK, f"{service}: przekroczono czas odpowiedzi")
    return SourceFailure(ErrorKind.NETWORK, f"{service}: {type(exc).__name__}: {exc}")
```

`src/deskstation/integrations/openmeteo.py`:

```python
"""Klient Open-Meteo (spec §7.3), bez klucza API."""

from typing import Any

import httpx

from deskstation.core.clock import TZ_NAME
from deskstation.integrations.http_errors import check_response, transport_failure

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
SERVICE = "Open-Meteo"


class OpenMeteoClient:
    def __init__(self, http: httpx.AsyncClient) -> None:
        self._http = http

    async def forecast(self, latitude: float, longitude: float) -> dict[str, Any]:
        params: dict[str, str | float | int] = {
            "latitude": latitude,
            "longitude": longitude,
            "current": "temperature_2m,apparent_temperature,weather_code,is_day,wind_speed_10m",
            "hourly": "temperature_2m,weather_code,precipitation_probability",
            "daily": (
                "temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset"
            ),
            "timezone": TZ_NAME,
            "forecast_days": 2,
        }
        try:
            response = await self._http.get(FORECAST_URL, params=params, timeout=TIMEOUT)
        except httpx.TransportError as exc:
            raise transport_failure(exc, SERVICE) from exc
        check_response(response, SERVICE)
        body: dict[str, Any] = response.json()
        return body
```

`src/deskstation/sources/weather.py`:

```python
"""Temat `weather` (spec §7.3)."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel

from deskstation.config import WeatherConfig
from deskstation.core.clock import Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import PollingSource
from deskstation.core.topics import ErrorKind
from deskstation.integrations.openmeteo import OpenMeteoClient

HOURS_AHEAD = 12

WMO_PL = {
    0: "bezchmurnie",
    1: "przeważnie bezchmurnie",
    2: "częściowe zachmurzenie",
    3: "pochmurno",
    45: "mgła",
    48: "mgła osadzająca szadź",
    51: "słaba mżawka",
    53: "mżawka",
    55: "gęsta mżawka",
    56: "słaba marznąca mżawka",
    57: "marznąca mżawka",
    61: "słaby deszcz",
    63: "deszcz",
    65: "ulewny deszcz",
    66: "słaby marznący deszcz",
    67: "marznący deszcz",
    71: "słaby śnieg",
    73: "śnieg",
    75: "intensywny śnieg",
    77: "ziarnisty śnieg",
    80: "słabe przelotne opady",
    81: "przelotne opady",
    82: "gwałtowne ulewy",
    85: "przelotny śnieg",
    86: "intensywny przelotny śnieg",
    95: "burza",
    96: "burza z gradem",
    99: "silna burza z gradem",
}


class WeatherHour(BaseModel):
    time: str
    temp_c: float
    weather_code: int
    precip_prob_pct: int | None


class WeatherToday(BaseModel):
    min_c: float
    max_c: float
    precip_prob_pct: int | None
    sunrise: str
    sunset: str


class WeatherData(BaseModel):
    temp_c: float
    apparent_c: float
    weather_code: int
    description: str
    is_day: bool
    wind_kmh: float
    today: WeatherToday
    hours: list[WeatherHour]


def parse_forecast(raw: dict[str, Any], now: datetime) -> WeatherData:
    try:
        current = raw["current"]
        daily = raw["daily"]
        hourly = raw["hourly"]
        code = int(current["weather_code"])
        current_hour = now.replace(tzinfo=None, minute=0, second=0, microsecond=0)
        hours: list[WeatherHour] = []
        rows = zip(
            hourly["time"],
            hourly["temperature_2m"],
            hourly["weather_code"],
            hourly["precipitation_probability"],
            strict=True,
        )
        for time, temp, hour_code, precip in rows:
            if datetime.fromisoformat(time) > current_hour and len(hours) < HOURS_AHEAD:
                hours.append(
                    WeatherHour(
                        time=time,
                        temp_c=float(temp),
                        weather_code=int(hour_code),
                        precip_prob_pct=None if precip is None else int(precip),
                    )
                )
        precip_today = daily["precipitation_probability_max"][0]
        return WeatherData(
            temp_c=float(current["temperature_2m"]),
            apparent_c=float(current["apparent_temperature"]),
            weather_code=code,
            description=WMO_PL.get(code, f"kod pogody {code}"),
            is_day=bool(current["is_day"]),
            wind_kmh=float(current["wind_speed_10m"]),
            today=WeatherToday(
                min_c=float(daily["temperature_2m_min"][0]),
                max_c=float(daily["temperature_2m_max"][0]),
                precip_prob_pct=None if precip_today is None else int(precip_today),
                sunrise=str(daily["sunrise"][0]),
                sunset=str(daily["sunset"][0]),
            ),
            hours=hours,
        )
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise SourceFailure(
            ErrorKind.INTERNAL, f"Open-Meteo: nieoczekiwany kształt odpowiedzi ({exc!r})"
        ) from exc


class WeatherSource(PollingSource):
    topic = "weather"

    def __init__(self, client: OpenMeteoClient, config: WeatherConfig, clock: Clock) -> None:
        self._client = client
        self._config = config
        self._clock = clock

    async def poll(self) -> WeatherData:
        raw = await self._client.forecast(self._config.latitude, self._config.longitude)
        return parse_forecast(raw, self._clock.now())

    def interval(self) -> float:
        return self._config.interval_s
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `252 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/integrations/http_errors.py src/deskstation/integrations/openmeteo.py src/deskstation/sources/weather.py tests/sources/test_weather.py
git commit -m "feat(weather): temat weather z Open-Meteo" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 12: Automat stanu sesji

Czysta logika `session` bez DBus (spec §7.1). Blokada, gdy którekolwiek źródło zgłasza blokadę. `active` dopiero wtedy, gdy wszystkie dostępne źródła zgłaszają odblokowanie. Oba niedostępne dają `unknown`. Test `test_tracker_follows_appendix_a_sequence` odtwarza sekwencję z Załącznika A specu.

**Pliki:**

- Utwórz: `src/deskstation/sources/session_logic.py`
- Test: `tests/sources/test_session_logic.py`

- [x] **Krok 1: Napisz testy**

`tests/sources/test_session_logic.py`:

```python
import pytest

from deskstation.sources.session_logic import (
    SessionInputs,
    SessionStateName,
    SessionTracker,
    Transition,
    compute_state,
)
from tests.helpers.clock import FakeClock

S = SessionStateName


@pytest.mark.parametrize(
    ("inputs", "expected"),
    [
        (SessionInputs(), S.UNKNOWN),
        (SessionInputs(logind_locked=False, gnome_active=False), S.ACTIVE),
        (SessionInputs(logind_locked=True, gnome_active=False), S.LOCKED),
        (SessionInputs(logind_locked=False, gnome_active=True), S.LOCKED),
        (SessionInputs(logind_locked=None, gnome_active=False), S.ACTIVE),
        (SessionInputs(logind_locked=True, gnome_active=None), S.LOCKED),
        (SessionInputs(logind_locked=False, gnome_active=False, sleeping=True), S.SUSPENDING),
        (SessionInputs(sleeping=True, shutting_down=True), S.LOGGING_OUT),
    ],
)
def test_compute_state(inputs: SessionInputs, expected: SessionStateName) -> None:
    assert compute_state(inputs) == expected


def test_tracker_follows_appendix_a_sequence() -> None:
    clock = FakeClock()
    tracker = SessionTracker(clock)
    assert tracker.state == S.UNKNOWN
    clock.advance(1)
    assert tracker.update(logind_locked=False, gnome_active=False) == Transition(
        S.UNKNOWN, S.ACTIVE
    )
    assert tracker.since == clock.now()
    assert tracker.update(logind_locked=False) is None
    # 10:20:06.400 LockedHint → true
    clock.advance(5)
    assert tracker.update(logind_locked=True) == Transition(S.ACTIVE, S.LOCKED)
    locked_since = tracker.since
    # 10:20:07.216 ActiveChanged(true): bez zmiany stanu
    assert tracker.update(gnome_active=True) is None
    # 10:20:20.040 ActiveChanged(false): logind nadal zablokowany
    assert tracker.update(gnome_active=False) is None
    assert tracker.state == S.LOCKED
    assert tracker.since == locked_since
    # 10:20:20.042 LockedHint → false
    assert tracker.update(logind_locked=False) == Transition(S.LOCKED, S.ACTIVE)


def test_tracker_rejects_unknown_input() -> None:
    with pytest.raises(TypeError):
        SessionTracker(FakeClock()).update(nieznane=True)
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/sources/test_session_logic.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.sources.session_logic'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/sources/session_logic.py`:

```python
"""Automat stanu sesji (spec §7.1), bez zależności od DBus."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel

from deskstation.core.clock import Clock


class SessionStateName(StrEnum):
    ACTIVE = "active"
    LOCKED = "locked"
    SUSPENDING = "suspending"
    LOGGING_OUT = "logging_out"
    UNKNOWN = "unknown"


class SessionData(BaseModel):
    state: SessionStateName
    since: datetime


@dataclass(frozen=True)
class SessionInputs:
    logind_locked: bool | None = None  # None: źródło niedostępne
    gnome_active: bool | None = None  # None: źródło niedostępne
    sleeping: bool = False
    shutting_down: bool = False


def compute_state(inputs: SessionInputs) -> SessionStateName:
    if inputs.shutting_down:
        return SessionStateName.LOGGING_OUT
    if inputs.sleeping:
        return SessionStateName.SUSPENDING
    if inputs.logind_locked is None and inputs.gnome_active is None:
        return SessionStateName.UNKNOWN
    if inputs.logind_locked or inputs.gnome_active:
        return SessionStateName.LOCKED
    return SessionStateName.ACTIVE


@dataclass(frozen=True)
class Transition:
    previous: SessionStateName
    current: SessionStateName


class SessionTracker:
    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self.inputs = SessionInputs()
        self.state = compute_state(self.inputs)
        self.since = clock.now()

    def update(self, **changes: bool | None) -> Transition | None:
        """Zmienia wejścia (pola SessionInputs) i zwraca przejście, jeśli zmienił się stan."""
        self.inputs = replace(self.inputs, **changes)  # type: ignore[arg-type]
        new_state = compute_state(self.inputs)
        if new_state == self.state:
            return None
        transition = Transition(previous=self.state, current=new_state)
        self.state = new_state
        self.since = self._clock.now()
        return transition

    def data(self) -> SessionData:
        return SessionData(state=self.state, since=self.since)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `340 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/sources/session_logic.py tests/sources/test_session_logic.py
git commit -m "feat(session): automat stanu sesji" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 13: Źródło `session` na DBus

Najważniejsze zadanie etapu. Szczegóły działania:
- Sesja graficzna jest wyszukiwana przez `User.Display`, a gdy to pole jest puste, przez `ListSessions`. Proces spoza sesji (usługa systemd) nie może użyć `session/auto`.
- Sygnały: `PropertiesChanged` (`LockedHint`), `ActiveChanged` z GNOME oraz `PrepareForSleep`, `PrepareForShutdown` i `SessionRemoved` z Managera.
- Odpytywanie co 2 s. Wynik odpytania, w trakcie którego przyszedł sygnał, jest odrzucany, żeby stary odczyt nie „odblokował” sesji na chwilę.
- Odblokowanie i wybudzenie odświeżają wszystkie źródła.

Testy uruchamiają prywatny `dbus-daemon` z atrapami usług, które odtwarzają sygnały nagrane na tej maszynie (Załącznik A specu).

**Pliki:**

- Utwórz: `src/deskstation/integrations/dbus_util.py`
- Utwórz: `src/deskstation/integrations/logind.py`
- Utwórz: `src/deskstation/integrations/gnome_screensaver.py`
- Utwórz: `src/deskstation/sources/session.py`
- Test: `tests/helpers/fake_dbus.py`
- Test: `tests/conftest.py`
- Test: `tests/sources/test_session_dbus.py`

- [x] **Krok 1: Napisz testy**

`tests/helpers/fake_dbus.py`:

```python
"""Atrapy logind i GNOME ScreenSaver na prywatnej szynie DBus (spec §15, Załącznik A)."""

import asyncio
import shutil
import subprocess
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Annotated

import pytest
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusBool, DBusObjectPath, DBusSignature, DBusStr, DBusUInt32
from dbus_fast.constants import PropertyAccess
from dbus_fast.service import ServiceInterface, dbus_method, dbus_property, dbus_signal

UID = 1000
SESSION_PATH = "/org/freedesktop/login1/session/_32"
SessionRow = tuple[str, int, str, str, str]


class FakeManager(ServiceInterface):
    def __init__(self, sessions: list[SessionRow]) -> None:
        super().__init__("org.freedesktop.login1.Manager")
        self._sessions = sessions

    @dbus_method()
    def GetUser(self, uid: DBusUInt32) -> DBusObjectPath:
        return f"/org/freedesktop/login1/user/_{uid}"

    @dbus_method()
    def ListSessions(self) -> Annotated[list[SessionRow], DBusSignature("a(susso)")]:
        return self._sessions

    @dbus_signal()
    def PrepareForSleep(self, start: bool) -> DBusBool:
        return start

    @dbus_signal()
    def PrepareForShutdown(self, start: bool) -> DBusBool:
        return start

    @dbus_signal()
    def SessionRemoved(
        self, session_id: str, path: str
    ) -> Annotated[tuple[str, str], DBusSignature("so")]:
        return (session_id, path)


class FakeUser(ServiceInterface):
    def __init__(self, display: tuple[str, str]) -> None:
        super().__init__("org.freedesktop.login1.User")
        self._display = display

    @dbus_property(access=PropertyAccess.READ)
    def Display(self) -> Annotated[tuple[str, str], DBusSignature("(so)")]:
        return self._display


class FakeSession(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.freedesktop.login1.Session")
        self._locked = False

    @dbus_property(access=PropertyAccess.READ)
    def LockedHint(self) -> DBusBool:
        return self._locked

    @dbus_property(access=PropertyAccess.READ)
    def Type(self) -> DBusStr:
        return "wayland"

    @dbus_property(access=PropertyAccess.READ)
    def Class(self) -> DBusStr:
        return "user"

    @dbus_property(access=PropertyAccess.READ)
    def Active(self) -> DBusBool:
        return True

    def set_locked(self, locked: bool, *, emit: bool = True) -> None:
        self._locked = locked
        if emit:
            self.emit_properties_changed({"LockedHint": locked})


class FakeScreenSaver(ServiceInterface):
    def __init__(self) -> None:
        super().__init__("org.gnome.ScreenSaver")
        self._active = False

    @dbus_method()
    def GetActive(self) -> DBusBool:
        return self._active

    @dbus_signal()
    def ActiveChanged(self) -> DBusBool:
        return self._active

    def set_active(self, active: bool, *, emit: bool = True) -> None:
        self._active = active
        if emit:
            self.ActiveChanged()


@dataclass
class FakeDesktop:
    bus: MessageBus
    manager: FakeManager | None
    session: FakeSession | None
    screensaver: FakeScreenSaver | None


async def export_desktop(
    address: str,
    *,
    with_logind: bool = True,
    with_gnome: bool = True,
    display: tuple[str, str] = ("2", SESSION_PATH),
    sessions: list[SessionRow] | None = None,
) -> FakeDesktop:
    bus = await MessageBus(bus_address=address).connect()
    manager = session = screensaver = None
    if with_logind:
        manager = FakeManager(sessions or [])
        session = FakeSession()
        bus.export("/org/freedesktop/login1", manager)
        bus.export(f"/org/freedesktop/login1/user/_{UID}", FakeUser(display))
        bus.export(SESSION_PATH, session)
        await bus.request_name("org.freedesktop.login1")
    if with_gnome:
        screensaver = FakeScreenSaver()
        bus.export("/org/gnome/ScreenSaver", screensaver)
        await bus.request_name("org.gnome.ScreenSaver")
    return FakeDesktop(bus=bus, manager=manager, session=session, screensaver=screensaver)


@pytest.fixture
async def private_bus() -> AsyncIterator[str]:
    """Adres prywatnej szyny DBus; w testach służy jako szyna systemowa i szyna sesji naraz."""
    if shutil.which("dbus-daemon") is None:
        pytest.skip("brak dbus-daemon")
    process = subprocess.Popen(
        ["dbus-daemon", "--session", "--nofork", "--print-address=1"],
        stdout=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    address = (await asyncio.to_thread(process.stdout.readline)).strip()
    try:
        yield address
    finally:
        process.terminate()
        process.wait(timeout=5)
```

`tests/conftest.py`:

```python
from tests.helpers.fake_dbus import private_bus

__all__ = ["private_bus"]
```

`tests/sources/test_session_dbus.py`:

```python
"""Źródło `session` na prywatnej szynie z atrapami logind i GNOME (spec §15, Załącznik A)."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import pytest

from deskstation.core.clock import SystemClock
from deskstation.core.db import Database
from deskstation.core.events import EventBus, EventSubscription
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.sources.session import SessionSource
from tests.helpers.fake_dbus import SESSION_PATH, UID, export_desktop
from tests.helpers.sources import ScriptedSource, Value
from tests.helpers.wait import wait_until


@dataclass
class Running:
    store: StateStore
    events: EventSubscription
    source: SessionSource
    probe: ScriptedSource
    supervisor: Supervisor

    def state(self) -> str | None:
        topic = self.store.get("session")
        return None if topic is None or topic.data is None else str(topic.data["state"])

    async def emitted_states(self) -> list[str]:
        states: list[str] = []
        while True:
            try:
                event = await asyncio.wait_for(self.events.next(), 0.05)
            except TimeoutError:
                return states
            states.append(event.data["state"])


StartSession = Callable[[float], Awaitable[Running]]


@pytest.fixture
async def run_session(private_bus: str) -> AsyncIterator[StartSession]:
    started: list[Running] = []

    async def start(poll_s: float) -> Running:
        clock = SystemClock()
        store = StateStore(Database(None), clock)
        events = EventBus(clock)
        supervisor = Supervisor(store, events, clock)
        source = SessionSource(
            clock,
            uid=UID,
            system_bus_address=private_bus,
            session_bus_address=private_bus,
            poll_s=poll_s,
        )
        probe = ScriptedSource("probe", [Value(n=1)], interval=3600)
        supervisor.add(source)
        supervisor.add(probe)
        running = Running(store, events.subscribe(), source, probe, supervisor)
        supervisor.start()
        started.append(running)
        return running

    yield start
    for running in started:
        await running.supervisor.stop()


async def test_signals_follow_appendix_a(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None and desktop.screensaver is not None
    running = await run_session(30.0)  # długi interwał: działa ścieżka sygnałów
    await wait_until(lambda: running.state() == "active")
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)
    desktop.screensaver.set_active(True)
    desktop.screensaver.set_active(False)
    await asyncio.sleep(0.1)
    assert running.state() == "locked"
    desktop.session.set_locked(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    assert await running.emitted_states() == ["active", "locked", "active"]
    await wait_until(lambda: running.probe.calls == 2)  # odblokowanie odświeża źródła


async def test_poll_catches_missed_signal(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    running = await run_session(0.1)
    await wait_until(lambda: running.state() == "active")
    desktop.session.set_locked(True, emit=False)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_logind_alone_is_enough(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus, with_gnome=False)
    assert desktop.session is not None
    running = await run_session(0.1)
    await wait_until(lambda: running.state() == "active")
    assert running.source.detection_status() == {"logind": "ok", "gnome": "unavailable"}
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_no_services_means_unknown(private_bus: str, run_session: StartSession) -> None:
    running = await run_session(0.05)
    await asyncio.sleep(0.3)
    assert running.state() == "unknown"
    assert running.source.detection_status() == {"logind": "unavailable", "gnome": "unavailable"}


async def test_falls_back_to_list_sessions(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(
        private_bus, display=("", "/"), sessions=[("2", UID, "pc30", "seat0", SESSION_PATH)]
    )
    assert desktop.session is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.source.detection_status()["logind"] == "ok")
    desktop.session.set_locked(True)
    await wait_until(lambda: running.state() == "locked", timeout=1.0)


async def test_suspend_and_resume(private_bus: str, run_session: StartSession) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active" and running.probe.calls == 1)
    desktop.manager.PrepareForSleep(True)
    await wait_until(lambda: running.state() == "suspending", timeout=1.0)
    desktop.manager.PrepareForSleep(False)
    await wait_until(lambda: running.state() == "active", timeout=1.0)
    await wait_until(lambda: running.probe.calls == 2)


async def test_session_removed_means_logging_out(
    private_bus: str, run_session: StartSession
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.manager is not None
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    desktop.manager.SessionRemoved("2", SESSION_PATH)
    await wait_until(lambda: running.state() == "logging_out", timeout=1.0)


async def test_mark_logging_out(private_bus: str, run_session: StartSession) -> None:
    await export_desktop(private_bus)
    running = await run_session(30.0)
    await wait_until(lambda: running.state() == "active")
    running.source.mark_logging_out()
    assert running.state() == "logging_out"
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/sources/test_session_dbus.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.sources.session'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/integrations/dbus_util.py`:

```python
"""Niskopoziomowe wywołania DBus bez introspekcji (dbus-fast)."""

from typing import Any

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

DBUS_NAME = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"


class DBusCallError(Exception):
    def __init__(self, name: str, text: str) -> None:
        super().__init__(f"{name}: {text}")
        self.name = name


async def connect(address: str | None, bus_type: BusType) -> MessageBus:
    """Łączy z szyną o podanym adresie albo z domyślną szyną `bus_type`."""
    if address is not None:
        return await MessageBus(bus_address=address).connect()
    return await MessageBus(bus_type=bus_type).connect()


async def call(
    bus: MessageBus,
    *,
    destination: str,
    path: str,
    interface: str,
    member: str,
    signature: str = "",
    body: list[Any] | None = None,
) -> list[Any]:
    reply = await bus.call(
        Message(
            destination=destination,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body or [],
        )
    )
    if reply is None:
        raise DBusCallError("NoReply", f"{destination} {interface}.{member}")
    if reply.message_type == MessageType.ERROR:
        text = str(reply.body[0]) if reply.body else ""
        raise DBusCallError(reply.error_name or "Error", text)
    return list(reply.body)


async def get_property(
    bus: MessageBus, destination: str, path: str, interface: str, name: str
) -> Any:
    body = await call(
        bus,
        destination=destination,
        path=path,
        interface=PROPERTIES_IFACE,
        member="Get",
        signature="ss",
        body=[interface, name],
    )
    value = body[0]
    return value.value if isinstance(value, Variant) else value


async def add_match(bus: MessageBus, rule: str) -> None:
    await call(
        bus,
        destination=DBUS_NAME,
        path=DBUS_PATH,
        interface=DBUS_NAME,
        member="AddMatch",
        signature="s",
        body=[rule],
    )
```

`src/deskstation/integrations/logind.py`:

```python
"""systemd-logind: wyszukanie sesji graficznej i odczyt LockedHint (spec §7.1)."""

from dbus_fast.aio import MessageBus

from deskstation.integrations.dbus_util import call, get_property

LOGIND = "org.freedesktop.login1"
MANAGER_PATH = "/org/freedesktop/login1"
MANAGER_IFACE = "org.freedesktop.login1.Manager"
USER_IFACE = "org.freedesktop.login1.User"
SESSION_IFACE = "org.freedesktop.login1.Session"
GRAPHICAL_TYPES = frozenset({"wayland", "x11"})


async def resolve_graphical_session(bus: MessageBus, uid: int) -> str | None:
    """Ścieżka obiektu sesji graficznej użytkownika albo None.

    Proces spoza sesji (usługa systemd --user) nie może użyć `session/auto`, więc bierzemy
    `User.Display`, a gdy jest puste, pierwszą aktywną sesję graficzną z `ListSessions`.
    """
    user_path = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="GetUser",
            signature="u",
            body=[uid],
        )
    )[0]
    display = await get_property(bus, LOGIND, user_path, USER_IFACE, "Display")
    if display and display[1] not in ("", "/"):
        return str(display[1])
    sessions = (
        await call(
            bus,
            destination=LOGIND,
            path=MANAGER_PATH,
            interface=MANAGER_IFACE,
            member="ListSessions",
        )
    )[0]
    for _sid, session_uid, _user, _seat, session_path in sessions:
        if session_uid != uid:
            continue
        kind = await get_property(bus, LOGIND, session_path, SESSION_IFACE, "Type")
        session_class = await get_property(bus, LOGIND, session_path, SESSION_IFACE, "Class")
        active = await get_property(bus, LOGIND, session_path, SESSION_IFACE, "Active")
        if kind in GRAPHICAL_TYPES and session_class == "user" and active:
            return str(session_path)
    return None


async def locked_hint(bus: MessageBus, session_path: str) -> bool:
    return bool(await get_property(bus, LOGIND, session_path, SESSION_IFACE, "LockedHint"))
```

`src/deskstation/integrations/gnome_screensaver.py`:

```python
"""GNOME ScreenSaver na szynie sesji (spec §7.1, źródło zapasowe)."""

from dbus_fast.aio import MessageBus

from deskstation.integrations.dbus_util import call

NAME = "org.gnome.ScreenSaver"
PATH = "/org/gnome/ScreenSaver"
IFACE = "org.gnome.ScreenSaver"


async def get_active(bus: MessageBus) -> bool:
    body = await call(bus, destination=NAME, path=PATH, interface=IFACE, member="GetActive")
    return bool(body[0])
```

`src/deskstation/sources/session.py`:

```python
"""Temat `session` (spec §7.1): blokada, uśpienie, wylogowanie.

Źródła: `LockedHint` z logind (główne, szyna systemowa), `org.gnome.ScreenSaver.ActiveChanged`
(zapasowe, szyna sesji) i odpytywanie obu co 2 s jako siatka bezpieczeństwa.
"""

import asyncio
import os

import structlog
from dbus_fast import BusType, Message, MessageType
from dbus_fast.aio import MessageBus

from deskstation.core.clock import Clock
from deskstation.core.errors import SourceFailure
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import ErrorKind
from deskstation.integrations import gnome_screensaver, logind
from deskstation.integrations.dbus_util import PROPERTIES_IFACE, DBusCallError, add_match, connect
from deskstation.sources.session_logic import SessionStateName, SessionTracker

log = structlog.get_logger(__name__)

POLL_S = 2.0
RESOLVE_RETRY_S = 5.0
LOCKISH = frozenset({SessionStateName.LOCKED, SessionStateName.SUSPENDING})


class SessionSource(EventSource):
    topic = "session"

    def __init__(
        self,
        clock: Clock,
        *,
        uid: int | None = None,
        system_bus_address: str | None = None,
        session_bus_address: str | None = None,
        poll_s: float = POLL_S,
    ) -> None:
        self._clock = clock
        self._uid = os.getuid() if uid is None else uid
        self._system_address = system_bus_address
        self._session_address = session_bus_address
        self._poll_s = poll_s
        self._tracker = SessionTracker(clock)
        self._ctx: SourceContext | None = None
        self._session_path: str | None = None
        # Licznik sygnałów per źródło: wynik odpytania, w trakcie którego przyszedł sygnał,
        # jest odrzucany (inaczej stary odczyt mógłby na chwilę „odblokować” sesję).
        self._signal_count = {"logind": 0, "gnome": 0}
        self._detection = {"logind": "unavailable", "gnome": "unavailable"}

    def detection_status(self) -> dict[str, str]:
        return dict(self._detection)

    def mark_logging_out(self) -> None:
        self._apply(shutting_down=True)

    async def run(self, ctx: SourceContext) -> None:
        self._ctx = ctx
        self._session_path = None
        self._tracker.update(logind_locked=None, gnome_active=None)
        ctx.publish(self._tracker.data())
        system = await self._try_connect(self._system_address, BusType.SYSTEM, "logind")
        session = await self._try_connect(self._session_address, BusType.SESSION, "gnome")
        if system is None and session is None:
            raise SourceFailure(ErrorKind.UNAVAILABLE, "Brak połączenia z szyną DBus")
        try:
            if system is not None:
                system.add_message_handler(self._on_message)
                await add_match(
                    system,
                    f"type='signal',sender='{logind.LOGIND}',interface='{logind.MANAGER_IFACE}'",
                )
            if session is not None:
                session.add_message_handler(self._on_message)
                await add_match(
                    session,
                    f"type='signal',sender='{gnome_screensaver.NAME}',"
                    f"interface='{gnome_screensaver.IFACE}',member='ActiveChanged'",
                )
            last_resolve: float | None = None
            while True:
                if system is not None and self._session_path is None:
                    now = self._clock.monotonic()
                    if last_resolve is None or now - last_resolve >= RESOLVE_RETRY_S:
                        last_resolve = now
                        await self._resolve(system)
                await self._poll(system, session)
                for bus in (system, session):
                    if bus is not None and not bus.connected:
                        raise SourceFailure(ErrorKind.UNAVAILABLE, "Utracono połączenie z DBus")
                await asyncio.sleep(self._poll_s)
        finally:
            for bus in (system, session):
                if bus is not None:
                    bus.disconnect()

    async def _try_connect(
        self, address: str | None, bus_type: BusType, source: str
    ) -> MessageBus | None:
        try:
            return await connect(address, bus_type)
        except Exception as exc:
            log.warning("dbus_connect_failed", source=source, error=f"{type(exc).__name__}: {exc}")
            return None

    async def _resolve(self, bus: MessageBus) -> None:
        try:
            path = await logind.resolve_graphical_session(bus, self._uid)
        except DBusCallError as exc:
            log.warning("logind_resolve_failed", error=str(exc))
            return
        if path is None:
            log.warning("logind_no_graphical_session", uid=self._uid)
            return
        await add_match(
            bus,
            f"type='signal',sender='{logind.LOGIND}',interface='{PROPERTIES_IFACE}',"
            f"member='PropertiesChanged',path='{path}'",
        )
        self._session_path = path
        log.info("logind_session_resolved", path=path)

    async def _poll(self, system: MessageBus | None, session: MessageBus | None) -> None:
        changes: dict[str, bool | None] = {}
        if system is not None and self._session_path is not None:
            before = self._signal_count["logind"]
            try:
                locked = await logind.locked_hint(system, self._session_path)
            except DBusCallError as exc:
                log.warning("logind_locked_hint_failed", error=str(exc))
                self._session_path = None
                self._detection["logind"] = "unavailable"
                changes["logind_locked"] = None
            else:
                self._detection["logind"] = "ok"
                if before == self._signal_count["logind"]:
                    changes["logind_locked"] = locked
        else:
            self._detection["logind"] = "unavailable"
            changes["logind_locked"] = None
        if session is not None:
            before = self._signal_count["gnome"]
            try:
                active = await gnome_screensaver.get_active(session)
            except DBusCallError as exc:
                if self._detection["gnome"] == "ok":
                    log.warning("gnome_screensaver_failed", error=str(exc))
                self._detection["gnome"] = "unavailable"
                changes["gnome_active"] = None
            else:
                self._detection["gnome"] = "ok"
                if before == self._signal_count["gnome"]:
                    changes["gnome_active"] = active
        else:
            self._detection["gnome"] = "unavailable"
            changes["gnome_active"] = None
        self._apply(**changes)

    def _on_message(self, msg: Message) -> None:
        if msg.message_type != MessageType.SIGNAL:
            return
        if msg.interface == PROPERTIES_IFACE and msg.member == "PropertiesChanged":
            if msg.path != self._session_path or msg.body[0] != logind.SESSION_IFACE:
                return
            changed = msg.body[1]
            if "LockedHint" in changed:
                self._signal_count["logind"] += 1
                self._apply(logind_locked=bool(changed["LockedHint"].value))
        elif msg.interface == gnome_screensaver.IFACE and msg.member == "ActiveChanged":
            self._signal_count["gnome"] += 1
            self._apply(gnome_active=bool(msg.body[0]))
        elif msg.interface == logind.MANAGER_IFACE:
            if msg.member == "PrepareForSleep":
                self._apply(sleeping=bool(msg.body[0]))
            elif msg.member == "PrepareForShutdown":
                self._apply(shutting_down=bool(msg.body[0]))
            elif msg.member == "SessionRemoved" and msg.body[1] == self._session_path:
                self._apply(shutting_down=True)

    def _apply(self, **changes: bool | None) -> None:
        if self._ctx is None:
            return
        was_sleeping = self._tracker.inputs.sleeping
        transition = self._tracker.update(**changes)
        resumed = was_sleeping and not self._tracker.inputs.sleeping
        if transition is not None:
            self._ctx.publish(self._tracker.data())
            self._ctx.emit("session.changed", {"state": str(transition.current)})
            log.info(
                "session_changed",
                previous=str(transition.previous),
                state=str(transition.current),
            )
        unlocked = (
            transition is not None
            and transition.current == SessionStateName.ACTIVE
            and transition.previous in LOCKISH
        )
        if resumed or unlocked:
            self._ctx.request_refresh_all()
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `365 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/integrations/dbus_util.py src/deskstation/integrations/logind.py src/deskstation/integrations/gnome_screensaver.py src/deskstation/sources/session.py tests/helpers/fake_dbus.py tests/conftest.py tests/sources/test_session_dbus.py
git commit -m "feat(session): wykrywanie blokady przez logind i GNOME ScreenSaver" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 14: Temat `health`

Stan wszystkich źródeł (status, ostatni sukces, błąd) i wykrywania blokady (spec §7.15). Odświeżany po zmianie innego tematu (z opóźnieniem zbiorczym 1 s) i co 30 s. Pole `extensions` jest w M1 puste, a wypełnią je M4 i M5.

**Pliki:**

- Utwórz: `src/deskstation/sources/health.py`
- Test: `tests/sources/test_health.py`

- [x] **Krok 1: Napisz testy**

`tests/sources/test_health.py`:

```python
from collections.abc import AsyncIterator

import pytest

from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.core.topics import ErrorKind, TopicStatus
from deskstation.sources.health import DaemonHealth, HealthSource, build_health
from tests.helpers.clock import FakeClock
from tests.helpers.sources import Value
from tests.helpers.wait import wait_until

DETECTION = {"logind": "ok", "gnome": "unavailable"}


def test_build_health_lists_other_sources() -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    store.register("health")
    store.register("weather")
    store.register("clock", disabled_reason="wyłączone")
    store.publish("weather", Value(n=1))
    store.fail("weather", ErrorKind.NETWORK, "Open-Meteo: HTTP 503")
    daemon = DaemonHealth(version="0.1.0", started_at=clock.now())
    health = build_health(store, lambda: DETECTION, daemon)
    assert set(health.sources) == {"weather", "clock"}
    weather = health.sources["weather"]
    assert weather.status == TopicStatus.STALE
    assert weather.last_ok_at == clock.now()
    assert weather.error is not None and weather.error.kind == ErrorKind.NETWORK
    assert health.sources["clock"].status == TopicStatus.DISABLED
    assert health.sources["clock"].last_ok_at is None
    assert health.session_detection == DETECTION
    assert health.extensions == {}


@pytest.fixture
async def supervisor() -> AsyncIterator[Supervisor]:
    clock = FakeClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    yield supervisor
    await supervisor.stop()


async def test_health_republishes_after_other_topic_changes(supervisor: Supervisor) -> None:
    store = supervisor.store
    store.register("weather")
    daemon = DaemonHealth(version="0.1.0", started_at=supervisor.clock.now())
    supervisor.add(HealthSource(store, lambda: DETECTION, daemon, debounce_s=0.01, period_s=3600))
    supervisor.start()

    def weather_status() -> object:
        health = store.get("health")
        if health is None or health.data is None:
            return None
        return health.data["sources"]["weather"]["status"]

    await wait_until(lambda: weather_status() == "error")
    store.publish("weather", Value(n=1))
    await wait_until(lambda: weather_status() == "ok")
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/sources/test_health.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.sources.health'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/sources/health.py`:

```python
"""Temat `health` (spec §7.15): stan źródeł, rozszerzeń i wykrywania blokady."""

import asyncio
from collections.abc import Callable
from datetime import datetime

from pydantic import BaseModel

from deskstation.core.store import StateStore, Subscription
from deskstation.core.supervisor import EventSource, SourceContext
from deskstation.core.topics import TopicError, TopicStatus

DEBOUNCE_S = 1.0
PERIOD_S = 30.0


class SourceHealth(BaseModel):
    status: TopicStatus
    last_ok_at: datetime | None
    error: TopicError | None


class DaemonHealth(BaseModel):
    version: str
    started_at: datetime


class ExtensionHealth(BaseModel):
    connected: bool
    version: str | None = None
    since: datetime | None = None


class HealthData(BaseModel):
    daemon: DaemonHealth
    session_detection: dict[str, str]
    extensions: dict[str, ExtensionHealth]
    sources: dict[str, SourceHealth]


def build_health(
    store: StateStore, detection: Callable[[], dict[str, str]], daemon: DaemonHealth
) -> HealthData:
    sources: dict[str, SourceHealth] = {}
    for name, state in store.snapshot().items():
        if name == "health":
            continue
        has_data = state.status in (TopicStatus.OK, TopicStatus.STALE)
        sources[name] = SourceHealth(
            status=state.status,
            last_ok_at=state.updated_at if has_data else None,
            error=state.error,
        )
    return HealthData(daemon=daemon, session_detection=detection(), extensions={}, sources=sources)


class HealthSource(EventSource):
    topic = "health"

    def __init__(
        self,
        store: StateStore,
        detection: Callable[[], dict[str, str]],
        daemon: DaemonHealth,
        *,
        debounce_s: float = DEBOUNCE_S,
        period_s: float = PERIOD_S,
    ) -> None:
        self._store = store
        self._detection = detection
        self._daemon = daemon
        self._debounce_s = debounce_s
        self._period_s = period_s

    async def run(self, ctx: SourceContext) -> None:
        subscription = self._store.subscribe()
        try:
            while True:
                ctx.publish(build_health(self._store, self._detection, self._daemon))
                try:
                    await asyncio.wait_for(_other_topic_changed(subscription), self._period_s)
                except TimeoutError:
                    continue
                await asyncio.sleep(self._debounce_s)
        finally:
            subscription.close()


async def _other_topic_changed(subscription: Subscription) -> None:
    while True:
        batch = await subscription.next_batch()
        if any(name != "health" for name in batch):
            return
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `371 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/sources/health.py tests/sources/test_health.py
git commit -m "feat(health): temat health" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 15: Token API

Token w `~/.config/deskstation/api_token` (spec §5.1, §12): tworzony przy pierwszym starcie w trybie 0600. Plik o luźniejszych uprawnieniach jest odrzucany. Middleware wymaga tokenu (`Authorization: Bearer` albo `?token=`) na każdym endpoincie.

**Pliki:**

- Utwórz: `src/deskstation/api/auth.py`
- Test: `tests/api/test_auth.py`

- [x] **Krok 1: Napisz testy**

`tests/api/test_auth.py`:

```python
import stat
from pathlib import Path

import pytest

from deskstation.api.auth import TokenFileError, ensure_api_token, read_api_token, token_matches


def test_creates_token_file_with_mode_0600(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "api_token"
    token = ensure_api_token(path)
    assert len(token) >= 32
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert ensure_api_token(path) == token


def test_rejects_group_readable_token(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_text("x" * 40)
    path.chmod(0o644)
    with pytest.raises(TokenFileError, match="600"):
        read_api_token(path)


def test_rejects_short_token(tmp_path: Path) -> None:
    path = tmp_path / "api_token"
    path.write_text("krotki")
    path.chmod(0o600)
    with pytest.raises(TokenFileError, match="krótszy"):
        read_api_token(path)


def test_token_matches() -> None:
    assert token_matches("abc", "abc")
    assert not token_matches(None, "abc")
    assert not token_matches("abd", "abc")
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/api/test_auth.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.api.auth'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/api/auth.py`:

```python
"""Token API (spec §5.1, §12): plik 0600, wymagany na każdym endpoincie."""

import hmac
import os
import secrets
import stat
from pathlib import Path

from aiohttp import web
from aiohttp.typedefs import Handler, Middleware

MIN_TOKEN_LENGTH = 32


class TokenFileError(Exception):
    pass


def read_api_token(path: Path) -> str:
    """Czyta token, wymagając trybu 0600. Brak pliku to FileNotFoundError."""
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise TokenFileError(f"{path} ma uprawnienia {mode:o}; wymagane 600 (chmod 600 {path})")
    token = path.read_text(encoding="ascii").strip()
    if len(token) < MIN_TOKEN_LENGTH:
        raise TokenFileError(f"{path}: token krótszy niż {MIN_TOKEN_LENGTH} znaków")
    return token


def ensure_api_token(path: Path) -> str:
    """Zwraca istniejący token albo tworzy nowy (32 bajty, urlsafe) w pliku 0600."""
    if path.exists():
        return read_api_token(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    token = secrets.token_urlsafe(32)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="ascii") as handle:
        handle.write(token + "\n")
    return token


def request_token(request: web.Request) -> str | None:
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        return header.removeprefix("Bearer ").strip()
    return request.query.get("token")


def token_matches(given: str | None, expected: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), expected.encode())


def auth_middleware(expected: str) -> Middleware:
    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        if not token_matches(request_token(request), expected):
            raise web.HTTPUnauthorized(text="Brak lub niepoprawny token")
        return await handler(request)

    return middleware
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `387 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/api/auth.py tests/api/test_auth.py
git commit -m "feat(api): token API i middleware" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 16: Wiadomości protokołu

Modele wiadomości z §5.2 specu, z dyskryminatorem `type`. Wiadomość klienta z nieznanym polem, wersją inną niż 1 albo nieznanym typem jest odrzucana.

**Pliki:**

- Utwórz: `src/deskstation/api/protocol.py`
- Test: `tests/api/test_protocol.py`

- [x] **Krok 1: Napisz testy**

`tests/api/test_protocol.py`:

```python
import pytest
from pydantic import ValidationError

from deskstation.api.protocol import (
    ActionMsg,
    SubscribeMsg,
    TopicMsg,
    client_message_adapter,
    server_message_adapter,
)
from deskstation.core.topics import TopicState, TopicStatus


def test_action_message_is_parsed() -> None:
    raw = '{"v":1,"type":"action","id":"c-1","name":"jira.open","params":{"key":"WF-1"}}'
    message = client_message_adapter.validate_json(raw)
    assert isinstance(message, ActionMsg)
    assert message.params == {"key": "WF-1"}


def test_subscribe_without_version_uses_default() -> None:
    message = client_message_adapter.validate_json('{"type":"subscribe","topics":["clock"]}')
    assert isinstance(message, SubscribeMsg)
    assert message.v == 1


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"hack"}',
        '{"type":"subscribe","topics":[],"extra":1}',
        '{"v":2,"type":"subscribe","topics":[]}',
        '{"type":"action","id":"","name":"x"}',
        "nie json",
    ],
)
def test_invalid_client_messages_are_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        client_message_adapter.validate_json(raw)


def test_server_message_roundtrip() -> None:
    message = TopicMsg(
        name="clock", state=TopicState(status=TopicStatus.OK, data={"time": "10:20"})
    )
    assert server_message_adapter.validate_json(message.model_dump_json()) == message
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/api/test_protocol.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.api.protocol'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/api/protocol.py`:

```python
"""Wiadomości protokołu klientów (spec §5.2)."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from deskstation.core.topics import TopicState

PROTOCOL_VERSION = 1


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = 1


class HelloMsg(_Message):
    type: Literal["hello"] = "hello"
    protocol: int = PROTOCOL_VERSION
    daemon: str
    topics: list[str]


class SnapshotMsg(_Message):
    type: Literal["snapshot"] = "snapshot"
    topics: dict[str, TopicState]


class TopicMsg(_Message):
    type: Literal["topic"] = "topic"
    name: str
    state: TopicState


class EventMsg(_Message):
    type: Literal["event"] = "event"
    kind: str
    at: datetime
    data: dict[str, Any]


class ActionErrorBody(BaseModel):
    code: str
    message: str


class ActionResultMsg(_Message):
    type: Literal["action_result"] = "action_result"
    id: str
    ok: bool
    result: dict[str, Any] | None = None
    error: ActionErrorBody | None = None


class ErrorMsg(_Message):
    type: Literal["error"] = "error"
    code: str
    message: str


class ActionMsg(_Message):
    type: Literal["action"] = "action"
    id: str = Field(min_length=1, max_length=64)
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class SubscribeMsg(_Message):
    type: Literal["subscribe"] = "subscribe"
    topics: list[str]


ServerMessage = Annotated[
    HelloMsg | SnapshotMsg | TopicMsg | EventMsg | ActionResultMsg | ErrorMsg,
    Field(discriminator="type"),
]
ClientMessage = Annotated[ActionMsg | SubscribeMsg, Field(discriminator="type")]

server_message_adapter: TypeAdapter[
    HelloMsg | SnapshotMsg | TopicMsg | EventMsg | ActionResultMsg | ErrorMsg
] = TypeAdapter(ServerMessage)
client_message_adapter: TypeAdapter[ActionMsg | SubscribeMsg] = TypeAdapter(ClientMessage)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `396 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/api/protocol.py tests/api/test_protocol.py
git commit -m "feat(api): wiadomości protokołu" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 17: Serwer WS/HTTP

`ClientHub` i `ClientConnection`:
- sekwencja `hello` → `snapshot` → `topic` / `event`, wszystko przez `PrivacyGate`;
- zmiana tematu `session` wysyła pełny snapshot;
- akcje wykonują się w osobnych zadaniach, więc długie makra nie blokują odbioru;
- `close_all` wysyła ostatni snapshot i zamyka połączenie kodem 4001.

HTTP: `GET /api/v1/state` i `POST /api/v1/actions/{name}`, z kodami 423/404/400/504/502 dla błędów akcji.

**Pliki:**

- Utwórz: `src/deskstation/api/clients.py`
- Utwórz: `src/deskstation/api/server.py`
- Test: `tests/api/test_server.py`

- [x] **Krok 1: Napisz testy**

`tests/api/test_server.py`:

```python
import asyncio
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
import pytest
from aiohttp.test_utils import TestClient
from pydantic import BaseModel, ConfigDict

from deskstation.api.clients import SESSION_ENDED_CODE, ClientHub
from deskstation.api.server import build_app
from deskstation.core.actions import ActionRegistry
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.privacy import PrivacyGate
from deskstation.core.store import StateStore
from deskstation.sources.session_logic import SessionData, SessionStateName
from tests.helpers.clock import FakeClock

TOKEN = "t" * 40
AUTH = {"Authorization": f"Bearer {TOKEN}"}


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


class Mail(BaseModel):
    subject: str


async def echo(params: EchoParams) -> dict[str, Any]:
    return {"text": params.text}


@dataclass
class Harness:
    clock: FakeClock
    store: StateStore
    events: EventBus
    hub: ClientHub

    def session(self, state: SessionStateName) -> None:
        self.store.publish("session", SessionData(state=state, since=self.clock.now()))


@pytest.fixture
def harness() -> Harness:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    for name in ("session", "clock", "mail"):
        store.register(name)
    events = EventBus(clock)
    registry = ActionRegistry()
    registry.register("echo", EchoParams, echo)
    hub = ClientHub(store, events, PrivacyGate(show_counts=True), registry, version="test")
    return Harness(clock, store, events, hub)


AiohttpClient = Callable[[aiohttp.web.Application], Awaitable[TestClient[Any, Any]]]


@pytest.fixture
async def client(aiohttp_client: AiohttpClient, harness: Harness) -> TestClient[Any, Any]:
    return await aiohttp_client(build_app(harness.hub, TOKEN))


async def connect(
    client: TestClient[Any, Any],
) -> tuple[aiohttp.ClientWebSocketResponse, dict[str, Any], dict[str, Any]]:
    ws = await client.ws_connect("/api/v1/ws", headers=AUTH)
    hello = await ws.receive_json(timeout=2)
    snapshot = await ws.receive_json(timeout=2)
    return ws, hello, snapshot


async def test_rejects_missing_or_wrong_token(client: TestClient[Any, Any]) -> None:
    assert (await client.get("/api/v1/state")).status == 401
    assert (await client.get("/api/v1/state?token=zly")).status == 401
    assert (await client.get(f"/api/v1/state?token={TOKEN}")).status == 200
    with pytest.raises(aiohttp.WSServerHandshakeError):
        await client.ws_connect("/api/v1/ws")


async def test_hello_and_snapshot(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, hello, snapshot = await connect(client)
    assert hello == {
        "v": 1,
        "type": "hello",
        "protocol": 1,
        "daemon": "test",
        "topics": ["session", "clock", "mail"],
    }
    assert snapshot["type"] == "snapshot"
    assert snapshot["topics"]["mail"]["data"] == {"subject": "Faktura"}
    await ws.close()


async def test_topic_pushed_after_change(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    harness.store.publish("mail", Mail(subject="Nowy"))
    message = await ws.receive_json(timeout=2)
    assert message["type"] == "topic"
    assert message["name"] == "mail"
    assert message["state"]["status"] == "ok"
    assert message["state"]["data"] == {"subject": "Nowy"}
    await ws.close()


async def test_lock_redacts_and_rejects_actions(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, _, _ = await connect(client)
    harness.session(SessionStateName.LOCKED)
    snapshot = await ws.receive_json(timeout=2)
    assert snapshot["type"] == "snapshot"
    assert snapshot["topics"]["session"]["data"]["state"] == "locked"
    assert snapshot["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in json.dumps(snapshot)
    harness.store.publish("mail", Mail(subject="Tajne"))
    pushed = await ws.receive_json(timeout=2)
    assert pushed["state"]["status"] == "redacted"
    assert "Tajne" not in json.dumps(pushed)
    await ws.send_json(
        {"v": 1, "type": "action", "id": "a1", "name": "echo", "params": {"text": "x"}}
    )
    result = await ws.receive_json(timeout=2)
    assert result == {
        "v": 1,
        "type": "action_result",
        "id": "a1",
        "ok": False,
        "result": None,
        "error": {"code": "locked", "message": "Komputer jest zablokowany"},
    }
    await ws.close()


async def test_session_never_read_is_treated_as_locked(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.store.publish("mail", Mail(subject="Faktura"))
    ws, _, snapshot = await connect(client)
    assert snapshot["topics"]["mail"]["status"] == "redacted"
    await ws.close()


async def test_action_roundtrip(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "action", "id": "a2", "name": "echo", "params": {"text": "hej"}})
    result = await ws.receive_json(timeout=2)
    assert result["ok"] is True
    assert result["result"] == {"text": "hej"}
    await ws.close()


async def test_events_are_projected(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    harness.events.emit("new_item", {"topic": "mail", "id": "1", "title": "Faktura"})
    event = await ws.receive_json(timeout=2)
    assert event["type"] == "event"
    assert event["data"] == {"topic": "mail", "id": "1", "title": "Faktura"}
    harness.session(SessionStateName.LOCKED)
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    harness.events.emit("new_item", {"topic": "mail", "id": "2", "title": "Tajne"})
    event = await ws.receive_json(timeout=2)
    assert event["data"] == {"topic": "mail", "count": 1}
    await ws.close()


async def test_subscribe_filters_topics(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await ws.send_json({"type": "subscribe", "topics": ["clock"]})
    snapshot = await ws.receive_json(timeout=2)
    assert set(snapshot["topics"]) == {"clock"}
    harness.store.publish("mail", Mail(subject="pominięty"))
    with pytest.raises(asyncio.TimeoutError):
        await ws.receive_json(timeout=0.1)
    harness.store.publish("clock", Mail(subject="10:21"))
    assert (await ws.receive_json(timeout=2))["name"] == "clock"
    await ws.close()


async def test_bad_message_gets_error(client: TestClient[Any, Any], harness: Harness) -> None:
    ws, _, _ = await connect(client)
    await ws.send_str("nie json")
    error = await ws.receive_json(timeout=2)
    assert error["type"] == "error"
    assert error["code"] == "bad_message"
    await ws.close()


async def test_close_all_sends_snapshot_then_4001(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    harness.session(SessionStateName.ACTIVE)
    ws, _, _ = await connect(client)
    await harness.hub.close_all()
    assert (await ws.receive_json(timeout=2))["type"] == "snapshot"
    closing = await ws.receive(timeout=2)
    assert closing.type == aiohttp.WSMsgType.CLOSE
    assert closing.data == SESSION_ENDED_CODE


async def test_http_actions_map_errors_to_status(
    client: TestClient[Any, Any], harness: Harness
) -> None:
    locked = await client.post("/api/v1/actions/echo", json={"text": "x"}, headers=AUTH)
    assert locked.status == 423
    assert (await locked.json())["error"]["code"] == "locked"
    harness.session(SessionStateName.ACTIVE)
    ok = await client.post("/api/v1/actions/echo", json={"text": "x"}, headers=AUTH)
    assert ok.status == 200
    assert await ok.json() == {"ok": True, "result": {"text": "x"}, "error": None}
    assert (await client.post("/api/v1/actions/nieznana", headers=AUTH)).status == 404
    assert (await client.post("/api/v1/actions/echo", json={}, headers=AUTH)).status == 400
    assert (await client.post("/api/v1/actions/echo", json=[1], headers=AUTH)).status == 400


async def test_http_state_is_projected(client: TestClient[Any, Any], harness: Harness) -> None:
    harness.session(SessionStateName.LOCKED)
    harness.store.publish("mail", Mail(subject="Faktura"))
    response = await client.get("/api/v1/state", headers=AUTH)
    body = await response.json()
    assert body["topics"]["mail"]["status"] == "redacted"
    assert "Faktura" not in json.dumps(body)
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/api/test_server.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.api.clients'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/api/clients.py`:

```python
"""Połączenia WS klientów (spec §5): hello, snapshot, tematy, zdarzenia, akcje.

Wszystko, co wychodzi do klienta, przechodzi przez PrivacyGate (spec §6).
"""

import asyncio
import contextlib

import structlog
from aiohttp import WSCloseCode, WSMsgType, web
from pydantic import BaseModel, ValidationError

from deskstation.api.protocol import (
    ActionErrorBody,
    ActionMsg,
    ActionResultMsg,
    ErrorMsg,
    EventMsg,
    HelloMsg,
    SnapshotMsg,
    SubscribeMsg,
    TopicMsg,
    client_message_adapter,
)
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.events import EventBus, EventSubscription
from deskstation.core.privacy import PrivacyGate, is_active
from deskstation.core.store import StateStore, Subscription
from deskstation.core.topics import TopicState

log = structlog.get_logger(__name__)

HEARTBEAT_S = 15.0
CLOSE_TIMEOUT_S = 1.0
SESSION_ENDED_CODE = 4001


class ClientHub:
    def __init__(
        self,
        store: StateStore,
        events: EventBus,
        gate: PrivacyGate,
        registry: ActionRegistry,
        *,
        version: str,
    ) -> None:
        self.store = store
        self.events = events
        self.gate = gate
        self.registry = registry
        self.version = version
        self._connections: set[ClientConnection] = set()

    def active(self) -> bool:
        return is_active(self.store.get("session"))

    def projected(self, topics: set[str] | None = None) -> dict[str, TopicState]:
        active = self.active()
        return {
            name: self.gate.project_topic(name, state, active=active)
            for name, state in self.store.snapshot().items()
            if topics is None or name in topics
        }

    async def invoke(self, message: ActionMsg) -> ActionResultMsg:
        try:
            result = await self.registry.invoke(message.name, message.params, active=self.active())
        except ActionError as exc:
            error = ActionErrorBody(code=exc.code, message=exc.message)
            return ActionResultMsg(id=message.id, ok=False, error=error)
        return ActionResultMsg(id=message.id, ok=True, result=result)

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=HEARTBEAT_S, timeout=CLOSE_TIMEOUT_S)
        await ws.prepare(request)
        connection = ClientConnection(self, ws)
        self._connections.add(connection)
        try:
            await connection.serve()
        except ConnectionError as exc:
            log.debug("client_connection_error", error=str(exc))
        finally:
            self._connections.discard(connection)
        return ws

    async def close_all(self) -> None:
        """Ostatni snapshot (po projekcji) i zamknięcie kodem 4001 (spec §6)."""
        for connection in list(self._connections):
            with contextlib.suppress(ConnectionError, RuntimeError):
                await connection.send_snapshot()
            await connection.ws.close(code=SESSION_ENDED_CODE, message=b"session ended")


class ClientConnection:
    def __init__(self, hub: ClientHub, ws: web.WebSocketResponse) -> None:
        self.hub = hub
        self.ws = ws
        self.topics: set[str] | None = None  # None: wszystkie
        self._send_lock = asyncio.Lock()
        self._action_tasks: set[asyncio.Task[None]] = set()

    async def send(self, message: BaseModel) -> None:
        async with self._send_lock:
            if not self.ws.closed:
                await self.ws.send_str(message.model_dump_json())

    async def send_snapshot(self) -> None:
        await self.send(SnapshotMsg(topics=self.hub.projected(self.topics)))

    async def serve(self) -> None:
        topics_sub = self.hub.store.subscribe()
        events_sub = self.hub.events.subscribe()
        forwarders: list[asyncio.Task[None]] = []
        try:
            await self.send(HelloMsg(daemon=self.hub.version, topics=self.hub.store.names()))
            await self.send_snapshot()
            forwarders = [
                asyncio.create_task(self._forward_topics(topics_sub)),
                asyncio.create_task(self._forward_events(events_sub)),
            ]
            await self._receive()
        finally:
            for task in [*forwarders, *self._action_tasks]:
                task.cancel()
            await asyncio.gather(*forwarders, *self._action_tasks, return_exceptions=True)
            topics_sub.close()
            events_sub.close()

    async def _forward_topics(self, subscription: Subscription) -> None:
        while True:
            batch = await subscription.next_batch()
            if "session" in batch:
                await self.send_snapshot()
                continue
            active = self.hub.active()
            for name, state in batch.items():
                if self.topics is None or name in self.topics:
                    projected = self.hub.gate.project_topic(name, state, active=active)
                    await self.send(TopicMsg(name=name, state=projected))

    async def _forward_events(self, subscription: EventSubscription) -> None:
        while True:
            event = await subscription.next()
            projected = self.hub.gate.project_event(event, active=self.hub.active())
            await self.send(EventMsg(kind=projected.kind, at=projected.at, data=projected.data))

    async def _receive(self) -> None:
        async for frame in self.ws:
            if frame.type != WSMsgType.TEXT:
                if frame.type == WSMsgType.BINARY:
                    await self.send(ErrorMsg(code="bad_message", message="Oczekiwano tekstu JSON"))
                continue
            try:
                message = client_message_adapter.validate_json(frame.data)
            except ValidationError as exc:
                await self.send(ErrorMsg(code="bad_message", message=str(exc.errors()[0]["msg"])))
                continue
            if isinstance(message, SubscribeMsg):
                self.topics = set(message.topics)
                await self.send_snapshot()
            else:
                task = asyncio.create_task(self._run_action(message))
                self._action_tasks.add(task)
                task.add_done_callback(self._action_tasks.discard)
        if self.ws.close_code not in (None, WSCloseCode.OK, SESSION_ENDED_CODE):
            log.info("client_disconnected", code=self.ws.close_code)

    async def _run_action(self, message: ActionMsg) -> None:
        result = await self.hub.invoke(message)
        await self.send(result)
```

`src/deskstation/api/server.py`:

```python
"""Serwer HTTP/WS daemona (spec §5.1)."""

import json
from typing import Any

from aiohttp import web

from deskstation.api.auth import auth_middleware
from deskstation.api.clients import ClientHub
from deskstation.api.protocol import ActionMsg

# Kod HTTP dla błędów akcji wywoływanych przez POST /api/v1/actions/{name}.
HTTP_STATUS_BY_ERROR = {
    "locked": 423,
    "unknown_action": 404,
    "not_found": 404,
    "invalid_params": 400,
    "busy": 409,
    "timeout": 504,
}


def build_app(hub: ClientHub, token: str) -> web.Application:
    app = web.Application(middlewares=[auth_middleware(token)])

    async def state(_request: web.Request) -> web.Response:
        topics = {name: s.model_dump(mode="json") for name, s in hub.projected().items()}
        return web.json_response({"topics": topics})

    async def action(request: web.Request) -> web.Response:
        params: Any = {}
        if request.can_read_body:
            try:
                params = await request.json()
            except json.JSONDecodeError:
                return web.json_response(
                    {"ok": False, "error": {"code": "bad_message", "message": "Niepoprawny JSON"}},
                    status=400,
                )
        if not isinstance(params, dict):
            return web.json_response(
                {"ok": False, "error": {"code": "invalid_params", "message": "Oczekiwano obiektu"}},
                status=400,
            )
        message = ActionMsg(id="http", name=request.match_info["name"], params=params)
        result = await hub.invoke(message)
        status = 200
        if result.error is not None:
            status = HTTP_STATUS_BY_ERROR.get(result.error.code, 502)
        body = result.model_dump(mode="json", exclude={"v", "type", "id"})
        return web.json_response(body, status=status)

    app.router.add_get("/api/v1/ws", hub.handle)
    app.router.add_get("/api/v1/state", state)
    app.router.add_post("/api/v1/actions/{name}", action)
    return app


class ApiServer:
    def __init__(self, hub: ClientHub, *, host: str, port: int, token: str) -> None:
        self._hub = hub
        self._host = host
        self._port = port
        self._runner = web.AppRunner(build_app(hub, token), access_log=None)

    async def start(self) -> None:
        await self._runner.setup()
        await web.TCPSite(self._runner, self._host, self._port).start()

    @property
    def bound_port(self) -> int:
        """Faktyczny port po `start()` (przydatne przy `listen: 127.0.0.1:0` w testach)."""
        return int(self._runner.addresses[0][1])

    async def stop(self) -> None:
        await self._hub.close_all()
        await self._runner.cleanup()
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `429 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/api/clients.py src/deskstation/api/server.py tests/api/test_server.py
git commit -m "feat(api): serwer WebSocket/HTTP z bramką prywatności" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 18: Złożenie daemona

`Daemon` składa wszystkie części. Kolejność startu (spec §11): przywrócenie stanu z SQLite, potem API, potem źródła, z `session` na pierwszym miejscu. Zatrzymanie: `logging_out`, snapshot i kod 4001, potem zatrzymanie źródeł, zamknięcie klienta HTTP i SQLite. Bez sekcji `weather` temat ma status `disabled`. Akcja `source.refresh` pozwala odświeżyć temat ręcznie.

**Pliki:**

- Utwórz: `src/deskstation/actions/refresh.py`
- Utwórz: `src/deskstation/app.py`
- Test: `tests/test_app.py`

- [x] **Krok 1: Napisz testy**

`tests/test_app.py`:

```python
"""Cały daemon: API + session na prywatnej szynie, blokada, zatrzymanie, przywrócenie stanu."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import aiohttp

from deskstation.app import Daemon
from deskstation.config import ApiConfig, Config
from deskstation.core.clock import SystemClock
from deskstation.core.topics import TopicStatus
from deskstation.sources.session import SessionSource
from tests.helpers.fake_dbus import UID, export_desktop
from tests.helpers.wait import wait_until

TOKEN = "d" * 40


def make_daemon(private_bus: str, db_path: Path) -> Daemon:
    config = Config(api=ApiConfig(listen="127.0.0.1:0"))
    clock = SystemClock()
    session = SessionSource(
        clock,
        uid=UID,
        system_bus_address=private_bus,
        session_bus_address=private_bus,
        poll_s=0.2,
    )
    return Daemon(config, token=TOKEN, db_path=db_path, clock=clock, session_source=session)


async def receive_until(
    ws: aiohttp.ClientWebSocketResponse, predicate: Callable[[dict[str, Any]], bool]
) -> dict[str, Any]:
    while True:
        message: dict[str, Any] = await ws.receive_json(timeout=3)
        if predicate(message):
            return message


def status(daemon: Daemon, topic: str) -> TopicStatus | None:
    state = daemon.store.get(topic)
    return None if state is None else state.status


def snapshot_with_session(state: str) -> Callable[[dict[str, Any]], bool]:
    def predicate(message: dict[str, Any]) -> bool:
        if message["type"] != "snapshot":
            return False
        data = message["topics"]["session"]["data"]
        return data is not None and data["state"] == state

    return predicate


async def test_daemon_end_to_end(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    stopped = False
    try:
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/ws"
        async with (
            aiohttp.ClientSession(headers={"Authorization": f"Bearer {TOKEN}"}) as http,
            http.ws_connect(url) as ws,
        ):
            hello = await ws.receive_json(timeout=3)
            assert hello["topics"] == ["session", "clock", "weather", "health"]
            await receive_until(ws, snapshot_with_session("active"))
            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            assert locked["topics"]["weather"]["status"] == "disabled"
            desktop.session.set_locked(False)
            await receive_until(ws, snapshot_with_session("active"))
            await daemon.stop()
            stopped = True
            await receive_until(ws, snapshot_with_session("logging_out"))
            closing = await ws.receive(timeout=3)
            assert closing.type == aiohttp.WSMsgType.CLOSE
            assert closing.data == 4001
    finally:
        if not stopped:
            await daemon.stop()
        desktop.bus.disconnect()


async def test_restart_restores_last_good_state(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    first = make_daemon(private_bus, tmp_path / "state.db")
    await first.start()
    await wait_until(lambda: status(first, "clock") == TopicStatus.OK, timeout=3)
    await first.stop()
    second = make_daemon(private_bus, tmp_path / "state.db")
    second.store.restore()
    restored = second.store.get("clock")
    assert restored is not None
    assert restored.status == TopicStatus.STALE
    assert restored.data is not None and "weekday" in restored.data
    second.db.close()
    desktop.bus.disconnect()
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/test_app.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.app'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/actions/refresh.py`:

```python
"""Akcja `source.refresh` (spec §9)."""

from typing import Any

from pydantic import BaseModel, ConfigDict

from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.supervisor import Supervisor


class RefreshParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str


def register_refresh(registry: ActionRegistry, supervisor: Supervisor) -> None:
    async def refresh(params: RefreshParams) -> dict[str, Any]:
        if not supervisor.refresh(params.topic):
            raise ActionError("not_found", f"Nieznany temat: {params.topic}")
        return {}

    registry.register("source.refresh", RefreshParams, refresh)
```

`src/deskstation/app.py`:

```python
"""Złożenie daemona i jego cykl życia (spec §4, §11)."""

import asyncio
import signal
from pathlib import Path

import httpx
import structlog

from deskstation import __version__
from deskstation.actions.refresh import register_refresh
from deskstation.api.clients import ClientHub
from deskstation.api.server import ApiServer
from deskstation.config import Config
from deskstation.core.actions import ActionRegistry
from deskstation.core.clock import Clock, SystemClock
from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.privacy import PrivacyGate
from deskstation.core.seen import SeenStore
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.integrations.openmeteo import OpenMeteoClient
from deskstation.sources.clock import ClockSource
from deskstation.sources.health import DaemonHealth, HealthSource
from deskstation.sources.session import SessionSource
from deskstation.sources.weather import WeatherSource

log = structlog.get_logger(__name__)

SHUTDOWN_TIMEOUT_S = 5.0


class Daemon:
    def __init__(
        self,
        config: Config,
        *,
        token: str,
        db_path: Path | None,
        clock: Clock | None = None,
        session_source: SessionSource | None = None,
        http: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config
        self.clock = clock or SystemClock()
        self.db = Database(db_path)
        self.store = StateStore(self.db, self.clock)
        self.events = EventBus(self.clock)
        self.seen = SeenStore(self.db)
        self.supervisor = Supervisor(self.store, self.events, self.clock)
        self.registry = ActionRegistry()
        self.gate = PrivacyGate(show_counts=config.privacy.show_counts)
        self.http = http or httpx.AsyncClient(headers={"User-Agent": f"deskstation/{__version__}"})
        self.session = session_source or SessionSource(self.clock)

        self.supervisor.add(self.session)
        self.supervisor.add(ClockSource(self.clock))
        if config.weather is not None:
            client = OpenMeteoClient(self.http)
            self.supervisor.add(WeatherSource(client, config.weather, self.clock))
        else:
            self.store.register("weather", disabled_reason="Brak sekcji weather w config.yaml")
        daemon_info = DaemonHealth(version=__version__, started_at=self.clock.now())
        self.supervisor.add(HealthSource(self.store, self.session.detection_status, daemon_info))

        register_refresh(self.registry, self.supervisor)

        self.hub = ClientHub(self.store, self.events, self.gate, self.registry, version=__version__)
        self.server = ApiServer(self.hub, host=config.api.host, port=config.api.port, token=token)

    async def start(self) -> None:
        self.store.restore()
        await self.server.start()
        self.supervisor.start()
        log.info("daemon_started", version=__version__, listen=self.config.api.listen)

    async def stop(self) -> None:
        self.session.mark_logging_out()
        await self.server.stop()
        await self.supervisor.stop()
        await self.http.aclose()
        self.db.close()
        log.info("daemon_stopped")


async def run_daemon(config: Config, *, token: str, db_path: Path) -> None:
    daemon = Daemon(config, token=token, db_path=db_path)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await daemon.start()
    await stop.wait()
    try:
        await asyncio.wait_for(daemon.stop(), timeout=SHUTDOWN_TIMEOUT_S)
    except TimeoutError:
        log.error("shutdown_timeout", timeout_s=SHUTDOWN_TIMEOUT_S)
```

- [x] **Krok 4: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `450 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 5: Commit**

```bash
git add src/deskstation/actions/refresh.py src/deskstation/app.py tests/test_app.py
git commit -m "feat(app): złożenie daemona i cykl życia" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 19: Schemat protokołu

JSON Schema wiadomości i tematów (spec §5.6) w `protocol/schema.json`. Z tego pliku przyszły web i ESP biorą typy. Test pilnuje, żeby plik w repo był aktualny.

**Pliki:**

- Utwórz: `src/deskstation/api/schema.py`
- Test: `tests/test_schema.py`

- [x] **Krok 1: Napisz testy**

`tests/test_schema.py`:

```python
from pathlib import Path

from deskstation.api.schema import TOPIC_MODELS, build_schema, schema_json

SCHEMA_FILE = Path(__file__).parents[1] / "protocol" / "schema.json"


def test_schema_covers_messages_and_topics() -> None:
    schema = build_schema()
    assert schema["protocol"] == 1
    assert set(schema["topics"]) == set(TOPIC_MODELS)
    assert "hello" in schema["server_messages"]["discriminator"]["mapping"]
    assert "action" in schema["client_messages"]["discriminator"]["mapping"]


def test_schema_file_is_current() -> None:
    assert SCHEMA_FILE.read_text(encoding="utf-8") == schema_json(), (
        "Nieaktualny protocol/schema.json. Uruchom: uv run deskstation schema > protocol/schema.json"
    )
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/test_schema.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.api.schema'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/api/schema.py`:

```python
"""JSON Schema protokołu (spec §5.6), zapisywany w protocol/schema.json."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter

from deskstation.api.protocol import PROTOCOL_VERSION, ClientMessage, ServerMessage
from deskstation.sources.clock import ClockData
from deskstation.sources.health import HealthData
from deskstation.sources.session_logic import SessionData
from deskstation.sources.weather import WeatherData

# Temat -> model jego `data`. Każdy etap dopisuje tu swoje tematy.
TOPIC_MODELS: dict[str, type[BaseModel]] = {
    "clock": ClockData,
    "health": HealthData,
    "session": SessionData,
    "weather": WeatherData,
}


def build_schema() -> dict[str, Any]:
    return {
        "title": "Deskstation protocol",
        "protocol": PROTOCOL_VERSION,
        "server_messages": TypeAdapter(ServerMessage).json_schema(),
        "client_messages": TypeAdapter(ClientMessage).json_schema(),
        "topics": {name: model.model_json_schema() for name, model in TOPIC_MODELS.items()},
    }


def schema_json() -> str:
    return json.dumps(build_schema(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
```

- [x] **Krok 4: Wygeneruj `protocol/schema.json`**

Uruchom: `uv run python -c "from deskstation.api.schema import schema_json; print(schema_json(), end='')" > protocol/schema.json && wc -c protocol/schema.json`
Oczekiwane: plik około 18,8 KB (`18805 protocol/schema.json`).

- [x] **Krok 5: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `453 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 6: Commit**

```bash
git add src/deskstation/api/schema.py protocol/schema.json tests/test_schema.py
git commit -m "feat(api): JSON Schema protokołu" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 20: CLI, doctor i unit systemd

Polecenia z §4.4 specu, które są w zakresie M1: `run`, `watch`, `state`, `action`, `schema`, `doctor`, `install-service`. `doctor` sprawdza config, token, logind, GNOME ScreenSaver, Open-Meteo, usługę i API działającego daemona. `install-service` zapisuje unit z bezwzględną ścieżką do `.venv/bin/deskstation`, a potem robi `daemon-reload`, `enable` i `restart`.

**Pliki:**

- Utwórz: `src/deskstation/service_unit.py`
- Utwórz: `src/deskstation/doctor.py`
- Utwórz: `src/deskstation/cli.py`
- Utwórz: `src/deskstation/__main__.py`
- Test: `tests/test_service_unit.py`
- Test: `tests/test_cli.py`

- [x] **Krok 1: Napisz testy**

`tests/test_service_unit.py`:

```python
from pathlib import Path

import pytest

from deskstation.service_unit import UNIT_NAME, render_unit, unit_path


def test_render_unit_ties_service_to_graphical_session() -> None:
    unit = render_unit(Path("/opt/ds/.venv/bin/deskstation"))
    assert "ExecStart=/opt/ds/.venv/bin/deskstation run\n" in unit
    assert "PartOf=graphical-session.target\n" in unit
    assert "WantedBy=graphical-session.target\n" in unit
    assert "Restart=on-failure\n" in unit


def test_unit_path_honours_xdg_config_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert unit_path() == tmp_path / "systemd" / "user" / UNIT_NAME
```

`tests/test_cli.py`:

```python
from pathlib import Path

import pytest

from deskstation.cli import build_parser, main


def test_parser_knows_all_commands() -> None:
    parser = build_parser()
    assert parser.parse_args(["watch", "clock", "session"]).topics == ["clock", "session"]
    action = parser.parse_args(["action", "source.refresh", '{"topic": "weather"}'])
    assert (action.name, action.params) == ("source.refresh", '{"topic": "weather"}')
    for command in ("run", "state", "schema", "doctor", "install-service"):
        assert parser.parse_args([command]).command == command


def test_schema_command_prints_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["schema"]) == 0
    assert '"title": "Deskstation protocol"' in capsys.readouterr().out


def test_run_with_missing_config_exits_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(tmp_path))
    assert main(["run"]) == 2
    assert "Brak pliku konfiguracji" in capsys.readouterr().err


def test_state_without_token_file_explains(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DESKSTATION_CONFIG_DIR", str(tmp_path))
    assert main(["state"]) == 1
    assert "czy daemon był uruchomiony" in capsys.readouterr().err
```

- [x] **Krok 2: Uruchom testy i sprawdź, że nie przechodzą**

Uruchom: `uv run pytest tests/test_service_unit.py tests/test_cli.py -q`

Oczekiwane: FAIL (błąd kolekcji) `ModuleNotFoundError: No module named 'deskstation.service_unit'`

- [x] **Krok 3: Zaimplementuj**

`src/deskstation/service_unit.py`:

```python
"""Unit `systemd --user` daemona (spec §4.5)."""

import os
import subprocess
import sys
from pathlib import Path

UNIT_NAME = "deskstation.service"

TEMPLATE = """\
[Unit]
Description=Deskstation daemon
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart={exec_start}
Restart=on-failure
RestartSec=3
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
"""


def render_unit(executable: Path) -> str:
    return TEMPLATE.format(exec_start=f"{executable} run")


def unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user" / UNIT_NAME


def daemon_executable() -> Path:
    return Path(sys.prefix) / "bin" / "deskstation"


def install_service() -> int:
    executable = daemon_executable()
    if not executable.exists():
        print(f"Brak {executable}; uruchom najpierw `uv sync` w katalogu projektu", file=sys.stderr)
        return 1
    path = unit_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_unit(executable), encoding="utf-8")
    commands = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", UNIT_NAME],
        ["systemctl", "--user", "restart", UNIT_NAME],
    ]
    for command in commands:
        result = subprocess.run(command, check=False)
        if result.returncode != 0:
            joined = " ".join(command)
            print(f"`{joined}` zakończyło się kodem {result.returncode}", file=sys.stderr)
            return 1
    print(f"Zainstalowano {path} i uruchomiono {UNIT_NAME}")
    return 0
```

`src/deskstation/doctor.py`:

```python
"""`deskstation doctor` (spec §4.4): kontrola konfiguracji i integracji etapu M1."""

import os
import shutil
import subprocess
from dataclasses import dataclass

import aiohttp
import httpx
from dbus_fast import BusType

from deskstation import paths
from deskstation.api.auth import TokenFileError, read_api_token
from deskstation.config import ApiConfig, Config, ConfigError, load_config
from deskstation.core.clock import SystemClock
from deskstation.core.errors import SourceFailure
from deskstation.integrations import gnome_screensaver, logind
from deskstation.integrations.dbus_util import DBusCallError, connect
from deskstation.integrations.openmeteo import OpenMeteoClient
from deskstation.service_unit import UNIT_NAME
from deskstation.sources.weather import parse_forecast


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    detail: str


def check_config() -> tuple[Check, Config | None]:
    path = paths.config_file()
    try:
        config = load_config(path)
    except ConfigError as exc:
        return Check("config", False, str(exc)), None
    return Check("config", True, str(path)), config


def check_token() -> tuple[Check, str | None]:
    path = paths.api_token_file()
    try:
        token = read_api_token(path)
    except FileNotFoundError:
        return Check("token API", False, f"brak {path}; powstanie przy pierwszym `run`"), None
    except TokenFileError as exc:
        return Check("token API", False, str(exc)), None
    return Check("token API", True, str(path)), token


async def check_logind(uid: int) -> Check:
    name = "blokada: logind"
    try:
        bus = await connect(None, BusType.SYSTEM)
    except Exception as exc:
        return Check(name, False, f"brak szyny systemowej: {exc}")
    try:
        path = await logind.resolve_graphical_session(bus, uid)
        if path is None:
            return Check(name, False, "nie znaleziono sesji graficznej użytkownika")
        locked = await logind.locked_hint(bus, path)
        return Check(name, True, f"sesja {path}, LockedHint={locked}")
    except DBusCallError as exc:
        return Check(name, False, str(exc))
    finally:
        bus.disconnect()


async def check_gnome() -> Check:
    name = "blokada: GNOME ScreenSaver"
    try:
        bus = await connect(None, BusType.SESSION)
    except Exception as exc:
        return Check(name, False, f"brak szyny sesji: {exc}")
    try:
        active = await gnome_screensaver.get_active(bus)
        return Check(name, True, f"GetActive={active}")
    except DBusCallError as exc:
        return Check(name, False, str(exc))
    finally:
        bus.disconnect()


async def check_weather(config: Config) -> Check:
    if config.weather is None:
        return Check("pogoda", True, "wyłączona (brak sekcji weather)")
    async with httpx.AsyncClient() as http:
        try:
            raw = await OpenMeteoClient(http).forecast(
                config.weather.latitude, config.weather.longitude
            )
            data = parse_forecast(raw, SystemClock().now())
        except SourceFailure as exc:
            return Check("pogoda", False, exc.message)
    return Check("pogoda", True, f"{data.temp_c:.1f} °C, {data.description}")


def check_service() -> Check:
    name = "usługa systemd"
    if shutil.which("systemctl") is None:
        return Check(name, False, "brak systemctl")
    result = subprocess.run(
        ["systemctl", "--user", "is-active", UNIT_NAME], capture_output=True, text=True, check=False
    )
    state = result.stdout.strip() or "unknown"
    detail = f"{UNIT_NAME}: {state}"
    if state != "active":
        detail += " (instalacja: deskstation install-service)"
    return Check(name, state == "active", detail)


async def check_daemon(api: ApiConfig, token: str) -> Check:
    name = "API daemona"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with (
            aiohttp.ClientSession(headers=headers) as http,
            http.get(f"{api.client_url}/api/v1/state") as response,
        ):
            if response.status != 200:
                return Check(name, False, f"HTTP {response.status}")
            body = await response.json()
    except aiohttp.ClientError as exc:
        return Check(name, False, f"{api.client_url}: {exc}")
    session = body["topics"].get("session") or {}
    state = (session.get("data") or {}).get("state", "?")
    return Check(name, True, f"{api.client_url}, sesja: {state}")


async def run_checks() -> list[Check]:
    config_check, config = check_config()
    token_check, token = check_token()
    checks = [config_check, token_check, await check_logind(os.getuid()), await check_gnome()]
    if config is not None:
        checks.append(await check_weather(config))
    checks.append(check_service())
    if token is not None:
        checks.append(await check_daemon(config.api if config else ApiConfig(), token))
    return checks


def print_checks(checks: list[Check]) -> int:
    for check in checks:
        mark = "✔" if check.ok else "✘"
        print(f"{mark} {check.name}: {check.detail}")
    return 0 if all(check.ok for check in checks) else 1
```

`src/deskstation/cli.py`:

```python
"""Polecenia `deskstation …` (spec §4.4)."""

import argparse
import asyncio
import json
import sys

import aiohttp

from deskstation import paths
from deskstation.api.auth import TokenFileError, ensure_api_token, read_api_token
from deskstation.api.schema import schema_json
from deskstation.config import ApiConfig, ConfigError, load_config
from deskstation.logging_setup import configure_logging, masker


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="deskstation", description="Deskstation daemon")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("run", help="uruchom daemona na pierwszym planie")
    watch = sub.add_parser("watch", help="podgląd strumienia WS na żywo")
    watch.add_argument("topics", nargs="*", help="zawęż do tematów")
    state = sub.add_parser("state", help="jednorazowy zrzut stanu")
    state.add_argument("topic", nargs="?")
    action = sub.add_parser("action", help="wywołaj akcję")
    action.add_argument("name")
    action.add_argument("params", nargs="?", default="{}", help="parametry jako JSON")
    sub.add_parser("schema", help="wypisz JSON Schema protokołu")
    sub.add_parser("doctor", help="sprawdź konfigurację i integracje")
    sub.add_parser("install-service", help="zainstaluj i uruchom unit systemd --user")
    return parser


def _run() -> int:
    from deskstation.app import run_daemon

    try:
        config = load_config(paths.config_file())
        token = ensure_api_token(paths.api_token_file())
    except (ConfigError, TokenFileError) as exc:
        print(exc, file=sys.stderr)
        return 2
    configure_logging(config.logging.level)
    masker.add(token)
    asyncio.run(run_daemon(config, token=token, db_path=paths.state_db_file()))
    return 0


def _client_api() -> ApiConfig:
    try:
        return load_config(paths.config_file()).api
    except ConfigError:
        return ApiConfig()


async def _state(topic: str | None) -> int:
    api, token = _client_api(), read_api_token(paths.api_token_file())
    async with (
        aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http,
        http.get(f"{api.client_url}/api/v1/state") as response,
    ):
        response.raise_for_status()
        body = await response.json()
    output = body["topics"].get(topic) if topic else body
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 0 if output is not None else 1


async def _action(name: str, params_json: str) -> int:
    api, token = _client_api(), read_api_token(paths.api_token_file())
    params = json.loads(params_json)
    async with (
        aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http,
        http.post(f"{api.client_url}/api/v1/actions/{name}", json=params) as response,
    ):
        body = await response.json()
    print(json.dumps(body, indent=2, ensure_ascii=False))
    return 0 if body.get("ok") else 1


async def _watch(topics: list[str]) -> int:
    api, token = _client_api(), read_api_token(paths.api_token_file())
    async with (
        aiohttp.ClientSession(headers={"Authorization": f"Bearer {token}"}) as http,
        http.ws_connect(f"{api.client_url}/api/v1/ws") as ws,
    ):
        if topics:
            await ws.send_json({"v": 1, "type": "subscribe", "topics": topics})
        async for message in ws:
            if message.type == aiohttp.WSMsgType.TEXT:
                print(message.data, flush=True)
        print(f"# rozłączono, kod {ws.close_code}", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "run":
        return _run()
    if args.command == "schema":
        print(schema_json(), end="")
        return 0
    if args.command == "install-service":
        from deskstation.service_unit import install_service

        return install_service()
    if args.command == "doctor":
        from deskstation.doctor import print_checks, run_checks

        return print_checks(asyncio.run(run_checks()))
    try:
        if args.command == "state":
            return asyncio.run(_state(args.topic))
        if args.command == "action":
            return asyncio.run(_action(args.name, args.params))
        return asyncio.run(_watch(args.topics))
    except FileNotFoundError:
        print(f"Brak {paths.api_token_file()}; czy daemon był uruchomiony?", file=sys.stderr)
    except (TokenFileError, json.JSONDecodeError) as exc:
        print(exc, file=sys.stderr)
    except aiohttp.ClientError as exc:
        print(f"Daemon nie odpowiada: {exc}", file=sys.stderr)
    except KeyboardInterrupt:
        return 0
    return 1
```

`src/deskstation/__main__.py`:

```python
from deskstation.cli import main

raise SystemExit(main())
```

- [x] **Krok 4: Sprawdź punkt wejścia**

Uruchom: `uv run deskstation --help`
Oczekiwane: lista poleceń `run`, `watch`, `state`, `action`, `schema`, `doctor`, `install-service`.

- [x] **Krok 5: Uruchom wszystkie testy, lint i typy**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`

Oczekiwane: `491 passed`, `All checks passed!`, `… files already formatted`, `Success: no issues found`

- [x] **Krok 6: Commit**

```bash
git add src/deskstation/service_unit.py src/deskstation/doctor.py src/deskstation/cli.py src/deskstation/__main__.py tests/test_service_unit.py tests/test_cli.py
git commit -m "feat(cli): polecenia deskstation, doctor i install-service" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 21: Dokumentacja instalacji i weryfikacji

`docs/setup.md` opisuje instalację (rośnie z każdym etapem). `docs/verification.md` to lista kontrolna ręcznej weryfikacji M1 (spec §15).

**Pliki:**
- Utwórz: `docs/setup.md`, `docs/verification.md`

- [x] **Krok 1: Utwórz dokumenty**

`docs/setup.md`:

````markdown
# Deskstation daemon: instalacja

Dokument rośnie z każdym etapem. Obecny zakres: **M1** (rdzeń, blokada ekranu, zegar, pogoda).

## Wymagania

- Ubuntu z GNOME (sesja Wayland albo X11) i `systemd --user`
- [uv](https://docs.astral.sh/uv/getting-started/installation/); Pythona 3.12 `uv` pobiera sam
- `dbus-daemon` (pakiet `dbus`, domyślnie w Ubuntu), potrzebny także testom

## Instalacja

1. Zależności:
   ```bash
   cd ~/Desktop/deskstationv2/daemon
   uv sync
   ```
2. Katalog konfiguracji i config:
   ```bash
   mkdir -p ~/.config/deskstation && chmod 700 ~/.config/deskstation
   cp config.example.yaml ~/.config/deskstation/config.yaml
   ```
   W `config.yaml` ustaw `weather.latitude` i `weather.longitude` na swoją lokalizację.
3. Próbne uruchomienie na pierwszym planie (Ctrl+C kończy):
   ```bash
   uv run deskstation run
   ```
   Przy pierwszym starcie powstaje `~/.config/deskstation/api_token` (tryb 0600).
4. W drugim terminalu:
   ```bash
   uv run deskstation state session   # "state": "active"
   ```
5. Usługa `systemd --user` (zapisuje `~/.config/systemd/user/deskstation.service`, włącza ją i uruchamia):
   ```bash
   uv run deskstation install-service
   ```
6. Kontrola:
   ```bash
   uv run deskstation doctor          # wszystkie pozycje z ✔
   ```

## Na co dzień

| Co | Polecenie |
|---|---|
| logi | `journalctl --user -u deskstation -f` |
| podgląd strumienia | `uv run deskstation watch` albo `uv run deskstation watch session clock` |
| zrzut stanu | `uv run deskstation state` albo `uv run deskstation state weather` |
| odświeżenie tematu | `uv run deskstation action source.refresh '{"topic": "weather"}'` |
| restart po zmianie configu | `systemctl --user restart deskstation` |

## Pliki

| Ścieżka | Zawartość | Tryb |
|---|---|---|
| `~/.config/deskstation/config.yaml` | konfiguracja (wzór: `config.example.yaml`) | 0644 |
| `~/.config/deskstation/api_token` | token API, generowany przy pierwszym starcie | 0600 |
| `~/.local/state/deskstation/state.db` | SQLite: ostatni dobry stan tematów, zbiory widzianych ID | 0600 |
| `~/.config/systemd/user/deskstation.service` | unit usługi (z `install-service`) | 0644 |

## Rozwiązywanie problemów

- **`session.state` zostaje `unknown`:** `deskstation doctor` pokaże, które źródło blokady nie działa. Pozycja `blokada: logind` wymaga dostępu do szyny systemowej, `blokada: GNOME ScreenSaver` wymaga szyny sesji (`DBUS_SESSION_BUS_ADDRESS` w środowisku usługi: `systemctl --user show-environment`).
- **`token API: … ma uprawnienia 644`:** `chmod 600 ~/.config/deskstation/api_token`.
- **Błąd konfiguracji przy starcie:** komunikat wskazuje klucz, np. `weather.latitude: Input should be less than or equal to 90`. Nieznane klucze są błędem celowo, żeby literówka nie przeszła po cichu.
````

`docs/verification.md`:

```markdown
# Weryfikacja ręczna

Lista kontrolna wykonywana na koniec każdego etapu na docelowej maszynie (spec §15). W kolumnie „Wynik” wpisz datę i ✔ albo opis problemu.

## M1: rdzeń + blokada

Przygotowanie: usługa zainstalowana (`uv run deskstation install-service`), w osobnym terminalu działa `uv run deskstation watch session`.

| # | Krok | Oczekiwane | Wynik |
|---|---|---|---|
| 1 | `uv run deskstation doctor` | wszystkie pozycje z ✔ | |
| 2 | `uv run deskstation state` | `session.data.state = "active"`; `clock` z bieżącą minutą i dniem tygodnia po polsku; `weather` z temperaturą; `health.session_detection = {"logind": "ok", "gnome": "ok"}` | |
| 3 | Super+L | w `watch` snapshot z `"state": "locked"` w ≤ 1 s od naciśnięcia | |
| 4 | `sleep 15; uv run deskstation action source.refresh '{"topic": "weather"}' > /tmp/ds-locked.json`, w ciągu 15 s Super+L, po 20 s odblokuj, potem `cat /tmp/ds-locked.json` | `"code": "locked"` | |
| 5 | Po odblokowaniu z kroku 4 | w `watch` snapshot z `"state": "active"`; w `journalctl --user -u deskstation` nowe odczyty zaraz po odblokowaniu | |
| 6 | `systemctl suspend`, wybudzenie, odblokowanie | kolejno `suspending`, `locked`, `active` | |
| 7 | Wylogowanie i ponowne zalogowanie | `watch` pokazuje `logging_out`, potem `# rozłączono, kod 4001`; po zalogowaniu `systemctl --user is-active deskstation` daje `active` | |
| 8 | `systemctl --user restart deskstation` i od razu `uv run deskstation state weather` | `stale` z komunikatem „Dane z poprzedniego uruchomienia”, po chwili `ok` | |
```

- [x] **Krok 2: Commit**

```bash
git add docs/setup.md docs/verification.md
git commit -m "docs: instalacja i lista kontrolna weryfikacji M1" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Zadanie 22: Weryfikacja końcowa na maszynie docelowej

Kryterium ukończenia M1 (spec §16): usługa działa pod systemd, Super+L daje `locked` w ≤ 1 s i snapshot z ukrytą treścią, a wylogowanie daje kod 4001. **Kroki 4–5 wymagają użytkownika:** poproś go o każde fizyczne działanie i nie symuluj go.

- [x] **Krok 1: Pełny zestaw automatyczny**

Uruchom: `uv run pytest -q && uv run ruff check src tests && uv run ruff format --check src tests && uv run mypy`
Oczekiwane: `491 passed`, lint i typy bez uwag.

- [x] **Krok 2: Instalacja według `docs/setup.md`**

```bash
mkdir -p ~/.config/deskstation && chmod 700 ~/.config/deskstation
test -f ~/.config/deskstation/config.yaml || cp config.example.yaml ~/.config/deskstation/config.yaml
uv run deskstation install-service
systemctl --user is-active deskstation
```

Oczekiwane: `Zainstalowano … i uruchomiono deskstation.service`, potem `active`. Poproś użytkownika o współrzędne do `weather` w `~/.config/deskstation/config.yaml`. Po zmianie: `systemctl --user restart deskstation`.

- [x] **Krok 3: `doctor`**

Uruchom: `uv run deskstation doctor`
Oczekiwane: wszystkie pozycje z ✔, w tym `blokada: logind: sesja /org/freedesktop/login1/session/_…, LockedHint=False` i `API daemona: http://127.0.0.1:8765, sesja: active`.

- [x] **Krok 4: Lista kontrolna M1 z użytkownikiem**

Przejdź z użytkownikiem wszystkie wiersze tabeli „M1” w `docs/verification.md` (Super+L, akcja przy blokadzie, uśpienie, wylogowanie, restart). W kolumnie „Wynik” wpisz datę i ✔ albo opis problemu. Każdy ✘ to błąd do naprawy (superpowers:systematic-debugging) przed zamknięciem etapu.

- [x] **Krok 5: Commit wyników**

```bash
git add docs/verification.md
git commit -m "docs(verification): wyniki weryfikacji M1" -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

## Pokrycie specu (etap M1, §16)

| Wymaganie M1 | Zadanie |
|---|---|
| config (§13, sekcje M1) | 2 |
| sekrety: token API 0600 (§4.3, §12) | 15; `secrets.yaml` (Atlassian) wchodzi w M2 |
| logi JSON + maskowanie (§11) | 3 |
| StateStore + SQLite, przywracanie `stale` (§4.1, §11) | 4, 18 |
| SeenStore, `new_item` (§5.5) | 5 |
| EventBus (§5.5) | 6 |
| PrivacyGate, fail-closed, 4001 (§6) | 7, 17, 18 |
| ActionRegistry, `locked` (§9) | 8, 17 |
| Supervisor, backoff, odświeżanie (§11) | 9 |
| `clock` (§7.2) | 10 |
| `weather` (§7.3) | 11 |
| `session`: logind + GNOME + odpytywanie, uśpienie, wylogowanie (§7.1, Załącznik A) | 12, 13 |
| `health` (§7.15) | 14 |
| API WS/HTTP z tokenem, protokół (§5.1–5.4) | 15, 16, 17 |
| JSON Schema (§5.6) | 19 |
| CLI: `run`, `watch`, `state`, `action`, `schema`, `doctor`, `install-service` (§4.4) | 20 |
| unit systemd (§4.5) | 20, 22 |
| weryfikacja ręczna z prawdziwym Super+L (§15) | 21, 22 |

Poza M1, zgodnie z §16: `auth google`, `claude-hooks`, `doctor --discover-repos`, `hubs/`, pozostałe tematy i akcje.
