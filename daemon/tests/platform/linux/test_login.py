"""The Linux login identity (`platform.linux.login`) with a fake `loginctl`."""

import subprocess
from collections.abc import Sequence
from typing import Any

import pytest
from structlog.testing import capture_logs

from zerknij.platform import login as neutral_login
from zerknij.platform.linux import login as login_module

pytestmark = pytest.mark.linux_only


class FakeLoginctl:
    """Answers `show-user` and `show-session` from a table; records the calls."""

    def __init__(self, answers: dict[tuple[str, ...], subprocess.CompletedProcess[str]]) -> None:
        self.answers = answers
        self.calls: list[tuple[Sequence[str], dict[str, Any]]] = []

    def __call__(self, command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, kwargs))
        return self.answers[tuple(command)]


def done(stdout: str = "", returncode: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], returncode, stdout, "")


USER = ("loginctl", "show-user", "1234", "-p", "Display", "--value")


def session(identifier: str) -> tuple[str, ...]:
    return ("loginctl", "show-session", identifier, "-p", "TimestampMonotonic", "--value")


def test_login_from_display_session() -> None:
    run = FakeLoginctl({USER: done("c2\n"), session("c2"): done("37140134\n")})
    assert login_module.current_login(run=run, uid=1234) == "c2-37140134"
    assert [tuple(call[0]) for call in run.calls] == [USER, session("c2")]
    for _, kwargs in run.calls:
        assert kwargs["timeout"] == 2
        assert kwargs["check"] is False
        assert kwargs["text"] is True
        assert kwargs["capture_output"] is True
        assert kwargs["env"]["LC_ALL"] == "C"


def test_same_output_same_identity_and_new_login_differs() -> None:
    first = FakeLoginctl({USER: done("2\n"), session("2"): done("100\n")})
    again = FakeLoginctl({USER: done("2\n"), session("2"): done("100\n")})
    other_id = FakeLoginctl({USER: done("3\n"), session("3"): done("100\n")})
    other_time = FakeLoginctl({USER: done("2\n"), session("2"): done("101\n")})
    identity = login_module.current_login(run=first, uid=1234)
    assert identity == login_module.current_login(run=again, uid=1234)
    assert identity != login_module.current_login(run=other_id, uid=1234)
    assert identity != login_module.current_login(run=other_time, uid=1234)


def test_uid_defaults_to_the_current_user(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login_module.os, "getuid", lambda: 4321)
    seen: list[Sequence[str]] = []

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        return done("")

    assert login_module.current_login(run=run) is None
    assert [tuple(c) for c in seen] == [
        ("loginctl", "show-user", "4321", "-p", "Display", "--value")
    ]


def test_uid_zero_is_not_replaced() -> None:
    seen: list[Sequence[str]] = []

    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(command)
        return done("")

    assert login_module.current_login(run=run, uid=0) is None
    assert seen[0][2] == "0"


def test_no_display_session() -> None:
    run = FakeLoginctl({USER: done("\n")})
    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert len(run.calls) == 1  # no session to ask about
    assert logs == []  # a text-only login is not a failure


def test_loginctl_missing() -> None:
    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        raise FileNotFoundError("loginctl")

    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert [(e["event"], e["error"]) for e in logs] == [("login_query_failed", "FileNotFoundError")]


@pytest.mark.parametrize("failing", ["user", "session"])
def test_loginctl_fails(failing: str) -> None:
    run = FakeLoginctl(
        {
            USER: done("2\n", 1 if failing == "user" else 0),
            session("2"): done("5\n", 1 if failing == "session" else 0),
        }
    )
    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert [(e["event"], e["error"]) for e in logs] == [("login_query_failed", "exit 1")]


@pytest.mark.parametrize("failing", ["user", "session"])
def test_timeout(failing: str) -> None:
    def run(command: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if failing == "session" and command[1] == "show-user":
            return done("2\n")
        raise subprocess.TimeoutExpired(command, 2)

    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert [(e["event"], e["error"]) for e in logs] == [("login_query_failed", "TimeoutExpired")]


@pytest.mark.parametrize("value", ["", "n/a", "12x", "-5", "1.5", "١٢"])
def test_bad_timestamp(value: str) -> None:
    run = FakeLoginctl({USER: done("2\n"), session("2"): done(value + "\n")})
    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert [e["event"] for e in logs] == ["login_query_failed"]
    assert not value or value not in str(logs)  # no loginctl output in the log


@pytest.mark.parametrize("value", ["a b", "../x", "2\n3"])
def test_bad_session_id(value: str) -> None:
    run = FakeLoginctl({USER: done(value + "\n")})
    with capture_logs() as logs:
        assert login_module.current_login(run=run, uid=1234) is None
    assert [e["event"] for e in logs] == ["login_query_failed"]
    assert len(run.calls) == 1


def test_neutral_dispatch_reaches_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(login_module, "current_login", lambda **_: "2-9")
    assert neutral_login.current_login() == "2-9"


def test_guard_blocks_real_loginctl() -> None:
    result = subprocess.run(
        ["loginctl", "show-user", "1", "-p", "Display", "--value"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 97
    assert "zerknij-test-guard" in result.stderr


def test_default_run_hits_the_guard_and_gives_none() -> None:
    with capture_logs() as logs:
        assert login_module.current_login() is None
    assert [(e["event"], e["error"]) for e in logs] == [("login_query_failed", "exit 97")]
