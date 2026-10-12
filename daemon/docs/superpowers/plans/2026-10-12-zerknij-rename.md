# Zmiana nazwy deskstation → zerknij (issues #2, #3, #4) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Daemon, rozszerzenia, ekran i firmware nazywają się `zerknij`, a istniejąca instalacja `deskstation` przechodzi na nową nazwę jednym poleceniem `zerknij install-service` (albo samym startem `zerknij run`).

**Architecture:** Zmiana nazwy to zamiana tekstu w trzech wariantach (`deskstation`, `Deskstation`, `DESKSTATION`) na ustalonych ścieżkach, sprawdzana testami. Jedyny nowy kod to `zerknij/legacy.py`: przeniesienie starych katalogów (`rename`, więc uprawnienia zostają), podmiana wpisów hooków Claude Code i usunięcie starego unitu systemd. Całość na gałęzi w osobnym worktree i do `main` naraz, bo usługa działa z checkoutu `main` (pakiet editable) i nie może zobaczyć stanu „po zmianie nazwy, przed migracją”.

**Tech Stack:** Python 3.12 (uv, pytest, mypy strict, ruff), JS rozszerzeń (`node --test`), C/LVGL (CMake, ctest), ESP-IDF v6.1, emsdk 6.0.11.

**Decyzje:**
- Nazwa wyświetlana: `Zerknij` (tytuły, manifesty, opis CLI); polecenie, pakiet, katalogi i unit: `zerknij`; zmienne środowiska: `ZERKNIJ_*`.
- Prefiks C `ds_`/`DS_` zostaje (epik #1).
- Id dodatku Thunderbirda zmienia się na `thunderbird@zerknij.invalid`: Thunderbird potraktuje go jak nowy dodatek, więc po wdrożeniu trzeba go zainstalować od nowa i wpisać token. Rozszerzenie Chrome ma stałe id z `key` w manifeście, wystarczy je przeładować.
- Karty `gnome-terminal` otwarte przed wdrożeniem mają stary znacznik `DESKSTATION_TAB` i nie zostaną rozpoznane, dopóki nie zostaną otwarte ponownie.
- Plik reguły udev `/etc/udev/rules.d/70-deskstation-esp.rules` zostaje: `doctor` czyta treść wszystkich reguł, nazwa pliku nie ma znaczenia. Nowa nazwa (`70-zerknij-esp.rules`) tylko w dokumentacji dla nowych instalacji.
- Poza zakresem tego planu (inne issues): stare specyfikacje i plany w `daemon/docs/superpowers/` (M7), `display/docs/sesja-latitude-e6.md` (notatka historyczna).

---

## Pliki

- Zmiana nazwy katalogu: `daemon/src/deskstation/` → `daemon/src/zerknij/`
- Zamiana tekstu: `daemon/src`, `daemon/tests`, `daemon/pyproject.toml`, `daemon/protocol/schema.json` (regenerowany), `daemon/extensions`, `display/src`, `display/tests`, `display/tools`, `display/CMakeLists.txt`, `display/firmware/CMakeLists.txt`, `display/firmware/sdkconfig.defaults`, `display/firmware/partitions.csv`, `display/firmware/main`
- Nowe: `daemon/src/zerknij/legacy.py`, `daemon/tests/test_legacy.py`
- Zmiana: `daemon/src/zerknij/cli.py` (wywołanie migracji w `run` i `install-service`), `daemon/tests/test_cli.py`
- Dokumentacja: `CLAUDE.md`, `daemon/CLAUDE.md`, `display/CLAUDE.md`, `daemon/docs/setup.md`, `daemon/docs/verification.md`, `daemon/config.example.yaml`

---

### Task 0: Worktree

- [ ] **Step 1: Gałąź w osobnym katalogu**

```bash
cd /home/pc30/Desktop/zerknij
git worktree add ../zerknij-rename -b feat/zerknij-rename
cd ../zerknij-rename/daemon && uv sync
```

Wszystkie dalsze ścieżki są względem `../zerknij-rename`. Nie uruchamiaj `uv sync` w `/home/pc30/Desktop/zerknij/daemon` aż do Task 5.

---

### Task 1: Daemon pod nazwą zerknij (#2)

**Files:** `daemon/src/**`, `daemon/tests/**`, `daemon/pyproject.toml`, `daemon/uv.lock`, `daemon/protocol/schema.json`

- [ ] **Step 1: Katalog pakietu**

```bash
cd daemon
git mv src/deskstation src/zerknij
```

- [ ] **Step 2: Zamiana tekstu w kodzie i testach**

```bash
grep -rlI -e deskstation -e Deskstation -e DESKSTATION src tests pyproject.toml \
  | xargs perl -pi -e 's/deskstation/zerknij/g; s/Deskstation/Zerknij/g; s/DESKSTATION/ZERKNIJ/g'
```

To obejmuje też: zmienne `ZERKNIJ_CONFIG_DIR`/`ZERKNIJ_STATE_DIR` (`paths.py`), katalogi `~/.config/zerknij` i `~/.local/state/zerknij`, `UNIT_NAME = "zerknij.service"` i `Description=Zerknij daemon` (`service_unit.py`), `prog="zerknij"` (`cli.py`), `HANDLER_NAME`, `User-Agent`, `AppKey`, nazwy unitów `zerknij-app-…` (`launcher.py`), znacznik `ZERKNIJ_TAB` (`integrations/terminal.py`), znacznik Meet `#zerknij-autojoin` (`actions/meet.py`, `devtools/chrome_recording.py`; strona rozszerzenia w Task 3), napisy w `doctor.py` i atrapy w `tests/conftest.py`.

- [ ] **Step 3: Synchronizacja i schemat**

```bash
uv sync
uv run zerknij schema > protocol/schema.json
grep -n '"title": "Zerknij protocol"' protocol/schema.json
```

Expected: jedna linia z tytułem.

- [ ] **Step 4: Nic nie zostało**

```bash
grep -rnI -i deskstation src tests pyproject.toml protocol
```

Expected: brak wyników.

- [ ] **Step 5: Pełne sprawdzenie**

```bash
uv run pytest -q && uv run mypy src && uv run ruff check src tests && uv run ruff format --check src tests
uv run zerknij --help
```

Expected: wszystko zielone, pomoc z `usage: zerknij`.

- [ ] **Step 6: Commit**

```bash
git add -A src tests
git add pyproject.toml uv.lock protocol/schema.json
git commit -m "refactor(daemon): pakiet, CLI i nazwy runtime jako zerknij"
```

(`git add -A src tests` tylko dlatego, że `git mv` przenosi cały katalog; `git status` przed commitem ma pokazać wyłącznie te ścieżki.)

---

### Task 2: Migracja starej instalacji (#3)

**Files:**
- Create: `daemon/src/zerknij/legacy.py`
- Create: `daemon/tests/test_legacy.py`
- Modify: `daemon/src/zerknij/cli.py` (`_run`, gałąź `install-service` w `main`)
- Modify: `daemon/tests/test_cli.py`

Kolejność migracji: stary unit zatrzymany i usunięty (tylko `install-service`), potem katalogi, potem hooki. Katalogi przenosi się tylko wtedy, gdy nowego jeszcze nie ma i nie ma nadpisania `ZERKNIJ_*_DIR` (osobna instancja do prób). Nic nie jest nadpisywane.

- [ ] **Step 1: Testy (czerwone)**

`daemon/tests/test_legacy.py`:

```python
import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from zerknij import claude_hooks, legacy, paths

NOW = datetime(2026, 10, 12, 9, 0, 0)
URL = "http://127.0.0.1:8765/hooks/claude"


@pytest.fixture
def xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    return tmp_path


def make_old_layout(root: Path) -> None:
    config = root / "config" / "deskstation"
    (config / "google").mkdir(parents=True)
    config.chmod(0o700)
    for name in ("config.yaml", "secrets.yaml", "api_token", "google/token-work.json"):
        (config / name).write_text(name, encoding="utf-8")
        (config / name).chmod(0o600)
    state = root / "state" / "deskstation"
    state.mkdir(parents=True)
    (state / "state.db").write_bytes(b"sqlite")


def test_moves_old_config_and_state_keeping_permissions(xdg: Path) -> None:
    make_old_layout(xdg)

    report = legacy.migrate_dirs()

    assert not (xdg / "config" / "deskstation").exists()
    assert not (xdg / "state" / "deskstation").exists()
    assert paths.config_dir() == xdg / "config" / "zerknij"
    for name in ("config.yaml", "secrets.yaml", "api_token", "google/token-work.json"):
        moved = paths.config_dir() / name
        assert moved.read_text(encoding="utf-8") == name
        assert moved.stat().st_mode & 0o777 == 0o600
    assert paths.config_dir().stat().st_mode & 0o777 == 0o700
    assert paths.state_db_file().read_bytes() == b"sqlite"
    assert len(report) == 2


def test_never_overwrites_existing_new_dir(xdg: Path) -> None:
    make_old_layout(xdg)
    paths.config_dir().mkdir(parents=True)
    (paths.config_dir() / "config.yaml").write_text("nowy", encoding="utf-8")

    report = legacy.migrate_dirs()

    assert (paths.config_dir() / "config.yaml").read_text(encoding="utf-8") == "nowy"
    assert (xdg / "config" / "deskstation").is_dir()
    assert any("Pominięto" in line for line in report)


def test_skips_dirs_with_explicit_override(
    xdg: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    make_old_layout(xdg)
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "osobna"))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "osobna-stan"))

    assert legacy.migrate_dirs() == []
    assert (xdg / "config" / "deskstation").is_dir()


def test_nothing_to_do_without_old_layout(xdg: Path) -> None:
    assert legacy.migrate_dirs() == []


def test_hooks_pointing_at_old_script_are_replaced(xdg: Path) -> None:
    old_script = (xdg / "config" / "deskstation" / "claude-hook.sh").absolute()
    settings = paths.claude_settings_file()
    claude_hooks.install(
        settings, old_script, token_file=xdg / "config" / "deskstation" / "api_token",
        url=URL, now=NOW,
    )
    make_old_layout(xdg)
    legacy.migrate_dirs()

    report = legacy.migrate_hooks(lambda: URL, now=NOW)

    document = json.loads(settings.read_text(encoding="utf-8"))
    new_command = claude_hooks.hook_command(paths.claude_hook_script().absolute())
    old_command = claude_hooks.hook_command(old_script)
    assert claude_hooks.installed_events(document, new_command) == frozenset(claude_hooks.HOOK_EVENTS)
    assert claude_hooks.installed_events(document, old_command) == frozenset()
    assert str(paths.api_token_file().absolute()) in paths.claude_hook_script().read_text(
        encoding="utf-8"
    )
    assert len(report) == 1


def test_hooks_untouched_when_old_entries_absent(xdg: Path) -> None:
    def no_url() -> str:
        raise AssertionError("URL potrzebny tylko przy migracji hooków")

    assert legacy.migrate_hooks(no_url, now=NOW) == []
    assert not paths.claude_settings_file().exists()


def test_retires_old_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = xdg / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")

    report = legacy.retire_legacy_unit()

    assert calls == [["systemctl", "--user", "disable", "--now", "deskstation.service"]]
    assert not old_unit.exists()
    assert len(report) == 1


def test_no_old_unit_no_systemctl(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("systemctl"))
    assert legacy.retire_legacy_unit() == []
```

- [ ] **Step 2: Uruchom, ma paść**

Run: `uv run pytest tests/test_legacy.py -q`
Expected: FAIL, `ImportError: cannot import name 'legacy'`.

- [ ] **Step 3: `daemon/src/zerknij/legacy.py`**

```python
"""Instalacja sprzed zmiany nazwy (deskstation → zerknij, issue #3).

Stare katalogi przechodzą na nowe przez `rename` (te same uprawnienia), tylko gdy nowych
jeszcze nie ma i nie są nadpisane zmienną `ZERKNIJ_*_DIR`. Nic nie jest nadpisywane.
"""

import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from zerknij import claude_hooks, paths, service_unit

LEGACY_NAME = "deskstation"
LEGACY_UNIT = f"{LEGACY_NAME}.service"


def legacy_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / LEGACY_NAME


def legacy_state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / LEGACY_NAME


def migrate_dirs() -> list[str]:
    report: list[str] = []
    pairs = (
        ("ZERKNIJ_CONFIG_DIR", legacy_config_dir(), paths.config_dir()),
        ("ZERKNIJ_STATE_DIR", legacy_state_dir(), paths.state_dir()),
    )
    for override, old, new in pairs:
        if os.environ.get(override) or not old.is_dir():
            continue
        if new.exists():
            report.append(f"Pominięto {old}: {new} już istnieje")
            continue
        new.parent.mkdir(parents=True, exist_ok=True)
        old.rename(new)
        report.append(f"Przeniesiono {old} → {new}")
    return report


def migrate_hooks(url: Callable[[], str], *, now: datetime) -> list[str]:
    """Wpisy wskazujące stary skrypt hooka zastępuje wpisami nowego (skrypt z nowym tokenem)."""
    settings = paths.claude_settings_file()
    old_script = (legacy_config_dir() / "claude-hook.sh").absolute()
    new_script = paths.claude_hook_script().absolute()
    try:
        document = claude_hooks.load_settings(settings)
        if not claude_hooks.installed_events(document, claude_hooks.hook_command(old_script)):
            return []
        claude_hooks.uninstall(settings, old_script, now=now)
        claude_hooks.install(
            settings,
            new_script,
            token_file=paths.api_token_file().absolute(),
            url=url(),
            now=now,
        )
    except claude_hooks.HooksError as exc:
        return [f"Nie przeniesiono hooków Claude Code: {exc}"]
    return [f"Hooki Claude Code w {settings} wskazują teraz {new_script}"]


def legacy_unit_path() -> Path:
    return service_unit.unit_path().with_name(LEGACY_UNIT)


def retire_legacy_unit() -> list[str]:
    """Zatrzymuje, wyłącza i usuwa stary unit; jego proces trzyma port API i łącze USB."""
    path = legacy_unit_path()
    if not path.exists():
        return []
    subprocess.run(["systemctl", "--user", "disable", "--now", LEGACY_UNIT], check=False)
    path.unlink()
    return [f"Usunięto {path} (usługa zatrzymana i wyłączona)"]
```

- [ ] **Step 4: Testy zielone**

Run: `uv run pytest tests/test_legacy.py -q`
Expected: PASS (8 testów).

- [ ] **Step 5: Test podpięcia w CLI (czerwony)**

Dopisz do `daemon/tests/test_cli.py` (importy `subprocess`, `Any`, `Path`, `pytest` dodaj, jeśli ich brak):

```python
def test_install_service_retires_old_unit_and_migrates_before_installing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from zerknij import cli, service_unit

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    executable = tmp_path / "venv" / "bin" / "zerknij"
    executable.parent.mkdir(parents=True)
    executable.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setattr(service_unit, "daemon_executable", lambda: executable)
    calls: list[list[str]] = []

    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = tmp_path / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    (tmp_path / "config" / "deskstation").mkdir()

    assert cli.main(["install-service"]) == 0

    assert calls[0] == ["systemctl", "--user", "disable", "--now", "deskstation.service"]
    assert ["systemctl", "--user", "enable", "zerknij.service"] in calls
    assert not old_unit.exists()
    assert (tmp_path / "config" / "zerknij").is_dir()
    assert (tmp_path / "config" / "systemd" / "user" / "zerknij.service").exists()
```

Run: `uv run pytest tests/test_cli.py -q -k retires_old_unit`
Expected: FAIL (stary unit nadal istnieje).

- [ ] **Step 6: Podpięcie w `cli.py`**

Nowa funkcja obok `_client_api`:

```python
def _migrate_legacy() -> None:
    """Instalacja sprzed zmiany nazwy (issue #3): katalogi, potem hooki Claude Code."""
    from zerknij import legacy

    report = legacy.migrate_dirs()
    report += legacy.migrate_hooks(
        lambda: f"{_client_api().client_url}{claude_hooks.HOOK_URL_PATH}", now=datetime.now()
    )
    for line in report:
        print(line, file=sys.stderr)
```

Na początku `_run()` (przed `load_config`):

```python
    _migrate_legacy()
```

Gałąź `install-service` w `main`:

```python
    if args.command == "install-service":
        from zerknij.legacy import retire_legacy_unit
        from zerknij.service_unit import install_service

        for line in retire_legacy_unit():
            print(line)
        _migrate_legacy()
        return install_service()
```

- [ ] **Step 7: Pełne sprawdzenie**

```bash
uv run ruff format src tests
uv run pytest -q && uv run mypy src && uv run ruff check src tests && uv run ruff format --check src tests
grep -rnI -i deskstation src | grep -v 'src/zerknij/legacy.py'
```

Expected: zielone; grep bez wyników.

- [ ] **Step 8: Commit**

```bash
git add src/zerknij/legacy.py src/zerknij/cli.py tests/test_legacy.py tests/test_cli.py
git commit -m "feat(daemon): migracja instalacji deskstation do zerknij"
```

---

### Task 3: Rozszerzenia, ekran i firmware (#4)

**Files:** `daemon/extensions/**`, `display/src/**`, `display/tests/**`, `display/tools/**`, `display/CMakeLists.txt`, `display/firmware/{CMakeLists.txt,sdkconfig.defaults,partitions.csv}`, `display/firmware/main/**`, `display/tests/snapshots/*.png`

- [ ] **Step 1: Zamiana tekstu**

```bash
cd ..   # katalog główny worktree
grep -rlI -e deskstation -e Deskstation -e DESKSTATION \
  daemon/extensions display/src display/tests display/tools display/firmware/main \
  display/CMakeLists.txt display/firmware/CMakeLists.txt \
  display/firmware/sdkconfig.defaults display/firmware/partitions.csv \
  | grep -v node_modules \
  | xargs perl -pi -e 's/deskstation/zerknij/g; s/Deskstation/Zerknij/g; s/DESKSTATION/ZERKNIJ/g'
```

Obejmuje: nazwy i opisy w `manifest.json` i `options.html`, id `thunderbird@zerknij.invalid`, `#zerknij-autojoin` i `ZerknijMeet` w rozszerzeniu Chrome, komunikat „Brak tokenu: otwórz przez zerknij ui” (`display/src/main/ds_main.c` i testy), tytuł strony web (`shell.html`, `main_web.c`), projekty CMake `zerknij_display`, `$ZERKNIJ_CONFIG_DIR` w `tools/web-smoke.sh`.

- [ ] **Step 2: Kopie `daemon_link.js` nadal identyczne**

```bash
for f in daemon/extensions/*/lib/daemon_link.js; do cmp daemon/extensions/common/daemon_link.js "$f"; done
```

Expected: brak wyjścia.

- [ ] **Step 3: Nic nie zostało**

```bash
grep -rnI -i deskstation daemon/extensions display/src display/tests display/tools display/firmware/main \
  display/CMakeLists.txt display/firmware/CMakeLists.txt display/firmware/sdkconfig.defaults \
  display/firmware/partitions.csv | grep -v node_modules
```

Expected: brak wyników.

- [ ] **Step 4: Testy rozszerzeń**

Run: `(cd daemon/extensions && node --test)`
Expected: PASS.

- [ ] **Step 5: Testy host i zrzuty**

```bash
cd display
cmake -B build-host -G Ninja -DDS_PLATFORM=host && cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
```

Jeśli padają tylko zrzuty z napisem „Deskstation” albo komunikatem o tokenie (np. `smoke.png`): `DS_UPDATE_SNAPSHOTS=1 ctest --test-dir build-host`, obejrzyj każdy zmieniony PNG w `tests/snapshots/` (`git status`) i upewnij się, że różni się tylko nazwą. Potem `ctest` jeszcze raz.
Expected: PASS.

- [ ] **Step 6: Build web i firmware**

```bash
source ~/emsdk/emsdk_env.sh && emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web && cmake --build build-web -j8
tools/web-smoke.sh   # obejrzyj build-web/smoke.png: tytuł i ekran bez „Deskstation”
export PATH=$HOME/esp/bin:$PATH && . ~/esp/esp-idf/export.sh
idf.py -C firmware -B firmware/build set-target esp32s3 && cmake --build firmware/build -j8
ls firmware/build/zerknij_display.bin
```

Expected: oba buildy przechodzą, plik `zerknij_display.bin` istnieje.

- [ ] **Step 7: Commit**

```bash
cd ..
git add daemon/extensions display/src display/tests display/tools display/CMakeLists.txt \
  display/firmware/CMakeLists.txt display/firmware/sdkconfig.defaults display/firmware/partitions.csv \
  display/firmware/main
git status --short   # tylko powyższe ścieżki
git commit -m "refactor: rozszerzenia, ekran i firmware jako zerknij"
```

---

### Task 4: Dokumentacja i CLAUDE.md

**Files:** `CLAUDE.md`, `daemon/CLAUDE.md`, `display/CLAUDE.md`, `daemon/docs/setup.md`, `daemon/docs/verification.md`, `daemon/config.example.yaml`

- [ ] **Step 1: Zamiana tekstu w instrukcjach dla użytkownika**

```bash
perl -pi -e 's/deskstation/zerknij/g; s/Deskstation/Zerknij/g; s/DESKSTATION/ZERKNIJ/g' \
  daemon/docs/setup.md daemon/docs/verification.md daemon/config.example.yaml
```

Potem `git diff` i przywróć starą nazwę tam, gdzie tekst opisuje coś istniejącego pod nią (np. `~/.config/deskstation-v1`, projekt GCP `deskstationjdudek`).

- [ ] **Step 2: `CLAUDE.md` ręcznie**

W `CLAUDE.md`, `daemon/CLAUDE.md` i `display/CLAUDE.md` zmień tylko polecenia, zmienne środowiska i ścieżki w instrukcjach (sekcje „Komendy”, „Testy i środowisko”, polecenia w bloku web/firmware). Wpisy historyczne („Stan prac”, daty, dawne repo, hashe) zostają bez zmian, bo opisują to, co wtedy się nazywało `deskstation`.
- Reguła „Nie czytaj” w każdym `CLAUDE.md`: `~/.config/zerknij*` i `~/.config/deskstation*` (druga maszyna może mieć jeszcze stary układ).
- `daemon/docs/setup.md`, sekcja reguły udev: nowa nazwa pliku `70-zerknij-esp.rules`, plus zdanie, że istniejący `70-deskstation-esp.rules` działa dalej.
- `daemon/docs/setup.md`: krótka sekcja „Przejście z deskstation” z krokami z Task 5 (bez kroków specyficznych dla pc30).

- [ ] **Step 3: Commit**

```bash
git add CLAUDE.md daemon/CLAUDE.md display/CLAUDE.md daemon/docs/setup.md daemon/docs/verification.md \
  daemon/config.example.yaml
git commit -m "docs: nazwa zerknij w poleceniach, ścieżkach i konwencjach"
```

---

### Task 5: Wdrożenie na pc30

- [ ] **Step 1: Merge i push**

```bash
cd /home/pc30/Desktop/zerknij
git merge --ff-only feat/zerknij-rename
git push origin main
git worktree remove ../zerknij-rename && git branch -d feat/zerknij-rename
```

- [ ] **Step 2: Przełączenie usługi**

```bash
systemctl --user stop deskstation.service   # stary proces importuje moduły leniwie, więc przed uv sync
cd daemon && uv sync
uv run zerknij install-service              # usuwa stary unit, przenosi katalogi i hooki, startuje nowy
systemctl --user status zerknij.service --no-pager
test -d ~/.config/zerknij && test ! -e ~/.config/deskstation && echo katalogi-ok
uv run zerknij doctor
```

Expected: usługa `active (running)`, `katalogi-ok`, `doctor` bez ✘ (linia „hooki Claude Code” ✔). Nie czytaj zawartości `~/.config/zerknij`.

- [ ] **Step 3: Rozszerzenia (ręcznie, użytkownik)**

- Chrome: `chrome://extensions` → przeładuj rozszerzenie (nazwa „Zerknij”).
- Thunderbird: usuń stary dodatek „Deskstation”, zainstaluj `daemon/extensions/thunderbird` od nowa, wpisz token w opcjach.

- [ ] **Step 4: Firmware**

Nie wgrywaj bez pytania użytkownika (zmiana tylko w nazwie projektu, łącze działa ze starym firmware). Jeśli użytkownik chce: procedura z `display/CLAUDE.md` (zatrzymana usługa, porównanie wersji z `main`).

- [ ] **Step 5: Latitude**

Te same kroki co Step 2 i 3 po `git pull` w checkoucie `zerknij` na Latitude (jeśli usługa tam działa jeszcze z dawnego repo `deskstation-daemon`, najpierw przejście na `zerknij`, poza tym planem).
