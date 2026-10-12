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
        settings,
        old_script,
        token_file=xdg / "config" / "deskstation" / "api_token",
        url=URL,
        now=NOW,
    )
    make_old_layout(xdg)
    legacy.migrate_dirs()

    report = legacy.migrate_hooks(lambda: URL, now=NOW)

    document = json.loads(settings.read_text(encoding="utf-8"))
    new_command = claude_hooks.hook_command(paths.claude_hook_script().absolute())
    old_command = claude_hooks.hook_command(old_script)
    assert claude_hooks.installed_events(document, new_command) == frozenset(
        claude_hooks.HOOK_EVENTS
    )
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


def install_old_hooks(root: Path) -> Path:
    old_script = (root / "config" / "deskstation" / "claude-hook.sh").absolute()
    settings = paths.claude_settings_file()
    claude_hooks.install(
        settings,
        old_script,
        token_file=root / "config" / "deskstation" / "api_token",
        url=URL,
        now=NOW,
    )
    return old_script


def test_hooks_untouched_with_config_dir_override(
    xdg: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    install_old_hooks(xdg)
    before = paths.claude_settings_file().read_bytes()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "osobna"))

    assert legacy.migrate_hooks(lambda: URL, now=NOW) == []
    assert paths.claude_settings_file().read_bytes() == before


def test_failed_uninstall_keeps_new_hooks_and_rerun_finishes(
    xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old_script = install_old_hooks(xdg)
    make_old_layout(xdg)
    legacy.migrate_dirs()
    real_uninstall = claude_hooks.uninstall

    def failing(*args: Any, **kwargs: Any) -> Any:
        raise claude_hooks.HooksError("zepsute")

    monkeypatch.setattr(claude_hooks, "uninstall", failing)

    report = legacy.migrate_hooks(lambda: URL, now=NOW)

    document = json.loads(paths.claude_settings_file().read_text(encoding="utf-8"))
    new_command = claude_hooks.hook_command(paths.claude_hook_script().absolute())
    assert claude_hooks.installed_events(document, new_command) == frozenset(
        claude_hooks.HOOK_EVENTS
    )
    assert len(report) == 1
    assert "Nie przeniesiono" in report[0]

    monkeypatch.setattr(claude_hooks, "uninstall", real_uninstall)
    legacy.migrate_hooks(lambda: URL, now=NOW)

    document = json.loads(paths.claude_settings_file().read_text(encoding="utf-8"))
    old_command = claude_hooks.hook_command(old_script)
    assert claude_hooks.installed_events(document, old_command) == frozenset()
    assert claude_hooks.installed_events(document, new_command) == frozenset(
        claude_hooks.HOOK_EVENTS
    )


def test_invalid_settings_reported_and_left_unchanged(xdg: Path) -> None:
    settings = paths.claude_settings_file()
    settings.parent.mkdir(parents=True)
    settings.write_text("to nie JSON", encoding="utf-8")

    report = legacy.migrate_hooks(lambda: URL, now=NOW)

    assert len(report) == 1
    assert report[0].startswith("Nie przeniesiono hooków")
    assert settings.read_text(encoding="utf-8") == "to nie JSON"


def make_old_unit(root: Path) -> Path:
    old_unit = root / "config" / "systemd" / "user" / "deskstation.service"
    old_unit.parent.mkdir(parents=True)
    old_unit.write_text("[Unit]\n", encoding="utf-8")
    return old_unit


def test_retire_unit_failing_command_keeps_unit(xdg: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        subprocess, "run", lambda command, **kw: subprocess.CompletedProcess(command, 1)
    )
    old_unit = make_old_unit(xdg)

    with pytest.raises(legacy.LegacyError):
        legacy.retire_legacy_unit()
    assert old_unit.exists()


def test_retire_unit_missing_systemctl_keeps_unit(
    xdg: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(subprocess, "run", run)
    old_unit = make_old_unit(xdg)

    with pytest.raises(legacy.LegacyError):
        legacy.retire_legacy_unit()
    assert old_unit.exists()
