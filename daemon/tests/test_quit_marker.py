"""The quit marker (`quit_marker`): written by "Zakończ", read by `zerknij run`."""

import json
import os
from pathlib import Path

import pytest

from zerknij import quit_marker
from zerknij.quit_marker import QUIT_MARKER_FILE


def test_write_read_roundtrip(tmp_path: Path) -> None:
    state = tmp_path / "state"
    quit_marker.write(state, "2-133500000000000000")
    assert json.loads((state / QUIT_MARKER_FILE).read_text(encoding="utf-8")) == {
        "login": "2-133500000000000000"
    }
    assert quit_marker.read(state) == "2-133500000000000000"
    assert quit_marker.exists(state)
    quit_marker.write(state, "3-1")  # an older marker is replaced
    assert quit_marker.read(state) == "3-1"
    assert sorted(os.listdir(state)) == [QUIT_MARKER_FILE]


def test_read_missing(tmp_path: Path) -> None:
    assert quit_marker.read(tmp_path) is None
    assert quit_marker.read(tmp_path / "no-such-dir") is None
    assert not quit_marker.exists(tmp_path)


@pytest.mark.parametrize("content", [b"{", b"", b"\xff\xfe", b"null", b"[1]"])
def test_read_malformed_json(tmp_path: Path, content: bytes) -> None:
    (tmp_path / QUIT_MARKER_FILE).write_bytes(content)
    assert quit_marker.read(tmp_path) is None
    assert quit_marker.exists(tmp_path)  # it is still there, to be removed


@pytest.mark.parametrize("content", ["{}", '{"login": 5}', '{"login": null}', '{"user": "x"}'])
def test_read_without_login(tmp_path: Path, content: str) -> None:
    (tmp_path / QUIT_MARKER_FILE).write_text(content, encoding="utf-8")
    assert quit_marker.read(tmp_path) is None


def test_read_unreadable(tmp_path: Path) -> None:
    (tmp_path / QUIT_MARKER_FILE).mkdir()  # a directory in its place cannot be read
    assert quit_marker.read(tmp_path) is None
    assert quit_marker.exists(tmp_path)


def test_remove_missing_is_fine(tmp_path: Path) -> None:
    quit_marker.remove(tmp_path)
    quit_marker.write(tmp_path, "1-1")
    quit_marker.remove(tmp_path)
    assert not quit_marker.exists(tmp_path)
    quit_marker.remove(tmp_path)


def test_remove_failure_propagates(tmp_path: Path) -> None:
    (tmp_path / QUIT_MARKER_FILE).mkdir()
    with pytest.raises(OSError):
        quit_marker.remove(tmp_path)


def test_write_is_atomic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, fresh = tmp_path / "state", tmp_path / "fresh"
    quit_marker.write(state, "1-1")
    assert quit_marker.read(state) == "1-1"

    def crash(src: object, dst: object) -> None:
        raise OSError("crash between the temporary file and the rename")

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", crash)
        with pytest.raises(OSError, match="crash"):
            quit_marker.write(state, "2-2")
        with pytest.raises(OSError, match="crash"):
            quit_marker.write(fresh, "3-3")
    # The old marker is whole and no temporary file is left behind.
    assert quit_marker.read(state) == "1-1"
    assert sorted(os.listdir(state)) == [QUIT_MARKER_FILE]
    assert os.listdir(fresh) == []  # no partial marker
