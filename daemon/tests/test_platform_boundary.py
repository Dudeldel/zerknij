"""OS-specific code lives only in `zerknij.platform` (issue #19).

Outside `src/zerknij/platform/` consumers get capabilities through `Platform`: from
`zerknij.platform.linux` only `linux_platform` may be imported, and nothing from its submodules;
the same for `zerknij.platform.windows` and `windows_platform`. The modules that exist only on
Windows (`WINDOWS_MODULES`) may be imported only under `src/zerknij/platform/windows/`, wherever
else in the tree the import is.
`ALLOWED` lists accepted offenders and stays empty; the test fails on a stale entry too.
"""

import ast
from pathlib import Path, PurePosixPath

SRC = Path(__file__).resolve().parents[1] / "src" / "zerknij"

FORBIDDEN_MODULES = frozenset({"dbus_fast", "termios", "fcntl", "ctypes", "pwd", "grp"})
FORBIDDEN_OS_ATTRS = frozenset(
    {"killpg", "setsid", "getuid", "statvfs", "sysconf", "getpgid", "chmod", "fchmod", "lchmod"}
)
# Permission bits and `chmod` go through `zerknij.platform.private_files` (ACLs on Windows).
FORBIDDEN_STAT_ATTRS = frozenset({"S_IMODE"})
FORBIDDEN_METHODS = frozenset({"chmod"})
FORBIDDEN_PREFIXES = ("/proc", "/sys/", "/dev/tty")
FORBIDDEN_COMMANDS = frozenset(
    {"systemctl", "systemd-run", "pactl", "pgrep", "gnome-terminal", "journalctl"}
)

# Top-level modules that exist only on Windows, besides every `win32*` (win32api, win32con, ...).
WINDOWS_MODULES = frozenset(
    {
        "pywintypes",
        "ntsecuritycon",
        "pythoncom",
        "winrt",
        "comtypes",
        "pycaw",
        "psutil",
        "serial",
        "winreg",
        "msvcrt",
        "_winapi",
    }
)

LINUX_PACKAGE = "zerknij.platform.linux"
LINUX_PUBLIC = frozenset({"linux_platform"})
WINDOWS_PACKAGE = "zerknij.platform.windows"
WINDOWS_PUBLIC = frozenset({"windows_platform"})
WINDOWS_DIR = PurePosixPath("platform/windows")

# {path relative to src/zerknij: violations as reported by `find_violations`}
ALLOWED: dict[str, set[str]] = {}


def _is_linux_module(module: str) -> bool:
    return module == LINUX_PACKAGE or module.startswith(f"{LINUX_PACKAGE}.")


def _is_windows_package_module(module: str) -> bool:
    return module == WINDOWS_PACKAGE or module.startswith(f"{WINDOWS_PACKAGE}.")


def is_windows_module(top_level: str) -> bool:
    """Whether a top-level module name exists only on Windows."""
    return top_level.startswith("win32") or top_level in WINDOWS_MODULES


def find_windows_imports(source: str, relative: str) -> set[str]:
    """Windows-only imports in a module at `relative` (path in `src/zerknij`, POSIX form).

    Allowed only under `platform/windows/`; the scan covers the whole tree, `platform/*.py` and
    `platform/linux/` included.
    """
    if PurePosixPath(relative).is_relative_to(WINDOWS_DIR):
        return set()
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            names = [node.module]
        else:
            continue
        found.update(
            f"import {top}"
            for top in (name.split(".")[0] for name in names)
            if is_windows_module(top)
        )
    return found


def find_violations(source: str) -> set[str]:
    """Violations in one module: imports, `os.<attr>`, `stat.S_IMODE`, `<anything>.chmod(…)` and
    `"<string>"`.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_MODULES:
                    found.add(f"import {top}")
                if _is_linux_module(alias.name) or _is_windows_package_module(alias.name):
                    found.add(f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            top = node.module.split(".")[0]
            if top in FORBIDDEN_MODULES:
                found.add(f"import {top}")
            elif node.module == LINUX_PACKAGE:
                found.update(
                    f"from {LINUX_PACKAGE} import {alias.name}"
                    for alias in node.names
                    if alias.name not in LINUX_PUBLIC
                )
            elif _is_linux_module(node.module):
                found.add(f"from {node.module} import")
            elif node.module == WINDOWS_PACKAGE:
                found.update(
                    f"from {WINDOWS_PACKAGE} import {alias.name}"
                    for alias in node.names
                    if alias.name not in WINDOWS_PUBLIC
                )
            elif _is_windows_package_module(node.module):
                found.add(f"from {node.module} import")
            elif node.module == "zerknij.platform" and any(
                alias.name in ("linux", "windows") for alias in node.names
            ):
                found.update(
                    f"from zerknij.platform import {alias.name}"
                    for alias in node.names
                    if alias.name in ("linux", "windows")
                )
            elif node.module == "os":
                found.update(
                    f"os.{alias.name}" for alias in node.names if alias.name in FORBIDDEN_OS_ATTRS
                )
            elif node.module == "stat":
                found.update(
                    f"stat.{alias.name}"
                    for alias in node.names
                    if alias.name in FORBIDDEN_STAT_ATTRS
                )
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in FORBIDDEN_OS_ATTRS
        ):
            found.add(f"os.{node.attr}")
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "stat"
            and node.attr in FORBIDDEN_STAT_ATTRS
        ):
            found.add(f"stat.{node.attr}")
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in FORBIDDEN_METHODS
            and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "os")
        ):
            found.add(f".{node.func.attr}()")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value.startswith(FORBIDDEN_PREFIXES) or value in FORBIDDEN_COMMANDS:
                found.add(f'"{value}"')
    return found


def scan_sources() -> dict[str, set[str]]:
    violations: dict[str, set[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC)
        text = path.read_text(encoding="utf-8")
        found = find_windows_imports(text, relative.as_posix())
        if relative.parts[0] != "platform":
            found |= find_violations(text)
        if found:
            violations[relative.as_posix()] = found
    return violations


def test_allowed_is_empty() -> None:
    assert ALLOWED == {}


def test_os_specific_code_stays_in_platform() -> None:
    violations = scan_sources()
    new = {
        path: found - ALLOWED.get(path, set())
        for path, found in violations.items()
        if found - ALLOWED.get(path, set())
    }
    stale = {
        path: allowed - violations.get(path, set())
        for path, allowed in ALLOWED.items()
        if allowed - violations.get(path, set())
    }
    assert new == {}, "OS-specific code outside zerknij.platform"
    assert stale == {}, "stale ALLOWED entries: remove them"


def test_checker_finds_imports_os_calls_and_paths() -> None:
    source = (
        "import termios\n"
        "from dbus_fast.aio import MessageBus\n"
        "import os\n"
        "os.killpg(1, 2)\n"
        "STAT = '/proc/stat'\n"
        "CMD = ('systemctl', '--user')\n"
        # Prefix match is deliberate: anything under "/proc" counts, even a lookalike.
        "PREFIX_ONLY = '/procfs'\n"
    )
    assert find_violations(source) == {
        "import termios",
        "import dbus_fast",
        "os.killpg",
        '"/proc/stat"',
        '"systemctl"',
        '"/procfs"',
    }


def test_checker_ignores_neutral_code() -> None:
    source = (
        "import os\nos.environ.get('HOME')\nPATH = '/etc/udev/rules.d'\nCMD = 'systemctl-ish'\n"
    )
    assert find_violations(source) == set()


def test_checker_allows_only_linux_platform_from_the_linux_package() -> None:
    source = (
        "from zerknij.platform.linux import linux_platform\n"
        "from zerknij.platform import Platform\n"
        "from zerknij.platform.media import MediaControl\n"
    )
    assert find_violations(source) == set()


def test_checker_finds_linux_implementation_imports() -> None:
    source = (
        "from zerknij.platform.linux import linux_platform, LinuxLauncher\n"
        "from zerknij.platform.linux.media import LinuxMediaControl\n"
        "import zerknij.platform.linux.dbus\n"
        "import zerknij.platform.linux\n"
        "from zerknij.platform import Platform, linux\n"
    )
    assert find_violations(source) == {
        "from zerknij.platform.linux import LinuxLauncher",
        "from zerknij.platform.linux.media import",
        "import zerknij.platform.linux.dbus",
        "import zerknij.platform.linux",
        "from zerknij.platform import linux",
    }


def test_checker_finds_windows_imports_outside_platform_windows() -> None:
    source = (
        "import win32api\n"
        "import win32com.client\n"
        "from winrt.windows.media import control\n"
        "import psutil\n"
        "import serial.tools.list_ports\n"
        "from comtypes import CoInitialize\n"
        "import msvcrt, winreg, pythoncom, pywintypes, pycaw, _winapi, ntsecuritycon\n"
        "import os, json\n"
        "import zerknij.platform.windows_like\n"
    )
    expected = {
        "import win32api",
        "import win32com",
        "import winrt",
        "import psutil",
        "import serial",
        "import comtypes",
        "import msvcrt",
        "import winreg",
        "import pythoncom",
        "import pywintypes",
        "import pycaw",
        "import _winapi",
        "import ntsecuritycon",
    }
    for relative in ("platform/stats.py", "platform/linux/stats.py", "modules/system/source.py"):
        assert find_windows_imports(source, relative) == expected, relative
    for relative in ("platform/windows/stats.py", "platform/windows/sub/__init__.py"):
        assert find_windows_imports(source, relative) == set(), relative


def test_checker_allows_only_windows_platform_from_the_windows_package() -> None:
    allowed = (
        "from zerknij.platform.windows import windows_platform\n"
        "from zerknij.platform import Platform\n"
        "from zerknij.platform.clock import boot_monotonic\n"
    )
    assert find_violations(allowed) == set()
    source = (
        "from zerknij.platform.windows import windows_platform, WindowsLauncher\n"
        "from zerknij.platform.windows.media import WindowsMediaControl\n"
        "import zerknij.platform.windows.stats\n"
        "import zerknij.platform.windows\n"
        "from zerknij.platform import Platform, windows\n"
    )
    assert find_violations(source) == {
        "from zerknij.platform.windows import WindowsLauncher",
        "from zerknij.platform.windows.media import",
        "import zerknij.platform.windows.stats",
        "import zerknij.platform.windows",
        "from zerknij.platform import windows",
    }


def test_checker_finds_chmod_and_imode() -> None:
    source = (
        "import os, stat\n"
        "from pathlib import Path\n"
        "os.chmod('x', 0o600)\n"
        "os.fchmod(3, 0o600)\n"
        "MODE = stat.S_IMODE(0o100644)\n"
        "Path('x').chmod(0o600)\n"
    )
    assert find_violations(source) == {"os.chmod", "os.fchmod", "stat.S_IMODE", ".chmod()"}
    assert find_violations("from os import lchmod\nfrom stat import S_IMODE\n") == {
        "os.lchmod",
        "stat.S_IMODE",
    }
    assert find_violations("import os\nos.lchmod('x', 0o600)\npath.chmod\n") == {"os.lchmod"}
