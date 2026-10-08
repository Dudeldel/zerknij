"""Fałszywe drzewo `/proc` dla kroku `terminal`: `stat`, `comm` i `environ` procesów."""

from pathlib import Path

# Pid fałszywego `gnome-terminal-server`, rodzica powłok kart.
SERVER_PID = 50


def add_process(
    proc: Path,
    pid: int | str,
    environ: bytes | None = None,
    *,
    ppid: int = SERVER_PID,
    comm: str = "bash",
) -> Path:
    """Katalog procesu; `comm` może mieć spacje i `)`, jak w prawdziwym `stat`."""
    directory = proc / str(pid)
    directory.mkdir(parents=True)
    (directory / "stat").write_bytes(f"{pid} ({comm}) S {ppid} {pid} {pid} 0 -1\n".encode())
    (directory / "comm").write_bytes(f"{comm}\n".encode())
    if environ is not None:
        (directory / "environ").write_bytes(environ)
    return directory


def add_terminal_server(proc: Path, pid: int = SERVER_PID) -> Path:
    return add_process(proc, pid, b"", ppid=1, comm="gnome-terminal-")


def add_tab(proc: Path, pid: int, marker: str, *, extra: bytes = b"") -> Path:
    """Powłoka karty: dziecko serwera terminala ze znacznikiem w środowisku."""
    return add_process(proc, pid, extra + f"DESKSTATION_TAB={marker}\0".encode())
