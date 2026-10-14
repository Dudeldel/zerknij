"""OS-specific code lives only in `zerknij.platform` (issue #19).

Outside `src/zerknij/platform/` consumers get capabilities through `Platform`: from
`zerknij.platform.linux` only `linux_platform` may be imported, and nothing from its submodules.
`ALLOWED` lists accepted offenders and stays empty; the test fails on a stale entry too.
"""

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "zerknij"

FORBIDDEN_MODULES = frozenset({"dbus_fast", "termios", "fcntl", "ctypes", "pwd", "grp"})
FORBIDDEN_OS_ATTRS = frozenset({"killpg", "setsid", "getuid", "statvfs", "sysconf", "getpgid"})
FORBIDDEN_PREFIXES = ("/proc", "/sys/", "/dev/tty")
FORBIDDEN_COMMANDS = frozenset(
    {"systemctl", "systemd-run", "pactl", "pgrep", "gnome-terminal", "journalctl"}
)

LINUX_PACKAGE = "zerknij.platform.linux"
LINUX_PUBLIC = frozenset({"linux_platform"})

# {path relative to src/zerknij: violations as reported by `find_violations`}
ALLOWED: dict[str, set[str]] = {}


def _is_linux_module(module: str) -> bool:
    return module == LINUX_PACKAGE or module.startswith(f"{LINUX_PACKAGE}.")


def find_violations(source: str) -> set[str]:
    """Violations in one module: imports, `os.<attr>` and `"<string>"`."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_MODULES:
                    found.add(f"import {top}")
                if _is_linux_module(alias.name):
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
            elif node.module == "zerknij.platform" and any(
                alias.name == "linux" for alias in node.names
            ):
                found.add("from zerknij.platform import linux")
            elif node.module == "os":
                found.update(
                    f"os.{alias.name}" for alias in node.names if alias.name in FORBIDDEN_OS_ATTRS
                )
        elif (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "os"
            and node.attr in FORBIDDEN_OS_ATTRS
        ):
            found.add(f"os.{node.attr}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
            if value.startswith(FORBIDDEN_PREFIXES) or value in FORBIDDEN_COMMANDS:
                found.add(f'"{value}"')
    return found


def scan_sources() -> dict[str, set[str]]:
    violations: dict[str, set[str]] = {}
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC)
        if relative.parts[0] == "platform":
            continue
        found = find_violations(path.read_text(encoding="utf-8"))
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
