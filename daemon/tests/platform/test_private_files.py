"""Owner-only files (`zerknij.platform.private_files`) on Linux: file modes."""

import os
import stat
from pathlib import Path

import pytest

from zerknij.platform import private_files

pytestmark = pytest.mark.linux_only


def mode_of(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def make(tmp_path: Path, mode: int) -> Path:
    path = tmp_path / "file"
    path.write_text("x", encoding="utf-8")
    os.chmod(path, mode)
    return path


@pytest.mark.parametrize("mode", [0o644, 0o666, 0o400, 0o700, 0o755])
def test_restrict_sets_0600(tmp_path: Path, mode: int) -> None:
    path = make(tmp_path, mode)
    private_files.restrict(path)
    assert mode_of(path) == 0o600


@pytest.mark.parametrize(
    ("mode", "private"),
    [
        (0o600, True),
        (0o400, True),
        (0o700, True),
        (0o000, True),
        (0o640, False),
        (0o604, False),
        (0o610, False),
        (0o601, False),
        (0o644, False),
    ],
)
def test_is_private_masks_group_and_other(tmp_path: Path, mode: int, private: bool) -> None:
    path = make(tmp_path, mode)
    assert private_files.is_private(path) is private
    fd = os.open(path, os.O_RDONLY) if mode & 0o400 else None
    if fd is not None:
        try:
            assert private_files.is_private(fd) is private
        finally:
            os.close(fd)


@pytest.mark.parametrize("mode", [0o600, 0o644, 0o700, 0o755, 0o400, 0o640])
def test_apply_mode_is_exact(tmp_path: Path, mode: int) -> None:
    path = make(tmp_path, 0o666)
    fd = os.open(path, os.O_RDONLY)
    try:
        private_files.apply_mode(fd, mode)
    finally:
        os.close(fd)
    assert mode_of(path) == mode
    other = tmp_path / "other"
    other.write_text("x", encoding="utf-8")
    os.chmod(other, 0o666)
    private_files.apply_mode(other, mode)
    assert mode_of(other) == mode


def test_apply_mode_on_a_directory_path(tmp_path: Path) -> None:
    directory = tmp_path / "dir"
    directory.mkdir(mode=0o755)
    private_files.apply_mode(directory, 0o700)
    assert mode_of(directory) == 0o700


def test_has_mode_is_exact(tmp_path: Path) -> None:
    path = make(tmp_path, 0o600)
    assert private_files.has_mode(path, 0o600) is True
    assert private_files.has_mode(path, 0o400) is False
    assert private_files.has_mode(path, 0o700) is False
    os.chmod(path, 0o700)
    assert private_files.has_mode(path, 0o700) is True
    fd = os.open(path, os.O_RDONLY)
    try:
        assert private_files.has_mode(fd, 0o700) is True
        assert private_files.has_mode(fd, 0o600) is False
    finally:
        os.close(fd)


def test_describe_octal_and_padded(tmp_path: Path) -> None:
    path = make(tmp_path, 0o644)
    assert private_files.describe(path) == "644"
    assert private_files.describe(path, padded=True) == "0644"
    os.chmod(path, 0o600)
    assert private_files.describe(path) == "600"
    assert private_files.describe(path, padded=True) == "0600"
    os.chmod(path, 0o640)
    assert private_files.describe(path) == "640"
    fd = os.open(path, os.O_RDONLY)
    try:
        assert private_files.describe(fd, padded=True) == "0640"
    finally:
        os.close(fd)
    assert private_files.required() == "600"


def test_fix_hint_is_chmod(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    assert private_files.fix_hint(path) == f"chmod 600 {path}"


def test_missing_file_raises_file_not_found(tmp_path: Path) -> None:
    missing = tmp_path / "missing"
    with pytest.raises(FileNotFoundError):
        private_files.is_private(missing)
    with pytest.raises(FileNotFoundError):
        private_files.restrict(missing)
