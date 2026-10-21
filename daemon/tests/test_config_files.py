"""`config_files`: the YAML dump and the atomic write helpers shared by the v1 migration and the
settings panel's save (plan S11)."""

import os
import stat
from pathlib import Path

import pytest
import yaml

from zerknij import config_files
from zerknij.config_files import YamlDumper, dump_yaml, sync_dir, write_temp


def test_dump_keeps_key_order_and_unicode() -> None:
    data = {"version": 2, "b": "zażółć", "a": [1, True, None]}
    text = dump_yaml(data)
    assert text == "version: 2\nb: zażółć\na:\n- 1\n- true\n- null\n".encode()
    assert yaml.safe_load(text.decode()) == data


@pytest.mark.parametrize("char", ["\x85", "\u2028", "\u2029", "\ufeff"])
def test_breaks_and_bom_are_escaped(char: str) -> None:
    data = {"argv": [f"a{char}b"]}
    text = dump_yaml(data).decode()
    assert char not in text
    assert '"a\\' in text  # double-quoted and escaped
    assert yaml.safe_load(text) == data
    assert issubclass(YamlDumper, yaml.SafeDumper)


def test_write_temp_sets_the_mode_before_any_byte(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[int, int, int]] = []
    real_fchmod = os.fchmod

    def spy(fd: int, mode: int) -> None:
        info = os.fstat(fd)
        seen.append((stat.S_IMODE(info.st_mode), info.st_size, mode))
        real_fchmod(fd, mode)

    monkeypatch.setattr(config_files.os, "fchmod", spy)
    temp = write_temp(tmp_path, "secrets.yaml", b"token: x\n", 0o600)
    # Created 0600 and still empty when its mode is set.
    assert seen == [(0o600, 0, 0o600)]
    assert temp.parent == tmp_path
    assert temp.name.startswith(".secrets.yaml.") and temp.name.endswith(".tmp")
    assert temp.read_bytes() == b"token: x\n"
    assert stat.S_IMODE(temp.stat().st_mode) == 0o600
    other = write_temp(tmp_path, "config.yaml", b"a: 1\n", 0o644)
    assert stat.S_IMODE(other.stat().st_mode) == 0o644


def test_write_temp_removes_the_file_on_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_fd: int) -> None:
        raise OSError(28, "No space left on device")

    directory = tmp_path / "cfg"
    directory.mkdir()
    monkeypatch.setattr(config_files.os, "fsync", fail)
    with pytest.raises(OSError):
        write_temp(directory, "config.yaml", b"a: 1\n", 0o644)
    assert list(directory.iterdir()) == []


def test_sync_dir_is_best_effort(tmp_path: Path) -> None:
    sync_dir(tmp_path)
    sync_dir(tmp_path / "missing")  # no error
