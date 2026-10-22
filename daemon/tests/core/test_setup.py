"""The setup wizard format (`core/setup.py`): step keys, the choose rule and the wizard JSON."""

import json
from typing import Any

import pytest

from tests.helpers.sample_modules import sample_setup, wizard_module
from zerknij.core.i18n import Message
from zerknij.core.setup import (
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
from zerknij.modules import BUILTIN_MODULES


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
    with pytest.raises(ValueError, match="empty"):
        FormStep("form")
    with pytest.raises(ValueError, match="url"):
        Link("sample.setup.intro.link", "javascript:alert(1)")
    with pytest.raises(ValueError, match="interval"):
        WaitStep("wait", lambda _ctx: None, interval_s=0)  # type: ignore[arg-type, return-value]


def test_choose_needs_field_or_apply() -> None:
    ChooseStep("pick", options, field="level")
    ChooseStep("pick", options, apply=ok)
    with pytest.raises(ValueError, match="field or apply"):
        ChooseStep("pick", options)
    with pytest.raises(ValueError, match="field or apply"):
        ChooseStep("pick", options, field="level", apply=ok)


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
            {"key": "note", "kind": "text", "options": [], "upload": False},
            {"key": "flavour", "kind": "select", "options": ["sweet", "sour"], "upload": False},
            {"key": "blob", "kind": "textarea", "options": [], "upload": True},
        ],
        "submit": True,
    }
    assert pick == {
        "kind": "choose",
        "key": "pick",
        "field": "level",
        "multiple": False,
        "search": False,
        "apply": False,
    }
    assert tags["apply"] is True and tags["search"] is True and tags["multiple"] is True
    assert wait == {"kind": "wait", "key": "ready", "interval_s": 2.0}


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
