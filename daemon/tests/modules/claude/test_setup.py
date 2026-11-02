"""The Claude wizard (plan S18): the check of limits and ccusage, the hooks action and the wait for
the first hook event."""

import asyncio
import json
import threading
from collections.abc import Callable, Iterator, Mapping
from datetime import UTC, timedelta
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx

from tests.helpers.clock import FakeClock
from tests.helpers.doctor_lines import line, lines
from tests.helpers.fake_dbus import export_desktop
from tests.modules.claude.test_checks import CCUSAGE_FIXTURE, fake_ccusage
from tests.modules.claude.test_usage import TOKEN as CLAUDE_TOKEN
from tests.modules.claude.test_usage import fixture as usage_fixture
from tests.modules.claude.test_usage import write_credentials
from tests.test_app import AUTH, make_daemon, post_hook
from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.db import Database
from zerknij.core.events import EventBus
from zerknij.core.http import make_http_client
from zerknij.core.setup import JSON, SetupContext, StepOutcome, WaitOutcome
from zerknij.core.store import StateStore
from zerknij.modules.claude import MODULE
from zerknij.modules.claude import hooks as claude_hooks
from zerknij.modules.claude import setup as claude_setup
from zerknij.modules.claude.sessions import ClaudeSessionsSource
from zerknij.modules.claude.sessions_logic import ClaudeHook
from zerknij.modules.claude.setup import ClaudeSetupState
from zerknij.modules.claude.store import ClaudeSessionStore
from zerknij.modules.claude.usage import MISSING_MESSAGE, USAGE_URL
from zerknij.platform import Platform

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


CLIENT_URL = "http://127.0.0.1:18767"
FORM_HINT = "(popraw w formularzu modułu Claude)"


class Masked:
    def __init__(self) -> None:
        self.values: list[str] = []

    def add(self, value: str) -> None:
        self.values.append(value)


def context(
    clock: FakeClock,
    *,
    draft: Mapping[str, Any] | None = None,
    state: object | None = None,
    inputs: Mapping[str, JSON] | None = None,
    http: Callable[[], httpx.AsyncClient] = make_http_client,
) -> SetupContext:
    return SetupContext(
        owner="claude",
        draft=draft or {},
        draft_secrets={},
        inputs=inputs or {},
        secrets=None,
        config=None,
        state=state,
        http=http,
        platform=Platform(name="test"),
        services={},
        store=StateStore(None, clock),
        clock=clock,
        client_url=CLIENT_URL,
        language="pl",
    )


def sessions_source(clock: FakeClock) -> ClaudeSessionsSource:
    """A sessions source on an in-memory database, as the module's build makes it."""
    db = Database(None)
    table = ClaudeSessionStore(db.connection)
    table.create()
    store = StateStore(db, clock)
    store.register("claude_sessions")
    return ClaudeSessionsSource(store, EventBus(clock), table, clock, max_items=20)


def step_handler(key: str) -> Any:
    assert MODULE.setup is not None
    step = MODULE.setup.step(key)
    assert step is not None
    return step


async def run_check(ctx: SetupContext) -> StepOutcome:
    result: StepOutcome = await step_handler("check").handler(ctx)
    return result


async def run_hooks(ctx: SetupContext) -> StepOutcome:
    result: StepOutcome = await step_handler("hooks").handler(ctx)
    return result


async def poll(ctx: SetupContext) -> WaitOutcome:
    result: WaitOutcome = await step_handler("first_event").handler(ctx)
    return result


# --- check ------------------------------------------------------------------------------------


@pytest.fixture
def clock() -> FakeClock:
    """2026-09-29 10:20 (Europe/Warsaw), before the credentials' `VALID_UNTIL`."""
    return FakeClock()


async def test_check_reports_limits_and_ccusage_with_the_draft(
    tmp_path: Path, respx_mock: respx.MockRouter, clock: FakeClock
) -> None:
    credentials = tmp_path / "creds.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    masked = Masked()
    state = ClaudeSetupState(sessions_source(clock), masked.add)
    draft = {"credentials_file": str(credentials), "ccusage_command": command}
    outcome = await run_check(context(clock, draft=draft, state=state))
    assert outcome.ok is True
    usage = "5h: 23% (reset 16:00), tydzień: 42% (reset wt 11:00), token ważny do 2026-10-01 18:00"
    assert lines(outcome.lines) == [
        f"✔ claude: limity: {usage}",
        "✔ claude: ccusage: dziś: 0 tokenów, $0.00; miesiąc: $0.00 (szacunek po cenach API)",
    ]
    assert masked.values == [CLAUDE_TOKEN]
    assert outcome.draft == {} and outcome.values == ()


async def test_failed_lines_point_at_the_form(
    tmp_path: Path, respx_mock: respx.MockRouter, clock: FakeClock
) -> None:
    command = fake_ccusage(tmp_path, "sys.stderr.write('tajne'); sys.exit(1)")
    draft = {"credentials_file": str(tmp_path / "missing.json"), "ccusage_command": command}
    outcome = await run_check(context(clock, draft=draft))
    assert outcome.ok is False
    assert lines(outcome.lines) == [
        f"✘ claude: limity: {MISSING_MESSAGE} {FORM_HINT}",
        f"✘ claude: ccusage: ccusage: kod wyjścia 1 {FORM_HINT}",
    ]
    assert all(check.hint_code == "claude.hint.form" for check in outcome.lines)
    assert len(respx_mock.calls) == 0


async def test_ccusage_alone_failing_does_not_fail_the_step(
    tmp_path: Path, respx_mock: respx.MockRouter, clock: FakeClock
) -> None:
    # Statistics are optional (the limits keep working without them), the limits are not.
    credentials = tmp_path / "creds.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    draft = {"credentials_file": str(credentials), "ccusage_command": [str(tmp_path / "nope")]}
    outcome = await run_check(context(clock, draft=draft))
    assert outcome.ok is True
    usage, ccusage = outcome.lines
    assert usage.ok is True and usage.hint_code is None
    assert ccusage.ok is False and ccusage.hint_code == "claude.hint.form"


async def test_check_without_a_running_module_still_runs(
    tmp_path: Path, respx_mock: respx.MockRouter, clock: FakeClock
) -> None:
    credentials = tmp_path / "creds.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    draft = {"credentials_file": str(credentials), "ccusage_command": command}
    outcome = await run_check(context(clock, draft=draft, state=None))
    assert outcome.ok is True


async def test_check_runs_both_checks_at_once(
    clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Up to ~10 s for the limits and ~22 s for ccusage: one after the other they would overrun
    # the engine's 30 s and lose both lines. Each fake waits for the other to have started.
    usage_started, ccusage_started = asyncio.Event(), asyncio.Event()

    async def usage(*_args: Any, **_kwargs: Any) -> Check:
        usage_started.set()
        await ccusage_started.wait()
        return Check("claude.check_name.usage", True, "check.message", {"message": "limity"})

    async def ccusage(*_args: Any, **_kwargs: Any) -> Check:
        ccusage_started.set()
        await usage_started.wait()
        return Check("claude.check_name.ccusage", False, "check.message", {"message": "stat"})

    monkeypatch.setattr(claude_setup, "check_claude_usage", usage)
    monkeypatch.setattr(claude_setup, "check_ccusage", ccusage)
    outcome = await asyncio.wait_for(run_check(context(clock)), timeout=2)
    assert outcome.ok is True
    assert lines(outcome.lines) == [
        "✔ claude: limity: limity",
        f"✘ claude: ccusage: stat {FORM_HINT}",
    ]


async def test_check_closes_its_client(
    tmp_path: Path, respx_mock: respx.MockRouter, clock: FakeClock
) -> None:
    credentials = tmp_path / "creds.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    issued: list[httpx.AsyncClient] = []

    def http() -> httpx.AsyncClient:
        issued.append(make_http_client())
        return issued[-1]

    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    draft = {"credentials_file": str(credentials), "ccusage_command": command}
    await run_check(context(clock, draft=draft, http=http))
    assert len(issued) == 1 and issued[0].is_closed


# --- hooks ------------------------------------------------------------------------------------


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def settings_document() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(paths.claude_settings_file().read_text(encoding="utf-8"))
    return document


async def test_hooks_installs_into_the_settings_file(clock: FakeClock) -> None:
    settings = paths.claude_settings_file()
    script = paths.claude_hook_script().absolute()
    outcome = await run_hooks(context(clock))
    assert outcome.ok is True
    events = "SessionStart, UserPromptSubmit, Notification, PostToolUse, Stop, SessionEnd"
    assert lines(outcome.lines) == [
        f"✔ claude: hooki: dodano hooki Zerknij w {settings}: {events}",
        f"✔ claude: hooki: skrypt hooka: {script}",
    ]
    command = claude_hooks.hook_command(script)
    assert claude_hooks.installed_events(settings_document(), command) == frozenset(
        claude_hooks.HOOK_EVENTS
    )
    content = script.read_text(encoding="utf-8")
    assert f"{CLIENT_URL}/hooks/claude" in content
    assert str(paths.api_token_file().absolute()) in content


async def test_hooks_again_says_already_installed(clock: FakeClock) -> None:
    await run_hooks(context(clock))
    outcome = await run_hooks(context(clock))
    assert outcome.ok is True
    settings = paths.claude_settings_file()
    assert lines(outcome.lines) == [
        f"✔ claude: hooki: hooki Zerknij już zainstalowane w {settings}",
        f"✔ claude: hooki: skrypt hooka: {paths.claude_hook_script().absolute()}",
    ]


async def test_hooks_reports_the_backup_of_an_existing_file(clock: FakeClock) -> None:
    settings = paths.claude_settings_file()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{"model": "opus"}', encoding="utf-8")
    outcome = await run_hooks(context(clock))
    assert outcome.ok is True
    [backup] = [check for check in outcome.lines if check.code == "claude.check.hooks_backup"]
    path = Path(str(backup.params["path"]))
    assert path.parent == settings.parent and path.name.startswith("settings.json.bak-")
    assert text(path) == '{"model": "opus"}'
    assert line(backup) == f"✔ claude: hooki: kopia poprzedniej wersji: {path}"
    assert settings_document()["model"] == "opus"


async def test_hooks_error_is_a_failed_line_and_leaves_the_file(clock: FakeClock) -> None:
    settings = paths.claude_settings_file()
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{"hooks": ', encoding="utf-8")
    with pytest.raises(claude_hooks.HooksError) as info:
        claude_hooks.load_settings(settings)
    outcome = await run_hooks(context(clock))
    assert outcome.ok is False
    assert lines(outcome.lines) == [f"✘ claude: hooki: {info.value!s}"]
    assert settings.read_text(encoding="utf-8") == '{"hooks": '


async def test_hooks_file_work_runs_off_the_event_loop(
    clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    threads: list[threading.Thread] = []
    install = claude_hooks.install

    def recording(*args: Any, **kwargs: Any) -> claude_hooks.InstallResult:
        threads.append(threading.current_thread())
        return install(*args, **kwargs)

    monkeypatch.setattr(claude_setup.hooks, "install", recording)
    await run_hooks(context(clock))
    assert threads and threads[0] is not threading.main_thread()


# --- first event ------------------------------------------------------------------------------


@pytest.fixture
def source(clock: FakeClock) -> Iterator[ClaudeSessionsSource]:
    yield sessions_source(clock)


def hook() -> ClaudeHook:
    return ClaudeHook(event="UserPromptSubmit", session_id="s1", cwd="/w/repo")


async def test_wait_until_a_hook_at_or_after_started_at(
    clock: FakeClock, source: ClaudeSessionsSource
) -> None:
    state = ClaudeSetupState(source, Masked().add)
    started = clock.now()
    inputs: dict[str, JSON] = {"started_at": started.isoformat()}
    assert await poll(context(clock, state=state, inputs=inputs)) == WaitOutcome(done=False)

    clock.advance(-1)
    source.handle_hook(hook())  # before the wait began
    assert await poll(context(clock, state=state, inputs=inputs)) == WaitOutcome(done=False)

    clock.advance(1)  # exactly `started_at`
    source.handle_hook(hook())
    outcome = await poll(context(clock, state=state, inputs=inputs))
    assert outcome.done is True
    assert outcome.line is not None
    assert line(outcome.line) == "✔ claude: hooki: pierwsze zdarzenie o 10:20:06"


async def test_wait_takes_the_panels_utc_time(
    clock: FakeClock, source: ClaudeSessionsSource
) -> None:
    # The panel sends `new Date().toISOString()`: UTC with a `Z` and milliseconds.
    state = ClaudeSetupState(source, Masked().add)
    source.handle_hook(hook())
    started = (clock.now() - timedelta(seconds=1)).astimezone(UTC)
    inputs: dict[str, JSON] = {"started_at": started.strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    assert (await poll(context(clock, state=state, inputs=inputs))).done is True
    later = (clock.now() + timedelta(seconds=1)).astimezone(UTC)
    inputs = {"started_at": later.strftime("%Y-%m-%dT%H:%M:%S.000Z")}
    assert (await poll(context(clock, state=state, inputs=inputs))).done is False


async def test_wait_without_the_module_running_says_so(clock: FakeClock) -> None:
    inputs: dict[str, JSON] = {"started_at": clock.now().isoformat()}
    outcome = await poll(context(clock, state=None, inputs=inputs))
    assert outcome.done is False
    assert outcome.line is not None
    assert line(outcome.line) == (
        "✘ moduł claude: nie działa: włącz moduł w ustawieniach, zapisz i uruchom daemona ponownie"
    )


@pytest.mark.parametrize("started_at", [None, "", "wczoraj", "2026-09-29T10:20:00", 5])
async def test_wait_refuses_a_bad_started_at(
    clock: FakeClock, source: ClaudeSessionsSource, started_at: JSON
) -> None:
    state = ClaudeSetupState(source, Masked().add)
    source.handle_hook(hook())
    inputs: dict[str, JSON] = {} if started_at is None else {"started_at": started_at}
    with pytest.raises(ValueError):
        await poll(context(clock, state=state, inputs=inputs))


async def test_a_hook_post_to_the_daemon_completes_the_wait(
    private_bus: str, tmp_path: Path
) -> None:
    """Through the daemon's real `POST /hooks/claude` and the module's `setup_state`."""
    desktop = await export_desktop(private_bus)
    daemon = make_daemon(private_bus, tmp_path / "state.db")
    await daemon.start()
    try:
        state = daemon.module("claude").setup_state
        assert isinstance(state, ClaudeSetupState)
        clock = FakeClock(daemon.clock.now())
        inputs: dict[str, JSON] = {"started_at": daemon.clock.now().isoformat()}
        assert (await poll(context(clock, state=state, inputs=inputs))).done is False
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            await post_hook(http, base, "UserPromptSubmit", tmp_path)
        assert state.sessions.last_hook_at is not None
        assert (await poll(context(clock, state=state, inputs=inputs))).done is True
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
