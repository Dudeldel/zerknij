"""Test setup: the per-OS guards and the platform marks (`tests/helpers/platform_marks.py`).

Guards are pytest plugins, so that each OS loads only its own: `guards_linux` (home, desktop
programs, session bus, serial ports, `/proc`) and `guards_windows` (home, programs, COM ports).
A module-level `linux_only` or `windows_only` mark keeps the file from being imported on the
other system, `WINDOWS_PENDING` files are not imported on Windows, and item-level marks skip.
"""

import sys
from pathlib import Path

import pytest

from tests.helpers.platform_marks import WINDOWS_PENDING, module_marks

pytest_plugins = (
    ["tests.helpers.guards_linux"] if sys.platform == "linux" else ["tests.helpers.guards_windows"]
)

TESTS_DIR = Path(__file__).resolve().parent


def pytest_ignore_collect(collection_path: Path) -> bool | None:
    if collection_path.suffix != ".py" or not collection_path.is_file():
        return None
    marks = module_marks(collection_path)
    if sys.platform != "linux" and "linux_only" in marks:
        return True
    if sys.platform != "win32" and "windows_only" in marks:
        return True
    if sys.platform == "win32":
        relative = collection_path.resolve().relative_to(TESTS_DIR).as_posix()
        if relative in WINDOWS_PENDING:
            return True
    return None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if sys.platform != "linux" and item.get_closest_marker("linux_only"):
            item.add_marker(pytest.mark.skip(reason="Linux only"))
        if sys.platform != "win32" and item.get_closest_marker("windows_only"):
            item.add_marker(pytest.mark.skip(reason="Windows only"))
