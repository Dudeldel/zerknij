"""Hook forwarder scripts on Linux: a `sh` script with `curl`, run by its path."""

import sys

assert sys.platform == "linux"

import shlex
from pathlib import Path


def script_name(stem: str) -> str:
    return f"{stem}.sh"


def forwarder_script(
    token_file: Path,
    url: str,
    *,
    title: str,
    braces_for: str | None = None,
    braces_note: str | None = None,
) -> str:
    token = shlex.quote(str(token_file))
    curl = (
        # `-q` (first option) skips ~/.curlrc, and `--noproxy '*'` skips proxies from environment
        # variables: the hook body (prompt, tool input and output) and the token go only to the
        # daemon.
        "curl -q --noproxy '*' -s -m 1 -X POST"
        f' -H "Authorization: Bearer $(cat {token} 2>/dev/null)"'
        " -H 'Content-Type: application/json' --data-binary @- "
        f"{shlex.quote(url)} >/dev/null 2>&1"
    )
    if braces_for is None:
        return f"#!/bin/sh\n# {title}\n{curl}; exit 0\n"
    note = f"# {braces_note}\n" if braces_note else ""
    return (
        f"#!/bin/sh\n# {title}\n{curl}\n{note}"
        f"if [ \"$1\" = {shlex.quote(braces_for)} ]; then printf '{{}}\\n'; fi\n"
        "exit 0\n"
    )


def hook_command(script: Path, *args: str) -> str:
    return " ".join(shlex.quote(part) for part in (str(script), *args))


def native_hook_command(script: Path, *args: str) -> str:
    """The system's own shell is `sh` too."""
    return hook_command(script, *args)


def required_programs() -> tuple[str, ...]:
    return ("curl",)
