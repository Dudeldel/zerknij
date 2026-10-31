"""Processes in tests on both systems: running a Python fake, whether a pid still lives, killing it.

Windows runs no shebang scripts, so a fake runs through the interpreter there; in a venv that
interpreter is a launcher that starts the real one as its child (W12), so the pid a fake records
is not the pid of the process the code started.
"""

import contextlib
import os
import signal
import sys
from pathlib import Path


def script_argv(path: Path) -> list[str]:
    """The argv that runs a Python script that starts with a shebang line."""
    if sys.platform == "win32":
        return [sys.executable, str(path)]
    path.chmod(0o755)
    return [str(path)]


if sys.platform == "win32":
    import psutil

    def alive(pid: int) -> bool:
        """The process runs (Windows has no zombies)."""
        try:
            return bool(psutil.Process(pid).is_running())
        except psutil.NoSuchProcess:
            return False

    def gone(pid: int) -> bool:
        """The process has ended."""
        return not alive(pid)

    def kill_hard(pid: int) -> None:
        """`TerminateProcess`; a process that has already ended is fine."""
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGTERM)

else:

    def alive(pid: int) -> bool:
        """The process exists and is not a zombie (`Z`); a missing `/proc/<pid>` means reaped."""
        try:
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        except (FileNotFoundError, ProcessLookupError):
            return False
        return stat.rsplit(")", 1)[1].split()[0] != "Z"

    def gone(pid: int) -> bool:
        """Reaped: neither a process nor a zombie remains."""
        return not Path(f"/proc/{pid}").exists()

    def kill_hard(pid: int) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)
