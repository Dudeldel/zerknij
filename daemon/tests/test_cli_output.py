"""The CLI's output survives an encoding without the characters it prints (Windows writes a pipe in
the ANSI code page)."""

import os
import subprocess
import sys
from pathlib import Path


def test_unencodable_output_is_escaped_not_fatal(tmp_path: Path) -> None:
    env = {
        **os.environ,
        "PYTHONIOENCODING": "ascii",  # strict ASCII on both systems, like cp1250 for `✔`
        "ZERKNIJ_CONFIG_DIR": str(tmp_path / "config"),
        "ZERKNIJ_STATE_DIR": str(tmp_path / "state"),
        "CODEX_HOME": str(tmp_path / "codex"),
    }
    done = subprocess.run(
        [sys.executable, "-m", "zerknij", "codex-hooks", "uninstall"],
        capture_output=True,
        env=env,
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.decode("ascii").startswith(r"Brak hook\xf3w Zerknij w ")
