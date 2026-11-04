"""Neutral identity of the current login (the quit marker names one login)."""

import sys


def current_login() -> str | None:
    """A string naming this login (another login gives another string); `None` when it cannot
    be told. Windows: the session id and its logon time; Linux: always `None` (nothing there
    writes a quit marker)."""
    if sys.platform == "win32":
        from zerknij.platform.windows import login

        return login.current_login()
    return None
