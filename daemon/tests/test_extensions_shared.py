"""Copies of the shared JS module in the extensions match the canonical one byte for byte."""

from pathlib import Path

import pytest

EXTENSIONS = Path(__file__).parents[1] / "extensions"
CANONICAL = EXTENSIONS / "common" / "daemon_link.js"


def find_copies(base: Path) -> list[Path]:
    return sorted(base.glob("*/lib/daemon_link.js"))


def is_identical(copy: Path, canonical: Path) -> bool:
    return copy.read_bytes() == canonical.read_bytes()


def test_canonical_copy_exists() -> None:
    assert CANONICAL.is_file()


@pytest.mark.parametrize("copy", find_copies(EXTENSIONS), ids=lambda path: path.parents[1].name)
def test_copy_is_identical_to_canonical(copy: Path) -> None:
    assert is_identical(copy, CANONICAL), (
        f"{copy} differs from {CANONICAL}: edit only the canonical copy, then copy it over"
    )


def test_difference_of_one_byte_is_detected(tmp_path: Path) -> None:
    data = CANONICAL.read_bytes()
    good = tmp_path / "chrome" / "lib" / "daemon_link.js"
    bad = tmp_path / "thunderbird" / "lib" / "daemon_link.js"
    for path in (good, bad):
        path.parent.mkdir(parents=True)
    good.write_bytes(data)
    bad.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))

    assert find_copies(tmp_path) == [good, bad]
    assert is_identical(good, CANONICAL)
    assert not is_identical(bad, CANONICAL)
