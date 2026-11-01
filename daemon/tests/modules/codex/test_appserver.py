"""The short-lived `codex app-server` exchange over stdio, against the fake from the recordings."""

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.fake_codex import MARKER, VERSION, fake_codex_command
from tests.helpers.processes import script_argv
from tests.helpers.wait import wait_until
from zerknij import __version__
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.codex import appserver
from zerknij.modules.codex.appserver import (
    BAD_RESPONSE,
    EXITED,
    NOT_FOUND,
    NOT_LOGGED_IN,
    TOO_LONG,
    AppServerClient,
    app_server_error,
    codex_version,
)

PACKAGE = Path(appserver.__file__).resolve().parent


def client(scenario: str = "success", *options: str, **kwargs: Any) -> AppServerClient:
    kwargs.setdefault("codex_home", None)
    return AppServerClient(fake_codex_command(scenario, *options), **kwargs)


async def failure_of(app_server: AppServerClient) -> SourceFailure:
    with pytest.raises(SourceFailure) as info:
        await app_server.rate_limits()
    return info.value


async def failure(scenario: str, *options: str, timeout_s: float = 5.0) -> SourceFailure:
    return await failure_of(client(scenario, *options, timeout_s=timeout_s))


def records(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def exists(pid: int) -> bool:
    """Any process with this PID, a zombie too (a reaped child is gone)."""
    return Path(f"/proc/{pid}").exists()


def alive(pid: int) -> bool:
    """A process that exists and is not a zombie (a killed child waits for its reaper)."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


async def test_success_returns_rate_limits() -> None:
    result = await client().rate_limits()
    limits = result["rateLimits"]
    assert limits["primary"] == {
        "usedPercent": 12,
        "windowDurationMins": 300,
        "resetsAt": 1792418832,
    }
    assert limits["secondary"]["windowDurationMins"] == 10080


async def test_requests_are_initialize_initialized_then_read(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    await client("success", "--record", str(record)).rate_limits()
    first, *received = records(record)
    assert first["argv"] == ["app-server"]
    messages = [entry["msg"] for entry in received]
    assert [message.get("method") for message in messages] == [
        "initialize",
        "initialized",
        "account/rateLimits/read",
    ]
    initialize, initialized, read = messages
    assert initialize["params"] == {"clientInfo": {"name": "zerknij", "version": __version__}}
    assert "id" not in initialized
    assert isinstance(initialize["id"], int) and isinstance(read["id"], int)
    assert initialize["id"] != read["id"]


async def test_notifications_before_the_response_are_skipped() -> None:
    # The recording sends `remoteControl/status/changed` before the read response.
    result = await client("weekly_only").rate_limits()
    assert result["rateLimits"]["primary"]["windowDurationMins"] == 10080
    assert result["rateLimits"]["secondary"] is None


async def test_hooks_list_returns_the_result(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    result = await client("hooks_trusted", "--record", str(record)).hooks_list(tmp_path)
    hooks = result["data"][0]["hooks"]
    assert {hook["trustStatus"] for hook in hooks} == {"trusted"}
    read = records(record)[-1]["msg"]
    assert read["method"] == "hooks/list"
    assert read["params"] == {"cwds": [str(tmp_path)]}


async def test_not_logged_in_is_auth() -> None:
    error = await failure("not_logged_in")
    assert (error.kind, error.message) == (ErrorKind.AUTH, NOT_LOGGED_IN)
    assert NOT_LOGGED_IN == "Codex: brak logowania"


async def test_other_error_gives_only_the_code() -> None:
    # The fake's message contains the logged-out phrase, but the code is not -32600.
    error = await failure("other_error")
    assert (error.kind, error.message) == (ErrorKind.UNAVAILABLE, app_server_error(-32603))
    assert error.message == "Codex: błąd app-server (-32603)"


async def test_invalid_request_without_the_phrase_is_not_logged_out() -> None:
    error = await failure("invalid_request")
    assert (error.kind, error.message) == (ErrorKind.UNAVAILABLE, app_server_error(-32600))


def pids_written(pid_file: Path) -> bool:
    """The fake has written its PID and its sleeping child's (the first thing it does)."""
    return pid_file.exists() and len(pid_file.read_text(encoding="utf-8").split()) == 2


def read_pids(pid_file: Path) -> list[int]:
    return [int(line) for line in pid_file.read_text(encoding="utf-8").split()]


async def test_hang_times_out_and_kills_the_group(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    # Long enough for the fake to start and write its PIDs before the limit.
    error = await failure("hang", "--pid-file", str(pid_file), timeout_s=1.0)
    assert (error.kind, error.message) == (ErrorKind.UNAVAILABLE, "Codex: TimeoutError")
    await wait_until(lambda: pids_written(pid_file), timeout=3)
    leader, child = read_pids(pid_file)
    assert not exists(leader)  # reaped by the client
    await wait_until(lambda: not alive(child), timeout=3)


async def test_cancellation_kills_the_group(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    task = asyncio.create_task(client("hang", "--pid-file", str(pid_file)).rate_limits())
    await wait_until(lambda: pids_written(pid_file), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    leader, child = read_pids(pid_file)
    assert not exists(leader)
    await wait_until(lambda: not alive(child), timeout=3)


@pytest.mark.parametrize("scenario", ["success", "not_logged_in", "garbage"])
async def test_the_group_is_killed_after_every_answer(scenario: str, tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    try:
        await client(scenario, "--pid-file", str(pid_file)).rate_limits()
    except SourceFailure:
        assert scenario != "success"
    leader, child = read_pids(pid_file)
    # The leader is reaped before the call returns; the sleeping child would live 60 s more
    # unless the whole group was killed.
    assert not exists(leader)
    await wait_until(lambda: not alive(child), timeout=3)


async def test_exit_early() -> None:
    error = await failure("exit_early")
    assert (error.kind, error.message) == (ErrorKind.INTERNAL, EXITED)
    assert EXITED == "Codex: app-server zakończył się"


async def test_garbage_and_long_line() -> None:
    garbage = await failure("garbage")
    assert (garbage.kind, garbage.message) == (ErrorKind.INTERNAL, BAD_RESPONSE)
    long_line = await failure("long_line")
    assert (long_line.kind, long_line.message) == (ErrorKind.INTERNAL, TOO_LONG)
    assert TOO_LONG == "Codex: za długa odpowiedź"
    assert BAD_RESPONSE == "Codex: nieoczekiwany kształt odpowiedzi"


async def test_program_not_found(tmp_path: Path) -> None:
    missing = AppServerClient([str(tmp_path / "brak-codex")], codex_home=None)
    with pytest.raises(SourceFailure) as info:
        await missing.rate_limits()
    assert (info.value.kind, info.value.message) == (ErrorKind.CONFIG, NOT_FOUND)
    assert NOT_FOUND == "Codex: nie znaleziono programu"


@pytest.mark.linux_only  # the exec bit; Windows: test_not_a_program
async def test_program_not_executable(tmp_path: Path) -> None:
    program = tmp_path / "codex"
    program.write_text("#!/bin/sh\n", encoding="utf-8")
    program.chmod(0o644)
    with pytest.raises(SourceFailure) as info:
        await AppServerClient([str(program)], codex_home=None).rate_limits()
    assert (info.value.kind, info.value.message) == (ErrorKind.CONFIG, "Codex: PermissionError")


@pytest.mark.windows_only
async def test_not_a_program(tmp_path: Path) -> None:
    """A file Windows cannot start (`CreateProcess`: not a valid application) is a config error."""
    program = tmp_path / "nie-program"  # not `codex`: the guard would run instead
    program.write_text("nie program", encoding="utf-8")
    with pytest.raises(SourceFailure) as info:
        await AppServerClient([str(program)], codex_home=None).rate_limits()
    assert (info.value.kind, info.value.message) == (ErrorKind.CONFIG, "Codex: OSError")


async def test_codex_home_is_passed_to_the_child(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    await client("success", "--record", str(record), codex_home=home).rate_limits()
    assert records(record)[0]["codex_home"] == str(home)


async def test_without_codex_home_the_child_inherits_the_environment(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    await client("success", "--record", str(record)).rate_limits()
    assert records(record)[0]["codex_home"] == os.environ["CODEX_HOME"]


def install_fake_as_codex(directory: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The fake as `codex` in a directory put ahead of the guard on `PATH`."""
    directory.mkdir()
    script = directory / "codex"
    command = " ".join(fake_codex_command())
    script.write_text(f'#!/bin/sh\nexec {command} "$@"\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", os.pathsep.join([str(directory), os.environ["PATH"]]))


# Windows finds only `codex.exe` for a bare `codex` (CreateProcess adds `.exe`), and no test can
# make one; W15's LX3 ran the default against the real `codex.exe` on `PATH`.
@pytest.mark.linux_only
async def test_default_command_runs_codex_from_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_as_codex(tmp_path / "bin", monkeypatch)
    result = await AppServerClient(["codex"], codex_home=None).rate_limits()
    assert result["rateLimits"]["primary"]["windowDurationMins"] == 300
    assert await codex_version(["codex"], timeout_s=5) == VERSION


async def test_guarded_codex_on_path_is_not_the_real_one() -> None:
    error = await failure_of(AppServerClient(["codex"], codex_home=None))
    assert error.message == EXITED


@pytest.mark.parametrize(
    "scenario",
    [
        "success",
        "not_logged_in",
        "other_error",
        "invalid_request",
        "garbage",
        "long_line",
        "exit_early",
    ],
)
async def test_secret_marker_never_in_messages_or_logs(scenario: str) -> None:
    with structlog.testing.capture_logs() as logs:
        try:
            result = await client(scenario).rate_limits()
        except SourceFailure as exc:
            assert MARKER not in exc.message
            assert MARKER not in repr(exc)
            assert exc.__cause__ is None or MARKER not in repr(exc.__cause__)
        else:
            # The marker sits only in ignored fields of the result.
            assert MARKER not in json.dumps(result["rateLimits"])
    assert MARKER not in repr(logs)
    assert "authentication" not in repr(logs)


async def test_version_is_the_first_line() -> None:
    assert await codex_version(fake_codex_command(), timeout_s=5) == VERSION


async def test_version_is_printable_ascii_and_short(tmp_path: Path) -> None:
    program = tmp_path / "codex"
    program.write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        "sys.stdout.buffer.write("
        "b'codex\\x1b[31m-cli \\xc3\\xb3 ' + b'x' * 100 + b'\\nsecond line\\n')\n",
        encoding="utf-8",
    )
    version = await codex_version(script_argv(program), timeout_s=5)
    assert version.startswith("codex[31m-cli")
    assert all(0x20 <= ord(char) < 0x7F for char in version)
    assert len(version) == 64


async def test_version_failures(tmp_path: Path) -> None:
    with pytest.raises(SourceFailure) as missing:
        await codex_version([str(tmp_path / "brak")], timeout_s=5)
    assert missing.value.message == NOT_FOUND
    with pytest.raises(SourceFailure) as failed:
        await codex_version([sys.executable, "-c", "import sys; sys.exit(3)"], timeout_s=5)
    assert failed.value.message == EXITED
    with pytest.raises(SourceFailure) as hung:
        await codex_version([sys.executable, "-c", "import time; time.sleep(30)"], timeout_s=0.2)
    assert hung.value.message == "Codex: TimeoutError"


def test_module_never_names_auth_json() -> None:
    for path in PACKAGE.rglob("*.py"):
        assert "auth.json" not in path.read_text(encoding="utf-8"), path
