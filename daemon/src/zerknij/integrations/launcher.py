"""Launching programs outside the daemon's cgroup through `systemd-run` (spec §9, §10.1, D12).

A launched application must survive a daemon restart, hence: its own session, standard streams
on /dev/null and no killing on shutdown. That is why there is no `asyncio.create_subprocess_exec`
(its transport kills the running process on close) and no thread waiting on `wait()` (it would
hold up the daemon's shutdown until the application ends).
"""

import asyncio
import ctypes
import errno
import os
import re
import secrets
import signal
import subprocess
from collections.abc import Mapping, Sequence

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


class LaunchError(Exception):
    """Failed to launch the program; a human-readable message.

    Built only from constants, the program name and the exit code (it goes into the action
    response).
    """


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


class Launcher:
    def __init__(self, systemd_run: str = "systemd-run") -> None:
        self._systemd_run = systemd_run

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
