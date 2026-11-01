"""Platform marks: every test file that needs one OS says so at module level.

A module-level mark keeps the file from being imported on the other system, so a file that imports
Linux-only (or Windows-only) code without the mark fails at collection there. These tests find such
files on either system, from the AST.
"""

import ast
import re
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from tests.helpers.platform_marks import WINDOWS_PENDING, module_marks
from tests.test_platform_boundary import is_windows_module

TESTS = Path(__file__).resolve().parent
SRC = TESTS.parent / "src" / "zerknij"

LINUX_HELPERS = frozenset(
    {
        "fake_dbus",
        "fake_mpris",
        "fake_pactl",
        "fake_discord_app",
        "fake_proc",
        "fake_sysstats",
        "serial",
    }
)
LINUX_FIXTURES = frozenset({"private_bus", "players"})
WINDOWS_HELPERS = frozenset({"guards_windows"})
# Modules of `zerknij.platform.windows` that import nothing Windows-only (importable anywhere).
WINDOWS_PURE_MODULES = frozenset({"clock", "hook_script", "paths", "serial_bridge"})


def iter_test_files() -> list[Path]:
    return sorted(
        path for path in TESTS.rglob("test_*.py") if "helpers" not in path.relative_to(TESTS).parts
    )


def walk_unguarded(node: ast.AST) -> Iterator[ast.AST]:
    """All nodes below `node`, except the branches of `if sys.platform ...:` (OS-aware code)."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, ast.If) and "sys.platform" in ast.unparse(child.test):
            continue
        yield child
        yield from walk_unguarded(child)


def imported_modules(tree: ast.Module) -> set[str]:
    """Dotted names of everything a module imports; `from a import b` also yields `a.b`.

    Imports inside `if sys.platform ...:` blocks do not count: such a file already handles the OS.
    """
    found: set[str] = set()
    for node in walk_unguarded(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            found.add(node.module)
            found.update(f"{node.module}.{alias.name}" for alias in node.names)
    return found


def iter_test_functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name.startswith("test_")
    ]


def local_module_path(module: str) -> Path | None:
    """The file of a `tests.*` module, or None for any other module."""
    parts = module.split(".")
    if parts[0] != "tests":
        return None
    base = TESTS.joinpath(*parts[1:])
    for candidate in (base.with_suffix(".py"), base / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def depends_on(
    tree: ast.Module,
    direct: Callable[[ast.Module], bool],
    mark: str,
    seen: set[Path] | None = None,
) -> bool:
    """Whether a module needs the OS directly, or imports a `tests.*` module that does.

    A test module imported from another one (`from tests.test_app import make_daemon`) counts as
    needing the OS when it carries the module-level `mark`: importing it runs its imports.
    """
    if direct(tree):
        return True
    seen = set() if seen is None else seen
    for module in imported_modules(tree):
        local = local_module_path(module)
        if local is None or local in seen:
            continue
        seen.add(local)
        if mark in module_marks(local):
            return True
        if depends_on(ast.parse(local.read_text(encoding="utf-8")), direct, mark, seen):
            return True
    return False


def direct_linux(tree: ast.Module) -> bool:
    for module in imported_modules(tree):
        parts = module.split(".")
        if parts[0] == "dbus_fast" or module.startswith("zerknij.platform.linux"):
            return True
        if parts[:2] == ["tests", "helpers"] and len(parts) > 2 and parts[2] in LINUX_HELPERS:
            return True
    return any(
        arg.arg in LINUX_FIXTURES
        for function in iter_test_functions(tree)
        for arg in (*function.args.posonlyargs, *function.args.args, *function.args.kwonlyargs)
    )


def is_windows_adapter(module: str) -> bool:
    parts = module.split(".")
    if parts[:3] != ["zerknij", "platform", "windows"] or len(parts) < 4:
        return False
    return parts[3] not in WINDOWS_PURE_MODULES and not parts[3].endswith("_logic")


def needs_linux(tree: ast.Module) -> bool:
    return depends_on(tree, direct_linux, "linux_only")


def direct_windows(tree: ast.Module) -> bool:
    for module in imported_modules(tree):
        parts = module.split(".")
        if is_windows_module(parts[0]) or is_windows_adapter(module):
            return True
        if parts[:2] == ["tests", "helpers"] and len(parts) > 2 and parts[2] in WINDOWS_HELPERS:
            return True
    return False


def needs_windows(tree: ast.Module) -> bool:
    return depends_on(tree, direct_windows, "windows_only")


def unmarked(needs: str, predicate: Callable[[ast.Module], bool]) -> list[str]:
    missing = []
    for path in iter_test_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if predicate(tree) and needs not in module_marks(path):
            missing.append(path.relative_to(TESTS).as_posix())
    return missing


def test_module_marks_reads_single_and_list_forms(tmp_path: Path) -> None:
    single = tmp_path / "single.py"
    single.write_text("import pytest\npytestmark = pytest.mark.linux_only\n", encoding="utf-8")
    listed = tmp_path / "listed.py"
    listed.write_text(
        "import pytest\n"
        "pytestmark = [pytest.mark.asyncio, pytest.mark.windows_only, pytest.mark.skipif(True)]\n",
        encoding="utf-8",
    )
    annotated = tmp_path / "annotated.py"
    annotated.write_text(
        "import pytest\npytestmark: tuple = (pytest.mark.linux_only,)\n", encoding="utf-8"
    )
    plain = tmp_path / "plain.py"
    plain.write_text("import pytest\n", encoding="utf-8")
    assert module_marks(single) == {"linux_only"}
    assert module_marks(listed) == {"asyncio", "windows_only", "skipif"}
    assert module_marks(annotated) == {"linux_only"}
    assert module_marks(plain) == frozenset()


def test_module_marks_ignores_item_marks(tmp_path: Path) -> None:
    source = tmp_path / "items.py"
    source.write_text(
        "import pytest\n"
        "@pytest.mark.linux_only\n"
        "def test_a() -> None: ...\n"
        "@pytest.mark.windows_only\n"
        "class TestB:\n"
        "    @pytest.mark.linux_only\n"
        "    def test_c(self) -> None: ...\n",
        encoding="utf-8",
    )
    assert module_marks(source) == frozenset()


def test_linux_dependent_files_are_marked() -> None:
    assert unmarked("linux_only", needs_linux) == []


def test_windows_dependent_files_are_marked() -> None:
    assert unmarked("windows_only", needs_windows) == []


def test_pending_paths_exist() -> None:
    assert [path for path in WINDOWS_PENDING if not (TESTS / path).is_file()] == []


def test_pending_names_a_task() -> None:
    bad = {
        path: task
        for path, task in WINDOWS_PENDING.items()
        if not re.fullmatch(r"W\d+", task) or not 2 <= int(task[1:]) <= 17
    }
    assert bad == {}


def test_windows_pending_markers_name_a_task() -> None:
    bad: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if "windows-pending:" in line and not re.search(r"windows-pending: W\d+\b", line):
                bad.append(f"{path.relative_to(SRC).as_posix()}:{number}")
    assert bad == []


@pytest.mark.parametrize(
    ("module", "expected"),
    [
        ("zerknij.platform.windows", False),
        ("zerknij.platform.windows.clock", False),
        ("zerknij.platform.windows.stats_logic", False),
        ("zerknij.platform.windows.stats", True),
        ("zerknij.platform.linux.stats", False),
    ],
)
def test_windows_adapter_modules_are_recognised(module: str, expected: bool) -> None:
    assert is_windows_adapter(module) is expected


def test_nothing_pending_on_windows() -> None:
    """The port is done (W18): every test file runs on Windows, and no source line waits for a
    Windows task."""
    assert WINDOWS_PENDING == {}
    pending = [
        path.relative_to(SRC).as_posix()
        for path in sorted(SRC.rglob("*.py"))
        if "windows-pending:" in path.read_text(encoding="utf-8")
    ]
    assert pending == []
