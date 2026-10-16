"""M7 assembly: media, mic, the Startup macro with every kind of step, standup and lock.

Fakes only (the test guard in conftest): a private bus with a player, fake `pactl` and `pgrep`,
a record of `AppLauncher.launch` calls instead of `systemd-run`, a `/proc` tree in `tmp_path`,
the Chrome extension over WS, Jira and Bitbucket through `respx`, a git repo in `tmp_path`.
"""

import asyncio
import contextlib
import functools
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers import bitbucket_fixtures
from tests.helpers.browser import browser_hub
from tests.helpers.clock import PinnedClock
from tests.helpers.config import make_secrets
from tests.helpers.extension import connect_extension, next_json
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.fake_mpris import ExportPlayer, track_metadata
from tests.helpers.fake_pactl import install_fake_pactl
from tests.helpers.fake_proc import add_tab, add_terminal_server
from tests.helpers.jira_fixtures import (
    ALL_STATUSES,
    CREDENTIALS,
    SITE,
    issue,
    jira_config,
    search_page,
    status_list,
)
from tests.helpers.macros import macro_ids
from tests.helpers.wait import wait_until
from tests.modules.macros.test_standup import NOW, make_work_repo
from tests.test_app import (
    AUTH,
    TOKEN,
    make_daemon,
    receive_until,
    session_active,
    snapshot_with_session,
)
from zerknij.app import Daemon
from zerknij.modules.atlassian.bitbucket import API as BITBUCKET_API
from zerknij.modules.macros.config import MacroConfig, StandupConfig
from zerknij.modules.media.config import MediaConfig
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.terminal import MARKER_ENV, LinuxTerminal, terminal_argv
from zerknij.platform.terminal import TerminalTabSpec

ALL_TOPICS = [
    "session",
    "clock",
    # The disabled modules (weather, google and mail, no sections) before the built ones.
    "weather",
    "calendar",
    "chat",
    "tasks",
    "mail",
    "discord",
    "messengers",
    "jira",
    "bitbucket",
    "claude_sessions",
    "claude_usage",
    "media",
    "mic",
    "system",
    "macros",
    "health",
]
# Fake `pgrep -x`: a process runs if its name is a line of the `running` file (last argument).
PGREP_SCRIPT = '#!/bin/sh\nfor last; do :; done\ngrep -qxF -- "$last" {running}\n'
URLS = ["https://mail.google.com/mail/u/?authuser=ja@example.invalid", "https://chat.google.com/"]
TERMINAL_INDEX = 3
_MARKER_RE = re.compile(rf"{MARKER_ENV}=([^ ']+)")


def startup_macro(tabs_dir: Path) -> MacroConfig:
    return MacroConfig.model_validate(
        {
            "id": "startup",
            "label": "Start dnia",
            "steps": [
                {"browser.tab_group": {"title": "komunikacja", "color": "blue", "urls": URLS}},
                {"launch": {"argv": ["discord"], "skip_if_running": "Discord"}},
                {
                    "launch": {
                        "argv": ["spotify", "--audio-api=pulseaudio"],
                        "skip_if_running": "spotify",
                    }
                },
                {
                    "terminal": {
                        "tabs": [
                            {"cwd": str(tabs_dir)},
                            {"cwd": str(tabs_dir), "command": "claude"},
                        ]
                    }
                },
                {"action": {"name": "source.refresh", "params": {"topic": "clock"}}},
                {"wait": {"seconds": 0.01}},
            ],
        }
    )


class Desktop:
    """Fakes for `pgrep`, `/proc` and `AppLauncher.launch`: launched programs keep "running".

    After launch, `spotify` goes into the `pgrep` list, and `gnome-terminal` tabs into the `/proc`
    tree as terminal-server shells with a marker, as in a real session.
    """

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.running = tmp_path / "pgrep-running"
        self.running.write_text("Discord\n", encoding="utf-8")
        script = tmp_path / "fake-pgrep"
        script.write_text(PGREP_SCRIPT.format(running=self.running), encoding="utf-8")
        script.chmod(0o755)
        # `make_daemon` builds the platform afterwards, so its launcher gets this `pgrep`.
        monkeypatch.setattr(
            "zerknij.platform.linux.LinuxLauncher",
            functools.partial(LinuxLauncher, pgrep=str(script)),
        )
        self.proc = tmp_path / "proc"
        self.proc.mkdir()
        add_terminal_server(self.proc)
        # The fake tree belongs to the test's user, not to the fake bus's `UID`.
        monkeypatch.setattr(
            "zerknij.platform.linux.LinuxTerminal",
            lambda launcher, **_: LinuxTerminal(launcher, proc=self.proc),
        )
        self.calls: list[tuple[list[str], Mapping[str, str] | None, bool]] = []
        self._next_pid = 1000

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append((list(argv), env, login_shell))
        if argv[0] == "spotify":
            with self.running.open("a", encoding="utf-8") as handle:
                handle.write("spotify\n")
        elif argv[0] == "gnome-terminal":
            for marker in _MARKER_RE.findall(" ".join(argv)):
                self._next_pid += 1
                add_tab(self.proc, self._next_pid, marker)


async def answer_tab_groups(ws: aiohttp.ClientWebSocketResponse, seen: list[Any]) -> None:
    """Fake Chrome extension: every `tab_group` ends with the result `{created: 3}`."""
    while True:
        cmd = await next_json(ws, timeout=30)
        seen.append(cmd)
        if cmd.get("type") != "cmd" or cmd.get("name") != "tab_group":
            continue
        await ws.send_json(
            {"v": 1, "type": "cmd_result", "id": cmd["id"], "ok": True, "result": {"created": 3}}
        )


def mock_atlassian(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    respx_mock.post(f"{SITE}/rest/api/3/search/jql").mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-1", summary="Opis")]))
    )
    # Bitbucket provides `branch.open_pr` (no macro, decision 2026-10-06); topic may be in error.
    respx_mock.route(url__startswith=BITBUCKET_API).mock(return_value=httpx.Response(503))


@pytest.fixture
async def m7(
    private_bus: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    respx_mock: respx.MockRouter,
    players: ExportPlayer,
) -> AsyncIterator[tuple[Daemon, Desktop, Any, Path]]:
    mock_atlassian(respx_mock)
    desktop_bus = await export_desktop(private_bus)
    await players(status="Playing", metadata=track_metadata())
    install_fake_pactl(tmp_path, monkeypatch)
    fake = Desktop(tmp_path, monkeypatch)
    tabs_dir = tmp_path / "app"
    tabs_dir.mkdir()
    _, work = make_work_repo(tmp_path, "DEMO-7: coś")
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        media=MediaConfig(player="testplayer"),
        jira=jira_config(),
        bitbucket=bitbucket_fixtures.bitbucket_config(),
        standup=StandupConfig(repos=[work], author_email="ja@example.invalid"),
        macros=[startup_macro(tabs_dir)],
        secrets=make_secrets(jira=CREDENTIALS, bitbucket=bitbucket_fixtures.CREDENTIALS),
        # The test repo's commits have fixed dates: standup computes `since` from the daemon clock.
        clock=PinnedClock(NOW),
    )
    monkeypatch.setattr(daemon.platform.launcher, "launch", fake.launch)
    await daemon.start()
    try:
        yield daemon, fake, desktop_bus, tabs_dir
    finally:
        await daemon.stop()
        desktop_bus.bus.disconnect()


def topic_data(daemon: Daemon, topic: str) -> dict[str, Any] | None:
    state = daemon.store.get(topic)
    return None if state is None else state.data


async def run_macro(
    http: aiohttp.ClientSession, url: str, macro_id: str
) -> tuple[int, dict[str, Any]]:
    async with http.post(f"{url}/api/v1/actions/macro.run", json={"id": macro_id}) as response:
        return response.status, await response.json()


def step_flags(result: dict[str, Any]) -> list[tuple[int, bool, bool]]:
    return [(step["index"], step["ok"], step["skipped"]) for step in result["steps"]]


async def test_m7_assembly(m7: tuple[Daemon, Desktop, Any, Path]) -> None:
    daemon, fake, desktop_bus, tabs_dir = m7
    assert desktop_bus.session is not None
    url = f"http://127.0.0.1:{daemon.server.bound_port}"
    assert macro_ids(daemon) == ["startup", "standup", "branch.open_ticket"]
    await wait_until(functools.partial(session_active, daemon), timeout=3)
    await wait_until(lambda: (topic_data(daemon, "media") or {}).get("available") is True)
    await wait_until(lambda: topic_data(daemon, "mic") is not None)
    assert topic_data(daemon, "mic") == {"muted": False, "source": "alsa_input.test"}

    async with aiohttp.ClientSession(headers=AUTH) as http:
        ext_ws, _ = await connect_extension(http, url, "chrome", token=TOKEN)
        commands: list[Any] = []
        extension = asyncio.create_task(answer_tab_groups(ext_ws, commands))
        try:
            await wait_until(lambda: browser_hub(daemon).connected)
            async with http.ws_connect(f"{url}/api/v1/ws") as ws:
                hello = await ws.receive_json(timeout=3)
                assert hello["topics"] == ALL_TOPICS
                await receive_until(ws, snapshot_with_session("active"))

                # Startup from scratch: Discord runs, the rest launches. The fake's tabs are in
                # `/proc` already, so `terminal` does not wait `TERMINAL_CONFIRM_S` (5 s, dec. 8).
                loop = asyncio.get_running_loop()
                began = loop.time()
                status, body = await run_macro(http, url, "startup")
                assert loop.time() - began < 4.0
                assert status == 200, body
                result = body["result"]
                assert result["ok"] is True
                assert step_flags(result) == [
                    (0, True, False),
                    (1, True, True),
                    (2, True, False),
                    (3, True, False),
                    (4, True, False),
                    (5, True, False),
                ]
                tab_groups = [cmd for cmd in commands if cmd.get("name") == "tab_group"]
                assert [cmd["params"]["urls"] for cmd in tab_groups] == [URLS]
                tabs = [
                    (TerminalTabSpec(cwd=tabs_dir), f"startup/{TERMINAL_INDEX}/0"),
                    (
                        TerminalTabSpec(cwd=tabs_dir, command="claude"),
                        f"startup/{TERMINAL_INDEX}/1",
                    ),
                ]
                assert fake.calls == [
                    (["spotify", "--audio-api=pulseaudio"], None, True),
                    (terminal_argv(tabs), None, False),
                ]

                # Repeating duplicates nothing: launch and terminal are skipped.
                status, body = await run_macro(http, url, "startup")
                assert status == 200, body
                assert body["result"]["ok"] is True
                flags = step_flags(body["result"])
                assert [skipped for _, _, skipped in flags] == [
                    False,
                    True,
                    True,
                    True,
                    False,
                    False,
                ]
                assert len(fake.calls) == 2

                macros = (topic_data(daemon, "macros") or {})["macros"]
                assert [item["id"] for item in macros] == [
                    "startup",
                    "standup",
                    "branch.open_ticket",
                ]
                assert macros[0]["last_run"]["ok"] is True

                # Standup: text from Jira and from the git log of the repo in tmp_path.
                status, body = await run_macro(http, url, "standup")
                assert status == 200, body
                text = body["result"]["text"]
                assert "DEMO-1" in text and "DEMO-7-x" in text

                # Lock: media, mic and macros without data, macro rejected.
                desktop_bus.session.set_locked(True)
                locked = await receive_until(ws, snapshot_with_session("locked"))
                for topic in ("media", "mic", "macros"):
                    assert locked["topics"][topic]["status"] == "redacted", topic
                    assert locked["topics"][topic]["data"] is None, topic
                status, body = await run_macro(http, url, "startup")
                assert status == 423 and body["error"]["code"] == "locked"
                assert len(fake.calls) == 2
                desktop_bus.session.set_locked(False)
                await receive_until(ws, snapshot_with_session("active"))
        finally:
            extension.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await extension
            await ext_ws.close()
