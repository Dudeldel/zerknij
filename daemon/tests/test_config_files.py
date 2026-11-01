"""`config_files`: the YAML dump and the atomic write helpers shared by the v1 migration and the
settings panel's save (plan S11)."""

import os
import stat
from pathlib import Path

import pytest
import yaml

from zerknij import config_files
from zerknij.config_files import YamlDumper, dump_yaml, sync_dir, write_temp
from zerknij.platform import private_files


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
    seen: list[tuple[int, int]] = []
    real_apply_mode = private_files.apply_mode

    def spy(target: Path | int, mode: int) -> None:
        assert isinstance(target, int)
        seen.append((os.fstat(target).st_size, mode))
        real_apply_mode(target, mode)

    monkeypatch.setattr(config_files.private_files, "apply_mode", spy)
    temp = write_temp(tmp_path, "secrets.yaml", b"token: x\n", 0o600)
    # Still empty when its mode is set.
    assert seen == [(0, 0o600)]
    assert temp.parent == tmp_path
    assert temp.name.startswith(".secrets.yaml.") and temp.name.endswith(".tmp")
    assert temp.read_bytes() == b"token: x\n"
    assert private_files.has_mode(temp, 0o600)
    assert private_files.is_private(temp)


@pytest.mark.linux_only  # file modes
def test_write_temp_is_created_0600_and_gets_the_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    created: list[int] = []
    real_apply_mode = private_files.apply_mode

    def spy(target: Path | int, mode: int) -> None:
        assert isinstance(target, int)
        created.append(stat.S_IMODE(os.fstat(target).st_mode))
        real_apply_mode(target, mode)

    monkeypatch.setattr(config_files.private_files, "apply_mode", spy)
    temp = write_temp(tmp_path, "secrets.yaml", b"token: x\n", 0o600)
    assert created == [0o600]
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
