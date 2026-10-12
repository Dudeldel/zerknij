"""Procesy użytkownika: katalog `/proc` i `pgrep -x` (M7, `skip_if_running`)."""

import asyncio
import os
import subprocess
from pathlib import Path

# Czytane w chwili wywołania (`procs.PROC`), więc testy podstawiają drzewo przez `monkeypatch`.
PROC = Path("/proc")
# Czytane w chwili wywołania; testy podają własną atrapę. Strażnik testów podstawia w PATH
# program z kodem 97, więc żaden test nie woła prawdziwego `pgrep`.
PGREP = "pgrep"
PGREP_TIMEOUT_S = 5.0


class ProcessCheckError(Exception):
    """Nie udało się ustalić, czy proces działa; `message` tylko ze stałych i kodu wyjścia."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


async def is_running(name: str) -> bool:
    """Czy działa proces o dokładnie takiej nazwie (jądro obcina nazwę do 15 znaków).

    `-u` zawęża wynik do procesów użytkownika daemona (spec podaje samo `pgrep -x`). Strumienie
    idą na /dev/null (stderr `pgrep` nie trafia do komunikatów), a proces przekraczający limit
    albo przerwany anulowaniem jest zabijany i zbierany.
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
    """Nazwy (`comm`) procesów użytkownika `uid` z `proc` (domyślnie `PROC`), bez `\\n`.

    Dla `doctor` (podpowiedź nazwy `skip_if_running`). Proces, który zniknął w trakcie albo
    jest niedostępny, jest pomijany.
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
