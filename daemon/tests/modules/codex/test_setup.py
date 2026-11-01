"""The Codex wizard (plan S19): the command form, the check of the program and the limits, the hooks
action, the trust wait and the save, with the drafted section and the `fake_codex.py` scenarios."""

import asyncio
import json
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.helpers.clock import FakeClock
from tests.helpers.doctor_lines import line, lines
from tests.helpers.fake_codex import VERSION, fake_codex_command
from tests.settings import conftest as settings_conftest
from tests.settings.conftest import OpenApi
from tests.settings.test_wizard_api import call, ok_json
from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.http import make_http_client
from zerknij.core.setup import JSON, SetupContext, StepOutcome, WaitOutcome
from zerknij.core.store import StateStore
from zerknij.modules.codex import MODULE, hooks
from zerknij.modules.codex import setup as codex_setup
from zerknij.modules.codex.appserver import NOT_FOUND, NOT_LOGGED_IN, TIMEOUT
from zerknij.platform import Platform
from zerknij.settings.wizard import WAIT_POLL_TIMEOUT_S

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


# The settings API fixtures, for the whole wizard over the engine.
open_api = settings_conftest.open_api
config_dir = settings_conftest.config_dir

CLIENT_URL = "http://127.0.0.1:18769"
FORM_HINT = "(popraw polecenie Codex w pierwszym kroku)"
LIMITS = "5h: 12% (reset 16:07), tydzień: 0% (reset pn 11:47)"
ALL_EVENTS = ", ".join(hooks.HOOK_EVENTS)
TRUST_LINES = [
    "✔ codex: hooki: zaufaj hookom w Codex: uruchom codex, wpisz /hooks i zaakceptuj hooki Zerknij",
    "✔ codex: hooki: do tego czasu Codex je pomija, a zerknij doctor pokazuje ✘ przy "
    "„codex: zaufanie hooków”",
]


def context(
    *, draft: Mapping[str, Any] | None = None, inputs: Mapping[str, JSON] | None = None
) -> SetupContext:
    """A context as the engine gives it while the module does not run (`state` None)."""
    clock = FakeClock()
    return SetupContext(
        owner="codex",
        draft=draft or {},
        draft_secrets={},
        inputs=inputs or {},
        secrets=None,
        config=None,
        state=None,
        http=make_http_client,
        platform=Platform(name="test"),
        services={},
        store=StateStore(None, clock),
        clock=clock,
        client_url=CLIENT_URL,
        language="pl",
    )


def step(key: str) -> Any:
    assert MODULE.setup is not None
    found = MODULE.setup.step(key)
    assert found is not None
    return found


async def run_check(ctx: SetupContext) -> StepOutcome:
    result: StepOutcome = await step("check").handler(ctx)
    return result


async def run_hooks(ctx: SetupContext) -> StepOutcome:
    result: StepOutcome = await step("hooks").handler(ctx)
    return result


async def poll(ctx: SetupContext) -> WaitOutcome:
    result: WaitOutcome = await step("trusted").handler(ctx)
    return result


def script() -> Path:
    return paths.codex_hook_script().absolute()


def command(scenario: str, *options: str) -> list[str]:
    """The fake with `hooks/list` naming zerknij's script, as after `codex-hooks install`."""
    return fake_codex_command(scenario, "--hook-script", str(script()), *options)


# --- check ------------------------------------------------------------------------------------


async def test_check_reports_program_and_limits() -> None:
    outcome = await run_check(context(draft={"codex_command": fake_codex_command("success")}))
    assert outcome.ok is True
    assert lines(outcome.lines) == [f"✔ codex: program: {VERSION}", f"✔ codex: limity: {LIMITS}"]
    assert outcome.draft == {} and outcome.values == ()


async def test_check_not_logged_in_fails_only_the_limits_line() -> None:
    # The sessions work without a login; the limits line says what to do.
    draft = {"codex_command": fake_codex_command("not_logged_in")}
    outcome = await run_check(context(draft=draft))
    assert outcome.ok is True
    assert lines(outcome.lines) == [
        f"✔ codex: program: {VERSION}",
        f"✘ codex: limity: {NOT_LOGGED_IN}",
    ]


async def test_check_with_a_missing_program_points_at_the_form(tmp_path: Path) -> None:
    outcome = await run_check(context(draft={"codex_command": [str(tmp_path / "brak-codex")]}))
    assert outcome.ok is False
    assert lines(outcome.lines) == [
        f"✘ codex: program: {NOT_FOUND} {FORM_HINT}",
        f"✘ codex: limity: {NOT_FOUND}",
    ]


async def test_check_without_a_command_runs_the_default() -> None:
    # The conftest's `codex` on PATH exits with 97: the default `codex` is what ran.
    outcome = await run_check(context(draft={}))
    assert outcome.ok is False
    assert [check.ok for check in outcome.lines] == [False, False]


async def test_check_uses_the_drafted_codex_home(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    draft = {
        "codex_command": fake_codex_command("success", "--record", str(record)),
        "codex_home": str(home),
    }
    await run_check(context(draft=draft))
    found = [json.loads(text) for text in record.read_text(encoding="utf-8").splitlines()]
    app_servers = [entry for entry in found if entry.get("argv") == ["app-server"]]
    assert [entry["codex_home"] for entry in app_servers] == [str(home)]


async def test_check_runs_both_lines_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    # Up to 10 s each (plus the cleanup): one after the other they could overrun the engine's
    # 30 s. Each fake waits for the other to have started; the order of the lines stays.
    program_started, usage_started = asyncio.Event(), asyncio.Event()

    async def program(_config: Any) -> Check:
        program_started.set()
        await usage_started.wait()
        return Check("codex.check_name.program", True, "codex.check.version", {"version": "v"})

    async def usage(_config: Any) -> Check:
        usage_started.set()
        await program_started.wait()
        return Check("codex.check_name.usage", False, "check.message", {"message": "limity"})

    monkeypatch.setattr(codex_setup, "check_codex_program", program)
    monkeypatch.setattr(codex_setup, "check_codex_usage", usage)
    outcome = await asyncio.wait_for(run_check(context()), timeout=2)
    assert outcome.ok is True
    assert lines(outcome.lines) == ["✔ codex: program: v", "✘ codex: limity: limity"]


# --- hooks ------------------------------------------------------------------------------------


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def hooks_path(home: Path | None = None) -> Path:
    return hooks.hooks_file(home if home is not None else paths.codex_home())


async def test_hooks_installs_into_codex_home() -> None:
    target = hooks_path()
    assert target.parent == Path(str(paths.codex_home()))  # the conftest's tmp_path CODEX_HOME
    outcome = await run_hooks(context())
    assert outcome.ok is True
    assert lines(outcome.lines) == [
        f"✔ codex: hooki: dodano hooki Zerknij w {target}: {ALL_EVENTS}",
        f"✔ codex: hooki: skrypt hooka: {script()} (zapisany)",
        *TRUST_LINES,
    ]
    document = hooks.load_hooks(target)
    assert hooks.installed_events(document, script()) == frozenset(hooks.HOOK_EVENTS)
    content = script().read_text(encoding="utf-8")
    assert f"{CLIENT_URL}/hooks/codex" in content
    assert str(paths.api_token_file().absolute()) in content


async def test_hooks_go_to_the_drafted_codex_home(tmp_path: Path) -> None:
    home = tmp_path / "inny-codex"
    outcome = await run_hooks(context(draft={"codex_home": str(home)}))
    assert outcome.ok is True
    assert hooks.installed_events(hooks.load_hooks(hooks_path(home)), script()) == frozenset(
        hooks.HOOK_EVENTS
    )
    assert not hooks_path().exists()


async def test_hooks_again_says_already_installed() -> None:
    await run_hooks(context())
    outcome = await run_hooks(context())
    assert outcome.ok is True
    assert lines(outcome.lines) == [
        f"✔ codex: hooki: hooki Zerknij już zainstalowane w {hooks_path()}",
        f"✔ codex: hooki: skrypt hooka: {script()}",
        *TRUST_LINES,
    ]


async def test_hooks_report_the_backup_of_an_existing_file() -> None:
    target = hooks_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"hooks": {}}', encoding="utf-8")
    outcome = await run_hooks(context())
    assert outcome.ok is True
    [backup] = [check for check in outcome.lines if check.code == "codex.check.hooks_backup"]
    path = Path(str(backup.params["path"]))
    assert path.parent == target.parent and path.name.startswith("hooks.json.bak-")
    assert text(path) == '{"hooks": {}}'
    assert line(backup) == f"✔ codex: hooki: kopia poprzedniej wersji: {path}"
    assert outcome.lines.index(backup) == 1


async def test_hooks_error_is_a_failed_line_and_leaves_the_file() -> None:
    target = hooks_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text('{"hooks": ', encoding="utf-8")
    with pytest.raises(hooks.HooksError) as info:
        hooks.load_hooks(target)
    outcome = await run_hooks(context())
    assert outcome.ok is False
    assert lines(outcome.lines) == [f"✘ codex: hooki: {info.value!s}"]
    assert target.read_text(encoding="utf-8") == '{"hooks": '
    assert not script().exists()


async def test_hooks_file_work_runs_off_the_event_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    threads: list[threading.Thread] = []
    install = hooks.install

    def recording(*args: Any, **kwargs: Any) -> hooks.InstallResult:
        threads.append(threading.current_thread())
        return install(*args, **kwargs)

    monkeypatch.setattr(codex_setup.hooks, "install", recording)
    await run_hooks(context())
    assert threads and threads[0] is not threading.main_thread()


# --- trust ------------------------------------------------------------------------------------


async def test_wait_until_codex_trusts_the_hooks() -> None:
    await run_hooks(context())
    untrusted = await poll(context(draft={"codex_command": command("hooks_untrusted")}))
    assert untrusted.done is False
    assert untrusted.line is not None
    assert line(untrusted.line) == (
        f"✘ codex: zaufanie hooków: niezaufane: {ALL_EVENTS}; "
        "uruchom codex, wpisz /hooks i zaakceptuj"
    )
    trusted = await poll(context(draft={"codex_command": command("hooks_trusted")}))
    assert trusted.done is True
    assert trusted.line is not None
    assert line(trusted.line) == "✔ codex: zaufanie hooków: zaufane (7)"


async def test_wait_while_codex_does_not_see_the_hooks() -> None:
    outcome = await poll(context(draft={"codex_command": command("hooks_missing")}))
    assert outcome.done is False
    assert outcome.line is not None
    assert line(outcome.line) == (
        "✘ codex: zaufanie hooków: Codex nie widzi hooków Zerknij (zerknij codex-hooks install)"
    )


async def test_wait_asks_the_drafted_codex_home(tmp_path: Path) -> None:
    record = tmp_path / "record.jsonl"
    home = tmp_path / "moj-codex"
    draft = {
        "codex_command": command("hooks_trusted", "--record", str(record)),
        "codex_home": str(home),
    }
    assert (await poll(context(draft=draft))).done is True
    first = json.loads(record.read_text(encoding="utf-8").splitlines()[0])
    assert first == {"argv": ["app-server"], "codex_home": str(home)}


async def test_wait_poll_fits_the_engines_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # The app-server's limit plus its cleanup stays under the engine's poll limit, so a hanging
    # Codex gives its own line instead of the engine's timeout.
    assert codex_setup.TRUST_TIMEOUT_S + 2.0 < WAIT_POLL_TIMEOUT_S
    monkeypatch.setattr(codex_setup, "TRUST_TIMEOUT_S", 0.2)
    outcome = await poll(context(draft={"codex_command": command("hang")}))
    assert outcome.done is False
    assert outcome.line is not None
    assert line(outcome.line) == f"✘ codex: zaufanie hooków: {TIMEOUT}"


# --- the whole wizard over the settings API ---------------------------------------------------


async def test_wizard_from_check_to_save(open_api: OpenApi, config_dir: Path) -> None:
    """With no `codex` section the module does not run: every step works from the draft."""
    (config_dir / "config.yaml").write_text("version: 2\n", encoding="utf-8")
    api = await open_api(modules=[MODULE])
    draft: dict[str, Any] = {"codex_command": command("hooks_untrusted")}

    body = await ok_json(await call(api, "check", "run", owner="codex", draft=draft))
    assert body["ok"] is True
    assert [entry["name"] for entry in body["lines"]] == [
        "codex.check_name.program",
        "codex.check_name.usage",
    ]

    body = await ok_json(await call(api, "hooks", "run", owner="codex", draft=draft))
    assert body["ok"] is True
    assert hooks.installed_events(hooks.load_hooks(hooks_path()), script()) == frozenset(
        hooks.HOOK_EVENTS
    )

    body = await ok_json(await call(api, "trusted", "poll", owner="codex", draft=draft))
    assert body["done"] is False
    draft = {"codex_command": command("hooks_trusted")}  # the user accepted them in /hooks
    body = await ok_json(await call(api, "trusted", "poll", owner="codex", draft=draft))
    assert body["done"] is True

    reply = await call(api, "save", "save", owner="codex", draft=draft, base=None)
    assert (await ok_json(reply))["ok"] is True
    config = yaml.safe_load((config_dir / "config.yaml").read_text(encoding="utf-8"))
    assert config == {"version": 2, "codex": draft}
