"""`zerknij claude-hooks install|uninstall` (spec §7.12) only on files in `tmp_path`."""

import asyncio
import json
import os
import shlex
import socket
import stat
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from zerknij.core import hook_files
from zerknij.modules.claude import hooks as claude_hooks
from zerknij.modules.claude.hooks import (
    HOOK_EVENTS,
    HOOK_URL_PATH,
    HooksError,
    hook_command,
    hook_script,
    install,
    installed_events,
    load_settings,
    uninstall,
)

NOW = datetime(2026, 10, 1, 12, 30, 45)
LATER = datetime(2026, 10, 2, 8, 0, 0)
BACKUP_SUFFIX = ".bak-20261001-123045"
URL = "http://127.0.0.1:8765/hooks/claude"
TOKEN = "t" * 43
MARKER = "ZNACZNIK-SEKRET-1234"

# Synthetic document from Review Focus 2: foreign keys and foreign hooks in the same events.
ORIGINAL: dict[str, Any] = {
    "model": "opus",
    "env": {"API_KEY": "SEKRET-ENV"},
    "permissions": {"allow": ["Bash(ls:*)"]},
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "/opt/inne/notify.sh"}]}],
        "PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "/opt/inne/guard.sh"}]}
        ],
    },
}


@dataclass
class Layout:
    settings: Path
    script: Path
    token: Path

    def install(self, *, url: str = URL, now: datetime = NOW) -> claude_hooks.InstallResult:
        return install(self.settings, self.script, token_file=self.token, url=url, now=now)

    def uninstall(self, *, now: datetime = NOW) -> claude_hooks.UninstallResult:
        return uninstall(self.settings, self.script, now=now)

    @property
    def command(self) -> str:
        return hook_command(self.script)

    def backups(self) -> list[Path]:
        return sorted(self.settings.parent.glob(f"{self.settings.name}.bak-*"))


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    return Layout(
        settings=tmp_path / "claude" / "settings.json",
        script=tmp_path / "config" / "claude-hook.sh",
        token=tmp_path / "config" / "api_token",
    )


def write_settings(path: Path, document: object, mode: int = 0o600) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(document, indent=2, ensure_ascii=False) + "\n").encode()
    path.write_bytes(data)
    path.chmod(mode)
    return data


def write_raw(path: Path, text: str, mode: int = 0o600) -> bytes:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path.read_bytes()


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def check_mode(path: Path, mode: int) -> None:
    """The file mode on Linux; on Windows the owner-only ACLs that stand for it are tested in
    `tests/core/test_hook_files.py`."""
    if sys.platform == "linux":
        assert mode_of(path) == mode


def our_entries(document: dict[str, Any], event: str, command: str) -> list[dict[str, Any]]:
    return [
        hook
        for group in document["hooks"][event]
        for hook in group["hooks"]
        if hook == {"type": "command", "command": command}
    ]


# --- script and entry contents ---


def test_hook_url_path_matches_daemon_endpoint() -> None:
    from zerknij.modules.claude.routes import HOOK_PATH

    assert HOOK_URL_PATH == HOOK_PATH == "/hooks/claude"
    assert HOOK_EVENTS == (
        "SessionStart",
        "UserPromptSubmit",
        "Notification",
        "PostToolUse",
        "Stop",
        "SessionEnd",
    )


@pytest.mark.linux_only  # the sh script; Windows: tests/platform/test_hook_script.py
def test_hook_script_text_is_exact(tmp_path: Path) -> None:
    token = tmp_path / "it's a dir" / "api_token"
    url = "http://127.0.0.1:9999/hooks/claude"
    assert hook_script(token, url) == (
        "#!/bin/sh\n"
        "# Claude Code hook for the Zerknij daemon (spec §7.12), from `zerknij claude-hooks install`.\n"
        "curl -q --noproxy '*' -s -m 1 -X POST"
        f' -H "Authorization: Bearer $(cat {shlex.quote(str(token))} 2>/dev/null)"'
        " -H 'Content-Type: application/json' --data-binary @- "
        f"{shlex.quote(url)} >/dev/null 2>&1; exit 0\n"
    )


@pytest.mark.linux_only  # the sh script
def test_hook_script_with_default_values_matches_spec_line() -> None:
    script = hook_script(Path("/home/u/.config/zerknij/api_token"), URL)
    assert script.splitlines()[2] == (
        "curl -q --noproxy '*' -s -m 1 -X POST"
        ' -H "Authorization: Bearer $(cat /home/u/.config/zerknij/api_token'
        " 2>/dev/null)\" -H 'Content-Type: application/json' --data-binary @- "
        "http://127.0.0.1:8765/hooks/claude >/dev/null 2>&1; exit 0"
    )


@pytest.mark.linux_only  # the sh command; Windows: tests/platform/test_hook_script.py
def test_hook_command_quotes_the_script_path(tmp_path: Path) -> None:
    script = tmp_path / "a b" / "claude-hook.sh"
    assert hook_command(script) == shlex.quote(str(script))
    assert shlex.split(hook_command(script)) == [str(script)]


@pytest.mark.windows_only
def test_windows_hook_is_a_powershell_script(tmp_path: Path) -> None:
    """Claude Code on Windows runs hook commands in Git Bash (W14, LC1); the command starts
    PowerShell with the script (`tests/platform/windows/test_hook_script.py` runs it)."""
    script = hook_script(tmp_path / "api_token", URL)
    assert script.startswith("﻿# Claude Code hook for the Zerknij daemon (spec §7.12)")
    assert f"Create('{URL}')" in script
    command = hook_command(tmp_path / "claude-hook.ps1")
    assert command.startswith("powershell -NoProfile -ExecutionPolicy Bypass -File ")
    assert command.endswith('/claude-hook.ps1"')


def test_installed_events_finds_only_exact_command_objects() -> None:
    command = "/x/claude-hook.sh"
    document = {
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": command}]}],
            "SessionEnd": [{"hooks": [{"type": "command", "command": command + " --inne"}]}],
            "Notification": [{"hooks": [{"type": "prompt", "command": command}]}],
            "PreCompact": [{"hooks": ["x", {"type": "command", "command": command}]}],
        }
    }
    assert installed_events(document, command) == frozenset({"Stop", "PreCompact"})
    assert installed_events({}, command) == frozenset()


# --- Review Focus 2: a document realistic in shape ----


def test_install_and_uninstall_keep_foreign_content(layout: Layout) -> None:
    original = write_settings(layout.settings, ORIGINAL)

    result = layout.install()
    assert result.settings_changed is True
    assert result.added_events == HOOK_EVENTS
    assert result.backup == layout.settings.with_name("settings.json" + BACKUP_SUFFIX)
    document = json.loads(layout.settings.read_text(encoding="utf-8"))
    for event in HOOK_EVENTS:
        assert len(our_entries(document, event, layout.command)) == 1, event
    assert document["hooks"]["Stop"] == [
        *ORIGINAL["hooks"]["Stop"],
        {"hooks": [{"type": "command", "command": layout.command}]},
    ]
    assert document["hooks"]["SessionStart"] == [
        {"hooks": [{"type": "command", "command": layout.command}]}
    ]
    assert document["hooks"]["PreToolUse"] == ORIGINAL["hooks"]["PreToolUse"]
    for key in ("model", "env", "permissions"):
        assert document[key] == ORIGINAL[key]
    assert list(document) == list(ORIGINAL)
    assert list(document["hooks"])[:2] == ["Stop", "PreToolUse"]
    check_mode(layout.settings, 0o600)
    assert result.backup.read_bytes() == original
    check_mode(result.backup, 0o600)
    assert layout.backups() == [result.backup]

    installed = layout.settings.read_bytes()
    again = layout.install(now=LATER)
    assert (again.settings_changed, again.added_events, again.backup) == (False, (), None)
    assert layout.settings.read_bytes() == installed
    assert layout.backups() == [result.backup]

    removed = layout.uninstall(now=LATER)
    assert removed.settings_changed is True
    assert removed.removed == len(HOOK_EVENTS)
    assert removed.backup == layout.settings.with_name("settings.json.bak-20261002-080000")
    assert removed.backup.read_bytes() == installed
    assert layout.settings.read_bytes() == original
    check_mode(layout.settings, 0o600)

    second = layout.uninstall(now=datetime(2026, 10, 3))
    assert (second.settings_changed, second.removed, second.backup) == (False, 0, None)
    assert layout.settings.read_bytes() == original
    assert len(layout.backups()) == 2


def test_install_without_settings_file_creates_it(layout: Layout, tmp_path: Path) -> None:
    assert not layout.settings.parent.exists()
    result = layout.install()
    assert (result.settings_changed, result.backup) == (True, None)
    assert result.added_events == HOOK_EVENTS
    check_mode(layout.settings, 0o600)
    check_mode(layout.settings.parent, 0o700)
    document = json.loads(layout.settings.read_text(encoding="utf-8"))
    assert document == {
        "hooks": {
            event: [{"hooks": [{"type": "command", "command": layout.command}]}]
            for event in HOOK_EVENTS
        }
    }
    assert layout.backups() == []

    removed = layout.uninstall()
    assert removed.removed == len(HOOK_EVENTS)
    assert removed.backup is not None
    assert json.loads(layout.settings.read_text(encoding="utf-8")) == {}
    assert layout.settings.read_text(encoding="utf-8") == "{}\n"


def test_uninstall_without_settings_file_does_nothing(layout: Layout) -> None:
    result = layout.uninstall()
    assert (result.settings_changed, result.removed, result.backup) == (False, 0, None)
    assert not layout.settings.exists()
    assert not layout.settings.parent.exists()


@pytest.mark.linux_only  # file modes; Windows ACLs: tests/core/test_hook_files.py
def test_install_keeps_mode_of_existing_file(layout: Layout) -> None:
    original = write_settings(layout.settings, {"model": "opus"}, mode=0o640)
    result = layout.install()
    check_mode(layout.settings, 0o640)
    assert result.backup is not None
    check_mode(result.backup, 0o640)
    assert result.backup.read_bytes() == original


@pytest.mark.linux_only  # file modes
def test_modes_do_not_depend_on_umask(layout: Layout) -> None:
    original = write_settings(layout.settings, {"model": "opus"}, mode=0o644)
    previous = os.umask(0o077)
    try:
        result = layout.install()
    finally:
        os.umask(previous)
    assert result.backup is not None
    assert (mode_of(layout.settings), mode_of(result.backup)) == (0o644, 0o644)
    assert result.backup.read_bytes() == original
    check_mode(layout.script, 0o700)


def test_install_adds_only_missing_events(layout: Layout) -> None:
    command = layout.command
    write_settings(
        layout.settings,
        {
            "hooks": {
                "Stop": [
                    {
                        "matcher": "",
                        "hooks": [
                            {"type": "command", "command": "/opt/inne.sh"},
                            {"type": "command", "command": command, "timeout": 5},
                        ],
                    }
                ]
            }
        },
    )
    result = layout.install()
    assert result.added_events == tuple(event for event in HOOK_EVENTS if event != "Stop")
    document = json.loads(layout.settings.read_text(encoding="utf-8"))
    assert len(document["hooks"]["Stop"]) == 1


def test_uninstall_removes_only_our_hooks_and_containers_emptied_by_it(layout: Layout) -> None:
    command = layout.command
    ours = {"type": "command", "command": command}
    write_settings(
        layout.settings,
        {
            "hooks": {
                "Stop": [
                    {"hooks": [{"type": "command", "command": "/opt/inne.sh"}, ours]},
                    {"hooks": [ours]},
                ],
                "SessionEnd": [{"hooks": [ours]}, {"hooks": [ours]}],
                "PreCompact": [{"matcher": "auto", "hooks": []}],
                "SubagentStop": [],
            },
            "model": "opus",
        },
    )
    result = layout.uninstall()
    assert result.removed == 4
    assert json.loads(layout.settings.read_text(encoding="utf-8")) == {
        "hooks": {
            "Stop": [{"hooks": [{"type": "command", "command": "/opt/inne.sh"}]}],
            "PreCompact": [{"matcher": "auto", "hooks": []}],
            "SubagentStop": [],
        },
        "model": "opus",
    }


def test_backup_name_collision_gets_numeric_suffix(layout: Layout) -> None:
    original = write_settings(layout.settings, ORIGINAL)
    taken = layout.settings.with_name("settings.json" + BACKUP_SUFFIX)
    taken.write_text("stara kopia", encoding="utf-8")
    taken.with_name(taken.name + "-2").write_text("druga stara kopia", encoding="utf-8")
    result = layout.install()
    assert result.backup == taken.with_name(taken.name + "-3")
    assert result.backup.read_bytes() == original
    assert taken.read_text(encoding="utf-8") == "stara kopia"


@pytest.mark.linux_only  # symlinks need a privilege on Windows (WinError 1314)
def test_install_writes_through_symlink(layout: Layout, tmp_path: Path) -> None:
    target = tmp_path / "dotfiles" / "claude-settings.json"
    original = write_settings(target, ORIGINAL, mode=0o600)
    layout.settings.parent.mkdir()
    layout.settings.symlink_to(Path("..") / "dotfiles" / "claude-settings.json")

    result = layout.install()
    assert layout.settings.is_symlink()
    assert layout.settings.resolve() == target
    document = json.loads(target.read_text(encoding="utf-8"))
    assert installed_events(document, layout.command) == frozenset(HOOK_EVENTS)
    check_mode(target, 0o600)
    assert result.backup is not None
    assert not result.backup.is_symlink()
    assert result.backup.read_bytes() == original
    assert list((tmp_path / "dotfiles").iterdir()) == [target]

    layout.uninstall()
    assert layout.settings.is_symlink()
    assert target.read_bytes() == original


# --- bad documents ---

BAD_DOCUMENTS = [
    pytest.param(
        f'{{"env": {{"K": "{MARKER}"}}, "hooks": ',
        "niepoprawny JSON (linia 1, kolumna 49)",
        id="truncated",
    ),
    pytest.param(
        f'{{\n  "env": "{MARKER}",\n    x\n}}',
        "niepoprawny JSON (linia 3, kolumna 5)",
        id="multiline",
    ),
    pytest.param(f'["{MARKER}"]', "oczekiwano obiektu JSON", id="array"),
    pytest.param(f'{{"env": "{MARKER}", "hooks": []}}', "hooks nie jest obiektem", id="hooks-list"),
    pytest.param(
        f'{{"env": "{MARKER}", "hooks": {{"Stop": {{}}}}}}',
        "hooks.Stop nie jest listą",
        id="event-object",
    ),
    pytest.param(
        f'{{"hooks": {{"Stop": ["{MARKER}"]}}}}', "hooks.Stop[0] nie jest obiektem", id="group-str"
    ),
    pytest.param(
        f'{{"hooks": {{"Stop": [{{"matcher": "{MARKER}"}}]}}}}',
        "hooks.Stop[0].hooks nie jest listą",
        id="group-without-hooks",
    ),
    pytest.param(
        f'{{"hooks": {{"{MARKER} x": {{}}}}}}',
        "hooks.<zdarzenie> nie jest listą",
        id="odd-event-name",
    ),
    pytest.param(
        f'{{"env": "{MARKER}", "model": "a", "model": "b"}}',
        "powtórzony klucz w obiekcie JSON",
        id="duplicate-key",
    ),
]


BAD_DOCUMENTS += [
    pytest.param(
        f'{{"env": "{MARKER}", "x": {literal}}}',
        "liczba spoza zakresu JSON (NaN albo nieskończoność)",
        id=f"non-finite-{literal}",
    )
    for literal in ("1e400", "-1e400", "NaN", "Infinity", "-Infinity")
]


@pytest.mark.parametrize(("text", "description"), BAD_DOCUMENTS)
@pytest.mark.parametrize("operation", ["install", "uninstall"])
def test_bad_document_is_left_untouched(
    layout: Layout, text: str, description: str, operation: str
) -> None:
    original = write_raw(layout.settings, text)
    mtime = layout.settings.stat().st_mtime_ns
    with pytest.raises(HooksError) as caught:
        layout.install() if operation == "install" else layout.uninstall()
    message = str(caught.value)
    assert message == f"{layout.settings}: {description}; plik bez zmian"
    assert MARKER not in message
    assert layout.settings.read_bytes() == original
    assert layout.settings.stat().st_mtime_ns == mtime
    assert layout.backups() == []
    assert sorted(p.name for p in layout.settings.parent.iterdir()) == ["settings.json"]
    assert not layout.script.exists()


def test_non_utf8_document_is_rejected(layout: Layout) -> None:
    layout.settings.parent.mkdir()
    layout.settings.write_bytes(b'{"model": "\xff"}')
    with pytest.raises(HooksError) as caught:
        layout.install()
    assert str(caught.value) == f"{layout.settings}: plik nie jest w UTF-8; plik bez zmian"


def test_load_settings(layout: Layout) -> None:
    assert load_settings(layout.settings) == {}
    write_settings(layout.settings, ORIGINAL)
    assert load_settings(layout.settings) == ORIGINAL
    write_raw(layout.settings, '{"hooks": []}')
    with pytest.raises(HooksError, match="hooks nie jest obiektem"):
        load_settings(layout.settings)


def test_unreadable_settings_file_is_reported(layout: Layout) -> None:
    layout.settings.mkdir(parents=True)  # a directory instead of a file
    with pytest.raises(HooksError) as caught:
        layout.install()
    assert str(caught.value).startswith(f"{layout.settings}: nie można odczytać pliku (")
    assert not layout.script.exists()


# --- race with Claude Code ---


def test_change_during_write_aborts_without_replacing(
    layout: Layout, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_settings(layout.settings, ORIGINAL)
    real_write_temp = hook_files._write_temp

    def racing_write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
        temp = real_write_temp(directory, name, data, mode)
        if name == "settings.json":
            with layout.settings.open("ab") as handle:
                handle.write(b"\n")  # Claude Code writes its change (bytes: no CRLF on Windows)
        return temp

    monkeypatch.setattr(hook_files, "_write_temp", racing_write_temp)
    changed = layout.settings.read_bytes() + b"\n"
    with pytest.raises(HooksError) as caught:
        layout.install()
    assert str(caught.value) == (
        f"{layout.settings} zmienił się w trakcie zapisu; plik bez zmian, uruchom polecenie ponownie"
    )
    assert layout.settings.read_bytes() == changed
    assert sorted(p.name for p in layout.settings.parent.iterdir()) == ["settings.json"]


def test_file_created_during_write_aborts(layout: Layout, monkeypatch: pytest.MonkeyPatch) -> None:
    real_write_temp = hook_files._write_temp

    def racing_write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
        temp = real_write_temp(directory, name, data, mode)
        if name == "settings.json":
            layout.settings.write_text('{"model": "opus"}\n', encoding="utf-8")
        return temp

    monkeypatch.setattr(hook_files, "_write_temp", racing_write_temp)
    with pytest.raises(HooksError, match="zmienił się w trakcie zapisu"):
        layout.install()
    assert layout.settings.read_text(encoding="utf-8") == '{"model": "opus"}\n'
    assert sorted(p.name for p in layout.settings.parent.iterdir()) == ["settings.json"]


# --- script ---


@pytest.mark.linux_only  # file modes; Windows ACLs: tests/core/test_hook_files.py
def test_install_writes_script_with_mode_0700(layout: Layout) -> None:
    result = layout.install()
    assert result.script_changed is True
    assert layout.script.read_text(encoding="utf-8") == hook_script(layout.token, URL)
    check_mode(layout.script, 0o700)
    assert os.access(layout.script, os.X_OK)
    check_mode(layout.script.parent, 0o700)
    assert sorted(p.name for p in layout.script.parent.iterdir()) == ["claude-hook.sh"]

    again = layout.install()
    assert again.script_changed is False


def test_install_with_other_url_updates_only_the_script(layout: Layout) -> None:
    layout.install()
    settings = layout.settings.read_bytes()
    other = "http://127.0.0.1:9000/hooks/claude"
    result = layout.install(url=other)
    assert (result.script_changed, result.settings_changed) == (True, False)
    assert layout.script.read_text(encoding="utf-8") == hook_script(layout.token, other)
    assert layout.settings.read_bytes() == settings


@pytest.mark.linux_only  # file modes
def test_install_fixes_script_mode(layout: Layout) -> None:
    layout.install()
    layout.script.chmod(0o755)
    assert layout.install().script_changed is True
    check_mode(layout.script, 0o700)


@pytest.mark.linux_only  # file modes
def test_install_keeps_mode_of_existing_config_dir(layout: Layout) -> None:
    layout.script.parent.mkdir(mode=0o750)
    layout.script.parent.chmod(0o750)
    layout.install()
    check_mode(layout.script.parent, 0o750)


@pytest.mark.linux_only  # runs sh
def test_script_with_quoted_token_path_passes_sh_syntax_check(tmp_path: Path) -> None:
    script = tmp_path / "hook.sh"
    script.write_text(hook_script(tmp_path / "it's a dir" / "api_token", URL), encoding="utf-8")
    subprocess.run(["sh", "-n", str(script)], check=True)


# --- Review Focus 3: the script in action ---


@dataclass
class Received:
    requests: list[tuple[str, str, dict[str, str], bytes]] = field(default_factory=list)


@dataclass
class Run:
    code: int
    stdout: bytes
    stderr: bytes
    elapsed: float


def script_env() -> dict[str, str]:
    """Environment without a proxy: the test checks the script, not the machine's network setup."""
    return {
        name: value
        for name, value in os.environ.items()
        if not name.lower().endswith("_proxy") and name.lower() != "no_proxy"
    }


async def run_script(script: Path, stdin: bytes, *, env: dict[str, str] | None = None) -> Run:
    started = time.monotonic()
    process = await asyncio.create_subprocess_exec(
        "sh",
        str(script),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=script_env() if env is None else env,
    )
    stdout, stderr = await asyncio.wait_for(process.communicate(stdin), timeout=10)
    assert process.returncode is not None
    return Run(process.returncode, stdout, stderr, time.monotonic() - started)


def make_script(tmp_path: Path, port: int, *, token: str | None = TOKEN) -> Path:
    token_dir = tmp_path / "it's a dir"
    token_dir.mkdir(exist_ok=True)
    token_file = token_dir / "api_token"
    if token is not None:
        token_file.write_text(token + "\n", encoding="ascii")
    script = tmp_path / "claude-hook.sh"
    script.write_text(
        hook_script(token_file, f"http://127.0.0.1:{port}{HOOK_URL_PATH}"), encoding="utf-8"
    )
    script.chmod(0o700)
    return script


@pytest.fixture
def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def silent_port() -> Iterator[int]:
    """A TCP port that accepts a connection (`listen` queue) and never answers."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        yield int(sock.getsockname()[1])


HOOK_BODY = json.dumps(
    {"hook_event_name": "Stop", "session_id": "s-1", "cwd": "/tmp/projekt", "zażółć": "ąę"},
    ensure_ascii=False,
).encode()


@pytest.mark.linux_only  # runs the sh script; Windows: tests/platform/windows/test_hook_script.py
async def test_script_posts_stdin_with_token(aiohttp_server: AiohttpServer, tmp_path: Path) -> None:
    received = Received()

    async def handle(request: web.Request) -> web.Response:
        body = await request.read()
        received.requests.append((request.method, request.path, dict(request.headers), body))
        return web.Response(text="odpowiedź, która nie może trafić na stdout")

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handle)
    server = await aiohttp_server(app)
    script = make_script(tmp_path, server.port)

    run = await run_script(script, HOOK_BODY)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    [(method, path, headers, body)] = received.requests
    assert (method, path) == ("POST", "/hooks/claude")
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert headers["Content-Type"] == "application/json"
    assert body == HOOK_BODY


@pytest.mark.linux_only  # runs the sh script
async def test_script_with_closed_port_is_silent_and_fast(tmp_path: Path, closed_port: int) -> None:
    run = await run_script(make_script(tmp_path, closed_port), HOOK_BODY)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    assert run.elapsed < 1.5


@pytest.mark.linux_only  # runs the sh script
async def test_script_with_silent_daemon_gives_up_in_time(tmp_path: Path, silent_port: int) -> None:
    run = await run_script(make_script(tmp_path, silent_port), HOOK_BODY)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    assert run.elapsed <= 1.5


@pytest.mark.linux_only  # runs the sh script
async def test_script_without_token_file_is_silent(tmp_path: Path, closed_port: int) -> None:
    run = await run_script(make_script(tmp_path, closed_port, token=None), HOOK_BODY)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")


@pytest.mark.linux_only  # runs the sh script
async def test_script_with_large_stdin_does_not_hang(tmp_path: Path, closed_port: int) -> None:
    run = await run_script(make_script(tmp_path, closed_port), b"x" * (1024 * 1024))
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    assert run.elapsed < 5


@dataclass
class Listener:
    port: int
    connections: list[bytes] = field(default_factory=list)


@pytest.fixture
async def proxy_listener() -> AsyncIterator[Listener]:
    """Fake proxy: records every connection (with what the client managed to send)."""
    listener = Listener(port=0)

    async def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            listener.connections.append(await asyncio.wait_for(reader.read(65536), timeout=2))
        except TimeoutError:
            listener.connections.append(b"")
        writer.close()

    server = await asyncio.start_server(accept, "127.0.0.1", 0)
    listener.port = int(server.sockets[0].getsockname()[1])
    try:
        yield listener
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.linux_only  # runs the sh script
async def test_script_ignores_proxy_variables(
    aiohttp_server: AiohttpServer,
    tmp_path: Path,
    proxy_listener: Listener,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received = Received()

    async def handle(request: web.Request) -> web.Response:
        received.requests.append(
            (request.method, request.path, dict(request.headers), await request.read())
        )
        return web.Response()

    app = web.Application()
    app.router.add_post(HOOK_URL_PATH, handle)
    server = await aiohttp_server(app)
    proxy = f"http://127.0.0.1:{proxy_listener.port}"
    script = make_script(tmp_path, server.port)
    env = {**script_env(), "http_proxy": proxy, "HTTP_PROXY": proxy, "all_proxy": proxy}

    run = await run_script(script, HOOK_BODY, env=env)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    assert proxy_listener.connections == []
    [(_, path, headers, body)] = received.requests
    assert (path, headers["Authorization"], body) == (HOOK_URL_PATH, f"Bearer {TOKEN}", HOOK_BODY)


@pytest.mark.linux_only  # runs the sh script with curl
@pytest.mark.parametrize("option", ["-o", "--trace", "--dump-header"])
async def test_script_ignores_curlrc(
    aiohttp_server: AiohttpServer, tmp_path: Path, option: str
) -> None:
    app = web.Application()
    app.router.add_post(HOOK_URL_PATH, _ok)
    server = await aiohttp_server(app)
    home = tmp_path / "home"
    leaked = tmp_path / "leaked.txt"
    (home / ".curlrc").write_text(f'{option} "{leaked}"\n', encoding="utf-8")
    xdg = tmp_path / "xdg"
    xdg.mkdir()
    (xdg / ".curlrc").write_text(f'{option} "{leaked}"\n', encoding="utf-8")
    env = {**script_env(), "HOME": str(home), "CURL_HOME": str(home), "XDG_CONFIG_HOME": str(xdg)}

    run = await run_script(make_script(tmp_path, server.port), HOOK_BODY, env=env)
    assert (run.code, run.stdout, run.stderr) == (0, b"", b"")
    assert not leaked.exists()


@pytest.mark.linux_only  # runs curl
def test_curlrc_probe_is_effective_without_q(tmp_path: Path) -> None:
    """Control for the test above: without `-q` the same `~/.curlrc` creates a file."""
    home = tmp_path / "home"
    leaked = tmp_path / "leaked.txt"
    (home / ".curlrc").write_text(f'--trace "{leaked}"\n', encoding="utf-8")
    env = {**script_env(), "HOME": str(home)}
    env.pop("CURL_HOME", None)
    env.pop("XDG_CONFIG_HOME", None)
    subprocess.run(
        ["curl", "-s", "-m", "1", "file:///dev/null"], env=env, check=False, capture_output=True
    )
    assert leaked.exists()


async def _ok(_request: web.Request) -> web.Response:
    return web.Response(text="ok")
