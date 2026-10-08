"""MailSource pod Supervisor (M5, zadanie 2): cykl życia, `new_item`, prywatność logów."""

import io
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

import aiohttp
import pytest
import structlog
from aiohttp.test_utils import TestClient

from deskstation.core.db import Database
from deskstation.core.events import EventBus
from deskstation.core.seen import SeenStore
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.core.topics import ErrorKind, TopicStatus
from deskstation.hubs.mail import MailHub, MailState
from deskstation.logging_setup import HANDLER_NAME, configure_logging
from deskstation.sources.mail import NOT_CONNECTED, MailSource, build_mail_view
from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.mail import (
    TOKEN,
    AiohttpClient,
    mail_config,
    mail_state,
    serve_hub,
    tb_message,
)
from tests.helpers.wait import wait_until
from tests.sources.test_new_items import delivered

SECRET = "SEKRET"
COUNTS1 = {"account1": 1, "account2": 0, "account3": 0, "account4": 0}
COUNTS2 = {"account1": 2, "account2": 0, "account3": 0, "account4": 0}


class Env:
    def __init__(
        self,
        supervisor: Supervisor,
        store: StateStore,
        hub: MailHub,
        events: EventBus,
        db: Database,
        client: TestClient[Any, Any],
    ) -> None:
        self.supervisor = supervisor
        self.store = store
        self.hub = hub
        self.events = events
        self.db = db
        self.client = client

    async def connect(self) -> aiohttp.ClientWebSocketResponse:
        base = f"http://{self.client.host}:{self.client.port}"
        ws, _config = await connect_extension(self.client.session, base, "thunderbird", token=TOKEN)
        return ws

    def mail(self) -> Any:
        return self.store.get("mail")


EnvFactory = Callable[..., Awaitable[Env]]


@pytest.fixture
async def make_env(aiohttp_client: AiohttpClient, tmp_path: Path) -> AsyncIterator[EnvFactory]:
    created: list[Env] = []

    async def make(*, db_path: Path | None = None, config: Any = None) -> Env:
        clock = FakeClock()
        db = Database(db_path if db_path is not None else tmp_path / "state.db")
        store = StateStore(db, clock)
        events = EventBus(clock)
        supervisor = Supervisor(store, events, clock)
        hub = MailHub(clock)
        client = await serve_hub(aiohttp_client, hub)
        source = MailSource(
            hub, config or mail_config(), seen=SeenStore(db), events=events, max_items=20
        )
        supervisor.add(source)
        env = Env(supervisor, store, hub, events, db, client)
        created.append(env)
        return env

    yield make
    for env in created:
        await env.supervisor.stop()


async def send(
    ws: aiohttp.ClientWebSocketResponse, messages: list[dict[str, Any]], counts: Any
) -> None:
    await ws.send_json(
        {"v": 1, "type": "mail_state", **mail_state(messages=messages, unread_counts=counts)}
    )


# --- cykl życia ---------------------------------------------------------------------------------


async def test_unavailable_without_connection(make_env: EnvFactory) -> None:
    env = await make_env()
    env.supervisor.start()
    await wait_until(
        lambda: (
            env.mail() is not None
            and env.mail().error is not None
            and env.mail().error.message == NOT_CONNECTED
        )
    )
    state = env.mail()
    assert state.status == TopicStatus.ERROR
    assert state.error.kind == ErrorKind.UNAVAILABLE


async def test_stale_with_restored_data(make_env: EnvFactory, tmp_path: Path) -> None:
    db_path = tmp_path / "restore.db"
    clock = FakeClock()
    db0 = Database(db_path)
    store0 = StateStore(db0, clock)
    store0.register("mail")
    state = MailState.model_validate(
        mail_state(messages=[tb_message("account1", "m@example.invalid")], unread_counts=COUNTS1)
    )
    store0.publish("mail", build_mail_view(state, mail_config(), max_items=20).data)
    db0.close()

    env = await make_env(db_path=db_path)
    env.store.restore()
    env.supervisor.start()
    await wait_until(
        lambda: (
            env.mail().status == TopicStatus.STALE
            and env.mail().error is not None
            and env.mail().error.message == NOT_CONNECTED
        )
    )
    assert env.mail().data is not None and env.mail().data["messages"]


async def test_connection_lifecycle(make_env: EnvFactory) -> None:
    env = await make_env()
    env.supervisor.start()
    await wait_until(
        lambda: env.mail().error is not None and env.mail().error.message == NOT_CONNECTED
    )

    ws = await env.connect()
    await wait_until(lambda: env.hub.health().connected is True)
    assert env.mail().error.message == NOT_CONNECTED  # przed mail_state temat bez zmian

    await send(ws, [tb_message("account1", "m@example.invalid")], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)

    await ws.close()
    await wait_until(
        lambda: env.mail().status == TopicStatus.STALE and env.mail().error.message == NOT_CONNECTED
    )
    assert env.mail().data is not None

    ws2 = await env.connect()
    await send(ws2, [tb_message("account1", "m2@example.invalid")], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    await ws2.close()


async def test_recovers_after_publish_crash(
    make_env: EnvFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = await make_env()
    original = env.store.publish
    calls = {"mail": 0}

    def flaky(name: str, data: Any) -> None:
        if name == "mail":
            calls["mail"] += 1
            if calls["mail"] == 1:
                raise RuntimeError("boom")
        original(name, data)

    monkeypatch.setattr(env.store, "publish", flaky)
    env.supervisor.start()
    ws = await env.connect()
    await send(ws, [tb_message("account1", "m@example.invalid")], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK, timeout=6.0)
    await ws.close()


# --- new_item -----------------------------------------------------------------------------------


async def test_seed_then_one_new(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()

    await send(
        ws, [tb_message("account1", "1.test@example.invalid", subject="Temat testowy 1")], COUNTS1
    )
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []  # pierwszy stan tylko zasiewa

    await send(
        ws,
        [
            tb_message("account1", "2.test@example.invalid", subject="Temat testowy 2", tb_id=2),
            tb_message("account1", "1.test@example.invalid", subject="Temat testowy 1"),
        ],
        COUNTS2,
    )
    await wait_until(
        lambda: (
            env.mail().data is not None
            and any(
                m["id"] == "account1/2.test@example.invalid" for m in env.mail().data["messages"]
            )
        )
    )
    assert await delivered(env.events, subscription) == [
        {"topic": "mail", "id": "account1/2.test@example.invalid", "title": "Temat testowy 2"}
    ]


async def test_six_new_is_bulk(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()

    await send(ws, [tb_message("account1", "base@example.invalid")], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []

    extra = [tb_message("account1", f"n{i}@example.invalid", tb_id=i + 2) for i in range(6)]
    await send(
        ws,
        [tb_message("account1", "base@example.invalid"), *extra],
        {"account1": 7, "account2": 0, "account3": 0, "account4": 0},
    )
    await wait_until(lambda: env.mail().data is not None and len(env.mail().data["messages"]) == 7)
    assert await delivered(env.events, subscription) == [{"topic": "mail", "count": 6}]


async def test_empty_state_does_not_seed(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()

    await send(ws, [], {"account1": 0, "account2": 0, "account3": 0, "account4": 0})
    await wait_until(lambda: env.mail().status == TopicStatus.OK)

    three = [tb_message("account1", f"m{i}@example.invalid", tb_id=i + 1) for i in range(3)]
    await send(ws, three, {"account1": 3, "account2": 0, "account3": 0, "account4": 0})
    await wait_until(lambda: env.mail().data is not None and len(env.mail().data["messages"]) == 3)
    assert await delivered(env.events, subscription) == []  # zasiew dopiero teraz

    await send(
        ws,
        [tb_message("account1", "new@example.invalid", tb_id=99), *three],
        {"account1": 4, "account2": 0, "account3": 0, "account4": 0},
    )
    await wait_until(
        lambda: (
            env.mail().data is not None
            and any(m["id"] == "account1/new@example.invalid" for m in env.mail().data["messages"])
        )
    )
    assert await delivered(env.events, subscription) == [
        {"topic": "mail", "id": "account1/new@example.invalid", "title": "Temat testowy"}
    ]
    await ws.close()


async def test_no_events_on_thunderbird_restart(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()
    message = tb_message("account1", "m@example.invalid", tb_id=1)
    await send(ws, [message], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []

    await ws.close()
    await wait_until(lambda: env.mail().status == TopicStatus.STALE)
    ws2 = await env.connect()
    # ten sam Message-ID, inny tb_id, inny licznik (żeby wykryć przetworzenie stanu)
    await send(ws2, [tb_message("account1", "m@example.invalid", tb_id=777)], COUNTS2)
    await wait_until(lambda: env.mail().data is not None and env.mail().data["unread_total"] == 2)
    assert await delivered(env.events, subscription) == []
    await ws2.close()


async def test_no_events_on_daemon_restart(make_env: EnvFactory, tmp_path: Path) -> None:
    db_path = tmp_path / "daemon.db"
    env1 = await make_env(db_path=db_path)
    env1.supervisor.start()
    ws1 = await env1.connect()
    await send(ws1, [tb_message("account1", "m@example.invalid", tb_id=1)], COUNTS1)
    await wait_until(lambda: env1.mail().status == TopicStatus.OK)
    await ws1.close()
    await env1.supervisor.stop()
    env1.db.close()

    env2 = await make_env(db_path=db_path)
    subscription = env2.events.subscribe()
    env2.supervisor.start()
    ws2 = await env2.connect()
    await send(ws2, [tb_message("account1", "m@example.invalid", tb_id=55)], COUNTS1)
    await wait_until(lambda: env2.mail().status == TopicStatus.OK)
    assert await delivered(env2.events, subscription) == []
    await ws2.close()


def _window(indices: list[int], minutes: dict[int, str]) -> list[dict[str, Any]]:
    return [
        tb_message(
            "account1", f"m{i}@example.invalid", tb_id=i + 1, date=minutes[i], subject=f"T{i}"
        )
        for i in indices
    ]


async def test_window_of_fifty(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()
    counts = {"account1": 50, "account2": 0, "account3": 0, "account4": 0}

    # m1..m50: m1 najnowsza (09:59), m50 najstarsza (09:10); m51..m53 starsze (09:09..09:07).
    minutes = {i: f"2026-10-02T09:{60 - i:02d}:00.000Z" for i in range(1, 51)}
    minutes.update(
        {
            51: "2026-10-02T09:09:00.000Z",
            52: "2026-10-02T09:08:00.000Z",
            53: "2026-10-02T09:07:00.000Z",
        }
    )

    await send(ws, _window(list(range(1, 51)), minutes), counts)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []  # zasiew

    # B: m4..m53 (m1-m3 przeczytane, m51-m53 starsze niż m50) → brak zdarzeń.
    await send(ws, _window(list(range(4, 54)), minutes), counts)
    await wait_until(lambda: env.mail().data is not None and len(env.mail().data["messages"]) == 20)
    assert await delivered(env.events, subscription) == []

    # C: n0 nowsza od wszystkich + m4..m52 → jedno zdarzenie dla n0.
    minutes[0] = "2026-10-02T10:30:00.000Z"
    c_messages = [
        tb_message("account1", "n0@example.invalid", tb_id=999, date=minutes[0], subject="N0")
    ]
    c_messages += _window(list(range(4, 53)), minutes)
    await send(ws, c_messages, counts)
    await wait_until(
        lambda: (
            env.mail().data is not None
            and env.mail().data["messages"][0]["id"] == "account1/n0@example.invalid"
        )
    )
    assert await delivered(env.events, subscription) == [
        {"topic": "mail", "id": "account1/n0@example.invalid", "title": "N0"}
    ]
    await ws.close()


async def test_previous_under_fifty_announces_older(make_env: EnvFactory) -> None:
    env = await make_env()
    subscription = env.events.subscribe()
    env.supervisor.start()
    ws = await env.connect()
    minutes = {i: f"2026-10-02T09:{60 - i:02d}:00.000Z" for i in range(1, 51)}

    await send(
        ws,
        _window(list(range(1, 50)), minutes),
        {"account1": 49, "account2": 0, "account3": 0, "account4": 0},
    )  # 49 wiadomości
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []

    minutes[50] = "2026-10-02T09:05:00.000Z"  # starsza niż wszystkie
    await send(
        ws,
        _window(list(range(1, 51)), minutes),
        {"account1": 50, "account2": 0, "account3": 0, "account4": 0},
    )  # +1 starsza
    await wait_until(lambda: env.mail().data is not None and env.mail().data["unread_total"] == 50)
    assert await delivered(env.events, subscription) == [
        {"topic": "mail", "id": "account1/m50@example.invalid", "title": "T50"}
    ]
    await ws.close()


# --- Review Focus 1 i 3 (logi) ------------------------------------------------------------------


@pytest.fixture
def journal() -> Any:
    root = logging.getLogger()
    root_level = root.level
    quiet = {name: logging.getLogger(name).level for name in ("httpx", "httpcore", "aiohttp")}
    configure_logging("DEBUG")
    structlog.configure(cache_logger_on_first_use=False)
    buffer = io.StringIO()
    [handler] = [h for h in root.handlers if h.get_name() == HANDLER_NAME]
    assert isinstance(handler, logging.StreamHandler)
    handler.setStream(buffer)
    yield buffer
    structlog.reset_defaults()
    for old in [h for h in root.handlers if h.get_name() == HANDLER_NAME]:
        root.removeHandler(old)
    root.setLevel(root_level)
    for name, level in quiet.items():
        logging.getLogger(name).setLevel(level)


async def test_seen_failure_publishes_without_events(
    make_env: EnvFactory, journal: io.StringIO, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = await make_env()
    subscription = env.events.subscribe()

    def broken(topic: str, ids: list[str]) -> list[str]:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(env.supervisor._sources[0]._seen, "diff", broken)  # type: ignore[attr-defined]
    env.supervisor.start()
    ws = await env.connect()
    await send(ws, [tb_message("account1", "m@example.invalid")], COUNTS1)
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    assert await delivered(env.events, subscription) == []
    failures = [json.loads(line) for line in journal.getvalue().splitlines()]
    assert any(e["event"] == "seen_store_failed" and e.get("topic") == "mail" for e in failures)
    await ws.close()


async def test_no_mail_content_in_logs(make_env: EnvFactory, journal: io.StringIO) -> None:
    env = await make_env()
    env.supervisor.start()
    ws = await env.connect()
    await send(
        ws,
        [
            tb_message(
                "account1",
                "m@example.invalid",
                sender="SEKRET <s@example.invalid>",
                subject="SEKRET",
            )
        ],
        COUNTS1,
    )
    await wait_until(lambda: env.mail().status == TopicStatus.OK)
    await send(
        ws,
        [
            tb_message(
                "account1",
                "m2@example.invalid",
                sender="SEKRET2 <s@example.invalid>",
                subject="SEKRET temat",
                tb_id=2,
            )
        ],
        COUNTS2,
    )
    await wait_until(lambda: env.mail().data is not None and env.mail().data["unread_total"] == 2)
    assert SECRET not in journal.getvalue()
    await ws.close()
