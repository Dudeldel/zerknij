"""The Thunderbird add-on packed for "Install Add-on From File…" (plan S21)."""

import stat
import zipfile
from pathlib import Path

import pytest

from zerknij import paths
from zerknij.modules.mail.xpi import FIXED_TIME, XPI_NAME, build_xpi, xpi_target
from zerknij.platform import private_files


def tree(root: Path, files: dict[str, str]) -> Path:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def test_names_sorted_with_fixed_time_and_mode(tmp_path: Path) -> None:
    source = tree(
        tmp_path / "src",
        {"manifest.json": "{}", "lib/b.js": "b", "lib/a.js": "a", "background.js": "x"},
    )
    target = tmp_path / "out" / "addon.xpi"
    assert build_xpi(source, target) == target
    with zipfile.ZipFile(target) as xpi:
        infos = xpi.infolist()
        assert [info.filename for info in infos] == [
            "background.js",
            "lib/a.js",
            "lib/b.js",
            "manifest.json",
        ]
        assert xpi.read("lib/a.js") == b"a"
    for info in infos:
        assert info.date_time == FIXED_TIME
        assert info.external_attr >> 16 == stat.S_IFREG | 0o644
        assert info.compress_type == zipfile.ZIP_DEFLATED
    assert private_files.has_mode(target, 0o644)  # Linux: the mode; Windows: nothing to check


def test_the_same_tree_gives_the_same_bytes(tmp_path: Path) -> None:
    source = tree(tmp_path / "src", {"manifest.json": "{}", "lib/a.js": "a"})
    first = build_xpi(source, tmp_path / "1.xpi").read_bytes()
    (source / "lib" / "a.js").touch()  # a newer modification time changes nothing
    assert build_xpi(source, tmp_path / "2.xpi").read_bytes() == first


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
def test_hidden_files_and_links_stay_out(tmp_path: Path) -> None:
    """Hidden files at any depth (editor backups, `.git`) and symbolic links are not packed."""
    source = tree(
        tmp_path / "src",
        {"manifest.json": "{}", ".hidden": "x", "lib/.a.js.swp": "x", ".git/config": "x"},
    )
    outside = tree(tmp_path / "outside", {"secret.txt": "nie"})
    (source / "lib" / "link.js").symlink_to(outside / "secret.txt")
    (source / "linked").symlink_to(outside, target_is_directory=True)
    with zipfile.ZipFile(build_xpi(source, tmp_path / "a.xpi")) as xpi:
        assert xpi.namelist() == ["manifest.json"]


@pytest.mark.parametrize(
    "leftover",
    ["lib/a.js~", "lib/a.js.orig", "lib/a.js.rej", "lib/a.js.swp", "lib/a.js.swo", "lib/#a.js#"],
)
def test_editor_and_patch_leftovers_stay_out(tmp_path: Path, leftover: str) -> None:
    source = tree(tmp_path / "src", {"manifest.json": "{}", "lib/a.js": "a", leftover: "x"})
    with zipfile.ZipFile(build_xpi(source, tmp_path / "a.xpi")) as xpi:
        assert xpi.namelist() == ["lib/a.js", "manifest.json"]


def test_an_existing_package_is_replaced(tmp_path: Path) -> None:
    source = tree(tmp_path / "src", {"manifest.json": "{}"})
    target = tmp_path / "a.xpi"
    target.write_bytes(b"old")
    build_xpi(source, target)
    assert zipfile.is_zipfile(target)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("a.xpi")] == ["a.xpi"]


def test_a_missing_source_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        build_xpi(tmp_path / "none", tmp_path / "a.xpi")
    assert not (tmp_path / "a.xpi").exists()


def test_the_target_is_in_the_state_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    assert XPI_NAME == "zerknij-thunderbird.xpi"
    assert xpi_target() == paths.state_dir() / XPI_NAME


def test_the_real_add_on_packs_with_its_manifest_at_the_root(tmp_path: Path) -> None:
    source = paths.extensions_dir() / "thunderbird"
    with zipfile.ZipFile(build_xpi(source, tmp_path / XPI_NAME)) as xpi:
        names = xpi.namelist()
    assert "manifest.json" in names
    assert "lib/daemon_link.js" in names
    expected = sorted(
        p.relative_to(source).as_posix()
        for p in source.rglob("*")
        if p.is_file() and not any(part.startswith(".") for part in p.relative_to(source).parts)
    )
    assert names == expected
