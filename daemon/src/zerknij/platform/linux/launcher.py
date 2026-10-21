"""App launcher on Linux: `systemd-run` scopes, `pgrep`, `/proc` and the login shell `PATH`.

Programs start outside the daemon's cgroup through `systemd-run` (spec §9, §10.1, D12). A launched
application must survive a daemon restart, hence: its own session, standard streams on /dev/null
and no killing on shutdown. That is why `launch` uses no `asyncio.create_subprocess_exec` (its
transport kills the running process on close) and no thread waiting on `wait()` (it would hold up
the daemon's shutdown until the application ends).
"""

import sys

assert sys.platform == "linux"

import asyncio
import contextlib
import ctypes
import errno
import os
import re
import secrets
import signal
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

from zerknij.platform.launcher import LaunchError, ProcessCheckError
from zerknij.platform.linux.processes import group_spawn_kwargs, kill_group

# Spec §10.1: `launch` returns right after the process starts. That is how long we wait for an
# early systemd-run error (e.g. no user session); a process that keeps running is a success.
LAUNCH_CHECK_S = 0.5
UNIT_NAME_MAX = 32
# A login shell without argv parsing (M7, decision 3): `$@` passes the arguments unchanged, and
# `PATH` is the same as in a terminal (a systemd service lacks e.g. `/snap/bin`). The last "bash"
# is `$0`.
LOGIN_SHELL_PREFIX: tuple[str, ...] = ("bash", "-lc", 'exec "$@"', "bash")
# Shell exit code when `exec` does not find the program in `PATH`.
_EXIT_COMMAND_NOT_FOUND = 127
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")
# The pidfd_open syscall number is shared by all Linux architectures (since 5.3).
_SYS_PIDFD_OPEN = 434
# Timeouts and the doctor's program check are read at call time, so tests substitute them.
PGREP_TIMEOUT_S = 5.0
SYSTEMCTL_TIMEOUT_S = 5.0
COMMAND_CHECK_TIMEOUT_S = 5.0
# The same login shell as in `launch` (decision 3); the last "bash" is `$0`.
_COMMAND_CHECK = (LOGIN_SHELL_PREFIX[0], "-lc", 'command -v -- "$1"', "bash")


def _syscall_pidfd_open(pid: int) -> int:
    """`pidfd_open` through libc, when Python lacks `os.pidfd_open`.

    uv's Python (python-build-standalone) is sometimes built without it, though the kernel has it.
    """
    libc = ctypes.CDLL(None, use_errno=True)
    fd = int(libc.syscall(_SYS_PIDFD_OPEN, ctypes.c_int(pid), ctypes.c_uint(0)))
    if fd < 0:
        code = ctypes.get_errno() or errno.EINVAL
        raise OSError(code, os.strerror(code))
    os.set_inheritable(fd, False)  # like `os.pidfd_open`: not inherited by descendants
    return fd


_pidfd_open = getattr(os, "pidfd_open", _syscall_pidfd_open)


def _program_name(argv0: str) -> str:
    """File name from `argv[0]` in a form safe for a systemd unit name."""
    return _UNSAFE_NAME_CHARS.sub("_", os.path.basename(argv0))[:UNIT_NAME_MAX]


def _early_exit_message(name: str, code: int) -> str:
    """Description of an early exit; `--scope` does `exec`, so the code is usually the program's
    code.

    A negative code from `Popen` is a signal number. Only constants, the program name and the code
    or signal.
    """
    if code >= 0:
        return f"Program {name} zakończył się kodem {code} zaraz po uruchomieniu"
    try:
        signal_name = signal.Signals(-code).name
    except ValueError:  # e.g. real-time signals have no name in the enum
        signal_name = str(-code)
    return f"Program {name} został przerwany sygnałem {signal_name} zaraz po uruchomieniu"


class _Child:
    """A launched process: exit code and zombie reaping on the event loop, without a thread.

    The `pidfd` becomes readable when the process ends; then `poll()` does `waitpid(WNOHANG)`.
    Only the loop holds the reader. Closing it drops this object, and the process goes on:
    `Popen.__del__` does not kill it, and after the daemon exits systemd takes it over.
    """

    def __init__(self, process: subprocess.Popen[bytes], loop: asyncio.AbstractEventLoop) -> None:
        self._process = process
        self._loop = loop
        self.exited: asyncio.Future[int] = loop.create_future()
        self._pidfd = _pidfd_open(process.pid)
        try:
            loop.add_reader(self._pidfd, self._reap)
        except Exception:
            os.close(self._pidfd)
            raise

    def _reap(self) -> None:
        code = self._process.poll()
        if code is None:
            return
        self._loop.remove_reader(self._pidfd)
        os.close(self._pidfd)
        if not self.exited.done():  # nobody is waiting anymore when `launch` was interrupted
            self.exited.set_result(code)


def process_names(proc: Path, *, uid: int) -> set[str]:
    """Names (`comm`) of processes of user `uid` from `proc`, without `\\n`.

    A process that vanished in the meantime or is inaccessible is skipped.
    """
    names: set[str] = set()
    with os.scandir(proc) as entries:
        pids = [entry.name for entry in entries if entry.name.isascii() and entry.name.isdigit()]
    for pid in pids:
        directory = proc / pid
        try:
            if directory.stat().st_uid != uid:
                continue
            comm = (directory / "comm").read_bytes()
        except OSError:
            continue
        name = comm.rstrip(b"\n").decode("utf-8", errors="replace")
        if name:
            names.add(name)
    return names


class LinuxLauncher:
    """`AppLauncher` on Linux; the program names and `proc` are test seams (the test guard puts
    fakes of `systemd-run` and `pgrep` on `PATH`, so no test calls the real ones).
    """

    def __init__(
        self,
        *,
        systemd_run: str = "systemd-run",
        pgrep: str = "pgrep",
        proc: Path = Path("/proc"),
        systemctl: str = "systemctl",
    ) -> None:
        self._systemd_run = systemd_run
        self._pgrep = pgrep
        self._proc = proc
        self._systemctl = systemctl

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        """Launches a program in a separate scope and returns once it is known whether it started.

        Exiting within `LAUNCH_CHECK_S` with a code other than 0 (or by a signal) is `LaunchError`;
        exiting with code 0 or continuing to run is a success.

        `env` is added to the daemon's environment (`None`: inherit unchanged); `--scope` runs the
        program as a `systemd-run` process, so the environment passes to the application.
        `login_shell` runs `argv` through `bash -lc 'exec "$@"'`: `PATH` as in a terminal, and
        code 127 within the startup window means the program is not in that shell's `PATH`.
        """
        if not argv:
            raise ValueError("argv nie może być pusty")
        name = _program_name(argv[0])
        unit = f"zerknij-app-{name}-{secrets.token_hex(4)}"
        # `--` protects against an argv starting with `-`. No shell.
        command = [
            self._systemd_run,
            "--user",
            "--scope",
            "--collect",
            f"--unit={unit}",
            "--",
            *(LOGIN_SHELL_PREFIX if login_shell else ()),
            *argv,
        ]
        child_env = None if env is None else {**os.environ, **env}
        try:
            # A brief block (vfork + exec); alternatives are rejected by the module docstring.
            process = subprocess.Popen(  # noqa: ASYNC220
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=child_env,
                start_new_session=True,  # SIGINT from the daemon's terminal does not affect it
            )
        except OSError as exc:
            raise LaunchError(f"Nie udało się wywołać systemd-run dla {name}") from exc
        try:
            child = _Child(process, asyncio.get_running_loop())
        except OSError as exc:
            raise LaunchError(f"Uruchomiono {name}, ale nie można śledzić jego procesu") from exc
        try:
            async with asyncio.timeout(LAUNCH_CHECK_S):
                code = await child.exited
        except TimeoutError:
            return
        if login_shell and code == _EXIT_COMMAND_NOT_FOUND:
            raise LaunchError(f"Nie znaleziono programu {name} w PATH powłoki logowania")
        if code != 0:
            raise LaunchError(_early_exit_message(name, code))

    async def is_running(self, name: str) -> bool:
        """Whether a process with exactly this name is running (the kernel truncates the name to 15
        characters).

        `-u` narrows the result to processes of the daemon's user (the spec gives plain `pgrep -x`).
        The streams go to /dev/null (`pgrep` stderr does not reach messages), and a process
        exceeding the limit or interrupted by cancellation is killed and reaped.
        """
        try:
            process = await asyncio.create_subprocess_exec(
                self._pgrep,
                "-x",
                "-u",
                str(os.getuid()),
                "--",
                name,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as exc:
            raise ProcessCheckError("pgrep: brak programu") from exc
        try:
            try:
                async with asyncio.timeout(PGREP_TIMEOUT_S):
                    code = await process.wait()
            except TimeoutError as exc:
                raise ProcessCheckError(f"pgrep: brak odpowiedzi w {PGREP_TIMEOUT_S:g} s") from exc
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()
        if code == 0:
            return True
        if code == 1:
            return False
        raise ProcessCheckError(f"pgrep: kod wyjścia {code}")

    def process_names(self) -> set[str]:
        """Names of the daemon user's processes from `proc` (for `doctor`)."""
        return process_names(self._proc, uid=os.getuid())

    def browser_command(self) -> list[str] | None:
        """Chrome by its name; `PATH` is resolved when it starts."""
        return ["google-chrome"]

    async def service_path(self) -> str | None:
        """Service `PATH` from `systemctl --user show-environment`; `None` when it cannot be read.

        The service (and `launch`) starts with the `PATH` of the `systemd --user` manager, not of
        the terminal `doctor` was run from: programs added to `PATH` e.g. by nvm in `.bashrc` are
        not seen by the service.
        """
        try:
            process = await asyncio.create_subprocess_exec(
                self._systemctl,
                "--user",
                "show-environment",
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None
        try:
            async with asyncio.timeout(SYSTEMCTL_TIMEOUT_S):
                stdout, _ = await process.communicate()
        except TimeoutError:
            return None
        finally:
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
        if process.returncode != 0:
            return None
        for line in stdout.decode(errors="replace").splitlines():
            if line.startswith("PATH="):
                return line.removeprefix("PATH=")
        return None

    async def program_problem(self, program: str, path: str) -> str | None:
        """Problem when a login shell with `PATH` equal to `path` does not find `program`.

        This is how `launch` will start the program from the service (decision 3).
        """
        try:
            process = await asyncio.create_subprocess_exec(
                *_COMMAND_CHECK,
                program,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "PATH": path},
                # Own group: on the limit, everything started by the profile files dies too.
                **group_spawn_kwargs(),
            )
        except OSError:
            return f"{_COMMAND_CHECK[0]}: brak programu"
        try:
            async with asyncio.timeout(COMMAND_CHECK_TIMEOUT_S):
                code = await process.wait()
        except TimeoutError:
            return f"{program}: powłoka logowania nie odpowiada w {COMMAND_CHECK_TIMEOUT_S:g} s"
        finally:
            if process.returncode is None:
                kill_group(process)
                await process.wait()
        if code != 0:
            return f"{program}: nie ma w PATH powłoki logowania"
        return None
