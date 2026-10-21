"""The Google module in the whole daemon: topics, accounts, HTTP clients, reminders, lock."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.chat import FakeChatApi, iso, membership
from tests.helpers.chat import message as chat_message
from tests.helpers.chat import space as chat_space
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.google import token_info
from tests.helpers.tasks import task, task_list
from tests.helpers.wait import wait_until
from tests.test_app import AUTH, NO_BUS, RecordingFactory, make_daemon, status
from zerknij.app import Daemon
from zerknij.core.topics import ErrorKind, TopicStatus
from zerknij.modules import google
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_CHAT,
    SCOPES_IDENTITY,
    write_token_file,
)
from zerknij.modules.google.calendar import EVENTS_URL, CalendarSource
from zerknij.modules.google.config import (
    CalendarConfig,
    ChatConfig,
    GoogleAccountConfig,
    GoogleAccountName,
    TasksConfig,
)
from zerknij.modules.google.tasks import API as TASKS_API

pytestmark = pytest.mark.linux_only

GOOGLE_EMAIL = "a@example.com"  # address from the synthetic token (`tests.helpers.google`)
PRIVATE_EMAIL = "b@example.com"
GOOGLE_TOPICS = ("calendar", "chat", "tasks")
ALL_GOOGLE_SCOPES = sorted({*SCOPES_IDENTITY, SCOPE_CALENDAR, *SCOPES_CHAT, SCOPE_TASKS})


def google_sections(*, tasks_account: GoogleAccountName = "work") -> dict[str, Any]:
    accounts = {"work": GoogleAccountConfig(email=GOOGLE_EMAIL)}
    if tasks_account == "private":
        accounts["private"] = GoogleAccountConfig(email=PRIVATE_EMAIL)
    return {
        "google": {"accounts": accounts},
        "calendar": CalendarConfig(),
        "chat": ChatConfig(),
        "tasks": TasksConfig(account=tasks_account),
    }


@pytest.fixture
def google_config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    return config_dir


class RecordedAccounts:
    """Replacement for the module's `GoogleAccount` that remembers the accounts it created."""

    def __init__(self) -> None:
        self.created: list[GoogleAccount] = []

    def __call__(self, *args: Any, **kwargs: Any) -> GoogleAccount:
        account = GoogleAccount(*args, **kwargs)
        self.created.append(account)
        return account


def calendar_source(daemon: Daemon) -> CalendarSource | None:
    """The module's calendar source; `None` without it (also without the module)."""
    try:
        sources = daemon.module("google").sources
    except KeyError:
        return None
    return next((s for s in sources if isinstance(s, CalendarSource)), None)


def disabled_reason(daemon: Daemon, topic: str) -> str | None:
    state = daemon.store.get(topic)
    assert state is not None
    if state.status != TopicStatus.DISABLED:
        return None
    assert state.error is not None
    return state.error.message


async def test_without_google_sections_topics_are_disabled_and_actions_missing(
    private_bus: str, tmp_path: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    with pytest.raises(KeyError):
        daemon.module("google")
    await daemon.start()
    try:
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.status == TopicStatus.DISABLED
            assert state.error is not None
            assert state.error.message == "Brak sekcji google w config.yaml"
    finally:
        await daemon.stop()
    names = daemon.registry.names()
    assert "chat.open" not in names
    assert not any(name.startswith("tasks.") for name in names)


async def test_google_without_token_files_starts_with_auth_errors(
    private_bus: str, tmp_path: Path, google_config_dir: Path
) -> None:
    await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    await daemon.start()
    try:

        def error_kind(topic: str) -> ErrorKind | None:
            state = daemon.store.get(topic)
            return None if state is None or state.error is None else state.error.kind

        await wait_until(
            lambda: all(error_kind(topic) == ErrorKind.AUTH for topic in GOOGLE_TOPICS),
            timeout=3,
        )
        for topic in GOOGLE_TOPICS:
            state = daemon.store.get(topic)
            assert state is not None and state.error is not None
            assert state.status == TopicStatus.ERROR
            assert "brak tokenu" in state.error.message

        def health_sources() -> dict[str, Any] | None:
            health = daemon.store.get("health")
            if health is None or health.data is None:
                return None
            sources: dict[str, Any] = health.data["sources"]
            return sources

        await wait_until(
            lambda: (
                (sources := health_sources()) is not None
                and all(sources[topic]["error"]["kind"] == "auth" for topic in GOOGLE_TOPICS)
            ),
            timeout=3,
        )
    finally:
        await daemon.stop()
    assert {"chat.open", "tasks.complete", "tasks.uncomplete"} <= set(daemon.registry.names())


async def test_each_google_topic_gets_its_own_http_client_closed_by_stop(
    private_bus: str, tmp_path: Path, google_config_dir: Path
) -> None:
    await export_desktop(private_bus)
    factory = RecordingFactory()
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        http_factory=factory,
        **google_sections(tasks_account="private"),
    )
    assert len(factory.clients) == 5  # calendar, chat, tasks, Claude limits and cover art
    assert len(set(map(id, factory.clients))) == 5
    await daemon.start()
    await daemon.stop()
    assert all(client.is_closed for client in factory.clients)


async def test_calendar_and_chat_share_one_google_account(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(google, "GoogleAccount", recorded)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **google_sections(tasks_account="private"))
    try:
        assert [account.name for account in recorded.created] == ["work", "private"]
        work, private = recorded.created
        assert work._email == GOOGLE_EMAIL
        assert work._token_path == google_config_dir / "google" / "token-work.json"
        assert private._token_path == google_config_dir / "google" / "token-private.json"
        calendar = calendar_source(daemon)
        assert calendar is not None
        assert calendar._client._account is work
    finally:
        daemon.db.close()


async def test_one_google_account_for_all_topics_on_work(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(google, "GoogleAccount", recorded)
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **google_sections())
    daemon.db.close()
    assert [account.name for account in recorded.created] == ["work"]


async def test_only_accounts_of_enabled_topics_are_created(
    tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded = RecordedAccounts()
    monkeypatch.setattr(google, "GoogleAccount", recorded)
    sections = google_sections(tasks_account="private")
    del sections["calendar"], sections["chat"]
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", **sections)
    try:
        assert [account.name for account in recorded.created] == ["private"]
        assert calendar_source(daemon) is None
        assert disabled_reason(daemon, "calendar") == "Brak sekcji google.calendar w config.yaml"
        assert disabled_reason(daemon, "chat") == "Brak sekcji google.chat w config.yaml"
        assert disabled_reason(daemon, "tasks") is None
        assert "chat.open" not in daemon.registry.names()
        assert "tasks.complete" in daemon.registry.names()
    finally:
        daemon.db.close()


def test_accounts_without_subsections_disable_each_topic_with_its_reason(
    tmp_path: Path, google_config_dir: Path
) -> None:
    accounts = {"work": GoogleAccountConfig(email=GOOGLE_EMAIL)}
    factory = RecordingFactory()
    daemon = make_daemon(
        NO_BUS, tmp_path / "state.db", http_factory=factory, google={"accounts": accounts}
    )
    try:
        assert daemon.module("google").sources == []
        for topic in GOOGLE_TOPICS:
            assert disabled_reason(daemon, topic) == f"Brak sekcji google.{topic} w config.yaml"
        names = set(daemon.registry.names())
        assert not {"chat.open", "tasks.complete", "tasks.uncomplete", "meet.join"} & names
        assert len(factory.clients) == 2  # Claude limits and cover art
    finally:
        daemon.db.close()


async def test_stop_closes_calendar_reminders(
    private_bus: str, tmp_path: Path, google_config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    await export_desktop(private_bus)
    closed: list[bool] = []
    real_close = CalendarSource.close

    def recording_close(source: CalendarSource) -> None:
        # The sources are already stopped when the reminder timers are cancelled.
        closed.append(all(task.done() for task in daemon.supervisor._tasks))
        real_close(source)

    # Before the build: the module's closer is the source's bound `close`.
    monkeypatch.setattr(CalendarSource, "close", recording_close)
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    assert calendar_source(daemon) is not None
    await daemon.start()
    await daemon.stop()
    assert closed == [True]


def meet_event(start: datetime) -> dict[str, Any]:
    return {
        "kind": "calendar#event",
        "id": "ev1",
        "status": "confirmed",
        "summary": "Spotkanie syntetyczne",
        "hangoutLink": "https://meet.google.com/aaa-bbbb-ccc",
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + timedelta(minutes=30)).isoformat()},
        "organizer": {"email": "boss@example.com", "displayName": "Szef"},
    }


def install_google_apis(router: respx.MockRouter) -> FakeChatApi:
    now = datetime.now(UTC)
    router.get(EVENTS_URL).mock(
        return_value=httpx.Response(
            200, json={"kind": "calendar#events", "items": [meet_event(now + timedelta(hours=2))]}
        )
    )
    router.get(f"{TASKS_API}/users/@me/lists").mock(
        return_value=httpx.Response(200, json={"items": [task_list("L1", "Praca")]})
    )
    router.get(f"{TASKS_API}/lists/L1/tasks").mock(
        return_value=httpx.Response(200, json={"items": [task("t1", "001"), task("t2", "002")]})
    )
    chat = FakeChatApi()
    chat.add_space(
        chat_space("S1", now - timedelta(minutes=1), name="Zespół"),
        last_read=iso(now - timedelta(hours=1)),
        messages=[chat_message("S1", "m1", now - timedelta(minutes=1))],
        members=[membership("S1", "users/2", "Nadawca")],
    )
    chat.install(router)
    return chat


async def test_google_topics_ok_and_redacted_with_counts_when_locked(
    private_bus: str,
    tmp_path: Path,
    google_config_dir: Path,
    respx_mock: respx.MockRouter,
) -> None:
    write_token_file(
        google_config_dir / "google" / "token-work.json", token_info(scopes=ALL_GOOGLE_SCOPES)
    )
    install_google_apis(respx_mock)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db", **google_sections())
    await daemon.start()
    try:
        await wait_until(
            lambda: all(status(daemon, topic) == TopicStatus.OK for topic in GOOGLE_TOPICS),
            timeout=5,
        )
        await wait_until(daemon.hub.active, timeout=3)
        url = f"http://127.0.0.1:{daemon.server.bound_port}/api/v1/state"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            async with http.get(url) as response:
                active = (await response.json())["topics"]
            desktop.session.set_locked(True)
            await wait_until(lambda: not daemon.hub.active(), timeout=3)
            async with http.get(url) as response:
                locked = (await response.json())["topics"]
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
    assert [event["id"] for event in active["calendar"]["data"]["events"]] == ["ev1"]
    assert active["chat"]["data"]["unread_total"] == 1
    assert [item["id"] for item in active["tasks"]["data"]["tasks"]] == ["L1/t1", "L1/t2"]
    assert {topic: locked[topic]["status"] for topic in GOOGLE_TOPICS} == dict.fromkeys(
        GOOGLE_TOPICS, "redacted"
    )
    assert locked["calendar"]["data"] == {"count": 1}
    assert locked["chat"]["data"] == {"count": 1}
    assert locked["tasks"]["data"] == {"count": 2}
