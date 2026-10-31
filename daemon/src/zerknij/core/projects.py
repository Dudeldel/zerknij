"""The project of an agent session (Claude Code, Codex) from its working directory."""

import os
from pathlib import PurePath


def project_name(cwd: str) -> str:
    """Project name: the directory with `.git` (a directory or a file) closest to `cwd`.

    With no match, with a nonexistent or relative path and no permissions: the last component of
    `cwd`. Does not raise exceptions and does not start subprocesses.
    """
    path = PurePath(cwd)  # this system's paths: the agents run on the same machine
    if path.is_absolute():
        for directory in (path, *path.parents):
            # `os.path.lexists` returns False also on missing permissions and NUL characters in the
            # path.
            if os.path.lexists(directory / ".git"):
                return directory.name or "/"
    return path.name or cwd
