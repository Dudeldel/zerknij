"""A save that changes only `layout` reloads it instead of restarting (layout editor spec §6)."""

import asyncio
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Literal

import pytest
import yaml

from tests.helpers.config import make_config
from tests.helpers.service import FakeServiceInstaller
from tests.helpers.wait import wait_until
from tests.settings.conftest import Api, OpenApi
from tests.test_app import NO_BUS, WEATHER, private_bus_platform
from zerknij.app import Daemon
from zerknij.core.topics import TopicStatus
from zerknij.layout.config import CarouselConfig, LayoutConfig
from zerknij.layout.model import LayoutCarousel, LayoutData
from zerknij.settings import restart as restart_module
from zerknij.settings.api import CONFIG_PATH
from zerknij.settings.restart import layout_only

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24

LAYOUT = {
    "bar": [],
    "screens": [
        {
            "name": "Moje",
            "icon": "bolt",
            "widgets": [{"type": "weather_now", "at": [0, 0], "size": [3, 2]}],
        }
    ],
}
OTHER_LAYOUT = {
    "bar": ["mail"],
    "screens": [
        {
            "name": "Inne",
            "icon": "home",
            "widgets": [{"type": "cpu", "at": [0, 0], "size": [3, 2]}],
        }
    ],
}
SECRETS_TEXT = (
    "version: 2\natlassian:\n  jira:\n    email: me@example.com\n    api_token: old-token\n"
)


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart_module, "RESTART_DELAY_S", 0.0)


def running_config(**extra: Any) -> dict[str, Any]:
    """The config `make_daemon` runs with (`weather=WEATHER`), as the file holds it."""
    return {
        "version": 2,
        "api": {"listen": "127.0.0.1:0"},
        "weather": {"latitude": WEATHER.latitude, "longitude": WEATHER.longitude},
        "claude": {"ccusage_command": [str(Path.home() / "ccusage-fake")]},
        **extra,
    }


async def start(
    open_api: OpenApi,
    config_dir: Path,
    *,
    mode: Literal["service", "manual"] = "service",
    layout: dict[str, Any] | None = None,
) -> tuple[Api, FakeServiceInstaller]:
    """A daemon running the config of `running_config` (with `layout`), and that file."""
    service = FakeServiceInstaller(runs=mode == "service")
    api = await open_api(
        platform=private_bus_platform(NO_BUS, service=service), weather=WEATHER, layout=layout
    )
    extra = {} if layout is None else {"layout": layout}
    (config_dir / "config.yaml").write_text(yaml.safe_dump(running_config(**extra)), "utf-8")
    (config_dir / "secrets.yaml").write_text(SECRETS_TEXT, encoding="utf-8")
    await wait_until(lambda: screen_names(api.daemon) is not None)
    return api, service


async def put(
    api: Api, config: dict[str, Any], changes: Sequence[dict[str, Any]] = ()
) -> dict[str, Any]:
    current = await api.json(CONFIG_PATH)
    body = {"revision": current["revision"], "config": config, "secret_changes": list(changes)}
    reply = await api.put(CONFIG_PATH, body)
    assert reply.status == 200, reply.text
    answer: dict[str, Any] = reply.json()
    return answer


def screen_names(daemon: Daemon) -> list[str] | None:
    state = daemon.store.get("layout")
    if state is None or state.status != TopicStatus.OK or state.data is None:
        return None
    return [screen.name for screen in LayoutData.model_validate(state.data).screens]


async def settled() -> None:
    """Long enough for a scheduled restart (no delay here) or a reload to have happened."""
    await asyncio.sleep(0.05)


async def test_layout_only_save_reloads(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir)
    assert (screen_names(api.daemon) or [""])[0] == "Start"
    assert await put(api, running_config(layout=LAYOUT)) == {"ok": True, "restart": "reloaded"}
    await wait_until(lambda: screen_names(api.daemon) == ["Moje"])
    await settled()
    assert service.restarts == 0
    # The API's copy of the running config follows the reload.
    assert api.daemon.settings_api._config.layout == LayoutConfig.model_validate(LAYOUT)
    assert await put(api, running_config(layout=OTHER_LAYOUT)) == {
        "ok": True,
        "restart": "reloaded",
    }
    await wait_until(lambda: screen_names(api.daemon) == ["Inne"])
    await settled()
    assert service.restarts == 0


def carousel_of(daemon: Daemon) -> LayoutCarousel | None:
    state = daemon.store.get("layout")
    if state is None or state.status != TopicStatus.OK or state.data is None:
        return None
    return LayoutData.model_validate(state.data).carousel


async def test_carousel_only_save_reloads(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir)
    assert carousel_of(api.daemon) == LayoutCarousel(auto_advance=True, interval_s=15)
    carousel = {"auto_advance": False, "interval": 40}
    assert await put(api, running_config(carousel=carousel)) == {
        "ok": True,
        "restart": "reloaded",
    }
    await wait_until(
        lambda: carousel_of(api.daemon) == LayoutCarousel(auto_advance=False, interval_s=40)
    )
    await settled()
    assert service.restarts == 0
    assert (screen_names(api.daemon) or [""])[0] == "Start"
    assert api.daemon.settings_api._config.carousel == CarouselConfig.model_validate(carousel)


async def test_removing_layout_reloads_default(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir, layout=LAYOUT)
    assert screen_names(api.daemon) == ["Moje"]
    assert await put(api, running_config()) == {"ok": True, "restart": "reloaded"}
    await wait_until(lambda: (screen_names(api.daemon) or [""])[0] == "Start")
    await settled()
    assert service.restarts == 0


async def test_layout_and_other_key_restarts(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir)
    config = running_config(layout=LAYOUT)
    config["weather"] = {"latitude": 1.0, "longitude": 2.0}
    answer = await put(api, config)
    assert answer == {"ok": True, "restart": "restarting", "instance": api.daemon.instance}
    await wait_until(lambda: service.restarts == 1)
    assert (screen_names(api.daemon) or [""])[0] == "Start"


async def test_secret_change_with_layout_restarts(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir)
    secret = {
        "section": "atlassian",
        "path": ["jira", "api_token"],
        "op": "set",
        "value": "new-token",
    }
    answer = await put(api, running_config(layout=LAYOUT), [secret])
    assert answer == {"ok": True, "restart": "restarting", "instance": api.daemon.instance}
    await wait_until(lambda: service.restarts == 1)
    assert (screen_names(api.daemon) or [""])[0] == "Start"


async def test_pending_change_restarts(open_api: OpenApi, config_dir: Path) -> None:
    api, _service = await start(open_api, config_dir, mode="manual")
    other = running_config()
    other["weather"] = {"latitude": 1.0, "longitude": 2.0}
    assert await put(api, other) == {"ok": True, "restart": "manual"}
    # Only `layout` differs from the file, but the weather change still waits for a restart.
    assert await put(api, {**other, "layout": LAYOUT}) == {"ok": True, "restart": "manual"}
    await settled()
    assert (screen_names(api.daemon) or [""])[0] == "Start"


async def test_pending_secret_change_restarts(open_api: OpenApi, config_dir: Path) -> None:
    api, _service = await start(open_api, config_dir, mode="manual")
    secret = {
        "section": "atlassian",
        "path": ["jira", "api_token"],
        "op": "set",
        "value": "new-token",
    }
    assert await put(api, running_config(), [secret]) == {"ok": True, "restart": "manual"}
    # The config differs from the running one only in `layout`, but the daemon still runs the old
    # secret: the save waits for a restart too.
    assert await put(api, running_config(layout=LAYOUT)) == {"ok": True, "restart": "manual"}
    await settled()
    assert (screen_names(api.daemon) or [""])[0] == "Start"


async def test_reload_in_manual_mode(open_api: OpenApi, config_dir: Path) -> None:
    api, _service = await start(open_api, config_dir, mode="manual")
    assert await put(api, running_config(layout=LAYOUT)) == {"ok": True, "restart": "reloaded"}
    await wait_until(lambda: screen_names(api.daemon) == ["Moje"])


async def test_unchanged_layout_save_is_none(open_api: OpenApi, config_dir: Path) -> None:
    api, service = await start(open_api, config_dir, layout=LAYOUT)
    assert await put(api, running_config(layout=LAYOUT)) == {"ok": True, "restart": "none"}
    await settled()
    assert service.restarts == 0
    assert screen_names(api.daemon) == ["Moje"]


def test_layout_only() -> None:
    weather = {"latitude": 52.2, "longitude": 21.0}
    running = make_config(weather=weather, layout=LAYOUT)
    assert layout_only(running, make_config(weather=weather, layout=LAYOUT))
    assert layout_only(running, make_config(weather=weather, layout=OTHER_LAYOUT))
    assert layout_only(running, make_config(weather=weather))
    assert not layout_only(running, make_config(weather={**weather, "latitude": 1.0}))
    assert not layout_only(
        running, make_config(weather={**weather, "latitude": 1.0}, layout=OTHER_LAYOUT)
    )
    carousel = {"auto_advance": False, "interval": 30}
    assert layout_only(running, make_config(weather=weather, carousel=carousel))
    assert not layout_only(
        running, make_config(weather={**weather, "latitude": 1.0}, carousel=carousel)
    )
