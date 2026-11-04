"""The current Linux login: the user's graphical logind session and its start time.

`loginctl` is run (synchronously, with a short timeout) because `current_login()` is also called
on the event loop, where an async DBus round trip is not an option. Nothing from logind is logged
beyond the exception class or the exit code.
"""

import sys

assert sys.platform == "linux"

import os
import re
import subprocess
from collections.abc import Callable

import structlog

log = structlog.get_logger(__name__)

LOGINCTL_TIMEOUT_S = 2
_SESSION_ID = re.compile(r"[A-Za-z0-9_-]+")
_DIGITS = re.compile(r"[0-9]+")


class _QueryError(Exception):
    """A `loginctl` call that gave no usable answer; the message is safe to log."""


def _ask(run: Callable[..., subprocess.CompletedProcess[str]], *args: str) -> str:
    env = {**os.environ, "LC_ALL": "C"}
    try:
        result = run(
            ["loginctl", *args],
            capture_output=True,
            text=True,
            check=False,
            timeout=LOGINCTL_TIMEOUT_S,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise _QueryError(type(exc).__name__) from None
    if result.returncode != 0:
        raise _QueryError(f"exit {result.returncode}")
    return result.stdout.strip()


def current_login(
    *,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    uid: int | None = None,
) -> str | None:
    """`"<session id>-<start timestamp>"` of this user's graphical session; `None` when there is
    none or logind cannot be asked.

    `Display` of the logind user is the graphical session; its `TimestampMonotonic` (microseconds
    since boot) tells a new login from an earlier one under the same id.
    """
    user = str(os.getuid() if uid is None else uid)
    try:
        session = _ask(run, "show-user", user, "-p", "Display", "--value")
        if not session:
            return None  # no graphical session: not a failure
        if not _SESSION_ID.fullmatch(session):
            raise _QueryError("bad session id")
        timestamp = _ask(run, "show-session", session, "-p", "TimestampMonotonic", "--value")
        if not (timestamp.isascii() and _DIGITS.fullmatch(timestamp)):
            raise _QueryError("bad timestamp")
    except _QueryError as exc:
        log.warning("login_query_failed", error=str(exc))
        return None
    return f"{session}-{timestamp}"
