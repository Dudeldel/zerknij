"""Writing `config.yaml` and `secrets.yaml`: the YAML dump and the atomic write helpers shared by
the v1 → v2 rewrite (`config_migration`) and the settings panel's save (`settings/save.py`).

Private files get their mode through `PrivateFiles.apply_mode` (an owner-only DACL on Windows) on
a file created 0600, before any byte is written.
"""

import os
import tempfile
from pathlib import Path
from typing import Any

import yaml

from zerknij.platform import private_files

__all__ = ["YamlDumper", "dump_yaml", "sync_dir", "write_temp"]


class YamlDumper(yaml.SafeDumper):
    """Safe YAML with readable Unicode, except for the line breaks that do not survive in plain
    or single-quoted scalars (NEL, LS, PS) and BOM: strings with them are double-quoted, escaped.
    """


_ESCAPED = frozenset("\x85\u2028\u2029\ufeff")


def _represent_str(dumper: yaml.SafeDumper, value: str) -> yaml.ScalarNode:
    style = '"' if _ESCAPED.intersection(value) else None
    return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)


YamlDumper.add_representer(str, _represent_str)


def dump_yaml(data: Any) -> bytes:
    """`data` as UTF-8 YAML in its key order. Errors: `yaml.YAMLError`, `UnicodeEncodeError`
    (their text may quote the data, so callers must not pass it on)."""
    text = yaml.dump(data, Dumper=YamlDumper, sort_keys=False, allow_unicode=True)
    return text.encode("utf-8")


def write_temp(directory: Path, name: str, data: bytes, mode: int) -> Path:
    """Temporary file next to the target (same filesystem for `os.replace`), synced to disk.

    It is created 0600 and gets `mode` (`private_files.apply_mode`) before `data` is written; on
    any failure it is removed.
    """
    fd, temp = tempfile.mkstemp(dir=directory, prefix=f".{name}.", suffix=".tmp")  # mode 0600
    try:
        with os.fdopen(fd, "wb") as handle:
            private_files.apply_mode(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return Path(temp)


def sync_dir(directory: Path) -> None:
    """Make a new or renamed entry durable; best effort, the file operation itself succeeded."""
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
