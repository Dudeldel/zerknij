"""The daemon builds modules: sources, actions, routes, hubs, services and lifecycle hooks."""

import asyncio
import socket
import sqlite3
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import aiohttp
import pytest
from aiohttp import web
from pydantic import BaseModel
from structlog.testing import capture_logs

from tests.helpers.extension import RecordingHub
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.sample_modules import sample_module
from tests.helpers.wait import wait_until
from tests.test_app import (
    AUTH,
    NO_BUS,
    RecordingFactory,
    make_daemon,
    private_bus_platform,
    receive_until,
    snapshot_with_session,
    status,
)
from zerknij import app, logging_setup
from zerknij.app import Daemon, ModuleStartupError, StartupError
from zerknij.core.actions import NoParams
from zerknij.core.db import Database
from zerknij.core.modules import (
    Module,
    ModuleConfigError,
    ModuleContext,
    ModuleParts,
    ServiceKey,
    TopicSpec,
)
from zerknij.core.supervisor import PollingSource
from zerknij.core.topics import TopicStatus
from zerknij.platform import Capability

pytestmark = pytest.mark.linux_only


class SampleData(BaseModel):
    items: list[str]


SAMPLE_TOPIC = TopicSpec(
    "sample", SampleData, lock="counter", count=lambda data: len(data["items"])
)


class SampleSource(PollingSource):
    def __init__(self, topic: str = "sample", *, volatile: bool = False) -> None:
        self.topic = topic
        self.volatile = volatile
        self.polls = 0

    async def poll(self) -> BaseModel:
        self.polls += 1
        return SampleData(items=["a", "b"])

    def interval(self) -> float:
        return 60.0


def base_url(daemon: Daemon) -> str:
    return f"http://127.0.0.1:{daemon.server.bound_port}"


def full_build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
    async def ping(_params: NoParams) -> dict[str, Any]:
        return {"pong": True}

    async def route(_request: web.Request) -> web.Response:
        return web.json_response({"max_items": ctx.max_items})

    ctx.registry.register("sample.ping", NoParams, ping)
    return ModuleParts(
        sources=[SampleSource()],
        routes=[web.get("/sample/info", route)],
        hubs=[RecordingHub(ctx.clock, name="sample", label="Sample")],
    )


async def test_enabled_module_runs_source_action_route_hub_and_lock_policy(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    module = sample_module("sample", build=full_build, topics=[SAMPLE_TOPIC])
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    assert daemon.resolution.enabled == (module,)
    assert list(daemon.module("sample").hubs) == [daemon.extensions["sample"]]
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "sample") == TopicStatus.OK, timeout=3)
        base = base_url(daemon)
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base}/api/v1/ws") as ws,
        ):
            await receive_until(ws, snapshot_with_session("active"))
            await ws.send_json(
                {"v": 1, "type": "action", "id": "a1", "name": "sample.ping", "params": {}}
            )
            result = await receive_until(ws, lambda m: m["type"] == "action_result")
            assert (result["id"], result["ok"], result["result"]) == ("a1", True, {"pong": True})

            async with aiohttp.ClientSession() as anonymous:
                refused = await anonymous.get(f"{base}/sample/info")
                assert refused.status == 401
            response = await http.get(f"{base}/sample/info")
            assert response.status == 200
            assert await response.json() == {"max_items": daemon.config.api.max_items}

            async def health_extensions() -> dict[str, Any]:
                async with http.get(f"{base}/api/v1/state") as state:
                    extensions: dict[str, Any] = (await state.json())["topics"]["health"]["data"][
                        "extensions"
                    ]
                    return extensions

            await wait_until(lambda: status(daemon, "health") == TopicStatus.OK, timeout=3)
            assert "sample" in await health_extensions()

            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            assert locked["topics"]["sample"]["status"] == "redacted"
            assert locked["topics"]["sample"]["data"] == {"count": 2}
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_module_topic_without_lock_policy_has_no_content_while_locked(
    private_bus: str, tmp_path: Path
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    hidden = TopicSpec("sample", SampleData)  # default lock policy: hidden
    module = sample_module(
        "sample", build=lambda _ctx: ModuleParts(sources=[SampleSource()]), topics=[hidden]
    )
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    await daemon.start()
    try:
        await wait_until(lambda: status(daemon, "sample") == TopicStatus.OK, timeout=3)
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{base_url(daemon)}/api/v1/ws") as ws,
        ):
            active = await receive_until(ws, snapshot_with_session("active"))
            assert active["topics"]["sample"]["data"] == {"items": ["a", "b"]}
            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            # Hidden: the topic stays in the snapshot, but without any of its content.
            assert locked["topics"]["sample"]["status"] == "redacted"
            assert locked["topics"]["sample"]["data"] is None
            assert locked["topics"]["sample"]["error"] is None
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_module_without_section_has_disabled_topic(private_bus: str, tmp_path: Path) -> None:
    module = sample_module("sample", build=full_build, topics=[SAMPLE_TOPIC])
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module])
    try:
        assert daemon.resolution.enabled == ()
        state = daemon.store.get("sample")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Brak sekcji sample w config.yaml"
        assert "sample.ping" not in daemon.registry.names()
        assert "sample" not in daemon.extensions
        with pytest.raises(KeyError):
            daemon.module("sample")
    finally:
        daemon.db.close()


async def test_module_requiring_missing_capability_is_disabled_and_daemon_starts(
    private_bus: str, tmp_path: Path
) -> None:
    module = sample_module(
        "sample",
        build=full_build,
        topics=[SAMPLE_TOPIC],
        requires_platform=[Capability.Terminal],
    )
    platform = private_bus_platform(private_bus, terminal=None)
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", modules=[module], platform=platform, sample={}
    )
    await daemon.start()
    try:
        state = daemon.store.get("sample")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Wymaga Terminal, niedostępne na tej platformie"
    finally:
        await daemon.stop()


URLS: ServiceKey[list[str]] = ServiceKey("Urls")
OTHER: ServiceKey[object] = ServiceKey("Other")


def test_service_from_one_module_reaches_the_module_that_requires_it(
    private_bus: str, tmp_path: Path
) -> None:
    provided: list[str] = []
    received: list[object] = []

    def consumer(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        received.append(ctx.service(URLS))
        received.append(dict(ctx.services))
        return ModuleParts()

    # The consumer is listed first: the build order follows the services.
    modules = [
        sample_module("consumer", build=consumer, requires=[URLS]),
        sample_module(
            "provider", build=lambda _ctx: ModuleParts(services={URLS: provided}), provides=[URLS]
        ),
        sample_module(
            "other", build=lambda _ctx: ModuleParts(services={OTHER: object()}), provides=[OTHER]
        ),
    ]
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", modules=modules, consumer={}, provider={}, other={}
    )
    try:
        assert received == [provided, {URLS: provided}]
        assert [built.module.id for built in daemon.built] == ["provider", "consumer", "other"]
    finally:
        daemon.db.close()


def test_module_not_returning_its_declared_service_fails_construction(
    private_bus: str, tmp_path: Path
) -> None:
    module = sample_module("provider", provides=[URLS])
    with pytest.raises(ValueError, match="Urls"):
        make_daemon(private_bus, tmp_path / "state.db", modules=[module], provider={})


@pytest.mark.parametrize(
    ("topics", "source"),
    [
        ((), SampleSource()),
        ((SAMPLE_TOPIC,), SampleSource(volatile=True)),
    ],
    ids=["undeclared", "volatile-differs"],
)
def test_source_topic_must_match_the_declaration(
    private_bus: str, tmp_path: Path, topics: tuple[TopicSpec, ...], source: SampleSource
) -> None:
    module = sample_module(
        "sample", build=lambda _ctx: ModuleParts(sources=[source]), topics=topics
    )
    with pytest.raises(ValueError, match="sample"):
        make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})


def test_declared_topics_keep_their_volatile_flag(private_bus: str, tmp_path: Path) -> None:
    volatile = TopicSpec("sample", SampleData, volatile=True)
    quiet = TopicSpec("sample_quiet", SampleData, volatile=True)
    module = sample_module(
        "sample",
        build=lambda _ctx: ModuleParts(sources=[SampleSource(volatile=True)]),
        topics=[volatile, quiet],
    )
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    try:
        assert daemon.store.is_volatile("sample")
        assert daemon.store.is_volatile("sample_quiet")
        assert status(daemon, "sample_quiet") == TopicStatus.ERROR
    finally:
        daemon.db.close()


def http_module(id: str) -> Module[Any, Any]:
    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        ctx.http()
        return ModuleParts()

    return sample_module(id, build=build)


def test_failed_build_closes_http_clients_of_built_modules(
    private_bus: str, tmp_path: Path
) -> None:
    def broken(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zły adres w sekcji broken")

    factory = RecordingFactory()
    modules = [http_module("first"), sample_module("broken", build=broken)]
    with pytest.raises(ModuleStartupError):
        make_daemon(
            private_bus,
            tmp_path / "state.db",
            modules=modules,
            http_factory=factory,
            first={},
            broken={},
        )
    (client,) = factory.clients
    assert client.is_closed


async def test_failed_build_inside_event_loop_closes_http_clients(
    private_bus: str, tmp_path: Path
) -> None:
    factory = RecordingFactory()
    modules = [http_module("first"), sample_module("provider", provides=[URLS])]
    with pytest.raises(ValueError, match="Urls"):
        make_daemon(
            private_bus,
            tmp_path / "state.db",
            modules=modules,
            http_factory=factory,
            first={},
            provider={},
        )
    await asyncio.sleep(0)
    (client,) = factory.clients
    assert client.is_closed


def closing_modules(calls: list[str], opened: list[Database]) -> list[Module[Any, Any]]:
    """Two modules with sync, async and failing closers, then one whose build fails. An async
    closer records whether the database was still open when it finished.
    """

    async def async_closer(name: str) -> None:
        await asyncio.sleep(0)
        calls.append(f"{name}:{'open' if _is_open(opened[0]) else 'closed'}")

    def failing_closer() -> None:
        raise RuntimeError("boom")

    def broken(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zły adres w sekcji broken")

    return [
        sample_module(
            "first",
            build=lambda _ctx: ModuleParts(
                closers=[lambda: calls.append("first.a"), lambda: async_closer("first.b")]
            ),
        ),
        sample_module(
            "second",
            build=lambda _ctx: ModuleParts(
                closers=[
                    lambda: async_closer("second.a"),
                    failing_closer,
                    lambda: calls.append("second.b"),
                ]
            ),
        ),
        sample_module("broken", build=broken),
    ]


# Strict reverse build order, every async closer done while the database is still open.
CLOSE_ORDER = ["second.b", "second.a:open", "first.b:open", "first.a"]


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> list[Database]:
    databases: list[Database] = []

    class TrackedDatabase(Database):
        def __init__(self, path: Path | None) -> None:
            super().__init__(path)
            databases.append(self)

    monkeypatch.setattr(app, "Database", TrackedDatabase)
    return databases


def test_failed_build_runs_closers_of_built_modules(
    private_bus: str, tmp_path: Path, opened: list[Database]
) -> None:
    calls: list[str] = []
    with capture_logs() as logs, pytest.raises(ModuleStartupError):
        make_daemon(
            private_bus,
            tmp_path / "state.db",
            modules=closing_modules(calls, opened),
            first={},
            second={},
            broken={},
        )
    assert calls == CLOSE_ORDER
    failures = [entry for entry in logs if entry["event"] == "module_close_failed"]
    assert [(f["module"], f["error"]) for f in failures] == [("second", "RuntimeError")]
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].load_topics()


async def test_failed_build_inside_event_loop_runs_closers_of_built_modules(
    private_bus: str, tmp_path: Path, opened: list[Database]
) -> None:
    calls: list[str] = []
    factory = RecordingFactory()
    modules = [http_module("http"), *closing_modules(calls, opened)]
    with capture_logs() as logs, pytest.raises(ModuleStartupError):
        make_daemon(
            private_bus,
            tmp_path / "state.db",
            modules=modules,
            http_factory=factory,
            http={},
            first={},
            second={},
            broken={},
        )
    # Eager start: the closers up to the first suspension have run already.
    assert calls == ["second.b"]
    assert [entry["module"] for entry in logs if entry["event"] == "module_close_failed"] == [
        "second"
    ]
    await wait_until(lambda: len(calls) == len(CLOSE_ORDER))
    assert calls == CLOSE_ORDER
    await wait_until(lambda: all(client.is_closed for client in factory.clients))
    assert factory.clients
    await wait_until(lambda: not _is_open(opened[0]))


def _is_open(db: Database) -> bool:
    try:
        db.load_topics()
    except sqlite3.ProgrammingError:
        return False
    return True


def test_module_config_error_is_startup_error_and_closes_database(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[Database] = []

    class TrackedDatabase(Database):
        def __init__(self, path: Path | None) -> None:
            super().__init__(path)
            opened.append(self)

    monkeypatch.setattr(app, "Database", TrackedDatabase)

    def broken(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zły adres w sekcji sample")

    db_path = tmp_path / "state.db"
    module = sample_module("sample", build=broken)
    with pytest.raises(ModuleStartupError, match="Zły adres w sekcji sample") as caught:
        make_daemon(private_bus, db_path, modules=[module], sample={})
    assert isinstance(caught.value, StartupError)
    (db,) = opened
    with pytest.raises(sqlite3.ProgrammingError):
        db.load_topics()
    again = Database(db_path)
    try:
        again.save_topic("x", {}, datetime.now(UTC))
    finally:
        again.close()


def recording_module(
    id: str,
    calls: list[str],
    *,
    closers: list[Callable[[], Awaitable[None] | None]],
) -> Module[Any, Any]:
    return sample_module(
        id,
        build=lambda _ctx: ModuleParts(
            on_start=[lambda: calls.append(f"{id}.on_start")], closers=closers
        ),
    )


async def test_on_start_before_supervisor_and_closers_in_reverse_on_stop(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def async_closer(name: str) -> None:
        await asyncio.sleep(0)
        calls.append(name)

    def failing_closer() -> None:
        calls.append("second.fail")
        raise RuntimeError("boom")

    first = recording_module(
        "first",
        calls,
        closers=[lambda: calls.append("first.a"), lambda: async_closer("first.b")],
    )
    second = recording_module(
        "second", calls, closers=[lambda: async_closer("second.a"), failing_closer]
    )
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", modules=[first, second], first={}, second={}
    )
    real_start, real_stop, real_restore = (
        daemon.supervisor.start,
        daemon.supervisor.stop,
        daemon.store.restore,
    )

    def restore() -> None:
        calls.append("restore")
        real_restore()

    def start() -> None:
        calls.append("supervisor.start")
        real_start()

    async def stop() -> None:
        await real_stop()
        calls.append("supervisor.stop")

    monkeypatch.setattr(daemon.store, "restore", restore)
    monkeypatch.setattr(daemon.supervisor, "start", start)
    monkeypatch.setattr(daemon.supervisor, "stop", stop)
    await daemon.start()
    assert calls == ["restore", "first.on_start", "second.on_start", "supervisor.start"]
    calls.clear()
    with capture_logs() as logs:
        await daemon.stop()
    assert calls == ["supervisor.stop", "second.fail", "second.a", "first.b", "first.a"]
    failures = [entry for entry in logs if entry["event"] == "module_close_failed"]
    assert [(f["module"], f["error"]) for f in failures] == [("second", "RuntimeError")]
    with pytest.raises(sqlite3.ProgrammingError):
        daemon.db.load_topics()


async def test_bind_failure_runs_module_closers_and_releases(tmp_path: Path) -> None:
    calls: list[str] = []
    factory = RecordingFactory()
    module = recording_module("first", calls, closers=[lambda: calls.append("first.close")])
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        listen = f"127.0.0.1:{busy.getsockname()[1]}"
        daemon = make_daemon(
            NO_BUS,
            tmp_path / "state.db",
            listen=listen,
            modules=[module],
            http_factory=factory,
            first={},
        )
        with pytest.raises(StartupError, match="Nie można uruchomić API"):
            await daemon.start()
    assert calls == ["first.on_start", "first.close"]
    assert factory.clients and all(client.is_closed for client in factory.clients)
    with pytest.raises(sqlite3.ProgrammingError):
        daemon.db.load_topics()


async def test_failing_on_start_hook_closes_modules_releases_and_reraises(
    private_bus: str, tmp_path: Path
) -> None:
    calls: list[str] = []
    factory = RecordingFactory()

    def failing_hook() -> None:
        raise RuntimeError("boom")

    first = recording_module("first", calls, closers=[lambda: calls.append("first.close")])
    second = sample_module(
        "second",
        build=lambda _ctx: ModuleParts(
            on_start=[failing_hook], closers=[lambda: calls.append("second.close")]
        ),
    )
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        modules=[first, second],
        http_factory=factory,
        first={},
        second={},
    )
    with pytest.raises(RuntimeError, match="boom"):
        await daemon.start()
    assert calls == ["first.on_start", "second.close", "first.close"]
    assert factory.clients and all(client.is_closed for client in factory.clients)
    with pytest.raises(sqlite3.ProgrammingError):
        daemon.db.load_topics()
    assert daemon.server._runner.server is None


async def test_context_carries_section_secrets_and_core_objects(
    private_bus: str, tmp_path: Path
) -> None:
    seen: list[ModuleContext[Any, Any]] = []

    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        seen.append(ctx)
        return ModuleParts()

    module = sample_module("sample", build=build)
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    try:
        (ctx,) = seen
        assert ctx.config == daemon.config.section(module.section)
        assert ctx.config is not None
        assert ctx.secrets is None
        assert ctx.max_items == daemon.config.api.max_items
        assert (ctx.store, ctx.events, ctx.seen, ctx.registry, ctx.supervisor, ctx.db) == (
            daemon.store,
            daemon.events,
            daemon.seen,
            daemon.registry,
            daemon.supervisor,
            daemon.db,
        )
        assert (ctx.clock, ctx.platform) == (daemon.clock, daemon.platform)
        assert ctx.client_url == daemon.config.api.client_url == "http://127.0.0.1:0"
        assert ctx.services == {}
        client = ctx.http()
        assert client in daemon._http_clients
        assert daemon.module("sample") is daemon.built[0].parts
    finally:
        await daemon._release()


async def test_switched_off_module_has_disabled_topic(private_bus: str, tmp_path: Path) -> None:
    module = sample_module("sample", build=full_build, topics=[SAMPLE_TOPIC])
    daemon = make_daemon(
        private_bus, tmp_path / "state.db", modules=[module], sample={"enabled": False}
    )
    try:
        assert daemon.resolution.enabled == ()
        state = daemon.store.get("sample")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Wyłączony w config.yaml (enabled: false)"
        assert "sample.ping" not in daemon.registry.names()
    finally:
        daemon.db.close()


def test_disabled_topics_are_registered_with_their_reason(private_bus: str, tmp_path: Path) -> None:
    quiet = TopicSpec("sample_quiet", SampleData, volatile=True)
    plain = TopicSpec("sample_plain", SampleData)
    module = sample_module(
        "sample",
        build=lambda _ctx: ModuleParts(
            sources=[SampleSource()],
            disabled_topics={"sample_quiet": "Brak sekcji sample.quiet w config.yaml"},
        ),
        topics=[SAMPLE_TOPIC, quiet, plain],
    )
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    try:
        state = daemon.store.get("sample_quiet")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.DISABLED
        assert state.error.message == "Brak sekcji sample.quiet w config.yaml"
        assert daemon.store.is_volatile("sample_quiet")
        assert status(daemon, "sample_plain") == TopicStatus.ERROR
    finally:
        daemon.db.close()


def test_disabled_topic_with_a_source_fails_construction(private_bus: str, tmp_path: Path) -> None:
    module = sample_module(
        "sample",
        build=lambda _ctx: ModuleParts(
            sources=[SampleSource()], disabled_topics={"sample": "Brak sekcji"}
        ),
        topics=[SAMPLE_TOPIC],
    )
    with pytest.raises(ValueError, match="sample"):
        make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})


STOPPED: ServiceKey[int] = ServiceKey("Stopped")


def test_services_hold_what_built_modules_provide(private_bus: str, tmp_path: Path) -> None:
    provided: list[str] = []
    other = object()
    modules = [
        sample_module(
            "provider", build=lambda _ctx: ModuleParts(services={URLS: provided}), provides=[URLS]
        ),
        sample_module(
            "other", build=lambda _ctx: ModuleParts(services={OTHER: other}), provides=[OTHER]
        ),
        sample_module(
            "off", build=lambda _ctx: ModuleParts(services={STOPPED: 1}), provides=[STOPPED]
        ),
    ]
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=modules, provider={}, other={})
    try:
        assert daemon.services == {URLS: provided, OTHER: other}
    finally:
        daemon.db.close()


async def test_on_stop_runs_with_the_server_stop_and_before_the_supervisor(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []
    server_stopping = asyncio.Event()
    hook_running = asyncio.Event()

    async def hook() -> None:
        hook_running.set()
        await server_stopping.wait()  # deadlocks unless the hook runs alongside the server stop
        calls.append("hook")

    async def failing_hook() -> None:
        raise RuntimeError("boom")

    def raising_hook() -> Awaitable[None]:
        raise LookupError("sync")

    module = sample_module(
        "sample",
        build=lambda _ctx: ModuleParts(
            on_stop=[hook, failing_hook, raising_hook], closers=[lambda: calls.append("closer")]
        ),
    )
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    await daemon.start()
    real_server_stop, real_supervisor_stop = daemon.server.stop, daemon.supervisor.stop

    async def server_stop() -> None:
        calls.append("server.stop")
        server_stopping.set()
        await hook_running.wait()
        await real_server_stop()

    async def supervisor_stop() -> None:
        calls.append("supervisor.stop")
        await real_supervisor_stop()

    monkeypatch.setattr(daemon.server, "stop", server_stop)
    monkeypatch.setattr(daemon.supervisor, "stop", supervisor_stop)
    with capture_logs() as logs:
        await asyncio.wait_for(daemon.stop(), timeout=5)
    assert calls == ["server.stop", "hook", "supervisor.stop", "closer"]
    failures = [entry for entry in logs if entry["event"] == "module_stop_failed"]
    assert [(f["module"], f["error"]) for f in failures] == [
        ("sample", "RuntimeError"),
        ("sample", "LookupError"),
    ]


async def test_hanging_on_stop_hook_is_cut_off_and_the_stop_goes_on(
    private_bus: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[str] = []

    async def hanging() -> None:
        await asyncio.Event().wait()

    module = sample_module(
        "sample",
        build=lambda _ctx: ModuleParts(on_stop=[hanging], closers=[lambda: calls.append("closer")]),
    )
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    await daemon.start()
    real_supervisor_stop = daemon.supervisor.stop

    async def supervisor_stop() -> None:
        calls.append("supervisor.stop")
        await real_supervisor_stop()

    monkeypatch.setattr(daemon.supervisor, "stop", supervisor_stop)
    monkeypatch.setattr("zerknij.api.server.STOP_MAX_S", 0.05)
    with capture_logs() as logs:
        await asyncio.wait_for(daemon.stop(), timeout=5)
    assert calls == ["supervisor.stop", "closer"]
    failures = [entry for entry in logs if entry["event"] == "module_stop_failed"]
    assert [(f["module"], f["error"]) for f in failures] == [("sample", "TimeoutError")]


def test_context_unmask_removes_a_runtime_secret(private_bus: str, tmp_path: Path) -> None:
    secret = "runtime-secret-e2"

    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        ctx.mask(secret)
        assert logging_setup.masker.mask_text(secret) != secret
        ctx.unmask(secret)
        return ModuleParts()

    module = sample_module("sample", build=build)
    daemon = make_daemon(private_bus, tmp_path / "state.db", modules=[module], sample={})
    try:
        assert logging_setup.masker.mask_text(secret) == secret
    finally:
        logging_setup.masker.remove(secret)
        daemon.db.close()


async def test_module_table_through_the_database_connection(
    private_bus: str, tmp_path: Path
) -> None:
    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        conn = ctx.db.connection
        conn.execute("CREATE TABLE IF NOT EXISTS sample_rows (id TEXT PRIMARY KEY)")
        conn.execute("INSERT OR IGNORE INTO sample_rows(id) VALUES ('a')")
        conn.commit()
        return ModuleParts()

    db_path = tmp_path / "state.db"
    module = sample_module("sample", build=build)
    daemon = make_daemon(private_bus, db_path, modules=[module], sample={})
    await daemon._release()
    again = Database(db_path)
    try:
        rows = again.connection.execute("SELECT id FROM sample_rows").fetchall()
        assert rows == [("a",)]
    finally:
        again.close()
    with pytest.raises(AttributeError):
        cast(Any, again).connection = None
