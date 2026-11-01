"""Wizard steps shared by the modules (plan S21): the API token on request, extension lines."""

from pathlib import Path

import pytest

from tests.helpers.clock import FakeClock
from tests.helpers.extension import RecordingHub
from tests.helpers.setup_context import setup_context
from tests.test_app import TOKEN
from zerknij import paths
from zerknij.api.setup_steps import (
    ADDRESS_LABEL,
    TOKEN_BUTTON,
    TOKEN_LABEL,
    daemon_ws_url,
    extension_line,
    missing_extension_dir,
    not_running_line,
    show_api_token,
)
from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.i18n import Message
from zerknij.core.setup import CopyValue, StepOutcome
from zerknij.i18n import core_catalog

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


@pytest.fixture
def token_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "config"))
    path = paths.api_token_file()
    path.parent.mkdir()
    path.write_text(TOKEN + "\n", encoding="ascii")
    path.chmod(0o600)
    return path


async def test_show_api_token_gives_the_address_and_the_secret_token(token_file: Path) -> None:
    outcome = await show_api_token(setup_context("browser", client_url="http://127.0.0.1:18765"))
    assert outcome == StepOutcome(
        ok=True,
        values=(
            CopyValue(Message(ADDRESS_LABEL), "ws://127.0.0.1:18765"),
            CopyValue(Message(TOKEN_LABEL), TOKEN, secret=True),
        ),
    )
    # Never in a repr (what a log or a traceback would print).
    assert TOKEN not in repr(outcome)


async def test_a_missing_token_file_gives_doctors_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "none"))
    outcome = await show_api_token(setup_context("mail"))
    path = str(paths.api_token_file())
    assert outcome == StepOutcome(
        ok=False,
        lines=(Check("check_name.api_token", False, "check.token_missing", {"path": path}),),
    )


@pytest.fixture
def open_token_file(token_file: Path) -> Path:
    token_file.chmod(0o644)
    return token_file


@pytest.mark.usefixtures("open_token_file")
async def test_an_open_token_file_is_refused_without_its_content() -> None:
    outcome = await show_api_token(setup_context("mail"))
    assert outcome.ok is False
    assert outcome.values == ()
    (line,) = outcome.lines
    assert (line.name, line.code) == ("check_name.api_token", "check.message")
    assert TOKEN not in repr(outcome)


@pytest.mark.parametrize(
    ("client_url", "address"),
    [
        ("http://127.0.0.1:8765", "ws://127.0.0.1:8765"),
        ("http://[::1]:9000", "ws://[::1]:9000"),
        ("https://desk.example:443", "wss://desk.example:443"),
    ],
)
def test_the_daemon_address_as_the_extensions_take_it(client_url: str, address: str) -> None:
    """The options pages accept ws:// and wss:// addresses (`options_logic.js`)."""
    assert daemon_ws_url(client_url) == address


def test_texts_are_in_the_core_catalogs() -> None:
    for language in ("pl", "en"):
        catalog = core_catalog(language)
        assert catalog[TOKEN_BUTTON]
        assert catalog[TOKEN_LABEL]
        assert catalog[ADDRESS_LABEL]
    assert core_catalog("pl")[TOKEN_BUTTON] == "Pokaż token"
    assert core_catalog("en")[TOKEN_BUTTON] == "Show token"


# --- extension lines -----------------------------------------------------------------------------


def test_extension_line_reads_as_doctors() -> None:
    hub = RecordingHub(FakeClock(), name="chrome")
    since = hub.health().since
    assert since is not None
    assert extension_line(hub) == Check(
        "check_name.extension",
        False,
        "check.extension_disconnected",
        {"since": since.astimezone(TZ).strftime("%Y-%m-%d %H:%M")},
        name_params={"name": "chrome"},
    )


def test_not_running_line_gives_the_loaders_reason() -> None:
    reason = Message("disabled.no_capability", {"capability": "AppLauncher"})
    line = not_running_line(setup_context("browser", disabled=reason), restart_hint="x.hint")
    assert line == Check.from_message("check_name.module", False, reason, {"id": "browser"})


def test_a_switched_off_module_gets_the_hint() -> None:
    ctx = setup_context("browser", disabled=Message("disabled.switched_off"))
    line = not_running_line(ctx, restart_hint="browser.setup.connected.restart")
    assert line is not None
    assert (line.code, line.hint_code) == (
        "disabled.switched_off",
        "browser.setup.connected.restart",
    )


def test_no_line_while_the_module_runs_or_without_a_reason() -> None:
    assert not_running_line(setup_context("browser"), restart_hint="x.hint") is None


def test_a_missing_extensions_directory_is_a_failed_line(tmp_path: Path) -> None:
    missing = tmp_path / "extensions" / "chrome"
    assert missing_extension_dir(missing) == StepOutcome(
        ok=False,
        lines=(
            Check(
                "check_name.extensions_dir",
                False,
                "check.extensions_dir_missing",
                {"path": str(missing)},
            ),
        ),
    )
