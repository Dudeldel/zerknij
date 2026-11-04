"""Neutral identity of the current login (the quit marker names one login)."""

import sys


def current_login() -> str | None:
    """A string naming this login (another login gives another string); `None` when it cannot
    be told. Windows: the session id and its logon time; Linux: the graphical logind session
    and its start time; other systems: `None`."""
    if sys.platform == "win32":
        from zerknij.platform.windows import login

        return login.current_login()
    if sys.platform.startswith("linux"):
        from zerknij.platform.linux import login as linux_login

        return linux_login.current_login()
    return None
