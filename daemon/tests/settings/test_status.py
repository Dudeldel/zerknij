"""`/api/v1/settings/status`: the doctor's checks run inside the daemon (plan S14)."""

import asyncio
import time
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from tests.helpers.checks import stub_check
from tests.helpers.sample_modules import sample_module
from tests.settings.conftest import OpenApi
from tests.test_app import NO_BUS, private_bus_platform
from zerknij import doctor
from zerknij.core.checks import Check, check_to_json
from zerknij.core.i18n import Message
from zerknij.core.modules import DoctorCheck, ModuleContext, ModuleParts
from zerknij.settings import status
from zerknij.settings.api import STATUS_PATH

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


CHECK_KEYS = {"name", "name_params", "ok", "code", "params", "hint_code", "hint_params"}
SERVICE = stub_check("service-stub", True, "fake")


class FixedService:
    """`service.diagnose()` with one known line (the rest of the installer is not used)."""

    async def diagnose(self) -> list[Check]:
        return [SERVICE]

    def runs_this_process(self) -> bool:
        return False


def module_with(id: str, *checks: DoctorCheck) -> Any:
    def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        return ModuleParts(checks=list(checks))

    return sample_module(id, build=build)


def returning(*lines: Check) -> DoctorCheck:
    async def check() -> list[Check]:
        return list(lines)

    return check


def write_config(config_dir: Path, text: str = "version: 2\n") -> None:
    (config_dir / "config.yaml").write_text(text)


async def test_get_before_the_first_run(open_api: OpenApi) -> None:
    api = await open_api(modules=[module_with("one", returning(stub_check("a", True, "a")))])
    reply = await api.get(STATUS_PATH)
    assert reply.status == 200
    assert reply.json() == {"checked_at": None}


async def test_post_runs_and_keeps_the_result_with_time(open_api: OpenApi) -> None:
    calls = 0

    async def counted() -> list[Check]:
        nonlocal calls
        calls += 1
        return [stub_check("one: a", True, f"run {calls}")]

    api = await open_api(modules=[module_with("one", counted)], one={})
    clock = api.panel.clock
    reply = await api.post(STATUS_PATH, None)
    assert reply.status == 200, reply.text
    first = reply.json()
    assert first["checked_at"] == clock.now().isoformat()
    assert first["modules"]["one"]["checks"][0]["params"] == {"message": "run 1"}
    # GET returns the kept report without running the checks again.
    assert await api.json(STATUS_PATH) == first
    assert calls == 1

    clock.advance(90)
    second = (await api.post(STATUS_PATH, None)).json()
    assert second["checked_at"] == clock.now().isoformat() != first["checked_at"]
    assert second["modules"]["one"]["checks"][0]["params"] == {"message": "run 2"}
    assert await api.json(STATUS_PATH) == second


async def test_parallel_posts_share_one_run(open_api: OpenApi) -> None:
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def blocking() -> list[Check]:
        nonlocal calls
        calls += 1
        started.set()
        await release.wait()
        return [stub_check("one: a", True, "a")]

    api = await open_api(modules=[module_with("one", blocking)], one={})
    board = api.daemon.settings_api.status
    posted = asyncio.create_task(api.post(STATUS_PATH, None))
    await started.wait()  # the POST's run is in progress
    joined = asyncio.create_task(board.refresh())
    await asyncio.sleep(0.05)
    assert not joined.done()
    release.set()
    reply, report = await posted, await joined
    assert calls == 1
    assert reply.status == 200
    assert reply.json() == status.report_to_json(report)
    assert board.last is report

    # Two calls before either runs share one run too; a later call runs again.
    first, second = await asyncio.gather(board.refresh(), board.refresh())
    assert first is second
    assert calls == 2


async def test_disabled_module_reason_code(open_api: OpenApi) -> None:
    modules = [
        module_with("on", returning(stub_check("on: a", True, "a"))),
        module_with("off", returning(stub_check("off: a", True, "a"))),
        module_with("absent", returning(stub_check("absent: a", True, "a"))),
    ]
    api = await open_api(modules=modules, on={}, off={"enabled": False})
    body = (await api.post(STATUS_PATH, None)).json()
    assert list(body["modules"]) == ["on", "off", "absent"]
    assert body["modules"]["on"]["enabled"] is True
    assert body["modules"]["on"]["reason"] is None
    assert body["modules"]["off"] == {
        "enabled": False,
        "reason": {"code": "disabled.switched_off", "params": {}},
        "checks": [],
    }
    assert body["modules"]["absent"] == {
        "enabled": False,
        "reason": {"code": "disabled.no_section", "params": {"section": "absent"}},
        "checks": [],
    }


async def test_hanging_check_times_out(open_api: OpenApi, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status, "STATUS_TIMEOUT_S", 0.2)
    cancelled = asyncio.Event()

    async def hanging() -> list[Check]:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
        return []

    modules = [
        module_with("slow", returning(stub_check("slow: a", True, "a")), hanging),
        module_with("fast", returning(stub_check("fast: a", True, "a"))),
    ]
    api = await open_api(modules=modules, slow={}, fast={})
    body = (await api.post(STATUS_PATH, None)).json()
    assert body["modules"]["slow"]["checks"] == [
        {
            "name": "check_name.module",
            "name_params": {"id": "slow"},
            "ok": False,
            "code": "check.timeout",
            "params": {"seconds": "0.2"},
            "hint_code": None,
            "hint_params": {},
        }
    ]
    assert [c["params"] for c in body["modules"]["fast"]["checks"]] == [{"message": "a"}]
    assert cancelled.is_set()


async def test_modules_run_in_parallel_with_their_checks_in_order(open_api: OpenApi) -> None:
    def sleeping(label: str) -> DoctorCheck:
        async def check() -> list[Check]:
            await asyncio.sleep(0.3)
            return [stub_check(label, True, label)]

        return check

    modules = [
        module_with("first", sleeping("first: a"), sleeping("first: b")),
        module_with("second", sleeping("second: a"), sleeping("second: b")),
    ]
    api = await open_api(modules=modules, first={}, second={})
    began = time.monotonic()
    body = (await api.post(STATUS_PATH, None)).json()
    assert time.monotonic() - began < 1.1  # 0.6 s per module, not 1.2 s for both
    for id in ("first", "second"):
        names = [c["name"] for c in body["modules"][id]["checks"]]
        assert names == [f"{id}: a", f"{id}: b"]


async def test_raising_check_gives_the_error_line(open_api: OpenApi) -> None:
    async def broken() -> list[Check]:
        raise KeyError("x")

    module = module_with("one", broken, returning(stub_check("one: after", True, "ok")))
    api = await open_api(modules=[module], one={})
    body = (await api.post(STATUS_PATH, None)).json()
    checks = body["modules"]["one"]["checks"]
    assert checks[0] == {
        "name": "check_name.module",
        "name_params": {"id": "one"},
        "ok": False,
        "code": "check.check_failed",
        "params": {"error": "KeyError"},
        "hint_code": None,
        "hint_params": {},
    }
    assert checks[1]["name"] == "one: after"


async def test_core_lines_are_the_doctors_without_the_api(
    open_api: OpenApi, config_dir: Path
) -> None:
    write_config(config_dir, "version: 2\ndisplay_usb:\n  enabled: false\n")
    api = await open_api(modules=[], platform=private_bus_platform(NO_BUS, service=FixedService()))
    body = (await api.post(STATUS_PATH, None)).json()
    session_lock = api.daemon.platform.session_lock
    assert session_lock is not None
    lock = [check_to_json(check) for check in await session_lock.diagnose()]
    names = [check["name"] for check in body["core"]]
    assert names == [
        "check_name.config",
        "check_name.api_token",
        "check_name.secrets",
        *(check["name"] for check in lock),
        "service-stub",
    ]
    assert body["core"][0]["ok"] is True
    assert body["core"][0]["params"] == {"path": str(config_dir / "config.yaml")}
    assert body["modules"] == {}


async def test_no_request_to_the_own_api(
    open_api: OpenApi, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A config and a token: the CLI doctor would now ask the daemon's API.
    write_config(config_dir)
    token = config_dir / "api_token"
    token.write_text("t" * 40)
    token.chmod(0o600)
    asked: list[str] = []

    def forbidden(name: str) -> Any:
        async def call(*_args: Any, **_kwargs: Any) -> Any:
            asked.append(name)
            raise AssertionError(name)

        return call

    for name in ("check_daemon", "check_extensions", "check_display_usb", "_fetch_state"):
        monkeypatch.setattr(doctor, name, forbidden(name))
    api = await open_api(platform=private_bus_platform(NO_BUS, service=FixedService()))
    # Any HTTP client session made, and any request sent, while the checks run.
    sessions: list[aiohttp.ClientSession] = []
    requests: list[tuple[str, str]] = []
    original_init = aiohttp.ClientSession.__init__
    original_request = aiohttp.ClientSession._request

    def init(self: aiohttp.ClientSession, *args: Any, **kwargs: Any) -> None:
        sessions.append(self)
        original_init(self, *args, **kwargs)

    async def request(self: aiohttp.ClientSession, method: str, url: Any, **kwargs: Any) -> Any:
        requests.append((method, str(url)))
        return await original_request(self, method, url, **kwargs)

    monkeypatch.setattr(aiohttp.ClientSession, "__init__", init)
    monkeypatch.setattr(aiohttp.ClientSession, "_request", request)
    body = (await api.post(STATUS_PATH, None)).json()
    assert asked == []
    assert sessions == []
    assert requests == [("POST", f"{api.panel.origin}{STATUS_PATH}")]  # the test's own
    names = {check["name"] for check in body["core"]}
    assert {"check_name.config", "check_name.api_token"} <= names
    # The USB line from `health` would be `check_name.display_usb` (the serial ports' line is not).
    assert not names & {"check_name.daemon_api", "check_name.extension", "check_name.display_usb"}
    assert next(c for c in body["core"] if c["name"] == "check_name.api_token")["ok"] is True


async def test_status_json_shape(open_api: OpenApi) -> None:
    nested = Check(
        "one.check_name",
        False,
        "one.check.detail",
        {"count": 3, "items": ["a", Message("one.item", {"x": "y"})], "why": Message("one.why")},
        hint_code="one.hint.fix",
        hint_params={"step": Message("one.step", {"n": 1})},
        name_params={"label": "L"},
    )
    api = await open_api(modules=[module_with("one", returning(nested))], one={})
    body = (await api.post(STATUS_PATH, None)).json()
    assert set(body) == {"checked_at", "core", "modules"}
    assert all(set(check) == CHECK_KEYS for check in body["core"])
    assert body["modules"]["one"] == {
        "enabled": True,
        "reason": None,
        "checks": [
            {
                "name": "one.check_name",
                "name_params": {"label": "L"},
                "ok": False,
                "code": "one.check.detail",
                "params": {
                    "count": 3,
                    "items": ["a", {"code": "one.item", "params": {"x": "y"}}],
                    "why": {"code": "one.why", "params": {}},
                },
                "hint_code": "one.hint.fix",
                "hint_params": {"step": {"code": "one.step", "params": {"n": 1}}},
            }
        ],
    }


async def test_a_raising_core_check_gives_its_error_line(open_api: OpenApi) -> None:
    class RaisingService(FixedService):
        async def diagnose(self) -> list[Check]:
            raise OSError("boom")

    api = await open_api(
        modules=[], platform=private_bus_platform(NO_BUS, service=RaisingService())
    )
    body = (await api.post(STATUS_PATH, None)).json()
    assert body["core"][-1] == {
        "name": "check_name.service",
        "name_params": {},
        "ok": False,
        "code": "check.check_failed",
        "params": {"error": "OSError"},
        "hint_code": None,
        "hint_params": {},
    }


async def test_a_failing_file_check_gives_its_error_line(
    open_api: OpenApi, config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_config(config_dir)

    def broken(_path: Path) -> Any:
        raise RuntimeError("x")

    monkeypatch.setattr(status, "check_token", broken)
    api = await open_api(modules=[], platform=private_bus_platform(NO_BUS, service=FixedService()))
    reply = await api.post(STATUS_PATH, None)
    assert reply.status == 200
    core = reply.json()["core"]
    assert [check["name"] for check in core[:3]] == [
        "check_name.config",
        "check_name.api_token",
        "check_name.secrets",
    ]
    assert (core[0]["ok"], core[2]["ok"]) == (True, True)
    assert core[1] == {
        "name": "check_name.api_token",
        "name_params": {},
        "ok": False,
        "code": "check.check_failed",
        "params": {"error": "RuntimeError"},
        "hint_code": None,
        "hint_params": {},
    }


async def test_a_timeout_error_inside_a_check_is_not_the_status_timeout(
    open_api: OpenApi,
) -> None:
    class TimingOutService(FixedService):
        async def diagnose(self) -> list[Check]:
            raise TimeoutError

    async def timing_out() -> list[Check]:
        raise TimeoutError

    api = await open_api(
        modules=[module_with("one", timing_out)],
        one={},
        platform=private_bus_platform(NO_BUS, service=TimingOutService()),
    )
    body = (await api.post(STATUS_PATH, None)).json()
    for check in (body["core"][-1], body["modules"]["one"]["checks"][0]):
        assert (check["code"], check["params"]) == ("check.check_failed", {"error": "TimeoutError"})


async def test_a_cancelled_run_does_not_clear_the_next_one(open_api: OpenApi) -> None:
    started, release = asyncio.Event(), asyncio.Event()
    calls = 0

    async def slow_to_cancel() -> list[Check]:
        nonlocal calls
        calls += 1
        started.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            await asyncio.sleep(0.1)  # still ending when the next run starts
            raise
        return [stub_check("one: a", True, "a")]

    api = await open_api(modules=[module_with("one", slow_to_cancel)], one={})
    board = api.daemon.settings_api.status
    cancelled = asyncio.create_task(board.refresh())
    await started.wait()
    closing = asyncio.create_task(board.close())
    await asyncio.sleep(0)  # the first run is cancelled, its checks still ending
    started.clear()
    second = asyncio.create_task(board.refresh())
    await started.wait()
    await closing
    assert cancelled.cancelled()
    joined = asyncio.create_task(board.refresh())  # joins the second run, does not start a third
    await asyncio.sleep(0.05)
    assert calls == 2
    release.set()
    assert await second is await joined
