"""Owner-only files on Linux: the file mode."""

import sys

assert sys.platform == "linux"

import os
import stat
from pathlib import Path

PRIVATE_MODE = 0o600


def _mode(target: Path | int) -> int:
    status = os.fstat(target) if isinstance(target, int) else os.stat(target)
    return stat.S_IMODE(status.st_mode)


class LinuxPrivateFiles:
    def restrict(self, path: Path) -> None:
        os.chmod(path, PRIVATE_MODE)

    def is_private(self, target: Path | int) -> bool:
        return _mode(target) & 0o077 == 0

    def apply_mode(self, target: Path | int, mode: int) -> None:
        if isinstance(target, int):
            os.fchmod(target, mode)
        else:
            os.chmod(target, mode)

    def has_mode(self, target: Path | int, mode: int) -> bool:
        return _mode(target) == mode

    def describe(self, target: Path | int, *, padded: bool = False) -> str:
        mode = _mode(target)
        return f"{mode:04o}" if padded else f"{mode:o}"

    def required(self) -> str:
        return f"{PRIVATE_MODE:o}"

    def fix_hint(self, path: Path) -> str:
        return f"chmod {PRIVATE_MODE:o} {path}"
