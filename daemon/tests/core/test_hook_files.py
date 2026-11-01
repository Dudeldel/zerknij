"""Generic hook-file editing (`core/hook_files.py`): the parts the Claude module does not use.

Claude's behaviour (one command for every event, the script kept on uninstall, validation, backups,
the race with the agent) is covered by `tests/modules/claude/test_hooks.py`.
"""

import json
import os
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from zerknij.core import hook_files
from zerknij.core.hook_files import (
    HooksError,
    InstallResult,
    UninstallResult,
    install,
    installed_events,
    load_hooks,
    script_is_current,
    uninstall,
)
from zerknij.platform import private_files

NOW = datetime(2026, 10, 19, 9, 15, 0)
LATER = datetime(2026, 10, 19, 10, 0, 0)
SCRIPT = "#!/bin/sh\nexit 0\n"
EVENTS = ("SessionStart", "Stop", "PermissionRequest")
FOREIGN: dict[str, Any] = {
    "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "/opt/inne/notify.sh"}]}]},
    "other": {"keep": True},
}


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def write_json(path: Path, document: object) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode()
    path.write_bytes(data)
    private_files.restrict(path)
    return data


def command_for(script: Path, event: str) -> str:
    return f"{script} {event}"


def per_event_entries(script: Path, *, timeout: int | None = None) -> dict[str, dict[str, Any]]:
    entries: dict[str, dict[str, Any]] = {}
    for event in EVENTS:
        entry: dict[str, Any] = {"type": "command", "command": command_for(script, event)}
        if timeout is not None:
            entry["timeout"] = timeout
        entries[event] = entry
    return entries


def per_event_is_ours(script: Path) -> hook_files.IsOurs:
    def is_ours(event: str, hook: object) -> bool:
        return isinstance(hook, dict) and hook.get("command") == command_for(script, event)

    return is_ours


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    return tmp_path / "agent" / "hooks.json", tmp_path / "config" / "agent-hook.sh"


def do_install(
    hooks_file: Path, script: Path, *, timeout: int | None = None, now: datetime = NOW
) -> InstallResult:
    return install(
        hooks_file,
        script,
        script_content=SCRIPT,
        entries=per_event_entries(script, timeout=timeout),
        is_ours=per_event_is_ours(script),
        now=now,
    )


@pytest.mark.linux_only  # file modes; Windows: test_script_is_current_with_an_owner_only_acl
def test_install_adds_entries_with_extra_fields(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    result = do_install(hooks_file, script, timeout=5)
    assert result == InstallResult(
        settings_changed=True, script_changed=True, added_events=EVENTS, backup=None
    )
    document = json.loads(hooks_file.read_text(encoding="utf-8"))
    assert document == {
        "hooks": {
            event: [
                {
                    "hooks": [
                        {"type": "command", "command": command_for(script, event), "timeout": 5}
                    ]
                }
            ]
            for event in EVENTS
        }
    }
    assert mode_of(hooks_file) == hook_files.FILE_MODE == 0o600
    assert mode_of(hooks_file.parent) == hook_files.DIR_MODE == 0o700
    assert script.read_text(encoding="utf-8") == SCRIPT
    assert mode_of(script) == hook_files.SCRIPT_MODE == 0o700


def test_install_does_not_share_entry_objects(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    entries = per_event_entries(script, timeout=5)
    snapshot = json.loads(json.dumps(entries))
    install(
        hooks_file,
        script,
        script_content=SCRIPT,
        entries=entries,
        is_ours=per_event_is_ours(script),
        now=NOW,
    )
    assert entries == snapshot


def test_install_per_event_commands_are_recognized(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    # Our command under another event is not ours there: each event has its own command.
    write_json(
        hooks_file,
        {
            "hooks": {
                "Stop": [{"hooks": [{"type": "command", "command": f"{script} SessionStart"}]}]
            }
        },
    )
    result = do_install(hooks_file, script)
    assert result.added_events == EVENTS
    document = load_hooks(hooks_file)
    assert installed_events(document, per_event_is_ours(script)) == frozenset(EVENTS)
    assert [len(document["hooks"][event]) for event in EVENTS] == [1, 2, 1]
    removed = uninstall(hooks_file, script, is_ours=per_event_is_ours(script), now=LATER)
    assert removed.removed == len(EVENTS)
    # The lookalike under `Stop` stays: it is not our entry for that event.
    assert load_hooks(hooks_file) == {
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"{script} SessionStart"}]}]}
    }


def test_install_is_idempotent(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    write_json(hooks_file, FOREIGN)
    first = do_install(hooks_file, script)
    assert first.settings_changed is True
    assert first.backup is not None
    data = hooks_file.read_bytes()
    backups = sorted(hooks_file.parent.glob("hooks.json.bak-*"))
    again = do_install(hooks_file, script, now=LATER)
    assert again == InstallResult(
        settings_changed=False, script_changed=False, added_events=(), backup=None
    )
    assert hooks_file.read_bytes() == data
    assert sorted(hooks_file.parent.glob("hooks.json.bak-*")) == backups


def test_install_adds_only_missing_events(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    write_json(
        hooks_file,
        {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": f"{script} Stop"}]}]}},
    )
    result = do_install(hooks_file, script)
    assert result.added_events == ("SessionStart", "PermissionRequest")
    assert len(load_hooks(hooks_file)["hooks"]["Stop"]) == 1


def test_uninstall_removes_the_script_when_asked(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    write_json(hooks_file, FOREIGN)
    do_install(hooks_file, script)
    result = uninstall(
        hooks_file, script, is_ours=per_event_is_ours(script), now=LATER, remove_script=True
    )
    assert result.settings_changed is True
    assert result.removed == len(EVENTS)
    assert result.script_removed is True
    assert result.backup is not None
    assert not script.exists()
    assert load_hooks(hooks_file) == FOREIGN


def test_uninstall_removes_the_script_without_entries(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    do_install(hooks_file, script)
    hooks_file.unlink()
    result = uninstall(
        hooks_file, script, is_ours=per_event_is_ours(script), now=LATER, remove_script=True
    )
    assert result == UninstallResult(
        settings_changed=False, removed=0, backup=None, script_removed=True
    )
    assert not script.exists()


def test_uninstall_without_script_reports_nothing_removed(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    result = uninstall(
        hooks_file, script, is_ours=per_event_is_ours(script), now=LATER, remove_script=True
    )
    assert result == UninstallResult(
        settings_changed=False, removed=0, backup=None, script_removed=False
    )


def test_uninstall_keeps_the_script_by_default(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    do_install(hooks_file, script)
    result = uninstall(hooks_file, script, is_ours=per_event_is_ours(script), now=LATER)
    assert result.removed == len(EVENTS)
    assert result.script_removed is False
    assert script.read_text(encoding="utf-8") == SCRIPT


def test_uninstall_keeps_the_script_when_the_file_cannot_be_written(
    files: tuple[Path, Path],
) -> None:
    hooks_file, script = files
    do_install(hooks_file, script)
    hooks_file.write_text("[]\n", encoding="utf-8")
    with pytest.raises(HooksError, match="oczekiwano obiektu JSON"):
        uninstall(
            hooks_file, script, is_ours=per_event_is_ours(script), now=LATER, remove_script=True
        )
    assert script.read_text(encoding="utf-8") == SCRIPT


@pytest.mark.parametrize(
    "text",
    ['{"hooks": []}', "[]", '{"a": 1, "a": 2}', "{", '{"x": NaN}'],
)
def test_invalid_document_leaves_file_and_script_untouched(
    files: tuple[Path, Path], text: str
) -> None:
    hooks_file, script = files
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_text(text, encoding="utf-8")
    before = hooks_file.read_bytes()
    with pytest.raises(HooksError) as caught:
        do_install(hooks_file, script)
    assert str(caught.value).startswith(f"{hooks_file}: ")
    assert str(caught.value).endswith("plik bez zmian")
    assert hooks_file.read_bytes() == before
    assert not script.exists()
    assert sorted(p.name for p in hooks_file.parent.iterdir()) == ["hooks.json"]


@pytest.mark.linux_only  # file modes
def test_script_is_current(tmp_path: Path) -> None:
    script = tmp_path / "hook.sh"
    assert script_is_current(script, SCRIPT) is False
    script.write_text(SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    assert script_is_current(script, SCRIPT) is False  # wrong mode
    script.chmod(0o700)
    assert script_is_current(script, SCRIPT) is True
    assert script_is_current(script, SCRIPT + "#\n") is False
    os.chmod(script, 0o000)
    try:
        if not os.access(script, os.R_OK):  # root reads anyway
            assert script_is_current(script, SCRIPT) is False
    finally:
        script.chmod(0o700)


@pytest.mark.windows_only
def test_backup_and_rewrite_keep_an_owner_only_acl(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    write_json(hooks_file, FOREIGN)  # owner-only, like a 0600 file
    result = do_install(hooks_file, script)
    assert result.backup is not None
    assert private_files.is_private(result.backup)
    assert private_files.is_private(hooks_file)


@pytest.mark.windows_only
def test_backup_and_rewrite_keep_an_inherited_acl(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    hooks_file.parent.mkdir(parents=True)
    hooks_file.write_bytes(json.dumps(FOREIGN).encode())  # the directory's inherited ACL
    result = do_install(hooks_file, script)
    assert result.backup is not None
    assert not private_files.is_private(result.backup)
    assert not private_files.is_private(hooks_file)


@pytest.mark.windows_only
def test_script_is_current_with_an_owner_only_acl(files: tuple[Path, Path]) -> None:
    hooks_file, script = files
    do_install(hooks_file, script)
    assert private_files.is_private(hooks_file)
    assert private_files.is_private(script)
    assert script_is_current(script, SCRIPT) is True
    script.unlink()
    script.write_bytes(SCRIPT.encode("utf-8"))  # the inherited ACL
    assert script_is_current(script, SCRIPT) is False
    private_files.restrict(script)
    assert script_is_current(script, SCRIPT) is True
    assert script_is_current(script, SCRIPT + "#\n") is False


def test_change_during_write_aborts_without_replacing(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    hooks_file, script = files
    write_json(hooks_file, FOREIGN)
    real_write_temp = hook_files._write_temp

    def racing_write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
        temp = real_write_temp(directory, name, data, mode)
        if name == "hooks.json":
            with hooks_file.open("ab") as handle:
                handle.write(b"\n")  # the agent writes its change
        return temp

    monkeypatch.setattr(hook_files, "_write_temp", racing_write_temp)
    changed = hooks_file.read_bytes() + b"\n"
    with pytest.raises(HooksError, match="zmienił się w trakcie zapisu"):
        do_install(hooks_file, script)
    assert hooks_file.read_bytes() == changed
    assert sorted(p.name for p in hooks_file.parent.iterdir()) == ["hooks.json"]
