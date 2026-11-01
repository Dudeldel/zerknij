"""`POST /api/v1/settings/setup/<owner>/<step>`: the wizard engine over the sample wizard (S15)."""

import asyncio
import base64
import dataclasses
import logging
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import yaml

from tests.helpers.sample_modules import SampleSecrets, SampleWizard, wizard_module
from tests.helpers.service import FakeServiceInstaller
from tests.helpers.wait import wait_until
from tests.settings.conftest import Api, OpenApi
from tests.settings.test_access import Reply
from tests.test_app import NO_BUS, WEATHER, private_bus_platform
from zerknij.core.checks import Check, check_to_json
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    CheckStep,
    Choices,
    ChooseStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
)
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian import MODULE as ATLASSIAN_MODULE
from zerknij.modules.weather import MODULE as WEATHER_MODULE
from zerknij.modules.weather.client import FORECAST_URL
from zerknij.modules.weather.geocoding import GEOCODING_URL
from zerknij.platform.base import Capability
from zerknij.secrets import Secrets
from zerknij.settings import core_setup
from zerknij.settings import restart as restart_module
from zerknij.settings import wizard as wizard_module_
from zerknij.settings.api import SCHEMA_PATH
from zerknij.settings.save import CONFIG_CHANGED_MESSAGE

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


SETUP = "/api/v1/settings/setup"
MARKER = "zz-wizard-secret-5c1e"
NO_BASE = object()
# The `sample` section of `CONFIG` as the panel read it: the base of a save.
BASE = {"level": 1}
CONFIG = "version: 2\nprivacy:\n  show_counts: false\nsample:\n  level: 1\n"


async def call(
    api: Api,
    step: str,
    op: str,
    *,
    owner: str = "sample",
    draft: dict[str, Any] | None = None,
    draft_secrets: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
    base: Any = NO_BASE,
) -> Reply:
    body = {
        "op": op,
        "draft": {} if draft is None else draft,
        "draft_secrets": {} if draft_secrets is None else draft_secrets,
        "inputs": {} if inputs is None else inputs,
    }
    if base is not NO_BASE:
        body["base"] = base
    return await api.post(f"{SETUP}/{owner}/{step}", body)


async def ok_json(reply: Reply) -> Any:
    assert reply.status == 200, reply.text
    return reply.json()


def secrets_with(token: str) -> Secrets:
    return Secrets(sections={"sample": SampleSecrets(token=token, user="me")})  # type: ignore[arg-type]


@pytest.fixture
def wizard() -> SampleWizard:
    return SampleWizard()


@pytest.fixture
async def api(open_api: OpenApi, wizard: SampleWizard, config_dir: Path) -> Api:
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    return await open_api(
        modules=[wizard_module(wizard)], sample={}, secrets=secrets_with("saved-token")
    )


def line(name: str, ok: bool, code: str, **params: Any) -> dict[str, Any]:
    return check_to_json(Check(name, ok, code, params))


# --- the ops -------------------------------------------------------------------------------------


async def test_schema_lists_the_wizard(api: Api) -> None:
    body = await api.json(SCHEMA_PATH)
    (sample,) = body["sections"]
    assert sample["setup"] == wizard_module().setup.to_json()  # type: ignore[union-attr]
    assert body["core"]["setup"] == {"display_usb": core_setup.BOARD_SETUP.to_json()}


async def test_values_op(api: Api, wizard: SampleWizard) -> None:
    body = await ok_json(await call(api, "intro", "values"))
    assert body == {
        "ok": True,
        "lines": [],
        "values": [
            {
                "label": {"code": "sample.setup.intro.path", "params": {}},
                "value": "/opt/sample",
                "secret": False,
            },
            {
                "label": {"code": "sample.setup.intro.token", "params": {}},
                "value": "shown-once-token",
                "secret": True,
            },
        ],
    }
    assert len(wizard.contexts("intro")) == 1


async def test_submit_op_gets_the_whole_context(api: Api, wizard: SampleWizard) -> None:
    reply = await call(
        api,
        "details",
        "submit",
        draft={"level": 2},
        draft_secrets={"token": "typed-token"},
        inputs={"note": "hello", "flavour": "sour"},
    )
    assert await ok_json(reply) == {
        "ok": True,
        "lines": [line("sample.setup.details.title", True, "sample.setup.details.ok")],
        "draft": {"level": 3},
        "values": [],
    }
    (ctx,) = wizard.contexts("details")
    daemon = api.daemon
    assert ctx.owner == "sample"
    assert ctx.draft == {"level": 2}
    assert ctx.draft_secrets == {"token": "typed-token"}
    assert ctx.inputs == {"note": "hello", "flavour": "sour"}
    assert isinstance(ctx.secrets, SampleSecrets)
    assert ctx.secrets.token is not None
    assert ctx.secrets.token.get_secret_value() == "saved-token"
    assert ctx.config is not None
    assert ctx.config == daemon.config.section(wizard_module().section)  # type: ignore[arg-type]
    assert ctx.state is wizard.state
    assert ctx.disabled is None
    assert (ctx.store, ctx.clock, ctx.platform) == (daemon.store, daemon.clock, daemon.platform)
    assert ctx.services == daemon.services
    assert ctx.client_url == daemon.config.api.client_url
    assert ctx.language == "pl"
    assert ctx.http == daemon.new_http_client
    assert "typed-token" not in repr(ctx)


async def test_run_op_for_check_and_action(api: Api) -> None:
    body = await ok_json(await call(api, "probe", "run"))
    assert body["ok"] is True
    assert body["lines"] == [line("sample.setup.probe.title", True, "sample.setup.probe.ok")]
    body = await ok_json(await call(api, "probe", "run", draft_secrets={"token": "wrong"}))
    assert body["ok"] is False
    assert body["lines"] == [line("sample.setup.probe.title", False, "sample.setup.probe.bad")]
    body = await ok_json(await call(api, "act", "run"))
    assert body["values"] == [
        {
            "label": {"code": "sample.setup.act.done", "params": {}},
            "value": "sample --done",
            "secret": False,
        }
    ]


async def test_options_and_apply_ops(api: Api, wizard: SampleWizard) -> None:
    body = await ok_json(await call(api, "pick", "options"))
    assert body == {
        "ok": True,
        "lines": [],
        "options": [
            {"label": "One", "value": 1, "selected": False},
            {
                "label": {"code": "sample.setup.pick.two", "params": {}},
                "value": 2,
                "selected": True,
            },
        ],
    }
    body = await ok_json(await call(api, "tags", "options", inputs={"query": "al"}))
    assert [option["value"] for option in body["options"]] == ["alpha"]
    body = await ok_json(await call(api, "tags", "apply", inputs={"chosen": ["alpha", "beta"]}))
    assert body["draft"] == {"level": 2, "old": None}
    assert wizard.contexts("tags")[-1].inputs == {"chosen": ["alpha", "beta"]}


async def test_an_empty_option_list_says_nothing_found(open_api: OpenApi) -> None:
    async def none(ctx: SetupContext) -> tuple[Option, ...]:
        return ()

    w = SampleWizard()
    spec = SetupSpec(
        steps=(
            ChooseStep("pick", none, field="level"),
            ChooseStep("tags", w.tag_options, multiple=True, search=True, apply=w.apply_tags),
        )
    )
    api = await open_api(modules=[_with_setup(wizard_module(), spec)])
    body = await ok_json(await call(api, "pick", "options"))
    assert body == {
        "ok": True,
        "options": [],
        "lines": [line("sample.setup.pick.title", False, "check.nothing_found")],
    }
    body = await ok_json(await call(api, "tags", "options", inputs={"query": "zzz"}))
    assert body == {
        "ok": True,
        "options": [],
        "lines": [line("sample.setup.tags.title", False, "check.nothing_found")],
    }
    # A search box before any query: nothing searched, nothing to say.
    for inputs in ({}, {"query": "  "}, {"query": 7}):
        body = await ok_json(await call(api, "tags", "options", inputs=inputs))
        assert body == {"ok": True, "options": [], "lines": []}


async def test_min_query_and_lines_from_the_options_handler(open_api: OpenApi) -> None:
    async def some(ctx: SetupContext) -> tuple[Option, ...]:
        return ()

    skipped = Check("sample.setup.pick.title", True, "sample.setup.probe.ok")

    async def explained(ctx: SetupContext) -> Choices:
        query = ctx.inputs.get("query")
        return Choices((Option("One", 1),) if query == "one" else (), lines=(skipped,))

    spec = SetupSpec(
        steps=(
            ChooseStep("tags", some, multiple=True, search=True, min_query=3, field="level"),
            ChooseStep("pick", explained, field="level"),
        )
    )
    api = await open_api(modules=[_with_setup(wizard_module(), spec)])
    body = await ok_json(await call(api, "tags", "options", inputs={"query": " ab "}))
    assert body == {"ok": True, "options": [], "lines": []}
    body = await ok_json(await call(api, "tags", "options", inputs={"query": "abc"}))
    assert body["lines"] == [line("sample.setup.tags.title", False, "check.nothing_found")]
    # The handler's own lines replace "nothing found", and come with options too.
    body = await ok_json(await call(api, "pick", "options"))
    assert body == {"ok": True, "options": [], "lines": [check_to_json(skipped)]}
    body = await ok_json(await call(api, "pick", "options", inputs={"query": "one"}))
    assert body["options"] == [{"label": "One", "value": 1, "selected": False}]
    assert body["lines"] == [check_to_json(skipped)]


async def test_poll_op(api: Api, wizard: SampleWizard) -> None:
    started = "2026-10-22T10:00:00+02:00"
    body = await ok_json(await call(api, "ready", "poll", inputs={"started_at": started}))
    assert body == {"done": False, "line": None}
    wizard.ready = True
    body = await ok_json(await call(api, "ready", "poll"))
    assert body == {
        "done": True,
        "line": line("sample.setup.ready.title", True, "sample.setup.ready.ok"),
    }
    assert wizard.contexts("ready")[0].inputs == {"started_at": started}


async def test_wrong_op_is_400(api: Api) -> None:
    for step, op in (
        ("intro", "run"),
        ("details", "values"),
        ("probe", "submit"),
        ("pick", "apply"),  # a choose step by field has no apply handler
        ("consent", "run"),
        ("save", "run"),
        ("ready", "run"),
        ("probe", "nope"),
    ):
        reply = await call(api, step, op)
        assert reply.status == 400, (step, op)
        assert reply.json()["error"]["code"] == "bad_op"


async def test_malformed_bodies_are_400(api: Api, wizard: SampleWizard) -> None:
    path = f"{SETUP}/sample/probe"
    good = {"op": "run", "draft": {}, "draft_secrets": {}, "inputs": {}}
    for body in (
        [],
        {**good, "op": 1},
        {key: value for key, value in good.items() if key != "op"},
        {**good, "draft": []},
        {**good, "inputs": "x"},
        {**good, "draft_secrets": []},
        {**good, "draft_secrets": {"token": 5}},
        {**good, "draft_secrets": {"nope": "x"}},  # not a field of the secrets model
        {**good, "draft_secrets": {"token": {"inner": "x"}}},
        {**good, "extra": 1},
        b'{"op": "run", "draft": {"level": NaN}}',
    ):
        reply = await api.post(path, body)
        assert reply.status == 400, body
        assert reply.json()["error"]["code"] == "bad_request"
    assert wizard.calls == []
    # The three mappings may be left out (empty).
    assert (await api.post(path, {"op": "run"})).status == 200


async def test_state_is_none_while_the_module_does_not_run(
    open_api: OpenApi, wizard: SampleWizard
) -> None:
    api = await open_api(modules=[wizard_module(wizard)])  # no section: not built
    await ok_json(await call(api, "probe", "run"))
    (ctx,) = wizard.contexts("probe")
    assert (ctx.state, ctx.secrets) == (None, None)
    # The loader's reason, for a wait that shows why the module does not run.
    assert ctx.disabled == Message("disabled.no_section", {"section": "sample"})


# --- save ----------------------------------------------------------------------------------------


@pytest.fixture
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(restart_module, "RESTART_DELAY_S", 0.0)


@pytest.mark.usefixtures("quick")
async def test_save_merges_draft_and_restarts(
    open_api: OpenApi, wizard: SampleWizard, config_dir: Path
) -> None:
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    service = FakeServiceInstaller(runs=True)
    api = await open_api(
        modules=[wizard_module(wizard)],
        sample={},
        platform=private_bus_platform(NO_BUS, service=service),
    )
    instance = (await api.json(SCHEMA_PATH))["instance"]
    reply = await call(
        api,
        "save",
        "save",
        base=BASE,
        draft={"level": 5, "signed_in": True},
        draft_secrets={"token": "fresh-token", "user": "", "nested": {}},
    )
    assert await ok_json(reply) == {"ok": True, "restart": "restarting", "instance": instance}
    config = yaml.safe_load((config_dir / "config.yaml").read_text(encoding="utf-8"))
    assert config == {
        "version": 2,
        "privacy": {"show_counts": False},
        "sample": {"level": 5, "signed_in": True},
    }
    secrets = yaml.safe_load((config_dir / "secrets.yaml").read_text(encoding="utf-8"))
    # An empty value means "not typed": nothing is set for it.
    assert secrets == {"version": 2, "sample": {"token": "fresh-token"}}
    await wait_until(lambda: service.restarts == 1)
    assert wizard.calls == []  # a save calls no handler


async def test_save_refuses_a_hand_edit_of_its_section(api: Api, config_dir: Path) -> None:
    """The panel's base is the section as it read it: a hand edit since then is a conflict
    (plan note 19), an edit of another key is not, and an int read back as a float is no edit."""
    path = config_dir / "config.yaml"
    path.write_text(CONFIG + "  signed_in: true\n", encoding="utf-8")
    before = path.read_bytes()
    reply = await call(api, "save", "save", base=BASE, draft={"level": 2})
    assert reply.status == 409
    assert reply.json() == {
        "ok": False,
        "error": {"code": "config_changed", "message": CONFIG_CHANGED_MESSAGE},
    }
    assert path.read_bytes() == before
    # A removed section is an edit too, and a base of none for a section that is there.
    path.write_text("version: 2\n", encoding="utf-8")
    assert (await call(api, "save", "save", base=BASE, draft={"level": 2})).status == 409
    path.write_text(CONFIG, encoding="utf-8")
    assert (await call(api, "save", "save", base=None, draft={"level": 2})).status == 409
    # Another key edited by hand: saved, and kept.
    path.write_text(CONFIG.replace("show_counts: false", "show_counts: true"), encoding="utf-8")
    reply = await call(api, "save", "save", base={"level": 1.0}, draft={"level": 2})
    assert await ok_json(reply) == {"ok": True, "restart": "manual"}
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert config["privacy"] == {"show_counts": True}
    assert config["sample"] == {"level": 2}


async def test_a_section_the_files_lack_has_a_base_of_none(api: Api, config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text("version: 2\n", encoding="utf-8")
    reply = await call(api, "save", "save", base=None, draft={"level": 2})
    assert await ok_json(reply) == {"ok": True, "restart": "manual"}


async def test_save_needs_a_base(api: Api) -> None:
    reply = await call(api, "save", "save", draft={"level": 2})
    assert reply.status == 400
    assert reply.json()["error"]["code"] == "bad_request"


async def test_save_without_a_change_and_by_hand(api: Api, config_dir: Path) -> None:
    reply = await call(api, "save", "save", base=BASE, draft={"level": 1})
    assert await ok_json(reply) == {"ok": True, "restart": "none"}
    reply = await call(api, "save", "save", base=BASE, draft={"level": 4})
    assert await ok_json(reply) == {"ok": True, "restart": "manual"}


async def test_save_validation_errors_carry_paths(api: Api, config_dir: Path) -> None:
    before = (config_dir / "config.yaml").read_bytes()
    reply = await call(api, "save", "save", base=BASE, draft={"level": "many", "colour": "red"})
    assert reply.status == 400
    body = reply.json()
    assert body["ok"] is False
    paths = sorted(error["path"] for error in body["errors"])
    assert paths == [["sample", "colour"], ["sample", "level"]]
    assert (config_dir / "config.yaml").read_bytes() == before


async def test_save_of_an_unreadable_file(api: Api, config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text("sample: [\n", encoding="utf-8")
    reply = await call(api, "save", "save", base=BASE, draft={"level": 2})
    assert reply.status == 409
    assert reply.json()["error"]["code"] == "core.error.config_unreadable"


# --- secrets, failures and timeouts --------------------------------------------------------------


async def test_draft_secrets_never_echoed(
    api: Api, wizard: SampleWizard, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    wizard.echo = True
    secrets = {"token": MARKER}
    texts: list[str] = []
    for step, op in (("probe", "run"), ("details", "submit"), ("pick", "options")):
        texts.append((await call(api, step, op, draft_secrets=secrets)).text)
    # The careless check quoted the typed token: masked.
    wrong = await call(api, "probe", "run", draft_secrets={"token": "wrong"})
    assert wrong.json()["lines"][0]["params"] == {"token": "***"}
    # A save refused by validation, then one that goes through.
    texts.append(
        (
            await call(api, "save", "save", base=BASE, draft={"level": "x"}, draft_secrets=secrets)
        ).text
    )
    texts.append(
        (await call(api, "save", "save", base=BASE, draft={"level": 2}, draft_secrets=secrets)).text
    )
    wizard.errors["probe"] = ValueError(MARKER)
    texts.append((await call(api, "probe", "run", draft_secrets=secrets)).text)
    for text in texts:
        assert MARKER not in text
    assert MARKER not in repr(api.logs)
    assert MARKER not in caplog.text


async def test_a_draft_or_option_value_quoting_a_typed_secret_fails(open_api: OpenApi) -> None:
    """Masking would write `***` into the config: the step fails instead; shown text is masked."""

    async def leak(ctx: SetupContext) -> StepOutcome:
        token = ctx.draft_secrets["token"]
        line = Check("sample.setup.leak.title", True, "sample.setup.probe.ok", {"t": token})
        return StepOutcome(ok=True, lines=(line,), draft={"user": f"x{token}"})

    async def shown(ctx: SetupContext) -> StepOutcome:
        token = ctx.draft_secrets["token"]
        line = Check("sample.setup.shown.title", True, "sample.setup.probe.ok", {"t": token})
        return StepOutcome(ok=True, lines=(line,), draft={"level": 2})

    async def options(ctx: SetupContext) -> tuple[Option, ...]:
        return (Option("fine", 1), Option("leaky", [ctx.draft_secrets["token"]]))

    spec = SetupSpec(
        steps=(
            CheckStep("leak", leak),
            CheckStep("shown", shown),
            ChooseStep("pick", options, field="level"),
        )
    )
    api = await open_api(modules=[_with_setup(wizard_module(), spec)])
    secrets = {"token": MARKER}
    body = await ok_json(await call(api, "leak", "run", draft_secrets=secrets))
    assert body["ok"] is False and body["draft"] == {}
    assert body["lines"][0]["params"] == {"error": "ValueError"}
    body = await ok_json(await call(api, "shown", "run", draft_secrets=secrets))
    assert body["ok"] is True and body["draft"] == {"level": 2}
    assert body["lines"][0]["params"] == {"t": "***"}
    body = await ok_json(await call(api, "pick", "options", draft_secrets=secrets))
    assert body["ok"] is False and body["options"] == []
    assert body["lines"][0]["params"] == {"error": "ValueError"}
    assert MARKER not in repr(api.logs)


async def test_handler_exception_gives_a_constant_line(
    api: Api, wizard: SampleWizard, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    failed = line("sample.setup.probe.title", False, "check.setup_failed", error="RuntimeError")
    wizard.errors["probe"] = RuntimeError(f"detail {MARKER}")
    body = await ok_json(await call(api, "probe", "run"))
    assert body == {"ok": False, "lines": [failed], "draft": {}, "values": []}
    for step, op, key in (
        ("intro", "values", "values"),
        ("pick", "options", "options"),
    ):
        wizard.errors[step] = KeyError(MARKER)
        body = await ok_json(await call(api, step, op))
        assert body["ok"] is False and body[key] == []
        assert [entry["params"] for entry in body["lines"]] == [{"error": "KeyError"}]
    wizard.errors["ready"] = OSError(MARKER)
    body = await ok_json(await call(api, "ready", "poll"))
    assert body["done"] is False
    assert body["line"]["code"] == "check.setup_failed"
    assert body["line"]["params"] == {"error": "OSError"}
    logged = [entry for entry in api.logs if entry["event"] == "setup_step_failed"]
    assert {(entry["step"], entry["error"]) for entry in logged} == {
        ("probe", "RuntimeError"),
        ("intro", "KeyError"),
        ("pick", "KeyError"),
        ("ready", "OSError"),
    }
    assert MARKER not in repr(api.logs)
    assert MARKER not in caplog.text


async def test_a_source_failure_gives_its_constant_message(api: Api, wizard: SampleWizard) -> None:
    # A client's `SourceFailure` carries a constant-only message (what `health` shows while
    # locked), so the step shows it instead of the class name; a typed secret in it is masked.
    wizard.errors["pick"] = SourceFailure(ErrorKind.NETWORK, "Usługa: HTTP 503")
    body = await ok_json(await call(api, "pick", "options"))
    assert body == {
        "ok": False,
        "options": [],
        "lines": [
            line("sample.setup.pick.title", False, "check.message", message="Usługa: HTTP 503")
        ],
    }
    wizard.errors["probe"] = SourceFailure(ErrorKind.AUTH, f"Usługa: zły token {MARKER}")
    body = await ok_json(await call(api, "probe", "run", draft_secrets={"token": MARKER}))
    assert body["ok"] is False
    assert body["lines"][0]["code"] == "check.message"
    assert MARKER not in repr(body)
    logged = [entry for entry in api.logs if entry["event"] == "setup_step_failed"]
    assert [entry["error"] for entry in logged] == ["SourceFailure", "SourceFailure"]
    assert MARKER not in repr(api.logs)


async def test_a_handler_returning_the_wrong_type_fails(open_api: OpenApi) -> None:
    async def wrong(_ctx: SetupContext) -> StepOutcome:
        return {"ok": True}  # type: ignore[return-value]

    async def bad_draft(_ctx: SetupContext) -> StepOutcome:
        return StepOutcome(ok=True, draft={"level": object()})  # type: ignore[dict-item]

    module = wizard_module()
    spec = SetupSpec(steps=(CheckStep("wrong", wrong), CheckStep("bad_draft", bad_draft)))
    api = await open_api(modules=[_with_setup(module, spec)])
    for step, error in (("wrong", "TypeError"), ("bad_draft", "TypeError")):
        body = await ok_json(await call(api, step, "run"))
        assert body["ok"] is False
        assert body["lines"][0]["params"] == {"error": error}


async def test_handler_timeout(
    api: Api, wizard: SampleWizard, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (wizard_module_.SETUP_HANDLER_TIMEOUT_S, wizard_module_.WAIT_POLL_TIMEOUT_S) == (30, 10)
    monkeypatch.setattr(wizard_module_, "SETUP_HANDLER_TIMEOUT_S", 0.05)
    monkeypatch.setattr(wizard_module_, "WAIT_POLL_TIMEOUT_S", 0.05)
    wizard.delays["probe"] = 5.0
    wizard.delays["ready"] = 5.0
    started = asyncio.get_running_loop().time()
    body = await ok_json(await call(api, "probe", "run"))
    assert body["lines"] == [
        line("sample.setup.probe.title", False, "check.setup_failed", error="TimeoutError")
    ]
    body = await ok_json(await call(api, "ready", "poll"))
    assert body["line"]["params"] == {"error": "TimeoutError"}
    assert asyncio.get_running_loop().time() - started < 2.0


async def test_unknown_owner_or_step_404(api: Api, open_api: OpenApi) -> None:
    for path in (
        f"{SETUP}/nope/intro",
        f"{SETUP}/sample/nope",
        f"{SETUP}/weather/intro",  # a module without a wizard
        f"{SETUP}/display_usb/intro",  # no core wizard yet
        f"{SETUP}/Sample/intro",
        f"{SETUP}/sample/intro/more",
        f"{SETUP}/sample",
    ):
        reply = await api.post(path, {"op": "values"})
        assert reply.status == 404, path
        assert reply.json()["error"]["code"] == "not_found"


async def test_requires_cookie_and_origin(api: Api, wizard: SampleWizard) -> None:
    panel = api.panel
    data = b'{"op": "run"}'
    path = f"{SETUP}/sample/probe"
    json_type = {"Content-Type": "application/json"}
    origin = {"Origin": panel.origin}
    for cookie, headers, status in (
        (None, {**json_type, **origin, **api.session}, 401),
        (api.cookie, {**json_type, **api.session}, 403),  # no Origin
        (api.cookie, {**json_type, "Origin": "http://evil.example", **api.session}, 403),
        (api.cookie, {**json_type, **origin}, 401),  # no session header
        (api.cookie, {**json_type, **origin, "Sec-Fetch-Site": "cross-site", **api.session}, 403),
    ):
        reply = await panel.request("POST", path, cookie=cookie, headers=headers, body=data)
        assert reply.status == status, headers
    assert wizard.calls == []
    # Only POST: anything else falls to the API's catch-all.
    reply = await panel.request("GET", path, cookie=api.cookie, headers=api.session)
    assert reply.status == 404


# --- core owners and capabilities ----------------------------------------------------------------


async def test_core_setup_owner(
    open_api: OpenApi, monkeypatch: pytest.MonkeyPatch, config_dir: Path
) -> None:
    seen: list[SetupContext] = []

    async def probe(ctx: SetupContext) -> StepOutcome:
        seen.append(ctx)
        return StepOutcome(ok=True)

    spec = SetupSpec(steps=(CheckStep("udev", probe),))
    monkeypatch.setitem(core_setup.CORE_SETUPS, "display_usb", spec)
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    api = await open_api(modules=[])
    body = await api.json(SCHEMA_PATH)
    assert body["core"]["setup"] == {"display_usb": spec.to_json()}
    await ok_json(await call(api, "udev", "run", owner="display_usb", draft={"enabled": True}))
    (ctx,) = seen
    assert (ctx.owner, ctx.draft, ctx.secrets, ctx.state) == (
        "display_usb",
        {"enabled": True},
        None,
        None,
    )
    assert ctx.disabled is None  # a core key is no module
    reply = await call(api, "udev", "run", owner="display_usb", draft_secrets={"x": "y"})
    assert reply.status == 400


async def test_a_core_owner_saves_its_top_level_key(
    open_api: OpenApi, monkeypatch: pytest.MonkeyPatch, config_dir: Path
) -> None:
    monkeypatch.setitem(core_setup.CORE_SETUPS, "display_usb", SetupSpec(steps=(SaveStep("save"),)))
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    api = await open_api(modules=[wizard_module()])
    reply = await call(api, "save", "save", owner="display_usb", base=None, draft={"enabled": True})
    assert (await ok_json(reply))["ok"] is True
    config = yaml.safe_load((config_dir / "config.yaml").read_text(encoding="utf-8"))
    assert config["display_usb"] == {"enabled": True}
    assert config["sample"] == {"level": 1}


async def test_core_setups_are_the_board_wizard() -> None:
    assert core_setup.CORE_SETUPS == {"display_usb": core_setup.BOARD_SETUP}


async def test_wizard_of_a_module_without_its_capability_is_listed(open_api: OpenApi) -> None:
    module = wizard_module(requires_platform=[Capability.Microphone])
    platform = private_bus_platform(NO_BUS, microphone=None)
    api = await open_api(modules=[module], sample={}, platform=platform)
    (section,) = (await api.json(SCHEMA_PATH))["sections"]
    assert section["reason"]["code"] == "disabled.no_capability"
    assert section["setup"] is not None  # the panel hides its button


def _with_setup(module: Any, spec: SetupSpec) -> Any:
    return dataclasses.replace(module, setup=spec)


# --- a module's wizard over the API ---------------------------------------------------------------


async def test_weather_search_over_the_api(open_api: OpenApi, respx_mock: respx.MockRouter) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(503))
    geocoding = respx_mock.get(GEOCODING_URL)
    api = await open_api(modules=[WEATHER_MODULE], weather=WEATHER)
    geocoding.mock(
        return_value=httpx.Response(
            200,
            json={
                "results": [
                    {
                        "name": "Warszawa",
                        "admin1": "Mazowieckie",
                        "country": "Polska",
                        "latitude": 52.22977,
                        "longitude": 21.01178,
                    }
                ]
            },
        )
    )
    draft = {"latitude": 52.2297, "longitude": 21.0122, "interval_s": 900}
    body = await ok_json(
        await call(api, "place", "options", owner="weather", draft=draft, inputs={"query": "Wa"})
    )
    assert body == {
        "ok": True,
        "options": [
            {
                "label": "Warszawa, Mazowieckie, Polska (52.23, 21.01)",
                "value": {"latitude": 52.22977, "longitude": 21.01178},
                "selected": True,
            }
        ],
        "lines": [],
    }
    assert geocoding.calls.last.request.url.params["language"] == "pl"
    chosen = body["options"][0]["value"]
    body = await ok_json(
        await call(api, "place", "apply", owner="weather", draft=draft, inputs={"chosen": chosen})
    )
    assert body == {"ok": True, "lines": [], "draft": chosen, "values": []}


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx.Response(500, text="SEKRET"), "Open-Meteo: HTTP 500"),
        (httpx.Response(200, text="<p>SEKRET</p>"), "Open-Meteo: odpowiedź nie jest JSON-em"),
        (
            httpx.Response(200, json={"results": "SEKRET"}),
            "Open-Meteo: nieoczekiwany kształt odpowiedzi",
        ),
    ],
)
async def test_weather_search_errors_over_the_api(
    open_api: OpenApi, respx_mock: respx.MockRouter, response: httpx.Response, message: str
) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(503))
    respx_mock.get(GEOCODING_URL).mock(return_value=response)
    api = await open_api(modules=[WEATHER_MODULE], weather=WEATHER)
    reply = await call(api, "place", "options", owner="weather", inputs={"query": "Warszawa"})
    assert "SEKRET" not in reply.text
    assert reply.json() == {
        "ok": False,
        "options": [],
        "lines": [line("weather.setup.place.title", False, "check.message", message=message)],
    }


async def test_weather_search_without_results_says_nothing_found(
    open_api: OpenApi, respx_mock: respx.MockRouter
) -> None:
    respx_mock.get(FORECAST_URL).mock(return_value=httpx.Response(503))
    respx_mock.get(GEOCODING_URL).mock(
        return_value=httpx.Response(200, json={"generationtime_ms": 0.3})
    )
    api = await open_api(modules=[WEATHER_MODULE], weather=WEATHER)
    reply = await call(api, "place", "options", owner="weather", inputs={"query": "Xyzzy"})
    assert reply.json() == {
        "ok": True,
        "options": [],
        "lines": [line("weather.setup.place.title", False, "check.nothing_found")],
    }
    # Below the step's `min_query` nothing is searched, so nothing is "not found" either.
    reply = await call(api, "place", "options", owner="weather", inputs={"query": " W "})
    assert reply.json() == {"ok": True, "options": [], "lines": []}


# --- the Atlassian wizard over the API ------------------------------------------------------------

ATLASSIAN_SITE = "https://demo.atlassian.net"
CLOUD_ID = "0f1e2d3c-4b5a-6978-8a9b-0c1d2e3f4a5b"
ATLASSIAN_GATEWAY = f"https://api.atlassian.com/ex/jira/{CLOUD_ID}"


async def test_atlassian_check_uses_typed_secrets_and_never_returns_them(
    open_api: OpenApi, respx_mock: respx.MockRouter, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    token = "SEKRET-atlassian-token-77"
    respx_mock.get(f"{ATLASSIAN_SITE}/_edge/tenant_info").mock(
        return_value=httpx.Response(200, json={"cloudId": CLOUD_ID})
    )
    gateway = respx_mock.get(f"{ATLASSIAN_GATEWAY}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=[{"name": "To Do"}, {"name": "In Dev"}])
    )
    api = await open_api(modules=[ATLASSIAN_MODULE])
    draft = {"jira": {"site": ATLASSIAN_SITE, "statuses": ["In Dev"]}}
    typed = {"jira": {"email": "me@example.com", "api_token": token}}
    body = await ok_json(
        await call(api, "jira_check", "run", owner="atlassian", draft=draft, draft_secrets=typed)
    )
    assert body["ok"] is True
    assert body["draft"] == {"jira.api_base": ATLASSIAN_GATEWAY}
    sent = gateway.calls.last.request.headers["Authorization"]
    assert sent == "Basic " + base64.b64encode(f"me@example.com:{token}".encode()).decode()
    draft["jira"]["api_base"] = ATLASSIAN_GATEWAY
    reply = await call(
        api, "statuses", "options", owner="atlassian", draft=draft, draft_secrets=typed
    )
    assert reply.json()["options"] == [
        {"label": "To Do", "value": "To Do", "selected": False},
        {"label": "In Dev", "value": "In Dev", "selected": True},
    ]
    gateway.mock(return_value=httpx.Response(401, text="bad SEKRET"))
    respx_mock.get(f"{ATLASSIAN_SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(403, text="bad SEKRET")
    )
    texts = [
        reply.text,
        (
            await call(
                api, "jira_check", "run", owner="atlassian", draft=draft, draft_secrets=typed
            )
        ).text,
        (
            await call(
                api, "statuses", "options", owner="atlassian", draft=draft, draft_secrets=typed
            )
        ).text,
    ]
    assert all("SEKRET" not in text for text in texts)
    assert "atlassian.setup.jira_check.refused" in texts[1]
    assert token not in caplog.text
    assert token not in repr(api.logs)
