"""OS-specific code lives only in `zerknij.platform` (issue #19).

`ALLOWED` lists today's offenders outside `src/zerknij/platform/`. Every task of part A removes
the entries its move made obsolete; the test fails on a new violation and on a stale entry alike,
so the list can only shrink until it is empty.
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

# {path relative to src/zerknij: violations as reported by `find_violations`}
ALLOWED: dict[str, set[str]] = {
    "doctor.py": {'"/dev/ttyACM\\d+"', '"systemctl"', "import dbus_fast", "os.getuid"},
    "doctor_desktop.py": {'"systemctl"', "import dbus_fast", "os.killpg"},
    "integrations/ccusage.py": {"os.killpg"},
    "integrations/dbus_util.py": {"import dbus_fast"},
    "integrations/git.py": {"os.killpg"},
    "integrations/gnome_screensaver.py": {"import dbus_fast"},
    "integrations/launcher.py": {'"systemd-run"', "import ctypes"},
    "integrations/logind.py": {"import dbus_fast"},
    "integrations/mpris.py": {"import dbus_fast"},
    "integrations/pactl.py": {'"pactl"'},
    "integrations/procs.py": {'"/proc"', '"pgrep"', "os.getuid"},
    "integrations/sysstats.py": {'"/proc"', "os.statvfs"},
    "integrations/terminal.py": {'"gnome-terminal"', "os.getuid"},
    "legacy.py": {'"systemctl"'},
    "service_unit.py": {'"systemctl"'},
    "sources/discord.py": {'"/proc"', "import dbus_fast"},
    "sources/discord_logic.py": {"import dbus_fast"},
    "sources/media.py": {"import dbus_fast"},
    "sources/session.py": {"import dbus_fast", "os.getuid"},
    "sources/system.py": {"os.sysconf"},
    "usblink/port.py": {"import fcntl", "import termios"},
}


def find_violations(source: str) -> set[str]:
    """Violations in one module: `import <module>`, `os.<attr>` and `"<string>"`."""
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in FORBIDDEN_MODULES:
                    found.add(f"import {top}")
        elif isinstance(node, ast.ImportFrom) and node.module is not None and node.level == 0:
            top = node.module.split(".")[0]
            if top in FORBIDDEN_MODULES:
                found.add(f"import {top}")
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
