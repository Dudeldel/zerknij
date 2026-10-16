"""The macros module seen from a `Daemon`: its engine's `on_start` and the `macros` topic."""

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from zerknij.app import Daemon


def start_macros(daemon: "Daemon") -> None:
    """The module's `on_start` (the engine publishes the topic) for a daemon not started."""
    for hook in daemon.module("macros").on_start:
        hook()


def macros_info(daemon: "Daemon") -> list[dict[str, Any]]:
    state = daemon.store.get("macros")
    assert state is not None and state.data is not None
    macros: list[dict[str, Any]] = state.data["macros"]
    return macros


def macro_ids(daemon: "Daemon") -> list[str]:
    """Ids of the engine's macros in topic order (after `start_macros` or `Daemon.start`)."""
    return [item["id"] for item in macros_info(daemon)]


def macro_running(daemon: "Daemon", macro_id: str) -> bool:
    return any(item["id"] == macro_id and item["running"] for item in macros_info(daemon))
