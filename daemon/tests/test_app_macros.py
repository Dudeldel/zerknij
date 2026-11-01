"""Macros in the assembled daemon (spec §10, §5.4, §5.5, §6, §11)."""

import asyncio
import functools
from pathlib import Path
from typing import Any

import aiohttp
import pytest

from tests.helpers import bitbucket_fixtures, jira_fixtures
from tests.helpers.browser import browser_hub
from tests.helpers.config import make_secrets
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.macros import macro_ids, macro_running, macros_info, start_macros
from tests.helpers.wait import wait_until
from tests.test_app import (
    AUTH,
    NO_BUS,
    TOKEN,
    make_daemon,
    receive_until,
    session_active,
    snapshot_with_session,
    topic_order,
)
from zerknij.api.schema import TOPIC_MODELS
from zerknij.app import Daemon
from zerknij.core.actions import ActionError
from zerknij.modules.macros.config import MacroBoardConfig, MacroConfig
from zerknij.modules.macros.model import MacrosData

pytestmark = pytest.mark.linux_only

DEMO = MacroConfig.model_validate(
    {
        "id": "demo",
        "label": "Demo",
        "steps": [
            {"wait": {"seconds": 0.05}},
            {"action": {"name": "source.refresh", "params": {"topic": "clock"}}},
        ],
    }
)
# Lock during the first step (3 s of slack for delivering the lock): the second step ends
# `locked` (decision 2).
LOCKABLE = MacroConfig.model_validate(
    {
        "id": "lockable",
        "label": "Do blokady",
        "steps": [{"wait": {"seconds": 3}}, {"wait": {"seconds": 0.01}}],
    }
)
SLOW = MacroConfig.model_validate(
    {"id": "slow", "label": "Wolne", "steps": [{"wait": {"seconds": 10}}]}
)
GMAIL = "https://mail.google.com/mail/u/?authuser=ja@example.invalid"
TABS = MacroConfig.model_validate(
    {
        "id": "tabs",
        "label": "Karty",
        "steps": [
            {
                "browser.tabs": {
                    "tabs": [
                        "https://www.facebook.com/messages/",
                        {"url": GMAIL, "title": "ja@example.invalid"},
                    ]
                }
            }
        ],
    }
)


def base_url(daemon: Daemon) -> str:
    return f"http://127.0.0.1:{daemon.server.bound_port}"


def macro_finished(message: dict[str, Any]) -> bool:
    return message["type"] == "event" and message["kind"] == "macro.finished"


async def test_macro_run_over_http_ws_and_lock(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = make_daemon(private_bus, tmp_path / "state.db", macros=[DEMO, LOCKABLE])
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        url = base_url(daemon)
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{url}/api/v1/ws") as ws,
        ):
            hello = await ws.receive_json(timeout=3)
            assert hello["topics"] == topic_order()
            await receive_until(ws, snapshot_with_session("active"))

            response = await http.post(f"{url}/api/v1/actions/macro.run", json={"id": "demo"})
            assert response.status == 200
            body = await response.json()
            assert body["ok"] is True
            assert body["result"]["ok"] is True
            assert len(body["result"]["steps"]) == 2
            event = await receive_until(ws, macro_finished)
            assert event["data"] == {"id": "demo", "ok": True, "result": body["result"]}

            response = await http.get(f"{url}/api/v1/state")
            (demo, lockable, _settings) = (await response.json())["topics"]["macros"]["data"][
                "macros"
            ]
            assert (demo["id"], demo["label"], demo["running"]) == ("demo", "Demo", False)
            assert demo["last_run"]["ok"] is True
            assert demo["last_run"]["error"] is None
            assert lockable["last_run"] is None

            # Macro started while `active`, lock midway: it stops before the next step.
            await ws.send_json(
                {
                    "v": 1,
                    "type": "action",
                    "id": "a1",
                    "name": "macro.run",
                    "params": {"id": "lockable"},
                }
            )
            await wait_until(lambda: macro_running(daemon, "lockable"))
            desktop.session.set_locked(True)
            locked = await receive_until(ws, snapshot_with_session("locked"))
            assert locked["topics"]["macros"]["status"] == "redacted"
            assert locked["topics"]["macros"]["data"] is None
            event = await receive_until(ws, macro_finished)
            assert event["data"] == {"id": "lockable", "ok": False}
            info = {item["id"]: item for item in macros_info(daemon)}
            assert info["lockable"]["last_run"]["error"] == {
                "code": "locked",
                "message": "Komputer jest zablokowany",
            }
            desktop.session.set_locked(False)
            await receive_until(ws, snapshot_with_session("active"))
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_last_run_survives_restart(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    db_path = tmp_path / "state.db"
    daemon = make_daemon(private_bus, db_path, macros=[DEMO])
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        result = await daemon.registry.invoke("macro.run", {"id": "demo"}, active=True)
        assert result["ok"] is True
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
    again = make_daemon(NO_BUS, db_path, macros=[DEMO])
    await again.start()
    try:
        (demo, _settings) = macros_info(again)
        assert demo["running"] is False
        assert demo["last_run"]["ok"] is True
    finally:
        await again.stop()


async def test_stop_with_running_macro_fits_budget(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", macros=[SLOW])
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        caller = asyncio.create_task(
            daemon.registry.invoke("macro.run", {"id": "slow"}, active=True)
        )
        await wait_until(lambda: macro_running(daemon, "slow"))
        loop = asyncio.get_running_loop()
        began = loop.time()
        await daemon.stop()
        assert loop.time() - began <= 3.0
        with pytest.raises(ActionError) as info:
            await caller
        assert info.value.code == "unavailable"
    finally:
        desktop.bus.disconnect()


async def test_builtin_branch_macros_follow_config_macros(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        macros=[DEMO],
        jira=jira_fixtures.jira_config(),
        bitbucket=bitbucket_fixtures.bitbucket_config(),
        secrets=make_secrets(
            jira=jira_fixtures.CREDENTIALS, bitbucket=bitbucket_fixtures.CREDENTIALS
        ),
    )
    try:
        start_macros(daemon)
        assert macro_ids(daemon) == ["demo", "branch.open_ticket", "settings.open"]
        assert [(item["id"], item["label"]) for item in macros_info(daemon)] == [
            ("demo", "Demo"),
            ("branch.open_ticket", "Ticket z gałęzi"),
            ("settings.open", "Ustawienia daemona"),
        ]
    finally:
        await daemon.stop()


async def test_without_atlassian_no_branch_macros(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        start_macros(daemon)
        assert macro_ids(daemon) == ["settings.open"]  # the only built-in that needs no module
        assert "macro.run" in daemon.registry.names()
    finally:
        await daemon.stop()


async def test_browser_tabs_step_sends_open_tabs(private_bus: str, tmp_path: Path) -> None:
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db", macros=[TABS])
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        async with aiohttp.ClientSession(headers=AUTH) as http:
            ext_ws, _ = await connect_extension(http, base_url(daemon), "chrome", token=TOKEN)
            await wait_until(lambda: browser_hub(daemon).connected)
            caller = asyncio.create_task(
                daemon.registry.invoke("macro.run", {"id": "tabs"}, active=True)
            )
            cmd = await next_json(ext_ws)
            assert (cmd["type"], cmd["name"]) == ("cmd", "open_tabs")
            assert cmd["params"] == {
                "tabs": [
                    {"url": "https://www.facebook.com/messages/"},
                    {"url": GMAIL, "title": "ja@example.invalid"},
                ]
            }
            await ext_ws.send_json(
                {
                    "v": 1,
                    "type": "cmd_result",
                    "id": cmd["id"],
                    "ok": True,
                    "result": {"created": 1},
                }
            )
            result = await caller
            assert result["ok"] is True
            assert [(s["ok"], s["skipped"]) for s in result["steps"]] == [(True, False)]
            await ext_ws.close()
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


def test_schema_has_macros_model() -> None:
    assert TOPIC_MODELS["macros"] is MacrosData


async def test_macro_look_and_default_favorites_in_topic(tmp_path: Path) -> None:
    styled = MacroConfig.model_validate(
        {
            "id": "styled",
            "label": "Z wyglądem",
            "icon": "code",
            "color": "cyan",
            "steps": [{"wait": {"seconds": 0.01}}],
        }
    )
    macros = [styled, DEMO, LOCKABLE, SLOW]
    daemon = make_daemon(NO_BUS, tmp_path / "state.db", macros=macros)
    try:
        start_macros(daemon)
        state = daemon.store.get("macros")
        assert state is not None and state.data is not None
        info = {item["id"]: item for item in macros_info(daemon)}
        assert (info["styled"]["icon"], info["styled"]["color"]) == ("code", "cyan")
        assert (info["demo"]["icon"], info["demo"]["color"]) == (None, None)
        # Without `macro_board`: the first three macros.
        assert state.data["favorites"] == ["styled", "demo", "lockable"]
    finally:
        await daemon.stop()


async def test_configured_favorites_skip_missing_builtin(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        macros=[DEMO, LOCKABLE],
        macro_board=MacroBoardConfig(favorites=["standup", "demo"]),
    )
    try:
        start_macros(daemon)
        state = daemon.store.get("macros")
        assert state is not None and state.data is not None
        assert state.data["favorites"] == ["demo"]
    finally:
        await daemon.stop()


async def test_explicit_empty_favorites_in_topic(tmp_path: Path) -> None:
    daemon = make_daemon(
        NO_BUS,
        tmp_path / "state.db",
        macros=[DEMO],
        macro_board=MacroBoardConfig(favorites=[]),
    )
    try:
        start_macros(daemon)
        state = daemon.store.get("macros")
        assert state is not None and state.data is not None
        assert state.data["favorites"] == []
    finally:
        await daemon.stop()
