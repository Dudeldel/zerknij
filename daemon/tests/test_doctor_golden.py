"""Golden outputs of `zerknij doctor`: the report of each scenario, byte for byte.

Each scenario builds its files in `tmp_path` (config, secrets, token, Claude and Codex homes) and
runs what `zerknij doctor` runs after the file migration: `print_checks(await run_checks(...))`.
The text is compared with `tests/golden/doctor/<scenario>.txt` after the temporary directory and
the ports of the local servers are replaced by `<tmp>` and `<port>`. `ZERKNIJ_UPDATE_GOLDEN=1`
rewrites the golden files instead of comparing.

The scenarios borrow fixtures from other test modules (the atlassian `test_discover_repos`, the
claude `test_checks` and `test_usage`, the google `test_checks`, the weather `test_source`), so
editing those changes the goldens. `short_codex_home()` lives outside `tmp_path` because a Unix
socket path must be short. The conftest guards are not part of any golden: the platform comes
with a fake `pactl`, fake stats and a fake ModemManager unless a scenario passes its own.
"""

import dataclasses
import os
import re
import shutil
import socket
import subprocess
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from tests.helpers.bitbucket_fixtures import (
    WORKSPACE,
    pr_page,
    pull_request,
    user_body,
)
from tests.helpers.clock import FakeClock
from tests.helpers.fake_codex import fake_codex_command
from tests.helpers.fake_codex_daemon import short_codex_home, socket_path
from tests.helpers.fake_dbus import UID, FakeDiscordApp, export_desktop
from tests.helpers.fake_mpris import ExportPlayer
from tests.helpers.fake_pactl import FakePactl, install_fake_pactl
from tests.helpers.fake_sysstats import add_hwmon, add_net, minimal_tree
from tests.helpers.google import EMAIL
from tests.helpers.jira_fixtures import (
    ALL_STATUSES,
    issue,
    search_page,
    status_list,
)
from tests.helpers.jira_fixtures import (
    SITE as JIRA_SITE,
)
from tests.modules.atlassian.test_discover_repos import HIT, MISS, mock_workspace, pulls
from tests.modules.claude.test_checks import CCUSAGE_FIXTURE
from tests.modules.claude.test_usage import fixture as usage_fixture
from tests.modules.claude.test_usage import write_credentials
from tests.modules.google.test_checks import install_account, install_client, mock_apis
from tests.modules.weather.test_source import forecast
from zerknij import doctor, paths
from zerknij.config import ApiConfig
from zerknij.core.modules import Module, ModuleConfigError, ModuleContext, ModuleParts
from zerknij.doctor import print_checks, run_checks
from zerknij.logging_setup import masker
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.atlassian.bitbucket import API as BITBUCKET_API
from zerknij.modules.claude import hooks as claude_hooks
from zerknij.modules.claude.usage import USAGE_URL
from zerknij.modules.codex import hooks as codex_hooks
from zerknij.modules.google.calendar import EVENTS_URL
from zerknij.modules.google.chat import API as CHAT_API
from zerknij.modules.weather.client import FORECAST_URL
from zerknij.platform import Platform
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux.serial import LinuxSerialPorts
from zerknij.platform.linux.service import LinuxServiceInstaller
from zerknij.platform.linux.stats import LinuxSystemStats
from zerknij.platform.terminal import TerminalTabSpec

pytestmark = pytest.mark.linux_only  # the Linux platform's lines (logind, GNOME, systemd)


GOLDEN_DIR = Path(__file__).parent / "golden" / "doctor"
UPDATE_ENV = "ZERKNIJ_UPDATE_GOLDEN"
TOKEN = "t" * 40
PORT_PLACEHOLDER = "<port>"
TMP_PLACEHOLDER = "<tmp>"


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> FakeClock:
    """`doctor` clock at 2026-09-29 10:20 (Europe/Warsaw), before the credentials' expiry."""
    clock = FakeClock()
    monkeypatch.setattr(doctor, "SystemClock", lambda: clock)
    return clock


class Env:
    """The files and the environment of one scenario, all under `tmp_path`."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, http: respx.MockRouter
    ) -> None:
        self.monkeypatch = monkeypatch
        self.http = http
        self.tmp = tmp_path
        self.ports: set[int] = set()
        self.roots: list[str] = []
        self.config_dir = tmp_path / "config"
        self.config_dir.mkdir()
        monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(self.config_dir))
        monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
        self.no_bus = f"unix:path={tmp_path}/no-bus"
        self._pactl: FakePactl | None = None

    def config(self, config: dict[str, Any] | str) -> None:
        """Writes `config.yaml`. A mapping without `api` gets a port nobody listens on, so that
        a scenario with a token never reaches the real daemon on the default port.
        """
        if isinstance(config, str):
            text = config
        else:
            config = {"api": {"listen": f"127.0.0.1:{self.free_port()}"}, **config}
            text = yaml.safe_dump({"version": 2, **config})
        (self.config_dir / "config.yaml").write_text(text, encoding="utf-8")

    def secrets(self, secrets: dict[str, Any], *, mode: int = 0o600) -> None:
        path = paths.secrets_file()
        path.write_text(yaml.safe_dump({"version": 2, **secrets}), encoding="utf-8")
        path.chmod(mode)

    def token(self, *, mode: int = 0o600) -> None:
        path = paths.api_token_file()
        path.write_text(TOKEN, encoding="ascii")
        path.chmod(mode)

    def systemctl(self, state: str, *, name: str = "systemctl") -> str:
        """A `systemctl` that prints `state`; the path to pass to the installer."""
        script = self.tmp / "fake-bin" / name
        script.parent.mkdir(exist_ok=True)
        script.write_text(f"#!/bin/sh\necho {state}\n", encoding="utf-8")
        script.chmod(0o755)
        return str(script)

    def curl(self, *, present: bool) -> None:
        """`curl` is (not) on `PATH` for the hook checks; every other program is looked up."""
        real = shutil.which

        def which(name: str, *args: Any, **kwargs: Any) -> str | None:
            if name == "curl":
                return "/usr/bin/curl" if present else None
            return real(name, *args, **kwargs)

        self.monkeypatch.setattr(shutil, "which", which)

    def free_port(self) -> int:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port: int = sock.getsockname()[1]
        self.ports.add(port)
        return port

    def pactl(self) -> FakePactl:
        """The fake `pactl` of this scenario (installed once)."""
        if self._pactl is None:
            self._pactl = install_fake_pactl(self.tmp, self.monkeypatch)
        return self._pactl

    def platform(
        self, *, bus: str | None = None, systemctl: str = "inactive", **overrides: Any
    ) -> Platform:
        """The Linux platform on the fake `bus` (none: a bus that does not exist) with a fake
        `systemctl`, `pactl`, stats and ModemManager; `overrides` replace capabilities, `None`
        removes one.
        """
        address = bus or self.no_bus
        if "service" not in overrides:
            overrides["service"] = LinuxServiceInstaller(systemctl=self.systemctl(systemctl))
        if "microphone" not in overrides:
            overrides["microphone"] = self.pactl().microphone()
        if "stats" not in overrides:
            overrides["stats"] = fake_stats(self)
        if "serial" not in overrides:
            overrides["serial"] = LinuxSerialPorts(
                modemmanager_command=(self.systemctl("inactive", name="mm"), "is-active", "mm"),
                rule_dirs=(self.tmp / "no-rules",),
            )
        return linux_platform(
            uid=UID, system_bus_address=address, session_bus_address=address, **overrides
        )

    def normalise(self, text: str) -> str:
        for root in {str(self.tmp), str(self.tmp.resolve()), *self.roots}:
            text = text.replace(root, TMP_PLACEHOLDER)
        text = re.sub(r"(dysk \S+): \d+%", r"\1: <pct>%", text)
        for port in self.ports:
            text = re.sub(rf"(?<!\d){port}(?!\d)", PORT_PLACEHOLDER, text)
        return text


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, respx_mock: respx.MockRouter) -> Env:
    """The scenario's files; HTTP goes only through `env.http` (a request without a route fails)."""
    return Env(monkeypatch, tmp_path, respx_mock)


@pytest.fixture(autouse=True)
def closed_default_api(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """`doctor` falls back to the default `api` (the real service's port) when the config is
    missing or broken: point that default at a port nobody listens on.
    """
    port = env.free_port()
    monkeypatch.setattr(doctor, "ApiConfig", lambda: ApiConfig(listen=f"127.0.0.1:{port}"))


def without(platform: Platform, *fields: str) -> Platform:
    """`platform` without the capabilities named by the `Platform` fields."""
    return dataclasses.replace(platform, **dict.fromkeys(fields))


async def report(
    env: Env,
    capsys: pytest.CaptureFixture[str],
    platform: Platform,
    *,
    modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES,
    discover_repos: bool = False,
) -> tuple[str, int]:
    """What `zerknij doctor` prints (stdout) and its exit code."""
    checks = await run_checks(discover_repos=discover_repos, platform=platform, modules=modules)
    capsys.readouterr()  # integration logs go to stderr in the CLI, not into the report
    code = print_checks(checks)
    return env.normalise(capsys.readouterr().out), code


def compare(name: str, text: str) -> None:
    path = GOLDEN_DIR / f"{name}.txt"
    if os.environ.get(UPDATE_ENV) == "1":
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    assert path.read_text(encoding="utf-8") == text


def parts(*named: tuple[str, str]) -> str:
    """Several reports in one golden file, each under a `## <title>` line."""
    return "".join(f"## {title}\n{text}" for title, text in named)


# --- the scenarios ---


async def test_no_config(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    text, code = await report(env, capsys, env.platform())
    assert code == 1
    compare("no_config", text)


async def test_config_error(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    env.config("version: 2\nweather:\n  latitude: 99\n  longitude: 21\nfoo: 1\n")
    env.token(mode=0o644)
    platform = env.platform()
    unreadable_token, code = await report(env, capsys, platform)
    assert code == 1
    # A readable token with a broken config: the daemon check falls back to the default `api`.
    env.token()
    default_api, code = await report(env, capsys, platform)
    assert code == 1
    compare(
        "config_error",
        parts(("token with the wrong mode", unreadable_token), ("valid token", default_api)),
    )


async def test_defaults_only(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """Core keys only: the modules enabled by default run on fakes, the daemon is not running.

    `claude` keeps its default `ccusage_command` (nvm paths under the scenario's `HOME`, which do
    not exist), so its ccusage line says the program cannot start: that is the intended content.
    """
    env.config({})
    env.token()
    env.curl(present=True)
    text, code = await report(env, capsys, env.platform())
    assert code == 1
    compare("defaults_only", text)


async def test_secrets_error(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """A secrets file with the wrong mode: the modules that need secrets are skipped."""
    env.config(
        {
            "atlassian": {
                "jira": {"site": "https://demo.atlassian.net", "statuses": ["To Dev"]},
                "bitbucket": {"workspace": "demo-ws", "repos": ["alpha"]},
            },
            "weather": {"latitude": 52.2, "longitude": 21.0},
        }
    )
    env.secrets(
        {"atlassian": {"jira": {"email": "ktos@example.invalid", "api_token": "tajne-jira"}}},
        mode=0o644,
    )
    env.curl(present=True)
    env.http.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    text, code = await report(env, capsys, env.platform())
    assert code == 1
    assert "tajne" not in text
    compare("secrets_error", text)


def with_build(
    modules: Sequence[Module[Any, Any]], module_id: str, build: Callable[..., ModuleParts]
) -> tuple[Module[Any, Any], ...]:
    return tuple(
        dataclasses.replace(module, build=build) if module.id == module_id else module
        for module in modules
    )


async def test_build_error(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """A module that cannot be built gives its own line, the modules after it are skipped."""
    env.config({"weather": {"latitude": 52.2, "longitude": 21.0}})
    env.token()
    env.http.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    env.curl(present=True)

    def bad_config(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zła współrzędna w sekcji weather")

    def crash(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise RuntimeError("SEKRET")

    platform = env.platform()
    first, code = await report(
        env, capsys, platform, modules=with_build(BUILTIN_MODULES, "weather", bad_config)
    )
    assert code == 1
    second, code = await report(
        env, capsys, platform, modules=with_build(BUILTIN_MODULES, "mic", crash)
    )
    assert code == 1
    assert "SEKRET" not in first + second
    compare("build_error", parts(("ModuleConfigError", first), ("RuntimeError", second)))


async def test_disabled_reasons(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """Every reason a module does not run: no section, `enabled: false`, a missing capability
    (✔ for `mic`, present only by default; ✘ for `discord`, written in the config), a missing
    service and a provider that is switched off.
    """
    env.config(
        {
            "system": {"enabled": False},
            "browser": {"enabled": False},
            "discord": {},
            "atlassian": {"jira": {"site": "https://demo.atlassian.net", "statuses": ["To Dev"]}},
            "google": {
                "accounts": {"work": {"email": "ktos@example.invalid"}},
                "calendar": {},
            },
            "mail": {
                "accounts": [
                    {"email": "ktos@example.invalid", "label": "Praca", "webmail": "gmail"}
                ]
            },
        }
    )
    env.secrets(
        {"atlassian": {"jira": {"email": "ktos@example.invalid", "api_token": "tajne-jira"}}}
    )
    env.token()
    env.curl(present=True)
    platform = env.platform(microphone=None, notifications=None)
    switched_off, code = await report(env, capsys, platform)
    assert code == 1
    no_provider = tuple(module for module in BUILTIN_MODULES if module.id != "browser")
    missing, code = await report(env, capsys, platform, modules=no_provider)
    assert code == 1
    compare(
        "disabled_reasons",
        parts(("provider switched off", switched_off), ("no provider", missing)),
    )


# --- the world of `all_ok` and `all_failing`: fakes of everything a module talks to ---

GIT_ENV = {
    "GIT_AUTHOR_NAME": "A",
    "GIT_AUTHOR_EMAIL": "ktos@example.invalid",
    "GIT_COMMITTER_NAME": "A",
    "GIT_COMMITTER_EMAIL": "ktos@example.invalid",
}
CLAUDE_HOOK_URL_PATH = claude_hooks.HOOK_URL_PATH


def git(repo: Path, *args: str) -> None:
    env = {**GIT_ENV, "PATH": os.environ["PATH"], "HOME": str(repo.parent)}
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def make_repo(
    path: Path, branch: str, *, origin: str | None = None, remote_refs: Sequence[str] = ()
) -> Path:
    """A repo with one commit on `branch`, an optional `origin` and remote branches (no fetch)."""
    path.mkdir(parents=True)
    git(path, "init", "-b", branch)
    git(path, "commit", "--allow-empty", "-m", "start")
    if origin is not None:
        git(path, "remote", "add", "origin", origin)
    for ref in remote_refs:
        git(path, "update-ref", f"refs/remotes/{ref}", "HEAD")
    return path


class FakeLauncher:
    """`AppLauncher` with no processes: `problems` maps a program to its problem text."""

    def __init__(
        self,
        *,
        running: Collection[str] = (),
        names: Collection[str] = (),
        problems: Mapping[str, str] | None = None,
        service_path: str | None = "/usr/bin:/bin",
    ) -> None:
        self.running = set(running)
        self.names = set(names)
        self.problems = dict(problems or {})
        self.path = service_path

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        raise AssertionError("doctor launches nothing")

    async def is_running(self, name: str) -> bool:
        return name in self.running

    def process_names(self) -> set[str]:
        return set(self.names)

    async def service_path(self) -> str | None:
        return self.path

    async def program_problem(self, program: str, path: str) -> str | None:
        return self.problems.get(program)


class FakeTerminal:
    program = "gnome-terminal"

    async def open_tabs(self, tabs: Sequence[tuple[TerminalTabSpec, str]]) -> None:
        raise AssertionError("doctor opens no terminal")

    def running_markers(self, prefix: str) -> set[str]:
        return set()


def fake_stats(env: Env, *, disk: Path | None = None) -> LinuxSystemStats:
    """Computer stats on a small `/proc` and `/sys` with a sensor and two interfaces."""
    proc, sysfs, disk_dir = minimal_tree(env.tmp / "stats")
    add_hwmon(sysfs, 0, "coretemp", {"Package id 0": 60000})
    add_net(sysfs, "wlp0s20f3", rx=1, tx=1)
    add_net(sysfs, "enp0s31f6", rx=1, tx=1)
    return LinuxSystemStats(proc=proc, sysfs=sysfs, disk_path=disk or disk_dir)


def install_claude_hooks(env: Env, port: int) -> None:
    """Like `zerknij claude-hooks install` for the API on `port`."""
    claude_hooks.install(
        paths.claude_settings_file(),
        paths.claude_hook_script().absolute(),
        token_file=paths.api_token_file().absolute(),
        url=f"http://127.0.0.1:{port}{CLAUDE_HOOK_URL_PATH}",
        now=datetime(2026, 10, 2, 12, 0),
    )


def install_codex_hooks(home: Path, port: int) -> Path:
    """Like `zerknij codex-hooks install` for the API on `port`; returns the hook script."""
    script = paths.codex_hook_script().absolute()
    codex_hooks.install(
        codex_hooks.hooks_file(home),
        script,
        token_file=paths.api_token_file().absolute(),
        url=codex_hooks.hook_url(f"http://127.0.0.1:{port}"),
        now=datetime(2026, 10, 19, 12, 0),
    )
    return script


def fake_ccusage(env: Env, body: str) -> list[str]:
    script = env.tmp / "fake-bin" / "ccusage"
    script.parent.mkdir(exist_ok=True)
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(0o700)
    return [str(script)]


def ccusage_daily(env: Env) -> str:
    """The shared ccusage fixture moved to the days around the fixed doctor clock (09-29)."""
    text = CCUSAGE_FIXTURE.read_text(encoding="utf-8")
    for old, new in (("2026-09-30", "2026-09-27"), ("2026-10-01", "2026-09-28")):
        text = text.replace(old, new)
    text = text.replace("2026-10-02", "2026-09-29")
    daily = env.tmp / "ccusage-daily.json"
    daily.write_text(text, encoding="utf-8")
    return str(daily)


def health_body(
    *, detection: Mapping[str, str], extensions: Mapping[str, Any], display_usb: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "topics": {
            "session": {"status": "ok", "data": {"state": "active"}},
            "health": {
                "status": "ok",
                "data": {
                    "session_detection": dict(detection),
                    "extensions": dict(extensions),
                    "display_usb": dict(display_usb),
                },
            },
        }
    }


async def serve_state(aiohttp_server: AiohttpServer, body: Any) -> int:
    """A local server answering `/api/v1/state` with `body`; returns its port."""

    async def state(_request: web.Request) -> web.Response:
        return web.json_response(body)

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    return int((await aiohttp_server(app)).port)


SINCE = "2026-10-02T10:15:00+00:00"  # in Europe/Warsaw (CEST): 12:15
JIRA_STATUSES = ["Draft", "To Dev", "In Dev"]


def mock_atlassian(env: Env) -> None:
    env.http.get(JIRA_SITE + "/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    env.http.post(JIRA_SITE + "/rest/api/3/search/jql").mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-1"), issue("DEMO-2")]))
    )
    env.http.get(f"{BITBUCKET_API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    for slug, count in (("alpha", 2), ("beta", 1)):
        pulls = f"{BITBUCKET_API}/repositories/{WORKSPACE}/{slug}/pullrequests"
        page = pr_page([pull_request(number) for number in range(1, count + 1)])
        env.http.get(pulls).mock(return_value=httpx.Response(200, json=page))


async def test_all_ok(
    env: Env,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    private_bus: str,
    players: ExportPlayer,
    aiohttp_server: AiohttpServer,
) -> None:
    """Every built-in module configured and passing, on fakes of everything it talks to."""
    port = await serve_state(
        aiohttp_server,
        health_body(
            detection={"logind": "ok", "gnome": "ok"},
            extensions={
                "chrome": {"connected": True, "version": "0.1.0", "since": SINCE},
                "thunderbird": {"connected": True, "version": "0.2.0", "since": SINCE},
            },
            display_usb={
                "state": "connected",
                "port": "/dev/ttyACM0",
                "firmware": "0.1.0",
                "since": SINCE,
            },
        ),
    )
    env.ports.add(port)
    env.token()
    env.curl(present=True)
    install_claude_hooks(env, port)
    env.pactl().set_state(source="alsa_input.test", muted=False)
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    await players("org.mpris.MediaPlayer2.spotify")
    repos = env.tmp / "repos"
    dev_repo = make_repo(
        repos / "dev", "DEMO-101-opis", origin="git@bitbucket.org:demo-ws/alpha.git"
    )
    standup_repo = make_repo(
        repos / "standup",
        "DEMO-1-x",
        remote_refs=["origin/master", "origin/DEMO-1-x", "origin/hotfix-abc"],
    )
    install_account("work")
    mock_apis(env.http)
    mock_atlassian(env)
    env.http.get(FORECAST_URL).mock(return_value=httpx.Response(200, json=forecast()))
    env.http.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    claude_credentials = paths.claude_dir() / ".credentials.json"
    claude_credentials.parent.mkdir(parents=True, exist_ok=True)
    write_credentials(claude_credentials)

    with short_codex_home() as codex_home:
        env.roots.append(str(codex_home))
        script = install_codex_hooks(codex_home, port)
        env.config(
            {
                "api": {"listen": f"127.0.0.1:{port}"},
                "weather": {"latitude": 52.23, "longitude": 21.01},
                "atlassian": {
                    "jira": {"site": JIRA_SITE, "statuses": JIRA_STATUSES},
                    "bitbucket": {"workspace": WORKSPACE, "repos": ["alpha", "beta"]},
                    "dev_repo": str(dev_repo),
                },
                "google": {
                    "accounts": {"work": {"email": EMAIL}},
                    "calendar": {},
                    "chat": {},
                    "tasks": {"account": "work"},
                },
                "claude": {
                    "ccusage_command": fake_ccusage(env, f"cat '{ccusage_daily(env)}'"),
                },
                "codex": {
                    "codex_command": fake_codex_command(
                        "hooks_trusted", "--hook-script", str(script)
                    ),
                    "codex_home": str(codex_home),
                },
                "browser": {},
                "mail": {
                    "accounts": [
                        {"email": "ktos@example.invalid", "label": "Praca", "webmail": "gmail"}
                    ]
                },
                "media": {},
                "mic": {},
                "system": {},
                "discord": {},
                "macros": {
                    "items": [
                        {
                            "id": "startup",
                            "label": "Start",
                            "steps": [
                                {"launch": {"argv": ["slack"], "skip_if_running": "slack"}},
                                {"terminal": {"tabs": [{"cwd": str(dev_repo)}]}},
                            ],
                        }
                    ],
                    "board": {"favorites": ["startup", "standup"]},
                    "standup": {
                        "repos": [str(standup_repo)],
                        "author_email": "ktos@example.invalid",
                        "exclude_branches": ["origin/master"],
                    },
                },
            }
        )
        env.secrets(
            {
                "atlassian": {
                    "jira": {"email": "ktos@example.invalid", "api_token": "tajne-jira"},
                    "bitbucket": {"email": "ktos@example.invalid", "api_token": "tajne-bb"},
                }
            }
        )
        platform = env.platform(
            bus=private_bus,
            systemctl="active",
            launcher=FakeLauncher(running=["slack"]),
            terminal=FakeTerminal(),
            stats=fake_stats(env),
        )
        async with FakeDiscordApp() as discord:
            await discord.start(private_bus)
            text, code = await report(env, capsys, platform)
    assert code == 0, text
    assert "tajne" not in text
    compare("all_ok", text)


async def test_all_failing(
    env: Env,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    aiohttp_server: AiohttpServer,
) -> None:
    """Every module with its main failure, on a platform without a desktop."""
    port = await serve_state(
        aiohttp_server,
        health_body(
            detection={"logind": "ok", "gnome": "unavailable"},
            extensions={"chrome": {"connected": False, "version": "0.1.0", "since": SINCE}},
            display_usb={"state": "searching", "port": "/dev/ttyACM0", "problem": "permission"},
        ),
    )
    env.ports.add(port)
    env.token()
    env.curl(present=False)
    env.pactl().set_state(mode="fail")
    repos = env.tmp / "repos"
    plain_dir = repos / "plain"
    plain_dir.mkdir(parents=True)
    install_account("work")
    install_client("private")
    env.http.get(FORECAST_URL).mock(return_value=httpx.Response(503, text="SEKRET"))
    env.http.get(JIRA_SITE + "/rest/api/3/status").mock(
        return_value=httpx.Response(401, text="SEKRET")
    )
    env.http.post(JIRA_SITE + "/rest/api/3/search/jql").mock(
        return_value=httpx.Response(401, text="SEKRET")
    )
    env.http.get(f"{BITBUCKET_API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    alpha = f"{BITBUCKET_API}/repositories/{WORKSPACE}/alpha/pullrequests"
    env.http.get(alpha).mock(return_value=httpx.Response(404, text="SEKRET"))
    env.http.get(EVENTS_URL).mock(return_value=httpx.Response(500, text="SEKRET"))
    env.http.get(f"{CHAT_API}/spaces").mock(return_value=httpx.Response(404, text="SEKRET"))
    env.http.get(USAGE_URL).mock(return_value=httpx.Response(401, text="SEKRET"))
    paths.claude_dir().mkdir(parents=True, exist_ok=True)
    write_credentials(paths.claude_dir() / ".credentials.json")

    with short_codex_home() as codex_home:
        env.roots.append(str(codex_home))
        stale = socket_path(codex_home)
        stale.parent.mkdir()
        env.config(
            {
                "api": {"listen": f"127.0.0.1:{port}"},
                "weather": {"latitude": 52.23, "longitude": 21.01},
                "atlassian": {
                    "jira": {"site": JIRA_SITE, "statuses": JIRA_STATUSES},
                    "bitbucket": {"workspace": WORKSPACE, "repos": ["alpha", "beta"]},
                    "dev_repo": str(plain_dir),
                },
                "google": {
                    "accounts": {
                        "work": {"email": EMAIL},
                        "private": {"email": "b@example.com"},
                    },
                    "calendar": {},
                    "chat": {},
                    "tasks": {"account": "private"},
                },
                "claude": {"ccusage_command": fake_ccusage(env, "echo tajne >&2; exit 1")},
                "codex": {
                    "codex_command": [str(env.tmp / "brak-codex")],
                    "codex_home": str(codex_home),
                },
                "browser": {},
                "mail": {
                    "accounts": [
                        {"email": "ktos@example.invalid", "label": "Praca", "webmail": "gmail"}
                    ]
                },
                "media": {},
                "mic": {},
                "system": {},
                "discord": {},
                "macros": {
                    "items": [
                        {
                            "id": "startup",
                            "label": "Start",
                            "steps": [
                                {"launch": {"argv": ["brak-programu"]}},
                                {"launch": {"argv": ["slak"], "skip_if_running": "slack"}},
                                {"terminal": {"tabs": [{"cwd": str(env.tmp / "brak-katalogu")}]}},
                            ],
                        }
                    ],
                    "board": {"favorites": ["startup", "branch.open_ticket"]},
                    "standup": {
                        "repos": [str(plain_dir)],
                        "author_email": "ktos@example.invalid",
                    },
                },
            }
        )
        env.secrets(
            {
                "atlassian": {
                    "jira": {"email": "ktos@example.invalid", "api_token": "tajne-jira"},
                    "bitbucket": {"email": "ktos@example.invalid", "api_token": "tajne-bb"},
                }
            }
        )
        proc, sysfs, disk = minimal_tree(env.tmp / "stats")
        (proc / "stat").unlink()
        platform = env.platform(
            systemctl="failed",
            launcher=FakeLauncher(
                names=["Slack"], problems={"brak-programu": "brak-programu: nie znaleziono w PATH"}
            ),
            terminal=FakeTerminal(),
            stats=LinuxSystemStats(proc=proc, sysfs=sysfs, disk_path=disk),
            serial=LinuxSerialPorts(
                modemmanager_command=(
                    env.systemctl("active", name="mm"),
                    "is-active",
                    "ModemManager",
                ),
                rule_dirs=(env.tmp / "no-rules",),
            ),
        )
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(stale))  # left by a Codex daemon that is gone
            text, code = await report(env, capsys, platform)
    assert code == 1
    assert "SEKRET" not in text and "tajne" not in text
    compare("all_failing", text)


async def test_discover_repos(env: Env, capsys: pytest.CaptureFixture[str]) -> None:
    """`doctor --discover-repos`: the discovery line comes last, or says why it did not run."""
    env.config({"atlassian": {"bitbucket": {"workspace": WORKSPACE, "repos": ["alpha", "beta"]}}})
    env.secrets(
        {"atlassian": {"bitbucket": {"email": "ktos@example.invalid", "api_token": "tajne"}}}
    )
    env.curl(present=True)
    mock_workspace(env.http, ["alpha", "beta", "gamma"])
    env.http.get(pulls("alpha")).mock(return_value=HIT)
    env.http.get(pulls("beta")).mock(return_value=MISS)
    env.http.get(pulls("gamma")).mock(return_value=HIT)
    platform = env.platform()
    found, code = await report(env, capsys, platform, discover_repos=True)
    assert code == 1
    (env.config_dir / "config.yaml").write_text("api: [unclosed\n", encoding="utf-8")
    skipped, code = await report(env, capsys, platform, discover_repos=True)
    assert code == 1
    assert "tajne" not in found + skipped
    compare("discover_repos", parts(("repos found", found), ("no config", skipped)))


def test_every_golden_file_belongs_to_a_scenario() -> None:
    scenarios = {
        "no_config",
        "config_error",
        "defaults_only",
        "all_ok",
        "all_failing",
        "disabled_reasons",
        "secrets_error",
        "build_error",
        "discover_repos",
    }
    assert {path.stem for path in GOLDEN_DIR.glob("*.txt")} == scenarios
