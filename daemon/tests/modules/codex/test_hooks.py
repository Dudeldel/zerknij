"""`zerknij codex-hooks install|uninstall` only on files in `tmp_path`."""

import argparse
import asyncio
import json
import os
import re
import shlex
import stat
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from zerknij import paths
from zerknij.core.hook_files import SCRIPT_MODE, HooksError
from zerknij.core.modules import CommandContext, ModuleConfigError, SectionReader
from zerknij.modules.codex import hooks
from zerknij.modules.codex.config import CODEX_SECTION, CodexConfig
from zerknij.modules.codex.hooks import (
    CODEX_HOOKS_COMMAND,
    HOOK_EVENTS,
    HOOK_TIMEOUT_S,
    hook_command,
    hook_script,
    hook_url,
    hooks_file,
    install,
    uninstall,
)
from zerknij.modules.codex.routes import HOOK_PATH
from zerknij.platform import hook_script as forwarders

NOW = datetime(2026, 10, 19, 12, 30, 45)
LATER = datetime(2026, 10, 20, 8, 0, 0)
BACKUP_SUFFIX = ".bak-20261019-123045"
URL = "http://127.0.0.1:8765/hooks/codex"
MARKER = "ZNACZNIK-SEKRET-1234"

# A user's `hooks.json`: other events, groups with matchers and extra keys, and a foreign hook in
# one of our events.
USER_DOCUMENT: dict[str, Any] = {
    "version": 1,
    "hooks": {
        "PreToolUse": [
            {
                "matcher": "shell",
                "hooks": [{"type": "command", "command": "/opt/inne/guard.sh", "timeout": 2}],
            }
        ],
        "Stop": [
            {
                "matcher": ".*",
                "note": "moje",
                "hooks": [{"type": "command", "command": "/opt/inne/notify.sh"}],
            }
        ],
    },
}


@dataclass
class Layout:
    hooks_file: Path
    script: Path
    token: Path


@pytest.fixture
def layout(tmp_path: Path) -> Layout:
    return Layout(
        hooks_file=tmp_path / "codex" / "hooks.json",
        script=tmp_path / "config" / forwarders.script_name("codex-hook"),
        token=tmp_path / "config" / "api_token",
    )


def do_install(layout: Layout, now: datetime = NOW) -> hooks.InstallResult:
    return install(layout.hooks_file, layout.script, token_file=layout.token, url=URL, now=now)


def do_uninstall(layout: Layout, now: datetime = NOW) -> hooks.UninstallResult:
    return uninstall(layout.hooks_file, layout.script, now=now)


def write_json(path: Path, document: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def ours(layout: Layout, event: str) -> dict[str, Any]:
    return {"type": "command", "command": hook_command(layout.script, event), "timeout": 5}


def backups(layout: Layout) -> list[Path]:
    return sorted(layout.hooks_file.parent.glob("hooks.json.bak-*"))


def test_constants_and_helpers(tmp_path: Path) -> None:
    assert HOOK_TIMEOUT_S == 5
    assert HOOK_EVENTS == (
        "SessionStart",
        "UserPromptSubmit",
        "PermissionRequest",
        "PostToolUse",
        "Stop",
        "Interrupt",
        "SessionEnd",
    )
    assert hooks_file(tmp_path / "c") == tmp_path / "c" / "hooks.json"
    assert hook_url("http://127.0.0.1:8765") == URL
    assert URL.endswith(HOOK_PATH)
    script = tmp_path / "z spacją" / "codex-hook.sh"
    assert hook_command(script, "Stop") == forwarders.native_hook_command(script, "Stop")


@pytest.mark.linux_only  # the sh command; Windows: test_windows_command_is_powershell
def test_hook_command_quotes_the_script_path(tmp_path: Path) -> None:
    script = tmp_path / "z spacją" / "codex-hook.sh"
    assert hook_command(script, "Stop") == f"{shlex.quote(str(script))} Stop"


@pytest.mark.windows_only
def test_windows_command_is_powershell(tmp_path: Path) -> None:
    """Codex on Windows runs the command in PowerShell (W15, LX1): the script's text as a script
    block, its path a single-quoted literal."""
    script = tmp_path / "z spacją" / "codex-hook.ps1"
    # Quotes in `tmp_path` (a user name like O'Brien) are doubled in the literal.
    literal = re.sub("(['‘’‚‛])", r"\1\1", str(script))
    assert hook_command(script, "Stop") == (
        f"& ([scriptblock]::Create([IO.File]::ReadAllText('{literal}'))) Stop"
    )
    assert hook_script(tmp_path / "api_token", URL).startswith(
        "﻿# Codex hook for the Zerknij daemon, from `zerknij codex-hooks install`.\n"
    )


def check_mode(path: Path, mode: int) -> None:
    """The file mode on Linux; on Windows the owner-only ACLs that stand for it are tested in
    `tests/core/test_hook_files.py`."""
    if sys.platform == "linux":
        assert stat.S_IMODE(path.stat().st_mode) == mode


def test_install_adds_seven_entries_with_timeout(layout: Layout) -> None:
    result = do_install(layout)
    assert result.added_events == HOOK_EVENTS
    assert result.settings_changed and result.script_changed
    assert result.backup is None  # there was no file to copy
    assert read_json(layout.hooks_file) == {
        "hooks": {event: [{"hooks": [ours(layout, event)]}] for event in HOOK_EVENTS}
    }
    check_mode(layout.hooks_file, 0o600)


def test_install_keeps_user_entries(layout: Layout) -> None:
    write_json(layout.hooks_file, USER_DOCUMENT)
    do_install(layout)
    document = read_json(layout.hooks_file)
    assert document["version"] == 1
    assert document["hooks"]["PreToolUse"] == USER_DOCUMENT["hooks"]["PreToolUse"]
    # The user's group stays first and untouched; ours is a group of its own after it.
    assert document["hooks"]["Stop"] == [
        USER_DOCUMENT["hooks"]["Stop"][0],
        {"hooks": [ours(layout, "Stop")]},
    ]
    for event in HOOK_EVENTS:
        if event != "Stop":
            assert document["hooks"][event] == [{"hooks": [ours(layout, event)]}]
    (backup,) = backups(layout)
    assert backup.name == f"hooks.json{BACKUP_SUFFIX}"
    assert read_json(backup) == USER_DOCUMENT


def test_install_is_idempotent(layout: Layout) -> None:
    write_json(layout.hooks_file, USER_DOCUMENT)
    do_install(layout)
    content = layout.hooks_file.read_bytes()
    again = do_install(layout, LATER)
    assert again.added_events == ()
    assert not again.settings_changed and not again.script_changed
    assert again.backup is None
    assert layout.hooks_file.read_bytes() == content


def test_backup_only_on_change(layout: Layout) -> None:
    write_json(layout.hooks_file, USER_DOCUMENT)
    first = do_install(layout)
    assert first.backup is not None
    do_install(layout, LATER)
    assert backups(layout) == [first.backup]
    # A missing entry is added back, with a copy of the file before that change.
    document = read_json(layout.hooks_file)
    del document["hooks"]["Interrupt"]
    write_json(layout.hooks_file, document)
    repaired = do_install(layout, LATER)
    assert repaired.added_events == ("Interrupt",)
    assert repaired.backup is not None
    assert read_json(repaired.backup) == document
    assert len(backups(layout)) == 2


@pytest.mark.parametrize(
    ("content", "description"),
    [
        (f'{{"env": "{MARKER}", "hooks": ', "niepoprawny JSON (linia 1, kolumna 42)"),
        (f'{{"x": "{MARKER}", "hooks": []}}', "hooks nie jest obiektem"),
        ('{"hooks": {"Stop": [{"hooks": {}}]}}', "hooks.Stop[0].hooks nie jest listą"),
    ],
)
def test_invalid_file_untouched(layout: Layout, content: str, description: str) -> None:
    layout.hooks_file.parent.mkdir(parents=True)
    layout.hooks_file.write_text(content, encoding="utf-8")
    for operation in (do_install, do_uninstall):
        with pytest.raises(HooksError) as excinfo:
            operation(layout)
        assert str(excinfo.value) == f"{layout.hooks_file}: {description}; plik bez zmian"
        assert MARKER not in str(excinfo.value)
    assert layout.hooks_file.read_text(encoding="utf-8") == content
    assert backups(layout) == []
    assert not layout.script.exists()


def test_uninstall_removes_only_ours_and_the_script(layout: Layout) -> None:
    write_json(layout.hooks_file, USER_DOCUMENT)
    do_install(layout)
    # Our command under another event, or with another script, is not ours for that event.
    document = read_json(layout.hooks_file)
    foreign = {"type": "command", "command": hook_command(layout.script, "Stop")}
    document["hooks"]["PreToolUse"][0]["hooks"].append(foreign)
    write_json(layout.hooks_file, document)
    result = do_uninstall(layout, LATER)
    assert result.removed == len(HOOK_EVENTS)
    assert result.script_removed
    assert not layout.script.exists()
    expected = json.loads(json.dumps(USER_DOCUMENT))
    expected["hooks"]["PreToolUse"][0]["hooks"].append(foreign)
    assert read_json(layout.hooks_file) == expected
    assert result.backup is not None

    again = do_uninstall(layout, LATER)
    assert (again.removed, again.script_removed, again.backup) == (0, False, None)


def test_uninstall_without_hooks_file_removes_the_script(layout: Layout) -> None:
    layout.script.parent.mkdir(parents=True)
    layout.script.write_text("#!/bin/sh\n", encoding="utf-8")
    result = do_uninstall(layout)
    assert (result.removed, result.script_removed) == (0, True)
    assert not layout.hooks_file.exists()


@pytest.mark.linux_only  # the sh script; Windows: tests/platform/test_hook_script.py
def test_hook_script_text_is_exact(tmp_path: Path) -> None:
    token = tmp_path / "z spacją" / "api_token"
    assert hook_script(token, URL) == (
        "#!/bin/sh\n"
        "# Codex hook for the Zerknij daemon, from `zerknij codex-hooks install`.\n"
        "curl -q --noproxy '*' -s -m 1 -X POST"
        f' -H "Authorization: Bearer $(cat {shlex.quote(str(token))} 2>/dev/null)"'
        " -H 'Content-Type: application/json' --data-binary @- "
        f"{URL} >/dev/null 2>&1\n"
        "# Codex expects JSON on stdout from Stop and accepts nothing from the other events.\n"
        "if [ \"$1\" = Stop ]; then printf '{}\\n'; fi\n"
        "exit 0\n"
    )


def test_install_writes_script_with_mode_0700(layout: Layout) -> None:
    do_install(layout)
    assert layout.script.read_text(encoding="utf-8") == hook_script(layout.token, URL)
    assert SCRIPT_MODE == 0o700
    check_mode(layout.script, SCRIPT_MODE)


# --- the script, run with a fake `curl` (sh); Windows: test_windows_entries_run_in_powershell ---


def fake_curl(tmp_path: Path, *, exit_code: int) -> Path:
    """A `curl` on `PATH` that saves its arguments and stdin, prints noise and exits."""
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    curl = bin_dir / "curl"
    curl.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > {shlex.quote(str(tmp_path / "curl-args"))}\n'
        f"cat > {shlex.quote(str(tmp_path / 'curl-stdin'))}\n"
        "echo odpowiedz-demona\n"
        "echo blad >&2\n"
        f"exit {exit_code}\n",
        encoding="utf-8",
    )
    curl.chmod(0o755)
    return bin_dir


def run_script(layout: Layout, bin_dir: Path, event: str) -> subprocess.CompletedProcess[bytes]:
    do_install(layout)
    env = {**os.environ, "PATH": os.pathsep.join([str(bin_dir), os.environ["PATH"]])}
    return subprocess.run(
        [str(layout.script), event],
        input=b'{"hook_event_name": "x"}',
        capture_output=True,
        env=env,
        timeout=10,
        check=False,
    )


@pytest.mark.linux_only
@pytest.mark.parametrize("event", HOOK_EVENTS)
def test_script_prints_braces_only_for_stop(layout: Layout, tmp_path: Path, event: str) -> None:
    layout.token.parent.mkdir(parents=True)
    layout.token.write_text("token-123\n", encoding="ascii")
    bin_dir = fake_curl(tmp_path, exit_code=0)
    done = run_script(layout, bin_dir, event)
    assert done.returncode == 0
    assert done.stdout == (b"{}\n" if event == "Stop" else b"")
    assert done.stderr == b""
    assert (tmp_path / "curl-stdin").read_bytes() == b'{"hook_event_name": "x"}'
    args = (tmp_path / "curl-args").read_text(encoding="utf-8").splitlines()
    assert args[:2] == ["-q", "--noproxy"]
    assert "Authorization: Bearer token-123" in args
    assert args[-1] == URL


@pytest.mark.linux_only
@pytest.mark.parametrize("event", ["Stop", "PostToolUse"])
def test_script_exits_zero_when_curl_fails(layout: Layout, tmp_path: Path, event: str) -> None:
    bin_dir = fake_curl(tmp_path, exit_code=7)
    done = run_script(layout, bin_dir, event)
    assert done.returncode == 0
    assert done.stdout == (b"{}\n" if event == "Stop" else b"")
    assert done.stderr == b""
    assert (tmp_path / "curl-stdin").read_bytes() == b'{"hook_event_name": "x"}'


@pytest.mark.linux_only
def test_script_exits_zero_without_curl(layout: Layout, tmp_path: Path) -> None:
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    do_install(layout)
    done = subprocess.run(
        ["/bin/sh", str(layout.script), "Stop"],
        input=b"{}",
        capture_output=True,
        env={**os.environ, "PATH": str(empty)},
        timeout=10,
        check=False,
    )
    assert (done.returncode, done.stdout, done.stderr) == (0, b"{}\n", b"")


@pytest.mark.linux_only
def test_hook_command_runs_the_script_under_a_quoted_path(tmp_path: Path) -> None:
    # As Codex runs the entry: through the shell, with the path as `hook_command` quoted it.
    base = tmp_path / "katalog z ' i spacją"
    layout = Layout(
        hooks_file=base / "codex" / "hooks.json",
        script=base / "config" / "codex-hook.sh",
        token=base / "config" / "api_token",
    )
    do_install(layout)
    bin_dir = fake_curl(tmp_path, exit_code=0)
    env = {**os.environ, "PATH": os.pathsep.join([str(bin_dir), os.environ["PATH"]])}
    for event, stdout in (("Stop", b"{}\n"), ("SessionStart", b"")):
        done = subprocess.run(
            ["sh", "-c", hook_command(layout.script, event)],
            input=b"{}",
            capture_output=True,
            env=env,
            timeout=10,
            check=False,
        )
        assert (done.returncode, done.stdout, done.stderr) == (0, stdout, b"")
    assert (tmp_path / "curl-args").read_text(encoding="utf-8").splitlines()[-1] == URL


@pytest.mark.windows_only
async def test_windows_entries_run_in_powershell(
    tmp_path: Path, aiohttp_server: AiohttpServer, real_powershell: list[str]
) -> None:
    """The installed entries run as Codex runs them on Windows (W15, LX1:
    `powershell.exe -NoProfile -Command <command>`), from a folder with Polish letters and both
    apostrophes, without the execution policy of the process that runs the tests."""
    received: list[tuple[bytes, str | None]] = []

    async def hook(request: web.Request) -> web.Response:
        received.append((await request.read(), request.headers.get("Authorization")))
        return web.json_response({})

    app = web.Application()
    app.router.add_post(HOOK_PATH, hook)
    server = await aiohttp_server(app)
    base = tmp_path / "Zażółć O'Brien O’Neil"
    layout = Layout(
        hooks_file=base / "codex" / "hooks.json",
        script=base / "config" / forwarders.script_name("codex-hook"),
        token=base / "config" / "api_token",
    )
    url = f"http://127.0.0.1:{server.port}{HOOK_PATH}"
    install(layout.hooks_file, layout.script, token_file=layout.token, url=url, now=NOW)
    layout.token.write_text("token-123\n", encoding="utf-8")
    document = read_json(layout.hooks_file)
    env = {k: v for k, v in os.environ.items() if k != "PSExecutionPolicyPreference"}
    body = '{"hook_event_name": "Stop", "prompt": "gęślą jaźń"}'.encode()
    for event, stdout in (("Stop", b"{}\n"), ("SessionStart", b"")):
        [group] = document["hooks"][event]
        [entry] = group["hooks"]
        assert set(entry) == {"type", "command", "timeout"}  # `command` only (LX1)
        process = await asyncio.create_subprocess_exec(
            "powershell",
            "-NoProfile",
            "-Command",
            entry["command"],
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        out, err = await asyncio.wait_for(process.communicate(body), 30)
        assert (process.returncode, out, err) == (0, stdout, b"")
    assert received == [(body, "Bearer token-123")] * 2


# --- the hooks file the command uses ---


@dataclass
class FakeConfig:
    codex: CodexConfig | None

    def section(self, spec: Any) -> Any:
        assert spec is CODEX_SECTION
        return self.codex


def command_context(codex: CodexConfig | None) -> CommandContext:
    def load() -> SectionReader:
        return FakeConfig(codex)

    return CommandContext(load_config=load)


def config_file_exists() -> None:
    """The command reads the config only when the file exists; `load_config` here is a fake."""
    paths.config_file().parent.mkdir(parents=True, exist_ok=True)
    paths.config_file().touch()


def run_command(ctx: CommandContext, operation: str) -> int:
    return CODEX_HOOKS_COMMAND.run(argparse.Namespace(operation=operation), ctx)


def test_hooks_file_follows_the_section_codex_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    config_file_exists()
    home = tmp_path / "moj-codex"
    assert run_command(command_context(CodexConfig(codex_home=home)), "install") == 0
    assert (home / "hooks.json").is_file()
    assert not (paths.codex_home() / "hooks.json").exists()
    assert f"Dodano hooki Zerknij w {home / 'hooks.json'}: " in capsys.readouterr().out


def test_hooks_file_without_the_section_is_in_codex_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    assert paths.codex_home() == tmp_path / "codex"
    config_file_exists()
    assert run_command(command_context(None), "install") == 0
    assert (tmp_path / "codex" / "hooks.json").is_file()
    assert paths.codex_hook_script().is_file()


def test_command_with_a_config_error_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))

    def broken() -> SectionReader:
        raise ModuleConfigError("config.yaml: zepsuty")

    config_file_exists()
    for operation in ("install", "uninstall"):
        assert run_command(CommandContext(load_config=broken), operation) == 2
        out, err = capsys.readouterr()
        assert (out, err) == ("", "config.yaml: zepsuty\n")
    assert not (tmp_path / "codex").exists()
    assert not paths.codex_hook_script().exists()


def test_command_spec() -> None:
    assert CODEX_HOOKS_COMMAND.name == "codex-hooks"
    assert CODEX_HOOKS_COMMAND.help == "dodaj lub usuń hooki Codex"
    assert CODEX_HOOKS_COMMAND.parent is None
    parser = argparse.ArgumentParser()
    CODEX_HOOKS_COMMAND.configure(parser)
    assert parser.parse_args(["install"]).operation == "install"
    with pytest.raises(SystemExit):
        parser.parse_args(["update"])


def test_command_without_a_config_file_uses_codex_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))

    def unused() -> SectionReader:
        raise AssertionError("no config file to load")

    assert run_command(CommandContext(load_config=unused), "install") == 0
    assert (tmp_path / "codex" / "hooks.json").is_file()
