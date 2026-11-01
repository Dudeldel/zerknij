"""`LinuxLauncher.launch`: a fake systemd-run in tmp_path (neither the real systemd-run nor a
browser starts).
"""

import asyncio
import contextlib
import errno
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from tests.helpers.wait import wait_until
from zerknij.platform.launcher import AppLauncher, LaunchError
from zerknij.platform.linux import launcher, linux_platform
from zerknij.platform.linux.launcher import LinuxLauncher

pytestmark = pytest.mark.linux_only

# Error-detection window in tests that wait for the fake to finish: the result then does not
# depend on whether the fake (interpreter startup) finishes within the default 0.5 s.
LONG_WINDOW_S = 5.0
SLEEP_30 = b"sleep\x0030\x00"

# Like the real `systemd-run --scope`: records its argv and PID, then `exec`s the program after
# `--`, so the fake's PID is the application's PID and its environment reaches the application.
# The "sucha" mode starts nothing (we do not touch real programs, e.g. /usr/bin/google-chrome).
FAKE_SCRIPT = """#!{python}
import json, os, sys
argv = sys.argv[1:]
with open({record!r}, "a") as record:
    record.write(
        json.dumps(
            {{
                "argv": argv,
                "pid": os.getpid(),
                "path": os.environ.get("PATH"),
                "ds_test": os.environ.get("DS_TEST"),
            }}
        )
        + "\\n"
    )
if {execute!r}:
    command = argv[argv.index("--") + 1:]
    os.execvp(command[0], command)
"""


class FakeSystemdRun:
    def __init__(self, directory: Path, *, execute: bool, monkeypatch: pytest.MonkeyPatch) -> None:
        directory.mkdir()
        self.record = directory / "record.jsonl"
        self.path = directory / "systemd-run"
        self.path.write_text(
            FAKE_SCRIPT.format(python=sys.executable, record=str(self.record), execute=execute)
        )
        self.path.chmod(0o755)
        self.processes: list[subprocess.Popen[bytes]] = []
        self.adopted: list[int] = []
        # LinuxLauncher calls `subprocess.Popen` from its own module. The overlay records every
        # process right after creation, so cleanup does not wait for the fake to write (its speed
        # varies).
        monkeypatch.setattr(
            launcher, "subprocess", SimpleNamespace(Popen=self._popen, DEVNULL=subprocess.DEVNULL)
        )

    def _popen(self, *args: Any, **kwargs: Any) -> "subprocess.Popen[bytes]":
        process = subprocess.Popen(*args, **kwargs)
        self.processes.append(process)
        return process

    def pids(self) -> list[int]:
        """PIDs of processes started by the launcher (the same PID before and after `exec`)."""
        return [process.pid for process in self.processes]

    def calls(self) -> list[dict[str, Any]]:
        """Calls recorded by the fake; complete once `launch` has waited for it to finish."""
        if not self.record.exists():
            return []
        return [json.loads(line) for line in self.record.read_text(encoding="utf-8").splitlines()]

    def recorded_pids(self) -> list[int]:
        return [call["pid"] for call in self.calls()]

    def unit(self, index: int = 0) -> str:
        return next(arg for arg in self.calls()[index]["argv"] if arg.startswith("--unit="))

    def adopt(self, pid: int) -> None:
        """A process started outside this interpreter (no `Popen` for it): killed after the test."""
        self.adopted.append(pid)

    async def kill_all(self) -> None:
        """Post-test cleanup: kills and reaps every process started by the launcher."""
        for process in self.processes:
            process.kill()
        for process in self.processes:
            process.wait(timeout=5)
        for pid in self.adopted:
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        with contextlib.suppress(AssertionError):  # an orphan is reaped by init, not by us
            await wait_until(lambda: all(proc_state(pid) is None for pid in self.adopted), 3)
        await asyncio.sleep(0.05)  # the loop gets to close the pidfds of reaped processes


def proc_state(pid: int) -> str | None:
    """Process state from /proc/<pid>/stat (`Z` is a zombie); None when there is no process."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return None
    return stat.rsplit(")", 1)[1].split()[0]


def cmdline(pid: int) -> bytes | None:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes()
    except (FileNotFoundError, ProcessLookupError):
        return None


@pytest.fixture
def long_window(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launcher, "LAUNCH_CHECK_S", LONG_WINDOW_S)


@pytest.fixture
async def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeSystemdRun]:
    """A fake that executes the program (`exec`); all its processes die after the test."""
    fake = FakeSystemdRun(tmp_path / "exec", execute=True, monkeypatch=monkeypatch)
    try:
        yield fake
    finally:
        await fake.kill_all()


@pytest.fixture
async def dry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, long_window: None
) -> AsyncIterator[FakeSystemdRun]:
    """A fake that only records the call, without running the program; `launch` waits for it."""
    dry = FakeSystemdRun(tmp_path / "dry", execute=False, monkeypatch=monkeypatch)
    try:
        yield dry
    finally:
        await dry.kill_all()


def test_linux_platform_has_a_linux_launcher() -> None:
    app_launcher: AppLauncher | None = linux_platform().launcher
    assert isinstance(app_launcher, LinuxLauncher)


def test_browser_command_is_google_chrome() -> None:
    assert LinuxLauncher().browser_command() == ["google-chrome"]


async def test_systemd_run_argv_is_exact(dry: FakeSystemdRun) -> None:
    argv = ["/usr/bin/google-chrome", "--incognito", "https://example.com/"]
    await LinuxLauncher(systemd_run=str(dry.path)).launch(argv)
    (call,) = dry.calls()
    unit = dry.unit()
    assert re.fullmatch(r"--unit=zerknij-app-google-chrome-[0-9a-f]{8}", unit)
    assert call["argv"] == ["--user", "--scope", "--collect", unit, "--", *argv]


@pytest.mark.parametrize(
    ("program", "name"),
    [
        ("google-chrome", "google-chrome"),
        ("/opt/Mój program (v2)!.sh", "M_j_program__v2___sh"),
        ("/usr/bin/" + "a" * 40, "a" * 32),
        ("/usr/bin/" + "ab_" * 20, ("ab_" * 20)[:32]),
    ],
)
async def test_unit_name_is_sanitized_and_truncated(
    dry: FakeSystemdRun, program: str, name: str
) -> None:
    await LinuxLauncher(systemd_run=str(dry.path)).launch([program])
    assert re.fullmatch(rf"--unit=zerknij-app-{name}-[0-9a-f]{{8}}", dry.unit())


async def test_each_launch_has_a_different_random_suffix(dry: FakeSystemdRun) -> None:
    launcher_ = LinuxLauncher(systemd_run=str(dry.path))
    await launcher_.launch(["/usr/bin/google-chrome"])
    await launcher_.launch(["/usr/bin/google-chrome"])
    assert dry.unit(0) != dry.unit(1)


async def test_empty_argv_is_value_error(dry: FakeSystemdRun) -> None:
    with pytest.raises(ValueError, match="argv"):
        await LinuxLauncher(systemd_run=str(dry.path)).launch([])
    assert dry.pids() == []


async def test_running_process_survives_in_its_own_session(fake: FakeSystemdRun) -> None:
    started = time.monotonic()
    await LinuxLauncher(systemd_run=str(fake.path)).launch(["sleep", "30"])
    elapsed = time.monotonic() - started
    assert elapsed < 1.5
    (pid,) = fake.pids()
    await wait_until(lambda: cmdline(pid) == SLEEP_30, timeout=5)  # the fake got to do exec
    assert proc_state(pid) not in (None, "Z")
    assert os.getsid(pid) == pid
    for descriptor in (0, 1, 2):
        assert os.readlink(f"/proc/{pid}/fd/{descriptor}") == "/dev/null"


async def test_exit_zero_returns_as_soon_as_the_process_exits(
    fake: FakeSystemdRun, long_window: None
) -> None:
    started = time.monotonic()
    await LinuxLauncher(systemd_run=str(fake.path)).launch(["true"])
    assert time.monotonic() - started < LONG_WINDOW_S / 2


async def test_non_zero_exit_is_launch_error_with_program_and_code(
    fake: FakeSystemdRun, long_window: None
) -> None:
    with pytest.raises(LaunchError) as info:
        await LinuxLauncher(systemd_run=str(fake.path)).launch(
            ["/bin/sh", "-c", "echo SEKRET; exit 3"]
        )
    assert str(info.value) == "Program sh zakończył się kodem 3 zaraz po uruchomieniu"


@pytest.mark.parametrize(
    ("number", "name"),
    [
        (signal.SIGKILL, "SIGKILL"),
        (signal.SIGTERM, "SIGTERM"),
        (35, "35"),
    ],  # 35: a real-time signal with no name in the enum
)
async def test_exit_by_signal_names_the_signal(
    fake: FakeSystemdRun, long_window: None, number: int, name: str
) -> None:
    with pytest.raises(LaunchError) as info:
        await LinuxLauncher(systemd_run=str(fake.path)).launch(
            ["sh", "-c", f"kill -{int(number)} $$"]
        )
    assert str(info.value) == f"Program sh został przerwany sygnałem {name} zaraz po uruchomieniu"


async def test_missing_systemd_run_is_launch_error(tmp_path: Path) -> None:
    missing = str(tmp_path / "brak" / "systemd-run")
    with pytest.raises(LaunchError, match="systemd-run") as info:
        await LinuxLauncher(systemd_run=missing).launch(["google-chrome"])
    assert str(tmp_path) not in str(info.value)


async def test_not_executable_systemd_run_is_launch_error(tmp_path: Path) -> None:
    script = tmp_path / "systemd-run"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o644)
    with pytest.raises(LaunchError, match="systemd-run"):
        await LinuxLauncher(systemd_run=str(script)).launch(["google-chrome"])


async def test_process_exiting_after_the_window_is_reaped(fake: FakeSystemdRun) -> None:
    descriptors = len(os.listdir("/proc/self/fd"))
    await LinuxLauncher(systemd_run=str(fake.path)).launch(["sleep", "1"])
    (pid,) = fake.pids()
    assert proc_state(pid) not in (None, "Z")  # still running after the 0.5 s window
    await wait_until(lambda: proc_state(pid) is None, timeout=4)
    assert len(os.listdir("/proc/self/fd")) == descriptors  # pidfd closed


async def test_cancelled_launch_leaves_the_process_running_and_reaped(
    fake: FakeSystemdRun,
) -> None:
    task = asyncio.create_task(LinuxLauncher(systemd_run=str(fake.path)).launch(["sleep", "30"]))
    await wait_until(lambda: bool(fake.pids()), timeout=3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    (pid,) = fake.pids()
    await asyncio.sleep(0.1)
    assert proc_state(pid) not in (None, "Z")
    os.kill(pid, signal.SIGKILL)
    await wait_until(lambda: proc_state(pid) is None, timeout=3)


@pytest.mark.parametrize("failing", ["pidfd_open", "add_reader"])
async def test_unwatchable_process_is_launch_error_without_leaking_pidfd(
    dry: FakeSystemdRun, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    def fail(*args: Any) -> None:
        raise OSError(failing)

    if failing == "pidfd_open":
        monkeypatch.setattr(launcher, "_pidfd_open", fail)
    else:
        monkeypatch.setattr(asyncio.get_running_loop(), "add_reader", fail)
    descriptors = len(os.listdir("/proc/self/fd"))
    with pytest.raises(LaunchError, match="śledzić"):
        await LinuxLauncher(systemd_run=str(dry.path)).launch(["google-chrome"])
    assert len(os.listdir("/proc/self/fd")) == descriptors
    assert len(dry.processes) == 1  # the process started; the fixture cleanup will kill and reap it


def test_syscall_pidfd_becomes_readable_when_the_process_exits() -> None:
    # Fallback path for Python without `os.pidfd_open`; tested directly on every machine.
    process = subprocess.Popen(["sleep", "0.1"])
    fd = launcher._syscall_pidfd_open(process.pid)
    try:
        assert not os.get_inheritable(fd)
        assert select.select([fd], [], [], 0)[0] == []
        assert select.select([fd], [], [], 5)[0] == [fd]
        assert process.wait(timeout=1) == 0
    finally:
        os.close(fd)


def test_syscall_pidfd_open_error_is_oserror() -> None:
    with pytest.raises(OSError) as info:
        launcher._syscall_pidfd_open(-1)
    assert info.value.errno == errno.EINVAL


# Separate interpreter: `Popen` is wrapped here only to print the PID right after startup.
SURVIVAL_SCRIPT = """
import asyncio, subprocess, sys, types
from zerknij.platform.linux import launcher

class Popen(subprocess.Popen):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        print(self.pid, flush=True)

launcher.subprocess = types.SimpleNamespace(Popen=Popen, DEVNULL=subprocess.DEVNULL)
asyncio.run(launcher.LinuxLauncher(systemd_run=sys.argv[1]).launch(["sleep", "30"]))
"""


async def test_process_survives_closing_the_event_loop(fake: FakeSystemdRun) -> None:
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-c", SURVIVAL_SCRIPT, str(fake.path)],
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    pids = result.stdout.split()
    for pid_text in pids:
        fake.adopt(int(pid_text))  # before the assertions so cleanup also works after a failure
    assert result.returncode == 0, result.stderr
    (pid,) = map(int, pids)
    await wait_until(lambda: cmdline(pid) == SLEEP_30, timeout=5)  # the fake got to do exec
    await wait_until(lambda: pid in fake.recorded_pids(), timeout=3)
    await asyncio.sleep(0.3)  # enough time for a possible kill on close to arrive
    assert proc_state(pid) not in (None, "Z")
    assert cmdline(pid) == SLEEP_30


# Login shell (task 5, decision 3). On Ubuntu `/etc/profile` overwrites PATH, so the directory
# of the test program is appended by `~/.bash_profile` in the temporary HOME (conftest guard).
PROG_SCRIPT = """#!{python}
import json, os, sys
with open({out!r}, "w") as out:
    json.dump({{"argv": sys.argv[1:], "ds_test": os.environ.get("DS_TEST")}}, out)
"""


@pytest.fixture
def prog(tmp_path: Path) -> Path:
    """Program `prog` visible only in the login shell's PATH; returns the file with its record."""
    bin_dir = tmp_path / "login-bin"
    bin_dir.mkdir()
    out = tmp_path / "prog-out.json"
    script = bin_dir / "prog"
    script.write_text(PROG_SCRIPT.format(python=sys.executable, out=str(out)), encoding="utf-8")
    script.chmod(0o755)
    home = Path(os.environ["HOME"])
    (home / ".bash_profile").write_text(f'export PATH="$PATH:{bin_dir}"\n', encoding="utf-8")
    return out


def prog_output(out: Path) -> dict[str, Any] | None:
    """Record of program `prog`; `None` until it exists or is fully written."""
    try:
        return json.loads(out.read_text(encoding="utf-8"))  # type: ignore[no-any-return]
    except (FileNotFoundError, ValueError):
        return None


async def test_login_shell_argv_is_exact_and_not_parsed(
    fake: FakeSystemdRun, prog: Path, long_window: None, tmp_path: Path
) -> None:
    pwn = tmp_path / "pwn"
    tricky = ["$HOME", "a\"b'c", f"$(touch {pwn})", f"`touch {pwn}`", "a b"]
    await LinuxLauncher(systemd_run=str(fake.path)).launch(
        ["prog", "--audio-api=pulseaudio", *tricky], login_shell=True
    )
    (call,) = fake.calls()
    assert call["argv"][call["argv"].index("--") :] == [
        "--",
        "bash",
        "-lc",
        'exec "$@"',
        "bash",
        "prog",
        "--audio-api=pulseaudio",
        *tricky,
    ]
    assert re.fullmatch(r"--unit=zerknij-app-prog-[0-9a-f]{8}", fake.unit())
    assert call["argv"][:3] == ["--user", "--scope", "--collect"]
    await wait_until(lambda: prog_output(prog) is not None, timeout=5)
    assert (prog_output(prog) or {})["argv"] == ["--audio-api=pulseaudio", *tricky]
    assert not pwn.exists()  # the shell does not parse the arguments


async def test_login_shell_env_reaches_the_program_and_keeps_the_parent_path(
    fake: FakeSystemdRun, prog: Path, long_window: None
) -> None:
    await LinuxLauncher(systemd_run=str(fake.path)).launch(
        ["prog"], env={"DS_TEST": "1"}, login_shell=True
    )
    (call,) = fake.calls()
    assert call["ds_test"] == "1"
    assert call["path"] == os.environ["PATH"]
    await wait_until(lambda: prog_output(prog) is not None, timeout=5)
    assert (prog_output(prog) or {})["ds_test"] == "1"


async def test_env_without_login_shell_is_merged_with_the_parent_environment(
    dry: FakeSystemdRun,
) -> None:
    await LinuxLauncher(systemd_run=str(dry.path)).launch(["/usr/bin/true"], env={"DS_TEST": "2"})
    (call,) = dry.calls()
    assert call["ds_test"] == "2"
    assert call["path"] == os.environ["PATH"]


async def test_without_env_the_environment_is_inherited_unchanged(
    dry: FakeSystemdRun, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DS_TEST", "dziedziczone")
    await LinuxLauncher(systemd_run=str(dry.path)).launch(["/usr/bin/true"])
    (call,) = dry.calls()
    assert call["ds_test"] == "dziedziczone"


async def test_login_shell_missing_program_is_a_launch_error(
    fake: FakeSystemdRun, prog: Path, long_window: None
) -> None:
    with pytest.raises(LaunchError) as caught:
        await LinuxLauncher(systemd_run=str(fake.path)).launch(
            ["brakprogramu-ds"], login_shell=True
        )
    assert str(caught.value) == "Nie znaleziono programu brakprogramu-ds w PATH powłoki logowania"


async def test_exit_127_without_login_shell_keeps_the_generic_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, long_window: None
) -> None:
    fake_run = tmp_path / "systemd-run-127"
    fake_run.write_text("#!/bin/sh\nexit 127\n", encoding="utf-8")
    fake_run.chmod(0o755)
    with pytest.raises(LaunchError) as caught:
        await LinuxLauncher(systemd_run=str(fake_run)).launch(["prog"])
    assert str(caught.value) == "Program prog zakończył się kodem 127 zaraz po uruchomieniu"


async def test_without_login_shell_argv_is_unchanged(dry: FakeSystemdRun) -> None:
    argv = ["/usr/bin/google-chrome", "https://example.com/"]
    await LinuxLauncher(systemd_run=str(dry.path)).launch(argv, login_shell=False)
    (call,) = dry.calls()
    assert call["argv"] == ["--user", "--scope", "--collect", dry.unit(), "--", *argv]


def test_login_shell_prefix_constant() -> None:
    assert launcher.LOGIN_SHELL_PREFIX == ("bash", "-lc", 'exec "$@"', "bash")
