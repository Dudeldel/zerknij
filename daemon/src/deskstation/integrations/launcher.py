"""Uruchamianie programów poza cgroupem daemona przez `systemd-run` (spec §9, §10.1, D12).

Uruchomiona aplikacja ma przeżyć restart daemona, więc: własna sesja, standardowe strumienie
na /dev/null i żadnego zabijania przy zatrzymaniu. Dlatego bez `asyncio.create_subprocess_exec`
(transport zabija działający proces przy zamknięciu) i bez wątku czekającego na `wait()`
(wstrzymałby zamknięcie daemona do końca aplikacji).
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

# Spec §10.1: `launch` kończy się zaraz po uruchomieniu procesu. Tyle czekamy na wczesny błąd
# systemd-run (np. brak sesji użytkownika); proces, który działa dalej, to sukces.
LAUNCH_CHECK_S = 0.5
UNIT_NAME_MAX = 32
# Powłoka logowania bez parsowania argv (M7, decyzja 3): `$@` przekazuje argumenty bez zmian, a
# `PATH` jest taki jak w terminalu (usługa systemd nie ma np. `/snap/bin`). Ostatnie "bash" to `$0`.
LOGIN_SHELL_PREFIX: tuple[str, ...] = ("bash", "-lc", 'exec "$@"', "bash")
# Kod powłoki, gdy `exec` nie znajduje programu w `PATH`.
_EXIT_COMMAND_NOT_FOUND = 127
_UNSAFE_NAME_CHARS = re.compile(r"[^A-Za-z0-9_-]")
# Numer wywołania pidfd_open jest wspólny dla wszystkich architektur Linuksa (od 5.3).
_SYS_PIDFD_OPEN = 434


def _syscall_pidfd_open(pid: int) -> int:
    """`pidfd_open` przez libc, gdy Python nie ma `os.pidfd_open`.

    Python z uv (python-build-standalone) bywa zbudowany bez niego, choć jądro je ma (pc30).
    """
    libc = ctypes.CDLL(None, use_errno=True)
    fd = int(libc.syscall(_SYS_PIDFD_OPEN, ctypes.c_int(pid), ctypes.c_uint(0)))
    if fd < 0:
        code = ctypes.get_errno() or errno.EINVAL
        raise OSError(code, os.strerror(code))
    os.set_inheritable(fd, False)  # jak `os.pidfd_open`: bez dziedziczenia przez potomków
    return fd


_pidfd_open = getattr(os, "pidfd_open", _syscall_pidfd_open)


class LaunchError(Exception):
    """Nie udało się uruchomić programu; komunikat czytelny dla człowieka.

    Zbudowany tylko ze stałych, nazwy programu i kodu wyjścia (trafia do odpowiedzi akcji).
    """


def _program_name(argv0: str) -> str:
    """Nazwa pliku z `argv[0]` w postaci bezpiecznej dla nazwy jednostki systemd."""
    return _UNSAFE_NAME_CHARS.sub("_", os.path.basename(argv0))[:UNIT_NAME_MAX]


def _early_exit_message(name: str, code: int) -> str:
    """Opis wczesnego zakończenia; `--scope` robi `exec`, więc kod jest zwykle kodem programu.

    Ujemny kod z `Popen` to numer sygnału. Tylko stałe, nazwa programu i kod lub sygnał.
    """
    if code >= 0:
        return f"Program {name} zakończył się kodem {code} zaraz po uruchomieniu"
    try:
        signal_name = signal.Signals(-code).name
    except ValueError:  # np. sygnały czasu rzeczywistego nie mają nazwy w enum
        signal_name = str(-code)
    return f"Program {name} został przerwany sygnałem {signal_name} zaraz po uruchomieniu"


class _Child:
    """Uruchomiony proces: kod wyjścia i zebranie zombie na pętli zdarzeń, bez wątku.

    `pidfd` staje się czytelny, gdy proces się kończy; wtedy `poll()` robi `waitpid(WNOHANG)`.
    Czytnik trzyma tylko pętla. Jej zamknięcie porzuca ten obiekt, a proces idzie dalej:
    `Popen.__del__` go nie zabija, po wyjściu daemona przejmie go systemd.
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
        if not self.exited.done():  # nikt już nie czeka, gdy `launch` przerwano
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
        """Uruchamia program w osobnym scope i wraca po rozstrzygnięciu, czy wystartował.

        Zakończenie w ciągu `LAUNCH_CHECK_S` kodem innym niż 0 (albo sygnałem) to `LaunchError`;
        zakończenie kodem 0 albo dalsze działanie to sukces.

        `env` jest dopisywane do środowiska daemona (`None`: dziedziczenie bez zmian); `--scope`
        uruchamia program jako proces `systemd-run`, więc środowisko przechodzi do aplikacji.
        `login_shell` uruchamia `argv` przez `bash -lc 'exec "$@"'`: `PATH` jak w terminalu,
        a kod 127 w oknie startu znaczy, że programu nie ma w `PATH` tej powłoki.
        """
        if not argv:
            raise ValueError("argv nie może być pusty")
        name = _program_name(argv[0])
        unit = f"deskstation-app-{name}-{secrets.token_hex(4)}"
        # `--` chroni przed argv zaczynającym się od `-`. Bez powłoki.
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
            # Krótkie blokowanie (vfork + exec); alternatywy odrzuca docstring modułu.
            process = subprocess.Popen(  # noqa: ASYNC220
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=child_env,
                start_new_session=True,  # SIGINT z terminala daemona go nie dotyka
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
