"""Złożenie M7: media, mic, makro Startup ze wszystkimi rodzajami kroków, standup i blokada.

Same atrapy (strażnik testów w conftest): prywatna szyna z odtwarzaczem, atrapa `pactl`, atrapa
`pgrep`, zapis wywołań `Launcher.launch` zamiast `systemd-run`, drzewo `/proc` w `tmp_path`,
rozszerzenie Chrome przez WS, Jira i Bitbucket przez `respx`, repo git w `tmp_path`.
"""

import asyncio
import contextlib
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from deskstation.app import Daemon
from deskstation.config import MacroConfig, MediaConfig, StandupConfig, TerminalTab
from deskstation.integrations import procs
from deskstation.integrations.bitbucket import API as BITBUCKET_API
from deskstation.integrations.terminal import MARKER_ENV, terminal_argv
from deskstation.secrets import Secrets
from tests.helpers import bitbucket_fixtures
from tests.helpers.clock import PinnedClock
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
from tests.helpers.wait import wait_until
from tests.macros.test_standup import NOW, make_work_repo
from tests.test_app import AUTH, TOKEN, make_daemon, receive_until, snapshot_with_session

ALL_TOPICS = [
    "session",
    "clock",
    "weather",
    "jira",
    "bitbucket",
    "calendar",
    "chat",
    "tasks",
    "claude_sessions",
    "claude_usage",
    "messengers",
    "discord",
    "mail",
    "media",
    "mic",
    "system",
    "macros",
    "health",
]
# Atrapa `pgrep -x`: działa proces, którego nazwa jest wierszem pliku `running` (ostatni argument).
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
    """Atrapy `pgrep`, `/proc` i `Launcher.launch`: uruchomione programy „działają” dalej.

    `spotify` po uruchomieniu trafia do listy `pgrep`, a karty `gnome-terminal` do drzewa `/proc`
    jako powłoki serwera terminala ze znacznikiem, tak jak w prawdziwej sesji.
    """

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.running = tmp_path / "pgrep-running"
        self.running.write_text("Discord\n", encoding="utf-8")
        script = tmp_path / "fake-pgrep"
        script.write_text(PGREP_SCRIPT.format(running=self.running), encoding="utf-8")
        script.chmod(0o755)
        monkeypatch.setattr(procs, "PGREP", str(script))
        self.proc = tmp_path / "proc"
        self.proc.mkdir()
        add_terminal_server(self.proc)
        monkeypatch.setattr(procs, "PROC", self.proc)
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
    """Atrapa rozszerzenia Chrome: każde `tab_group` kończy się wynikiem `{created: 3}`."""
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
        return_value=httpx.Response(200, json=search_page([issue("WF-1", summary="Opis")]))
    )
    # Bitbucket daje akcję `branch.open_pr` (bez makra, decyzja 2026-10-06); temat może być w błędzie.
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
    tabs_dir = tmp_path / "wfirma.pl"
    tabs_dir.mkdir()
    _, work = make_work_repo(tmp_path, "WF-7: coś")
    daemon = make_daemon(
        private_bus,
        tmp_path / "state.db",
        media=MediaConfig(player="testplayer"),
        jira=jira_config(),
        bitbucket=bitbucket_fixtures.bitbucket_config(),
        standup=StandupConfig(repos=[work], author_email="ja@example.invalid"),
        macros=[startup_macro(tabs_dir)],
        secrets=Secrets(jira=CREDENTIALS, bitbucket=bitbucket_fixtures.CREDENTIALS),
        # Commity repo testowego mają stałe daty: standup liczy `since` z zegara daemona.
        clock=PinnedClock(NOW),
    )
    monkeypatch.setattr(daemon.launcher, "launch", fake.launch)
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
    assert daemon.macros.ids() == ["startup", "standup", "branch.open_ticket"]
    await wait_until(daemon._session_active, timeout=3)
    await wait_until(lambda: (topic_data(daemon, "media") or {}).get("available") is True)
    await wait_until(lambda: topic_data(daemon, "mic") is not None)
    assert topic_data(daemon, "mic") == {"muted": False, "source": "alsa_input.test"}

    async with aiohttp.ClientSession(headers=AUTH) as http:
        ext_ws, _ = await connect_extension(http, url, "chrome", token=TOKEN)
        commands: list[Any] = []
        extension = asyncio.create_task(answer_tab_groups(ext_ws, commands))
        try:
            await wait_until(lambda: daemon.browser_hub.connected)
            async with http.ws_connect(f"{url}/api/v1/ws") as ws:
                hello = await ws.receive_json(timeout=3)
                assert hello["topics"] == ALL_TOPICS
                await receive_until(ws, snapshot_with_session("active"))

                # Startup od zera: Discord działa, reszta się uruchamia. Karty atrapy są w `/proc`
                # od razu, więc krok `terminal` nie czeka `TERMINAL_CONFIRM_S` (5 s, decyzja 8).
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
                    (TerminalTab(cwd=tabs_dir), f"startup/{TERMINAL_INDEX}/0"),
                    (TerminalTab(cwd=tabs_dir, command="claude"), f"startup/{TERMINAL_INDEX}/1"),
                ]
                assert fake.calls == [
                    (["spotify", "--audio-api=pulseaudio"], None, True),
                    (terminal_argv(tabs), None, False),
                ]

                # Powtórzenie niczego nie dubluje: launch i terminal pominięte.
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

                # Standup: tekst z Jiry i z git log repo w tmp_path.
                status, body = await run_macro(http, url, "standup")
                assert status == 200, body
                text = body["result"]["text"]
                assert "WF-1" in text and "WF-7-x" in text

                # Blokada: media, mic i macros bez danych, makro odrzucone.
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
