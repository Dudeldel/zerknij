"""Rejestracja akcji meet.join w daemonie: wymaga tematu calendar i konta work (§9)."""

from pathlib import Path

from deskstation.config import CalendarConfig, GoogleAccountConfig, GoogleConfig
from tests.test_app import NO_BUS, PRIVATE_EMAIL, google_sections, make_daemon


def test_meet_join_registered_with_google_sections(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **google_sections())
    try:
        assert "meet.join" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_meet_join_absent_without_calendar(tmp_path: Path) -> None:
    sections = {**google_sections(), "calendar": None}
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **sections)
    try:
        assert "meet.join" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_meet_join_absent_without_work_account(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        google=GoogleConfig(accounts={"private": GoogleAccountConfig(email=PRIVATE_EMAIL)}),
        calendar=CalendarConfig(account="private"),
    )
    try:
        assert "meet.join" not in daemon.registry.names()
    finally:
        daemon.db.close()
