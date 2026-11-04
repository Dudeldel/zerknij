"""`health` → what the tray icon shows."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from zerknij.core.store import NOT_YET_READ, RESTORED
from zerknij.core.topics import ErrorKind, TopicError, TopicStatus
from zerknij.modules.tray.view import TrayIcons, default_icons, errors_phrase, tray_state
from zerknij.platform.tray import TrayState
from zerknij.sources.health import (
    DaemonHealth,
    DisplayUsbHealth,
    HealthData,
    SourceHealth,
)

ICONS = TrayIcons(ok=Path("/icons/ok.ico"), error=Path("/icons/error.ico"))
NOW = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
LABELS = {"weather": "Pogoda", "chat": "Google (chat)", "session": "Sesja"}


def _label(topic: str) -> str:
    return LABELS.get(topic, topic)


def _ok() -> SourceHealth:
    return SourceHealth(status=TopicStatus.OK, last_ok_at=NOW, error=None)


def _error() -> SourceHealth:
    error = TopicError(kind=ErrorKind.UNAVAILABLE, message="Brak połączenia", since=NOW)
    return SourceHealth(status=TopicStatus.ERROR, last_ok_at=None, error=error)


def _stale(message: str) -> SourceHealth:
    error = TopicError(kind=ErrorKind.UNAVAILABLE, message=message, since=NOW)
    return SourceHealth(status=TopicStatus.STALE, last_ok_at=NOW, error=error)


def _health(
    display: DisplayUsbHealth, sources: dict[str, SourceHealth] | None = None
) -> dict[str, Any]:
    data = HealthData(
        daemon=DaemonHealth(version="1.0", started_at=NOW),
        session_detection={},
        extensions={},
        display_usb=display,
        sources=sources if sources is not None else {"session": _ok()},
    )
    return data.model_dump(mode="json")


def _state(health: dict[str, Any] | None) -> TrayState:
    return tray_state(health, label=_label, icons=ICONS)


def test_before_health() -> None:
    assert _state(None) == TrayState(ICONS.ok, "Zerknij: uruchamianie", ())


def test_connected_display_no_errors() -> None:
    health = _health(DisplayUsbHealth(state="connected", port="COM5", firmware="abc", since=NOW))
    assert _state(health) == TrayState(
        ICONS.ok, "Zerknij: ekran podłączony", ("Ekran: podłączony (COM5)",)
    )


def test_searching_display() -> None:
    health = _health(DisplayUsbHealth(state="searching"))
    assert _state(health) == TrayState(
        ICONS.ok, "Zerknij: ekran niepodłączony", ("Ekran: niepodłączony",)
    )


def test_disabled_display() -> None:
    health = _health(DisplayUsbHealth(state="disabled"))
    assert _state(health) == TrayState(ICONS.ok, "Zerknij: ekran wyłączony", ("Ekran: wyłączony",))


def test_permission_problem_is_an_error() -> None:
    health = _health(DisplayUsbHealth(state="searching", problem="permission"))
    assert _state(health) == TrayState(
        ICONS.error, "Zerknij: problem z ekranem, 1 błąd", ("Ekran: brak dostępu do portu",)
    )


def test_version_problem_is_an_error() -> None:
    health = _health(DisplayUsbHealth(state="searching", port="COM5", problem="version"))
    assert _state(health) == TrayState(
        ICONS.error,
        "Zerknij: problem z ekranem, 1 błąd",
        ("Ekran: nieobsługiwana wersja firmware",),
    )


def test_error_lines_use_labels_in_order() -> None:
    sources = {
        "session": _ok(),
        "weather": _error(),
        "clock": _ok(),
        "chat": _error(),
        "custom": _error(),
    }
    health = _health(DisplayUsbHealth(state="searching", problem="permission"), sources)
    assert _state(health) == TrayState(
        ICONS.error,
        "Zerknij: problem z ekranem, 4 błędy",
        (
            "Ekran: brak dostępu do portu",
            "Pogoda: błąd",
            "Google (chat): błąd",
            "custom: błąd",
        ),
    )


@pytest.mark.parametrize(
    ("count", "phrase"),
    [
        (1, "1 błąd"),
        (2, "2 błędy"),
        (4, "4 błędy"),
        (5, "5 błędów"),
        (12, "12 błędów"),
        (22, "22 błędy"),
    ],
)
def test_tooltip_counts_and_plurals(count: int, phrase: str) -> None:
    assert errors_phrase(count) == phrase
    sources = {f"topic{i}": _error() for i in range(count)}
    health = _health(DisplayUsbHealth(state="connected", port="COM5"), sources)
    state = _state(health)
    assert state.tooltip == f"Zerknij: ekran podłączony, {phrase}"
    assert len(state.lines) == count + 1


def test_icon_paths() -> None:
    working = _health(DisplayUsbHealth(state="searching"))
    failing = _health(DisplayUsbHealth(state="searching"), {"weather": _error()})
    assert _state(working).icon == ICONS.ok
    assert _state(failing).icon == ICONS.error


def test_default_icons_exist() -> None:
    icons = default_icons()
    assert icons.ok.name == "ok.ico"
    assert icons.error.name == "error.ico"
    for path in (icons.ok, icons.error):
        assert path.is_file()
        assert path.read_bytes()[:4] == b"\x00\x00\x01\x00"  # ICONDIR, type 1 (icon)


def test_not_yet_read_is_not_an_error() -> None:
    error = TopicError(kind=ErrorKind.UNAVAILABLE, message=NOT_YET_READ, since=NOW)
    unread = SourceHealth(status=TopicStatus.ERROR, last_ok_at=None, error=error)
    health = _health(DisplayUsbHealth(state="searching"), {"weather": unread})
    assert _state(health) == TrayState(
        ICONS.ok, "Zerknij: ekran niepodłączony", ("Ekran: niepodłączony",)
    )


def test_restored_stale_is_not_an_error() -> None:
    health = _health(DisplayUsbHealth(state="searching"), {"weather": _stale(RESTORED)})
    assert _state(health) == TrayState(
        ICONS.ok, "Zerknij: ekran niepodłączony", ("Ekran: niepodłączony",)
    )


def test_stale_after_failure_is_an_error() -> None:
    sources = {"weather": _stale("Pogoda: HTTP 500"), "chat": _ok()}
    health = _health(DisplayUsbHealth(state="searching"), sources)
    assert _state(health) == TrayState(
        ICONS.error,
        "Zerknij: ekran niepodłączony, 1 błąd",
        ("Ekran: niepodłączony", "Pogoda: błąd"),
    )
