"""The setup wizard format (`core/setup.py`): step keys, the choose rule and the wizard JSON."""

import json
from typing import Any

import pytest

from tests.helpers.sample_modules import sample_setup, wizard_module
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    ChooseStep,
    CopyValue,
    FormStep,
    InfoStep,
    Input,
    Link,
    OAuthBegin,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitStep,
    required_text_keys,
)
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.settings.api import core_model
from zerknij.settings.core_setup import CORE_SETUPS
from zerknij.settings.schema_export import object_schema, resolve_ref, section_schema


async def ok(_ctx: SetupContext) -> StepOutcome:
    return StepOutcome(ok=True)


async def options(_ctx: SetupContext) -> tuple[Option, ...]:
    return (Option("a", 1),)


def test_step_keys_unique_and_valid() -> None:
    SetupSpec(steps=(InfoStep("intro"), SaveStep("save_2")))
    for key in ("", "Intro", "1st", "a-b", "a.b", "a b", "ą"):
        with pytest.raises(ValueError, match="key"):
            InfoStep(key)
    with pytest.raises(ValueError, match="duplicate"):
        SetupSpec(steps=(InfoStep("intro"), CheckStep("intro", ok)))
    with pytest.raises(ValueError, match="no steps"):
        SetupSpec(steps=())
    # Input keys too, unique within their step and not a text suffix of the step.
    for key in ("Bad", "title", "body"):
        with pytest.raises(ValueError):
            FormStep("form", inputs=(Input(key, "text"),))
    with pytest.raises(ValueError, match="duplicate"):
        FormStep("form", inputs=(Input("a", "text"), Input("a", "textarea")))


def test_inputs_and_links_are_checked() -> None:
    with pytest.raises(ValueError, match="options"):
        Input("kind", "select")
    with pytest.raises(ValueError, match="options"):
        Input("note", "text", options=("a",))
    with pytest.raises(ValueError, match="upload"):
        Input("note", "text", upload=True)
    Input("blob", "textarea", upload=True)
    # A kept input travels to later steps and survives a reload: never a text area.
    Input("account", "select", options=("a", "b"), keep=True)
    with pytest.raises(ValueError, match="kept"):
        Input("blob", "textarea", keep=True)
    with pytest.raises(ValueError, match="empty"):
        FormStep("form")
    with pytest.raises(ValueError, match="url"):
        Link("sample.setup.intro.link", "javascript:alert(1)")
    # A link's field: a form step's own field or secret field, and never in an info step.
    with pytest.raises(ValueError, match="link field"):
        Link("sample.setup.form.create", "https://example.com", field="Not a path")
    create = Link("sample.setup.form.create", "https://example.com", field="token")
    FormStep("form", secret_fields=("token",), links=(create,))
    with pytest.raises(ValueError, match="not in the form"):
        FormStep("form", fields=("level",), links=(create,))
    with pytest.raises(ValueError, match="form step"):
        InfoStep("intro", links=(create,))
    with pytest.raises(ValueError, match="interval"):
        WaitStep("wait", lambda _ctx: None, interval_s=0)  # type: ignore[arg-type, return-value]


def test_choose_needs_field_or_apply() -> None:
    ChooseStep("pick", options, field="level")
    ChooseStep("pick", options, apply=ok)
    with pytest.raises(ValueError, match="field or apply"):
        ChooseStep("pick", options)
    with pytest.raises(ValueError, match="field or apply"):
        ChooseStep("pick", options, field="level", apply=ok)


def test_choose_min_query_is_positive() -> None:
    assert ChooseStep("pick", options, field="level").min_query == 1
    assert ChooseStep("pick", options, field="level", search=True, min_query=3).min_query == 3
    for wrong in (0, -1, True, 1.5):
        with pytest.raises(ValueError, match="min_query"):
            ChooseStep("pick", options, field="level", search=True, min_query=wrong)  # type: ignore[arg-type]


def _values(node: Any) -> list[Any]:
    if isinstance(node, dict):
        return [v for value in node.values() for v in [value, *_values(value)]]
    if isinstance(node, list):
        return [v for item in node for v in [item, *_values(item)]]
    return []


def test_wizard_json_has_no_handlers() -> None:
    spec = sample_setup()
    body = spec.to_json()
    # Plain JSON: it survives a round trip, and holds nothing callable.
    assert json.loads(json.dumps(body)) == body
    assert not any(callable(value) for value in _values(body))
    steps = body["steps"]
    assert [(s["kind"], s["key"]) for s in steps] == [
        ("info", "intro"),
        ("form", "details"),
        ("check", "probe"),
        ("action", "act"),
        ("choose", "pick"),
        ("choose", "tags"),
        ("oauth", "consent"),
        ("save", "save"),
        ("wait", "ready"),
    ]
    info, form, _, _, pick, tags, _, _, wait = steps
    assert info == {
        "kind": "info",
        "key": "intro",
        "links": [{"label_key": "sample.setup.intro.docs", "url": "https://example.com/docs"}],
        "values": True,
    }
    assert form == {
        "kind": "form",
        "key": "details",
        "fields": ["level"],
        "secret_fields": ["token"],
        "inputs": [
            {"key": "note", "kind": "text", "options": [], "upload": False, "keep": False},
            {
                "key": "flavour",
                "kind": "select",
                "options": ["sweet", "sour"],
                "upload": False,
                "keep": True,
            },
            {"key": "blob", "kind": "textarea", "options": [], "upload": True, "keep": False},
        ],
        "links": [
            {
                "label_key": "sample.setup.details.create",
                "url": "https://example.com/tokens",
                "field": "token",
            }
        ],
        "submit": True,
    }
    assert pick == {
        "kind": "choose",
        "key": "pick",
        "field": "level",
        "multiple": False,
        "search": False,
        "min_query": 1,
        "apply": False,
    }
    assert tags["apply"] is True and tags["search"] is True and tags["multiple"] is True
    assert wait == {"kind": "wait", "key": "ready", "interval_s": 2.0}


def test_action_button_is_a_catalog_key() -> None:
    """An action's button: its own `<owner>.setup.<step>.button` text by default, or a shared one
    named by `button` (e.g. the core's "Pokaż token")."""
    assert ActionStep("act", ok).to_json() == {"kind": "action", "key": "act", "button": None}
    shared = ActionStep("token", ok, button="wizard.show_token")
    assert shared.to_json() == {"kind": "action", "key": "token", "button": "wizard.show_token"}
    for bad in ("", "wizard", "Wizard.Show", "wizard..x", "wizard.show token"):
        with pytest.raises(ValueError, match="button"):
            ActionStep("act", ok, button=bad)


def test_required_text_keys() -> None:
    keys = required_text_keys("sample", sample_setup())
    assert "sample.setup.intro.title" in keys
    assert "sample.setup.intro.docs" in keys  # a link label
    assert "sample.setup.details.note" in keys  # an input label
    assert "sample.setup.details.flavour.sweet" in keys  # a select option
    assert not any(key.endswith(".body") for key in keys)  # the body is optional


def test_secret_values_stay_out_of_reprs() -> None:
    value = CopyValue(Message("sample.setup.intro.token"), "zz-hidden", secret=True)
    begin = OAuthBegin("https://example.com/auth", pending={"verifier": "zz-hidden"})
    assert "zz-hidden" not in repr(value)
    assert "zz-hidden" not in repr(begin)
    assert "zz-plain" in repr(CopyValue(Message("sample.setup.intro.path"), "zz-plain"))


def test_module_setup_slot() -> None:
    module = wizard_module()
    assert isinstance(module.setup, SetupSpec)
    assert all(isinstance(step.key, str) for step in module.setup.steps)


def test_form_only_modules_have_no_wizard() -> None:
    by_id = {module.id: module for module in BUILTIN_MODULES}
    for module_id in ("system", "mic", "media", "macros"):
        assert by_id[module_id].setup is None, module_id


def _resolves(schema: dict[str, Any] | None, path: str) -> bool:
    """Whether a dotted field path names a field of a section schema (through nested and optional
    objects)."""
    node = schema
    for name in path.split("."):
        found = None if node is None else object_schema(node, schema or {})
        if found is None or name not in found["properties"]:
            return False
        node = found["properties"][name]
    return True


def _owners() -> list[tuple[str, SetupSpec, dict[str, Any] | None, dict[str, Any] | None]]:
    """Every wizard with its section schema and secrets schema (None without one): the modules',
    the core keys' and the sample's (so the check is never vacuous)."""
    found = []
    for module in (*BUILTIN_MODULES, TEMPLATE_MODULE, wizard_module()):
        if module.setup is not None:
            secrets = module.section.secrets_model
            found.append(
                (
                    module.id,
                    module.setup,
                    section_schema(module.section.model),
                    None if secrets is None else section_schema(secrets),
                )
            )
    core = section_schema(core_model())
    for key, spec in CORE_SETUPS.items():
        found.append((key, spec, {**core, **resolve_ref(core["properties"][key], core)}, None))
    return found


def test_every_wizard_field_exists() -> None:
    owners = _owners()
    assert "sample" in [owner for owner, *_ in owners]
    missing = []
    for owner, spec, schema, secrets in owners:
        for step in spec.steps:
            paths: list[tuple[str, dict[str, Any] | None]] = []
            if isinstance(step, FormStep):
                paths += [(path, schema) for path in step.fields]
                paths += [(path, secrets) for path in step.secret_fields]
            if isinstance(step, ChooseStep) and step.field is not None:
                paths.append((step.field, schema))
            missing += [f"{owner}.{step.key}: {p}" for p, root in paths if not _resolves(root, p)]
    assert missing == []


def test_field_check_reports_what_does_not_exist() -> None:
    schema = section_schema(wizard_module().section.model)
    assert _resolves(schema, "level")
    assert not _resolves(schema, "nope")
    assert not _resolves(schema, "level.inner")
    assert not _resolves(None, "level")
