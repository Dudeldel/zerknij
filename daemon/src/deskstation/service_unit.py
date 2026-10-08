"""Unit `systemd --user` daemona (spec §4.5)."""

import os
import subprocess
import sys
from pathlib import Path

UNIT_NAME = "deskstation.service"

TEMPLATE = """\
[Unit]
Description=Deskstation daemon
PartOf=graphical-session.target
After=graphical-session.target

[Service]
ExecStart={exec_start}
Restart=on-failure
RestartSec=3
RestartPreventExitStatus=2
TimeoutStopSec=10

[Install]
WantedBy=graphical-session.target
"""


def render_unit(executable: Path) -> str:
    return TEMPLATE.format(exec_start=f"{executable} run")


def unit_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "systemd" / "user" / UNIT_NAME


def daemon_executable() -> Path:
    return Path(sys.prefix) / "bin" / "deskstation"


def install_service() -> int:
    executable = daemon_executable()
    if not executable.exists():
        print(f"Brak {executable}; uruchom najpierw `uv sync` w katalogu projektu", file=sys.stderr)
        return 1
    path = unit_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_unit(executable), encoding="utf-8")
    except OSError as exc:
        print(f"Nie można zapisać {path}: {exc.strerror or exc}", file=sys.stderr)
        return 1
    commands = [
        ["systemctl", "--user", "daemon-reload"],
        ["systemctl", "--user", "enable", UNIT_NAME],
        ["systemctl", "--user", "restart", UNIT_NAME],
    ]
    for command in commands:
        joined = " ".join(command)
        try:
            result = subprocess.run(command, check=False)
        except OSError as exc:
            print(f"Nie można uruchomić `{joined}`: {exc.strerror or exc}", file=sys.stderr)
            return 1
        if result.returncode != 0:
            print(f"`{joined}` zakończyło się kodem {result.returncode}", file=sys.stderr)
            return 1
    print(f"Zainstalowano {path} i uruchomiono {UNIT_NAME}")
    return 0
