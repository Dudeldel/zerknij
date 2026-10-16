"""The browser module's parts of a daemon built by `make_daemon`."""

from zerknij.app import Daemon
from zerknij.modules.browser.hub import BrowserHub


def browser_hub(daemon: Daemon) -> BrowserHub:
    """The Chrome hub of the built browser module."""
    (hub,) = daemon.module("browser").hubs
    assert isinstance(hub, BrowserHub)
    return hub
