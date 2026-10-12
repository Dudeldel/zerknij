"""User processes: the `/proc` directory and `pgrep -x` (M7, `skip_if_running`)."""

import asyncio
import os
import subprocess
from pathlib import Path

# Read at call time (`procs.PROC`), so tests substitute the tree through `monkeypatch`.
PROC = Path("/proc")
# Read at call time; tests supply their own stub. The test guard puts a program with exit code
# 97 on PATH, so no test calls the real `pgrep`.
PGREP = "pgrep"
PGREP_TIMEOUT_S = 5.0


class ProcessCheckError(Exception):
    """Could not determine whether the process is running; `message` only from constants and the
    exit code.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


async def is_running(name: str) -> bool:
    """Whether a process with exactly this name is running (the kernel truncates the name to 15
    characters).

    `-u` narrows the result to processes of the daemon's user (the spec gives plain `pgrep -x`).
    The streams go to /dev/null (`pgrep` stderr does not reach messages), and a process exceeding
    the limit or interrupted by cancellation is killed and reaped.
    """
    try:
        process = await asyncio.create_subprocess_exec(
            PGREP,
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


def process_names(*, proc: Path | None = None, uid: int | None = None) -> set[str]:
    """Names (`comm`) of processes of user `uid` from `proc` (default `PROC`), without `\\n`.

    For `doctor` (a hint for the `skip_if_running` name). A process that vanished in the meantime
    or is inaccessible is skipped.
    """
    root = PROC if proc is None else proc
    owner = os.getuid() if uid is None else uid
    names: set[str] = set()
    with os.scandir(root) as entries:
        pids = [entry.name for entry in entries if entry.name.isascii() and entry.name.isdigit()]
    for pid in pids:
        directory = root / pid
        try:
            if directory.stat().st_uid != owner:
                continue
            comm = (directory / "comm").read_bytes()
        except OSError:
            continue
        name = comm.rstrip(b"\n").decode("utf-8", errors="replace")
        if name:
            names.add(name)
    return names
