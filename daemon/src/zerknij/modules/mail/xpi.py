"""The Thunderbird add-on packed for "Install Add-on From File…" (plan S21).

`build_xpi` zips an add-on directory (`extensions/thunderbird` of the checkout) the same way every
time: names sorted, a fixed timestamp, mode 0644, so a package depends only on the files. Hidden
files at any depth (`.git`, a swap file), editor and patch leftovers (`~`, `.orig`, `.rej`,
`.swp`, `.swo`, `#…#`) and symbolic links (files or directories) stay out. The package goes to
the state directory (`xpi_target`), written to a temporary file first and then put in place, so a
half-written package is never installed.
"""

import os
import stat
import tempfile
import zipfile
from pathlib import Path

from zerknij import paths
from zerknij.platform import private_files

__all__ = ["FIXED_TIME", "XPI_NAME", "build_xpi", "xpi_target"]

XPI_NAME = "zerknij-thunderbird.xpi"
# The earliest time a zip entry can carry (1980-01-01 00:00:00).
FIXED_TIME = (1980, 1, 1, 0, 0, 0)
FILE_MODE = 0o644
# Editor and patch leftovers (backups, swap files, rejected hunks), never part of the add-on.
LEFTOVER_SUFFIXES = ("~", ".orig", ".rej", ".swp", ".swo")


def _left_out(name: str) -> bool:
    """Hidden files, editor and patch leftovers, and Emacs autosaves (`#name#`)."""
    autosave = len(name) > 1 and name.startswith("#") and name.endswith("#")
    return name.startswith(".") or name.endswith(LEFTOVER_SUFFIXES) or autosave


def xpi_target() -> Path:
    return paths.state_dir() / XPI_NAME


def _files(source: Path) -> list[tuple[str, Path]]:
    """The add-on's regular files by their name in the package (POSIX, relative), sorted."""
    found: list[tuple[str, Path]] = []
    for directory, subdirectories, names in os.walk(source):
        # Neither hidden nor linked directories are entered (`os.walk` follows no links anyway).
        subdirectories[:] = [name for name in subdirectories if not name.startswith(".")]
        for name in names:
            path = Path(directory) / name
            if _left_out(name) or path.is_symlink() or not path.is_file():
                continue
            found.append((path.relative_to(source).as_posix(), path))
    return sorted(found)


def build_xpi(source_dir: Path, target: Path) -> Path:
    """Packs `source_dir` into `target` (replaced when it exists); `FileNotFoundError` when
    `source_dir` is no directory."""
    if not source_dir.is_dir():
        raise FileNotFoundError(source_dir)
    files = _files(source_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as raw, zipfile.ZipFile(raw, "w") as package:
            for name, path in files:
                entry = zipfile.ZipInfo(name, date_time=FIXED_TIME)
                entry.external_attr = (stat.S_IFREG | FILE_MODE) << 16
                entry.compress_type = zipfile.ZIP_DEFLATED
                package.writestr(entry, path.read_bytes())
        private_files.apply_mode(Path(temporary), FILE_MODE)  # mkstemp makes it 0600
        Path(temporary).replace(target)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
    return target
