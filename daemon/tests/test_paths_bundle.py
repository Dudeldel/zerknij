"""`paths.bundle()`: the resources of an installed bundle (`bundle.json` next to `runtime/`)."""

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from zerknij import paths
from zerknij.cli import main
from zerknij.logging_setup import SecretMasker


def make_bundle(root: Path, data: dict[str, Any] | str | None = None) -> Path:
    """Writes `bundle.json` into `root` and returns the prefix (`root/runtime`)."""
    root.mkdir(parents=True, exist_ok=True)
    runtime = root / "runtime"
    runtime.mkdir(exist_ok=True)
    if data is None:
        data = {"version": "0.1.0+a9a2d2b", "commit": "a9a2d2b"}
    text = data if isinstance(data, str) else json.dumps(data)
    (root / paths.BUNDLE_FILE).write_text(text, encoding="utf-8")
    return runtime


def firmware_file(root: Path, name: str = "zerknij-a9a2d2b.bin") -> None:
    (root / "share" / "firmware").mkdir(parents=True, exist_ok=True)
    (root / "share" / "firmware" / name).write_bytes(b"\x00")


def test_no_bundle_in_a_checkout(tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    assert paths.bundle(tmp_path / ".venv") is None


def test_bundle_read_with_firmware(tmp_path: Path) -> None:
    firmware_file(tmp_path)
    prefix = make_bundle(
        tmp_path,
        {
            "version": "0.1.0+a9a2d2b",
            "commit": "a9a2d2b",
            "firmware": {"file": "share/firmware/zerknij-a9a2d2b.bin", "version": "a9a2d2b"},
        },
    )
    found = paths.bundle(prefix)
    assert found is not None
    assert (found.root, found.version, found.commit) == (tmp_path, "0.1.0+a9a2d2b", "a9a2d2b")
    assert found.firmware == paths.BundleFirmware(
        tmp_path / "share" / "firmware" / "zerknij-a9a2d2b.bin", "a9a2d2b"
    )
    assert found.firmware is not None and found.firmware.file.is_absolute()
    assert found.python == tmp_path / "runtime" / "python.exe"
    assert found.share == tmp_path / "share"


def test_bundle_without_firmware(tmp_path: Path) -> None:
    found = paths.bundle(make_bundle(tmp_path))
    assert found is not None and found.firmware is None


def test_bundle_default_prefix_is_sys_prefix(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    prefix = make_bundle(tmp_path)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    found = paths.bundle()
    assert found is not None and found.root == tmp_path


@pytest.mark.parametrize("content", ["{", "[]", ""])
def test_invalid_json_names_the_file(tmp_path: Path, content: str) -> None:
    prefix = make_bundle(tmp_path, content)
    with pytest.raises(paths.BundleError) as caught:
        paths.bundle(prefix)
    assert caught.value.message == (f"Uszkodzony plik {tmp_path / 'bundle.json'}: niepoprawny JSON")
    assert str(caught.value) == caught.value.message


def test_unreadable_file(tmp_path: Path) -> None:
    prefix = make_bundle(tmp_path)
    (tmp_path / "bundle.json").write_bytes(b"\xff\xfe\x00")
    with pytest.raises(paths.BundleError, match="nieczytelny"):
        paths.bundle(prefix)


def test_missing_field(tmp_path: Path) -> None:
    prefix = make_bundle(tmp_path, {"version": "0.1.0"})
    with pytest.raises(paths.BundleError) as caught:
        paths.bundle(prefix)
    assert caught.value.message == f"Uszkodzony plik {tmp_path / 'bundle.json'}: brak pola commit"


@pytest.mark.parametrize(
    ("data", "field"),
    [
        ({"version": "", "commit": "a9a2d2b"}, "version"),
        ({"version": "1", "commit": "xyz"}, "commit"),
        ({"version": "1", "commit": "a9a2d2"}, "commit"),
        ({"version": "1", "commit": "a" * 41}, "commit"),
        ({"version": 1, "commit": "a9a2d2b"}, "version"),
        ({"version": "1", "commit": "a9a2d2b", "extra": 1}, "extra"),
        (
            {"version": "1", "commit": "a9a2d2b", "firmware": {"file": "f", "version": ""}},
            "firmware.version",
        ),
        (
            {"version": "1", "commit": "a9a2d2b", "firmware": {"file": "f", "version": "é"}},
            "firmware.version",
        ),
        (
            {"version": "1", "commit": "a9a2d2b", "firmware": {"file": "f", "version": "a" * 33}},
            "firmware.version",
        ),
        ({"version": "1", "commit": "a9a2d2b", "firmware": {"version": "a"}}, "firmware.file"),
    ],
)
def test_invalid_field(tmp_path: Path, data: dict[str, Any], field: str) -> None:
    prefix = make_bundle(tmp_path, data)
    expected = "brak pola" if field == "firmware.file" else "niepoprawne pole"
    with pytest.raises(paths.BundleError) as caught:
        paths.bundle(prefix)
    assert caught.value.message.endswith(f": {expected} {field}")


@pytest.mark.parametrize("file", ["../outside.bin", "/etc/passwd", "share/../../x.bin", "C:/x.bin"])
def test_firmware_outside_root_rejected(tmp_path: Path, file: str) -> None:
    root = tmp_path / "root"
    (tmp_path / "outside.bin").write_bytes(b"\x00")
    prefix = make_bundle(
        root, {"version": "1", "commit": "a9a2d2b", "firmware": {"file": file, "version": "a"}}
    )
    with pytest.raises(paths.BundleError) as caught:
        paths.bundle(prefix)
    assert caught.value.message == (
        f"Uszkodzony plik {root / 'bundle.json'}: plik firmware poza katalogiem instalacji"
    )


def test_firmware_symlink_out_of_root_rejected(tmp_path: Path) -> None:
    root = tmp_path / "root"
    (root / "share").mkdir(parents=True)
    (tmp_path / "outside.bin").write_bytes(b"\x00")
    try:
        (root / "share" / "fw.bin").symlink_to(tmp_path / "outside.bin")
    except OSError:
        if sys.platform != "win32":
            raise
        pytest.skip("symlinks need Developer Mode or administrator rights on Windows")
    prefix = make_bundle(
        root,
        {"version": "1", "commit": "a9a2d2b", "firmware": {"file": "share/fw.bin", "version": "a"}},
    )
    with pytest.raises(paths.BundleError, match="poza katalogiem instalacji"):
        paths.bundle(prefix)


def test_missing_firmware_file(tmp_path: Path) -> None:
    prefix = make_bundle(
        tmp_path,
        {
            "version": "1",
            "commit": "a9a2d2b",
            "firmware": {"file": "share/firmware/zerknij-a9a2d2b.bin", "version": "a"},
        },
    )
    with pytest.raises(paths.BundleError) as caught:
        paths.bundle(prefix)
    assert caught.value.message == (
        f"Uszkodzony plik {tmp_path / 'bundle.json'}:"
        " brak pliku firmware share/firmware/zerknij-a9a2d2b.bin"
    )


def test_extensions_dir_from_bundle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(sys, "prefix", str(make_bundle(tmp_path)))
    assert paths.extensions_dir() == tmp_path / "share" / "extensions"


def test_extensions_dir_from_checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".venv").mkdir()
    monkeypatch.setattr(sys, "prefix", str(tmp_path / ".venv"))
    daemon = Path(__file__).resolve().parents[1]
    assert paths.extensions_dir() == daemon / "extensions"


def test_run_exits_2_on_broken_bundle(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "prefix", str(make_bundle(tmp_path / "install", "{")))
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setattr("zerknij.cli.configure_logging", lambda level, *, log_file=None: None)
    monkeypatch.setattr("zerknij.cli.masker", SecretMasker())
    assert main(["run"]) == 2
    assert f"Uszkodzony plik {tmp_path / 'install' / 'bundle.json'}" in capsys.readouterr().err
