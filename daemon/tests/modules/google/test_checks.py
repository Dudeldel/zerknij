"""Google checks in `zerknij doctor` (spec §4.4) on `respx` and files in `tmp_path`."""

import shutil
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import respx

from tests.helpers import config as config_helper
from tests.helpers.doctor_lines import line, lines, name, names
from tests.helpers.google import EMAIL, FakeRefresh, token_info
from tests.helpers.platform import fake_platform
from tests.helpers.tasks import task_list
from tests.modules.google.test_app import meet_event
from tests.test_app import RecordingFactory
from zerknij import doctor, paths
from zerknij.core.checks import Check
from zerknij.logging_setup import masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_CHAT,
    SCOPES_IDENTITY,
    write_token_file,
)
from zerknij.modules.google.calendar import EVENTS_URL
from zerknij.modules.google.chat import API as CHAT_API
from zerknij.modules.google.chat import NO_CHAT_APP
from zerknij.modules.google.checks import google_checks
from zerknij.modules.google.config import (
    GOOGLE_SECTION,
    CalendarConfig,
    ChatConfig,
    GoogleAccountConfig,
    GoogleAccountName,
    GoogleSection,
    TasksConfig,
)
from zerknij.modules.google.tasks import API as TASKS_API

pytestmark = pytest.mark.linux_only

PRIVATE_EMAIL = "b@example.com"
ALL_SCOPES = sorted({*SCOPES_IDENTITY, SCOPE_CALENDAR, *SCOPES_CHAT, SCOPE_TASKS})
LISTS_URL = f"{TASKS_API}/users/@me/lists"
SPACES_URL = f"{CHAT_API}/spaces"
SECRET = "SEKRET-TRESC"


@pytest.fixture
def config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(directory))
    return directory


def make_config(
    *,
    calendar: bool = True,
    chat: bool = True,
    tasks: bool = True,
    tasks_account: GoogleAccountName = "work",
    lists: Any = "all",
) -> GoogleSection:
    accounts = {"work": GoogleAccountConfig(email=EMAIL)}
    if tasks_account == "private":
        accounts["private"] = GoogleAccountConfig(email=PRIVATE_EMAIL)
    config = config_helper.make_config(
        google={"accounts": accounts},
        calendar=CalendarConfig() if calendar else None,
        chat=ChatConfig() if chat else None,
        tasks=TasksConfig(account=tasks_account, lists=lists) if tasks else None,
    )
    google = config.section(GOOGLE_SECTION)
    assert google is not None
    return google


def install_client(account: str, mode: int = 0o600) -> Path:
    path = paths.google_client_file(account)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text('{"installed": {"client_id": "x"}}', encoding="utf-8")
    path.chmod(mode)
    return path


def install_token(account: str, email: str = EMAIL) -> None:
    write_token_file(paths.google_token_file(account), token_info(email=email, scopes=ALL_SCOPES))


def install_account(account: str, email: str = EMAIL) -> None:
    install_client(account)
    install_token(account, email)


def fake_accounts(
    google: GoogleSection, **kwargs: Any
) -> Callable[[GoogleAccountName], GoogleAccount]:
    """Accounts with a fake refresh (no token server) or `kwargs` for `GoogleAccount`."""

    def factory(name: GoogleAccountName) -> GoogleAccount:
        email = google.accounts[name].email
        return GoogleAccount(
            name,
            email,
            paths.google_token_file(name),
            mask=masker.add,
            unmask=masker.remove,
            **({"refresh": FakeRefresh()} | kwargs),
        )

    return factory


def mock_apis(router: respx.MockRouter) -> None:
    now = datetime.now(UTC)
    router.get(EVENTS_URL).mock(
        return_value=httpx.Response(
            200,
            json={
                "items": [
                    meet_event(now + timedelta(hours=1)),
                    meet_event(now + timedelta(hours=3)),
                ]
            },
        )
    )
    router.get(SPACES_URL).mock(
        return_value=httpx.Response(
            200, json={"spaces": [{"name": "spaces/A"}, {"name": "spaces/B"}, {"name": "spaces/C"}]}
        )
    )
    router.get(LISTS_URL).mock(
        return_value=httpx.Response(
            200, json={"items": [task_list("L1", "Praca"), task_list("L2", "Dom")]}
        )
    )


def by_name(checks: list[Check]) -> dict[str, Check]:
    found = names(checks)
    assert len(found) == len(set(found)), found
    return {name(check): check for check in checks}


async def test_without_google_sections_one_disabled_entry(config_dir: Path) -> None:
    google = GoogleSection(accounts={"work": GoogleAccountConfig(email=EMAIL)})
    checks = await google_checks(google, account_factory=fake_accounts(google))
    assert lines(checks) == [
        "✔ google: wyłączone (brak sekcji google.calendar, google.chat i google.tasks)"
    ]


async def test_all_ok(config_dir: Path, respx_mock: respx.MockRouter) -> None:
    install_account("work")
    mock_apis(respx_mock)
    config = make_config()
    factory = RecordingFactory()
    checks = await google_checks(
        config, http_factory=factory, account_factory=fake_accounts(config)
    )
    assert lines(checks) == [
        f"✔ google (work): {EMAIL}, uprawnienia: OK",
        "✔ kalendarz: 2 spotkań z Meet w ciągu 24 h",
        "✔ chat: 3 przestrzeni",
        "✔ tasks: 2 list",
    ]
    assert len(factory.clients) == 3
    assert all(client.is_closed for client in factory.clients)


async def test_two_accounts_each_checked(config_dir: Path, respx_mock: respx.MockRouter) -> None:
    install_account("work")
    install_account("private", PRIVATE_EMAIL)
    mock_apis(respx_mock)
    config = make_config(tasks_account="private")
    checks = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    assert names(checks) == [
        "google (work)",
        "google (private)",
        "kalendarz",
        "chat",
        "tasks",
    ]
    assert all(check.ok for check in checks)
    assert (
        line(by_name(checks)["google (private)"])
        == f"✔ google (private): {PRIVATE_EMAIL}, uprawnienia: OK"
    )


async def test_missing_client_file(config_dir: Path) -> None:
    install_token("work")
    config = make_config()
    factory = RecordingFactory()
    checks = await google_checks(
        config, http_factory=factory, account_factory=fake_accounts(config)
    )
    [check] = checks
    assert line(check).startswith("✘ google (work): ")
    assert str(paths.google_client_file("work")) in line(check)
    assert "docs/setup.md" in line(check)
    assert factory.clients == []


async def test_unreadable_client_file(config_dir: Path) -> None:
    (config_dir / "google").write_text("", encoding="utf-8")  # the client file's parent is a file
    config = make_config()
    [check] = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    path = paths.google_client_file("work")
    assert line(check) == f"✘ google (work): nieczytelny plik klienta OAuth {path}: Not a directory"


async def test_client_file_with_wrong_mode(config_dir: Path) -> None:
    install_token("work")
    path = install_client("work", mode=0o644)
    config = make_config()
    [check] = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    assert line(check).startswith("✘ google (work): ")
    assert f"chmod 600 {path}" in line(check)


async def test_account_failure_uses_source_failure_message(config_dir: Path) -> None:
    """The real refresh: a missing token file ends before it (no network)."""
    install_client("work")
    factory = RecordingFactory()
    google = make_config()
    accounts = fake_accounts(google, refresh=None)
    [check] = await google_checks(google, http_factory=factory, account_factory=accounts)
    assert (
        line(check)
        == "✘ google (work): Google (work): brak tokenu, uruchom zerknij auth google --account work"
    )
    assert factory.clients == []


async def test_failing_account_skips_only_its_topics(
    config_dir: Path, respx_mock: respx.MockRouter
) -> None:
    install_account("work")
    install_client("private")
    mock_apis(respx_mock)
    config = make_config(tasks_account="private")
    checks = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    assert [(name(check), check.ok) for check in checks] == [
        ("google (work)", True),
        ("google (private)", False),
        ("kalendarz", True),
        ("chat", True),
    ]


async def test_account_with_missing_scopes(config_dir: Path) -> None:
    install_client("work")
    write_token_file(
        paths.google_token_file("work"),
        token_info(scopes=sorted([*SCOPES_IDENTITY, SCOPE_CALENDAR])),
    )
    config = make_config()
    [check] = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    assert not check.ok
    assert "token bez wymaganych uprawnień" in line(check)


async def test_chat_404_points_to_chat_app(config_dir: Path, respx_mock: respx.MockRouter) -> None:
    install_account("work")
    mock_apis(respx_mock)
    respx_mock.get(SPACES_URL).mock(
        return_value=httpx.Response(404, json={"error": {"code": 404, "message": SECRET}})
    )
    config = make_config()
    checks = by_name(
        await google_checks(
            config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
        )
    )
    assert line(checks["chat"]) == f"✘ chat: {NO_CHAT_APP}"
    assert checks["kalendarz"].ok and checks["tasks"].ok


async def test_unknown_task_lists_named_with_available(
    config_dir: Path, respx_mock: respx.MockRouter
) -> None:
    install_account("work")
    mock_apis(respx_mock)
    config = make_config(lists=["Praca", "Zakupy", "Inne"])
    checks = by_name(
        await google_checks(
            config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
        )
    )
    assert line(checks["tasks"]) == "✘ tasks: nieznane listy: Zakupy, Inne; dostępne: Praca, Dom"


async def test_known_task_lists_are_ok(config_dir: Path, respx_mock: respx.MockRouter) -> None:
    install_account("work")
    mock_apis(respx_mock)
    config = make_config(lists=["Dom"])
    checks = by_name(
        await google_checks(
            config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
        )
    )
    assert line(checks["tasks"]) == "✔ tasks: 2 list"


async def test_topic_error_uses_source_failure_message_without_body(
    config_dir: Path, respx_mock: respx.MockRouter
) -> None:
    install_account("work")
    mock_apis(respx_mock)
    respx_mock.get(EVENTS_URL).mock(return_value=httpx.Response(500, text=SECRET))
    config = make_config()
    factory = RecordingFactory()
    checks = by_name(
        await google_checks(config, http_factory=factory, account_factory=fake_accounts(config))
    )
    assert line(checks["kalendarz"]) == "✘ kalendarz: Google Calendar: HTTP 500"
    assert all(SECRET not in line(check) for check in checks.values())
    assert all(client.is_closed for client in factory.clients)


async def test_disabled_topics_are_listed(config_dir: Path, respx_mock: respx.MockRouter) -> None:
    install_account("work")
    mock_apis(respx_mock)
    config = make_config(calendar=False, tasks=False)
    checks = await google_checks(
        config, http_factory=RecordingFactory(), account_factory=fake_accounts(config)
    )
    assert lines(checks) == [
        f"✔ google (work): {EMAIL}, uprawnienia: OK",
        "✔ kalendarz: wyłączony (brak sekcji google.calendar)",
        "✔ chat: 3 przestrzeni",
        "✔ tasks: wyłączony (brak sekcji google.tasks)",
    ]


async def test_run_checks_includes_google_after_atlassian(
    config_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (config_dir / "config.yaml").write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-google-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-google-session")
    monkeypatch.setattr(shutil, "which", lambda name: None)
    found = names(await doctor.run_checks())
    # The google module (here its line without the section) right after the atlassian one.
    assert found[found.index("moduł atlassian") + 1] == "moduł google"


async def test_without_secrets_google_is_still_checked(config_dir: Path) -> None:
    """secrets.yaml failed to load (`None`): Google keeps no secrets there, so it is built and
    checked as usual, not skipped with "pominięto: błąd secrets.yaml".
    """
    config = config_helper.make_config(
        google={"accounts": {"work": GoogleAccountConfig(email=EMAIL)}}
    )
    platform = fake_platform(launcher=cast(Any, object()))  # browser needs one; never launched
    checks, _ = await doctor.module_checks(config, None, platform, BUILTIN_MODULES)
    assert "✔ google: wyłączone (brak sekcji google.calendar, google.chat i google.tasks)" in lines(
        checks
    )
    assert [check for check in checks if name(check) == "moduł google"] == []
