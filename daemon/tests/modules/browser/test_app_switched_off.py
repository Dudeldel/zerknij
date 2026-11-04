"""`browser: {enabled: false}`: the module and the modules that require its opener stay off."""

from pathlib import Path

import pytest

from tests.helpers.bitbucket_fixtures import CREDENTIALS as BITBUCKET_CREDENTIALS
from tests.helpers.bitbucket_fixtures import bitbucket_config
from tests.helpers.config import make_secrets
from tests.helpers.doctor_lines import line
from tests.helpers.jira_fixtures import CREDENTIALS as JIRA_CREDENTIALS
from tests.helpers.jira_fixtures import jira_config
from tests.helpers.mail import mail_config
from tests.modules.google.test_app import (
    google_config_dir,  # noqa: F401  (fixture: config dir without Google tokens)
    google_sections,
)
from tests.test_app import NO_BUS, WEATHER, make_daemon
from zerknij.app import Daemon
from zerknij.contracts.browser import URL_OPENER
from zerknij.core.topics import TopicStatus
from zerknij.modules import mail, weather
from zerknij.modules.macros.config import MacroConfig

pytestmark = pytest.mark.linux_only

OFF = {"enabled": False}
TABS_MACRO = MacroConfig.model_validate(
    {
        "id": "karty",
        "label": "Karty",
        "steps": [
            {
                "browser.tab_group": {
                    "title": "komunikacja",
                    "color": "blue",
                    "urls": ["https://chat.google.com/"],
                }
            },
            {"browser.tabs": {"tabs": ["https://mail.google.com/"]}},
            {"wait": {"seconds": 1}},
        ],
    }
)
SERVICE_REASON = "Wymaga UrlOpener z modułu browser, który jest wyłączony"


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


async def test_weather_only_with_browser_off_starts_without_the_browser(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS, tmp_path / "state.db", weather=WEATHER, browser=OFF, macros=[TABS_MACRO]
    )
    try:
        assert [m.id for m in daemon.resolution.enabled] == [
            "weather",
            "claude",
            "media",
            "mic",
            "system",
            "macros",
            "tray",
        ]
        assert disabled_reason(daemon, "messengers") == "Wyłączony w config.yaml (enabled: false)"
        assert "chrome" not in daemon.extensions
        assert URL_OPENER not in daemon.services
        assert "messengers.open" not in daemon.registry.names()
        # The macros run without `BrowserTabs`: `doctor` reports the browser steps.
        (tabs_line, _favorites) = [
            line for check in daemon.module("macros").checks for line in await check()
        ]
        assert (
            line(tabs_line)
            == "✘ makro karty: browser.tab_group: niedostępny; browser.tabs: niedostępny"
        )
        # Modules without their sections keep their own reasons.
        assert disabled_reason(daemon, "jira") == "Brak sekcji atlassian w config.yaml"
        assert disabled_reason(daemon, "calendar") == "Brak sekcji google w config.yaml"
        assert disabled_reason(daemon, "mail") == "Brak sekcji mail w config.yaml"
        # Parts that need nothing from the browser keep running.
        assert disabled_reason(daemon, "claude_usage") is None
        assert disabled_reason(daemon, "weather") is None
    finally:
        daemon.db.close()


@pytest.mark.usefixtures("google_config_dir")
def test_modules_that_require_the_opener_report_the_service_reason(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        browser=OFF,
        jira=jira_config(),
        bitbucket=bitbucket_config(),
        secrets=make_secrets(jira=JIRA_CREDENTIALS, bitbucket=BITBUCKET_CREDENTIALS),
        mail=mail_config(),
        **google_sections(),
    )
    try:
        for topic in ("jira", "bitbucket", "calendar", "chat", "tasks", "mail"):
            assert disabled_reason(daemon, topic) == SERVICE_REASON, topic
        assert "thunderbird" not in daemon.extensions
        names = daemon.registry.names()
        actions = ("jira.open", "bitbucket.open", "meet.join", "chat.open", "tasks.complete")
        for action in (*actions, "mail.open"):
            assert action not in names, action
        assert disabled_reason(daemon, "claude_sessions") is None
    finally:
        daemon.db.close()


def test_without_a_provider_the_reason_names_no_module(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        modules=[weather.MODULE, mail.MODULE],
        mail=mail_config(),
    )
    try:
        assert disabled_reason(daemon, "mail") == (
            "Wymaga UrlOpener, którego nie dostarcza żaden moduł"
        )
    finally:
        daemon.db.close()
