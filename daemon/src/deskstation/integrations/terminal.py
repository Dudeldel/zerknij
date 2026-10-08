"""Karty `gnome-terminal` oznaczone zmienną `DESKSTATION_TAB` (spec §10.1, decyzja 1).

Każda karta kroku `terminal` dostaje w środowisku powłoki znacznik `<makro>/<krok>/<karta>`.
Znacznik przeżywa `exec bash` i dziedziczą go programy z karty, więc przy powtórzeniu makra
daemon szuka go w `/proc/<pid>/environ` powłok kart (dzieci `gnome-terminal-server`)
i otwiera tylko brakujące karty.

Zawartość `environ` to cudze zmienne środowiskowe (także sekrety): poza znalezionymi
znacznikami nic z niej nie wychodzi z `running_markers`, ani do wyniku, ani do logu.
"""

import os
import shlex
from collections.abc import Sequence
from pathlib import Path

from deskstation.config import TerminalTab
from deskstation.integrations import procs

GNOME_TERMINAL = "gnome-terminal"
MARKER_ENV = "DESKSTATION_TAB"
# `comm` procesu `gnome-terminal-server`: jądro obcina nazwę do 15 znaków.
TERMINAL_SERVER_COMM = b"gnome-terminal-"

_MARKER_ENTRY = f"{MARKER_ENV}=".encode()
_READ_CHUNK = 64 * 1024


def tab_marker(macro_id: str, step_index: int, tab_index: int) -> str:
    return f"{macro_id}/{step_index}/{tab_index}"


def tab_argv(tab: TerminalTab, marker: str) -> list[str]:
    """Polecenie karty: znacznik w środowisku, potem powłoka.

    `bash -ic` czyta `.bashrc` (nvm), a `exec bash` zostawia powłokę po zamknięciu programu.
    Nowa linia zamiast `; ` (decyzja 7): `exec bash` działa też po poleceniu zakończonym `&`
    albo `;` i po komentarzu `#`. Config nie dopuszcza nowej linii w samym `command`.
    """
    prefix = ["env", f"{MARKER_ENV}={marker}", "bash"]
    if tab.command is None:
        return prefix
    return [*prefix, "-ic", f"{tab.command}\nexec bash"]


def terminal_argv(tabs: Sequence[tuple[TerminalTab, str]]) -> list[str]:
    """Jedno nowe okno z kartami w podanej kolejności (postać potwierdzona w K2, GT 3.44).

    `--command` działa per karta; GNOME Terminal rozkłada napis przez `g_shell_parse_argv`,
    a ten rozumie cytowanie `shlex.join` (pojedyncze cudzysłowy i `'"'"'`).
    """
    if not tabs:
        raise ValueError("terminal_argv: brak kart")
    argv = [GNOME_TERMINAL]
    for position, (tab, marker) in enumerate(tabs):
        argv += [
            "--window" if position == 0 else "--tab",
            f"--working-directory={tab.cwd}",
            f"--command={shlex.join(tab_argv(tab, marker))}",
        ]
    return argv


def _read_all(fd: int) -> bytes:
    chunks: list[bytes] = []
    while chunk := os.read(fd, _READ_CHUNK):
        chunks.append(chunk)
    return b"".join(chunks)


def _read_at(dir_fd: int, name: str) -> bytes:
    fd = os.open(name, os.O_RDONLY | os.O_CLOEXEC, dir_fd=dir_fd)
    try:
        return _read_all(fd)
    finally:
        os.close(fd)


def _parent_pid(stat: bytes) -> str | None:
    """Pole `ppid` z `/proc/<pid>/stat`: `pid (comm) stan ppid …`.

    `comm` może zawierać spacje i `)`, więc pola liczone są od ostatniego `)`.
    """
    fields = stat[stat.rfind(b")") + 1 :].split()
    if len(fields) < 2 or not fields[1].isdigit():
        return None
    return fields[1].decode("ascii")


def _comm(root: Path, pid: str) -> bytes | None:
    try:
        fd = os.open(root / pid / "comm", os.O_RDONLY | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        return _read_all(fd).rstrip(b"\n")
    except OSError:
        return None
    finally:
        os.close(fd)


def _tab_shell_environ(
    directory: str, root: Path, uid: int, parents: dict[str, bytes | None]
) -> bytes | None:
    """`environ` powłoki karty należącej do `uid`; `None` dla każdego innego procesu.

    Powłoka karty to bezpośrednie dziecko `gnome-terminal-server` (decyzja 6), więc programy,
    które przeżyły zamkniętą kartę, nie liczą się jako karta. Katalog procesu otwierany jest
    raz, a `fstat`, `stat` i `environ` idą przez ten sam deskryptor: gdy proces zniknie i jego
    pid dostanie inny proces, odczyt kończy się błędem zamiast zwrócić środowisko nowego
    (być może cudzego) procesu. `parents` to pamięć `comm` rodziców na jedno przeszukanie.
    """
    dir_fd = os.open(root / directory, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        if os.fstat(dir_fd).st_uid != uid:
            return None
        parent = _parent_pid(_read_at(dir_fd, "stat"))
        if parent is None:
            return None
        if parent not in parents:
            parents[parent] = _comm(root, parent)
        if parents[parent] != TERMINAL_SERVER_COMM:
            return None
        return _read_at(dir_fd, "environ")
    finally:
        os.close(dir_fd)


def running_markers(prefix: str, *, proc: Path | None = None, uid: int | None = None) -> set[str]:
    """Znaczniki `DESKSTATION_TAB` zaczynające się od `prefix` w powłokach kart użytkownika.

    Liczą się tylko procesy `uid`, których rodzic ma `comm` `gnome-terminal-` (decyzja 6).
    Błąd odczytu pojedynczego procesu (zniknął, brak uprawnień, zombie) go pomija. Błąd
    listowania samego katalogu procesów idzie dalej: bez niego nie wiadomo, czego brakuje.
    """
    root = procs.PROC if proc is None else proc
    owner = os.getuid() if uid is None else uid
    found: set[str] = set()
    parents: dict[str, bytes | None] = {}
    with os.scandir(root) as entries:
        names = [entry.name for entry in entries if entry.name.isascii() and entry.name.isdigit()]
    for name in names:
        try:
            environ = _tab_shell_environ(name, root, owner, parents)
        except OSError:  # FileNotFoundError, PermissionError, ProcessLookupError i reszta
            continue
        if environ is None:
            continue
        for entry in environ.split(b"\0"):
            if not entry.startswith(_MARKER_ENTRY):
                continue
            value = entry[len(_MARKER_ENTRY) :].decode("utf-8", errors="ignore")
            if value.startswith(prefix):
                found.add(value)
    return found
