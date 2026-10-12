"""Fake `/proc` tree for the `terminal` step: `stat`, `comm` and `environ` of processes."""

from pathlib import Path

# Pid of the fake `gnome-terminal-server`, parent of the tab shells.
SERVER_PID = 50


def add_process(
    proc: Path,
    pid: int | str,
    environ: bytes | None = None,
    *,
    ppid: int = SERVER_PID,
    comm: str = "bash",
) -> Path:
    """Process directory; `comm` may contain spaces and `)`, like in a real `stat`."""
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
    """Tab shell: a child of the terminal server with a marker in its environment."""
    return add_process(proc, pid, extra + f"ZERKNIJ_TAB={marker}\0".encode())
