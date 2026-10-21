"""Owner-only files (secrets, the API token, the state database): file modes on Linux, ACLs on
Windows.

Not a `Platform` field: its callers (secrets, the API token, the state database, the config
migration, CLI commands) run before a `Platform` exists, and every platform has it. The module
functions dispatch by OS, like `platform/paths.py`.

A target is a path or an open file descriptor. Errors are `OSError` (a missing file is
`FileNotFoundError` on both systems).
"""

import sys
from pathlib import Path
from typing import Protocol

Target = Path | int


class PrivateFiles(Protocol):
    def restrict(self, path: Path) -> None:
        """Make the file owner-only (Linux `0600`; Windows a protected DACL with one ACE, the
        current user with full control).
        """
        ...

    def is_private(self, target: Target) -> bool:
        """Whether nobody but the owner has access (Linux no group or other bits; Windows a
        protected DACL whose every access-allowed ACE is for the current user).
        """
        ...

    def apply_mode(self, target: Target, mode: int) -> None:
        """Linux: exactly `mode`. Windows: `restrict` when `mode` has no group or other bits,
        otherwise nothing (the inherited ACL stays).
        """
        ...

    def has_mode(self, target: Target, mode: int) -> bool:
        """Linux: exactly `mode`. Windows: `is_private` when `mode` has no group or other bits,
        otherwise True.
        """
        ...

    def describe(self, target: Target, *, padded: bool = False) -> str:
        """The file's permissions for a message (Linux octal, `padded` to four digits)."""
        ...

    def required(self) -> str:
        """The permissions an owner-only file must have, for a message."""
        ...

    def fix_hint(self, path: Path) -> str:
        """The command that makes the file owner-only."""
        ...


def _backend() -> PrivateFiles:
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux.private_files import LinuxPrivateFiles

        return LinuxPrivateFiles()
    if sys.platform == "win32":
        from zerknij.platform.windows.private_files import WindowsPrivateFiles

        return WindowsPrivateFiles()
    raise RuntimeError(f"Nieobsługiwana platforma: {sys.platform}")


def restrict(path: Path) -> None:
    """Make the file owner-only; `OSError` on failure."""
    _backend().restrict(path)


def is_private(target: Target) -> bool:
    """Whether nobody but the owner has access to the file."""
    return _backend().is_private(target)


def apply_mode(target: Target, mode: int) -> None:
    """Give the file `mode` (Windows: only an owner-only mode means anything)."""
    _backend().apply_mode(target, mode)


def has_mode(target: Target, mode: int) -> bool:
    """Whether the file has `mode` (Windows: only an owner-only mode is checked)."""
    return _backend().has_mode(target, mode)


def describe(target: Target, *, padded: bool = False) -> str:
    """The file's permissions for a message."""
    return _backend().describe(target, padded=padded)


def required() -> str:
    """The permissions an owner-only file must have, for a message."""
    return _backend().required()


def fix_hint(path: Path) -> str:
    """The command that makes the file owner-only."""
    return _backend().fix_hint(path)
