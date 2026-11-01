"""The restart after a save: `Restarter` and its use by `PUT /api/v1/settings/config` (plan S11)."""

import asyncio
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web

from tests.helpers.service import FakeServiceInstaller
from tests.helpers.wait import wait_until
from tests.settings.conftest import Api, OpenApi
from tests.test_app import NO_BUS, private_bus_platform
from zerknij.platform.service import ServiceError
from zerknij.settings import restart as restart_module
from zerknij.settings.api import CONFIG_PATH, SCHEMA_PATH
from zerknij.settings.restart import RESTART_DELAY_S, Restarter

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


CONFIG = "version: 2\nweather:\n  latitude: 52.2\n  longitude: 21.0\n"


def changed() -> dict[str, Any]:
    return {"version": 2, "weather": {"latitude": 1.0, "longitude": 2.0}}


async def put(api: Api, config: dict[str, Any]) -> Any:
    current = await api.json(CONFIG_PATH)
    body = {"revision": current["revision"], "config": config, "secret_changes": []}
    reply = await api.put(CONFIG_PATH, body)
    assert reply.status == 200, reply.text
    return reply.json()


@pytest.fixture(autouse=True)
def files(config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart_module, "RESTART_DELAY_S", 0.0)


def service_platform(service: FakeServiceInstaller | None) -> Any:
    return private_bus_platform(NO_BUS, service=service)


@pytest.mark.usefixtures("quick")
async def test_restart_scheduled_after_the_response(
    open_api: OpenApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert RESTART_DELAY_S == 0.5
    service = FakeServiceInstaller(runs=True)
    api = await open_api(platform=service_platform(service))
    events: list[str] = []
    real_eof = web.Response.write_eof
    real_schedule = Restarter.schedule

    async def eof(self: web.Response, data: bytes = b"") -> None:
        await real_eof(self, data)
        events.append("eof")

    def schedule(self: Restarter) -> None:
        events.append("schedule")
        real_schedule(self)

    # The answering daemon's instance: the panel waits for a different one.
    instance = (await api.json(SCHEMA_PATH))["instance"]
    assert isinstance(instance, str) and instance
    monkeypatch.setattr(web.Response, "write_eof", eof)
    monkeypatch.setattr(Restarter, "schedule", schedule)
    current = await api.json(CONFIG_PATH)
    events.clear()
    body = {"revision": current["revision"], "config": changed(), "secret_changes": []}
    reply = await api.put(CONFIG_PATH, body)
    assert (reply.status, reply.json()) == (
        200,
        {"ok": True, "restart": "restarting", "instance": instance},
    )
    # The whole response is written before the restart is scheduled.
    assert events == ["eof", "schedule"]
    await wait_until(lambda: service.restarts == 1)


async def test_restart_waits_for_the_delay(
    open_api: OpenApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(restart_module, "RESTART_DELAY_S", 0.3)
    service = FakeServiceInstaller(runs=True)
    api = await open_api(platform=service_platform(service))
    assert (await put(api, changed()))["restart"] == "restarting"
    await asyncio.sleep(0.1)
    assert service.restarts == 0
    await wait_until(lambda: service.restarts == 1)
    await asyncio.sleep(0.05)
    assert service.restarts == 1


@pytest.mark.usefixtures("quick")
async def test_manual_when_not_the_service(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=False)
    api = await open_api(platform=service_platform(service))
    assert await put(api, changed()) == {"ok": True, "restart": "manual"}
    await asyncio.sleep(0.05)
    assert service.restarts == 0
    restarter = Restarter(service, runs_as_service=False, request_stop=lambda: None)
    assert restarter.mode() == "manual"
    assert Restarter(service, runs_as_service=True, request_stop=lambda: None).mode() == "service"


@pytest.mark.usefixtures("quick")
async def test_restarts_itself_outside_the_service(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=False)
    restarted = asyncio.Event()
    api = await open_api(platform=service_platform(service), request_restart=restarted.set)
    assert (await api.json(SCHEMA_PATH))["restart"] == "self"
    assert (await put(api, changed()))["restart"] == "restarting"
    await asyncio.wait_for(restarted.wait(), timeout=3)
    assert service.restarts == 0
    # The service, when it runs this process, comes first.
    restart = restarted.set
    on_service = Restarter(
        service, runs_as_service=True, request_stop=lambda: None, request_restart=restart
    )
    assert on_service.mode() == "service"
    assert (
        Restarter(
            None, runs_as_service=False, request_stop=lambda: None, request_restart=restart
        ).mode()
        == "self"
    )


@pytest.mark.usefixtures("quick")
async def test_manual_without_the_capability(open_api: OpenApi) -> None:
    api = await open_api(platform=service_platform(None))
    assert await put(api, changed()) == {"ok": True, "restart": "manual"}
    assert Restarter(None, runs_as_service=True, request_stop=lambda: None).mode() == "manual"


@pytest.mark.usefixtures("quick")
async def test_self_restart_requests_stop(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=True, restart_by="self")
    stopped = asyncio.Event()
    api = await open_api(platform=service_platform(service), request_stop=stopped.set)
    assert (await put(api, changed()))["restart"] == "restarting"
    await asyncio.wait_for(stopped.wait(), timeout=3)
    assert service.restarts == 1


@pytest.mark.usefixtures("quick")
async def test_manager_restart_does_not_request_stop(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=True, restart_by="manager")
    stops: list[None] = []
    api = await open_api(
        platform=service_platform(service), request_stop=lambda: stops.append(None)
    )
    assert (await put(api, changed()))["restart"] == "restarting"
    await wait_until(lambda: service.restarts == 1)
    await asyncio.sleep(0.05)
    assert stops == []


@pytest.mark.usefixtures("quick")
async def test_service_error_logged(open_api: OpenApi) -> None:
    error = ServiceError("systemctl --user restart zerknij.service: brak jednostki")
    service = FakeServiceInstaller(runs=True, error=error)
    api = await open_api(platform=service_platform(service))
    assert (await put(api, changed()))["restart"] == "restarting"

    def logged() -> bool:
        return any(entry["event"] == "settings_restart_failed" for entry in api.logs)

    await wait_until(logged)
    entry = next(entry for entry in api.logs if entry["event"] == "settings_restart_failed")
    assert entry["message"] == error.message
    assert entry["log_level"] == "error"


@pytest.mark.usefixtures("quick")
async def test_no_restart_when_unchanged(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=True)
    api = await open_api(platform=service_platform(service))
    same = {"version": 2, "weather": {"latitude": 52.2, "longitude": 21.0}}
    assert await put(api, same) == {"ok": True, "restart": "none"}
    await asyncio.sleep(0.05)
    assert service.restarts == 0


async def test_pending_restart_cancelled_on_close(open_api: OpenApi) -> None:
    # `Daemon.stop` closes the settings API first: a stop inside the delay ends the restart.
    service = FakeServiceInstaller(runs=True)
    api = await open_api(platform=service_platform(service))
    assert (await put(api, changed()))["restart"] == "restarting"
    await api.daemon.settings_api.close()
    await asyncio.sleep(RESTART_DELAY_S + 0.1)
    assert service.restarts == 0


async def test_close_passes_on_its_own_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    release = asyncio.Event()
    started = asyncio.Event()

    async def stubborn(self: Restarter) -> None:
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            await release.wait()  # a restart that takes a while to end
            raise

    monkeypatch.setattr(Restarter, "_restart", stubborn)
    restarter = Restarter(
        FakeServiceInstaller(runs=True), runs_as_service=True, request_stop=lambda: None
    )
    restarter.schedule()
    await started.wait()
    closing = asyncio.create_task(restarter.close())
    await asyncio.sleep(0.01)
    closing.cancel()  # the caller of `close` is cancelled while it waits
    await asyncio.sleep(0.01)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await closing
    # Its own cancellation of the restart task is not passed on.
    restarter.schedule()
    await started.wait()
    release.set()
    await restarter.close()
