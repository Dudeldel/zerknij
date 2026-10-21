"""The text renderer: placeholder grammar shared with the JS twin (`tests/fixtures/i18n_vectors.json`)."""

import copy as copy_module
import json
from pathlib import Path
from typing import Any, cast

import pytest
from pydantic import BaseModel
from structlog.testing import capture_logs

from zerknij.core.i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    Message,
    Param,
    Texts,
    TextsError,
    merge_catalogs,
)

VECTORS: list[dict[str, Any]] = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "i18n_vectors.json").read_text(
        encoding="utf-8"
    )
)


def _param(raw: Any) -> Param:
    """A JSON parameter as the renderer takes it (an object is a nested message).

    Nothing is filtered or converted: a value the renderer must reject reaches it as it is.
    """
    if isinstance(raw, dict):
        return Message(raw["code"], {k: _param(v) for k, v in raw["params"].items()})
    if isinstance(raw, list):
        return cast("Param", [_param(item) for item in raw])
    return cast("Param", raw)


def test_languages() -> None:
    assert LANGUAGES == ("pl", "en")
    assert DEFAULT_LANGUAGE == "pl"


@pytest.mark.parametrize("case", VECTORS, ids=[case["name"] for case in VECTORS])
def test_vectors(case: dict[str, Any]) -> None:
    texts = Texts("pl", case["catalog"])
    message = Message(case["code"], {k: _param(v) for k, v in case["params"].items()})
    if "error" in case:
        problem = {"missing_param": "missing parameter", "unsupported_value": "unsupported"}
        with pytest.raises(TextsError, match=problem[case["error"]]):
            texts.render(message)
    else:
        assert texts.render(message) == case["expected"]


def test_list_param_default_and_custom_separator() -> None:
    texts = Texts("en", {"k.a": "{xs}", "k.b": "{xs|/}", "k.c": "{xs| and }"})
    xs = Message("k.a", {"xs": ["a", "b", "c"]})
    assert texts.render(xs) == "a, b, c"
    assert texts.render(Message("k.b", xs.params)) == "a/b/c"
    assert texts.render(Message("k.c", xs.params)) == "a and b and c"


def test_nested_message() -> None:
    texts = Texts("en", {"k.outer": "[{inner}]", "k.inner": "n={n}"})
    outer = Message("k.outer", {"inner": Message("k.inner", {"n": 3})})
    assert texts.render(outer) == "[n=3]"


def test_escaped_braces() -> None:
    texts = Texts("en", {"k.a": "{{x}} {x}"})
    assert texts.render(Message("k.a", {"x": "1"})) == "{x} 1"


def test_missing_key_renders_key_and_logs_once() -> None:
    texts = Texts("en", {})
    with capture_logs() as logs:
        assert texts.render(Message("k.gone")) == "k.gone"
        assert texts.render(Message("k.gone")) == "k.gone"
        assert texts.render(Message("k.other")) == "k.other"
    missing = [entry for entry in logs if entry["event"] == "i18n_missing_key"]
    assert [entry["key"] for entry in missing] == ["k.gone", "k.other"]
    assert all(entry["language"] == "en" for entry in missing)


def test_missing_param_raises() -> None:
    texts = Texts("en", {"k.a": "{x} {y}"})
    with pytest.raises(TextsError, match="y"):
        texts.render(Message("k.a", {"x": "1"}))


def test_unsupported_param_raises() -> None:
    texts = Texts("en", {"k.a": "{x}"})
    with pytest.raises(TextsError, match="x"):
        texts.render(Message("k.a", {"x": 1.5}))  # type: ignore[dict-item]
    with pytest.raises(TextsError, match="x"):
        texts.render(Message("k.a", {"x": True}))


def test_has_and_text() -> None:
    texts = Texts("pl", {"k.a": "Tak"})
    assert texts.has("k.a")
    assert not texts.has("k.b")
    assert texts.text("k.a") == "Tak"
    assert texts.language == "pl"
    with pytest.raises(KeyError):
        texts.text("k.b")


def test_message_to_json_nested() -> None:
    message = Message(
        "k.a",
        {
            "n": 2,
            "s": "x",
            "inner": Message("k.b", {"p": "q"}),
            "items": ["plain", Message("k.c")],
        },
    )
    assert message.to_json() == {
        "code": "k.a",
        "params": {
            "n": 2,
            "s": "x",
            "inner": {"code": "k.b", "params": {"p": "q"}},
            "items": ["plain", {"code": "k.c", "params": {}}],
        },
    }


def test_message_params_are_a_copy() -> None:
    items = ["a", "b"]
    params: dict[str, Param] = {"x": "1", "items": items}
    message = Message("k.a", params)
    params["x"] = "2"
    params["y"] = "3"
    items.append("c")
    assert Texts("en", {"k.a": "{x} {items}"}).render(message) == "1 a, b"
    assert dict(message.params) == {"x": "1", "items": ("a", "b")}
    assert message == Message("k.a", {"x": "1", "items": ["a", "b"]})


def test_message_survives_deepcopy() -> None:
    message = Message("k.a", {"inner": Message("k.b", {"n": 1}), "items": ["x", Message("k.c")]})
    copy = copy_module.deepcopy(message)
    assert copy == message
    assert copy is not message
    assert copy.to_json() == message.to_json()


class _Holder(BaseModel):
    message: Message


def test_message_in_a_pydantic_model_serialises() -> None:
    message = Message("k.a", {"n": 1, "items": ["x", Message("k.c")]})
    dumped = json.loads(_Holder(message=message).model_dump_json())
    assert dumped["message"]["code"] == "k.a"


def test_message_is_not_hashable() -> None:
    with pytest.raises(TypeError):
        hash(Message("k.a"))


def test_message_without_params_has_empty_params() -> None:
    assert Message("k.a").to_json() == {"code": "k.a", "params": {}}


def test_merge_accepts_prefixed_keys() -> None:
    texts = merge_catalogs("pl", {"panel.title": "Panel"}, {"weather": {"weather.name": "Pogoda"}})
    assert texts.text("panel.title") == "Panel"
    assert texts.text("weather.name") == "Pogoda"


@pytest.mark.parametrize(
    ("core", "modules", "problem"),
    [
        ({"weather.x": "x"}, {}, "weather.x"),
        ({"other.x": "x"}, {}, "other.x"),
        ({}, {"weather": {"mail.name": "x"}}, "mail.name"),
        ({}, {"weather": {"weathers.name": "x"}}, "weathers.name"),
        ({}, {"weather": {"weather": "x"}}, "weather"),
        ({"check.a": 1}, {}, "check.a"),
        # A module id that is a core prefix would make a key valid in both catalogs.
        ({}, {"check": {"check.name": "b"}}, "'check'"),
        ({}, {"check_name": {"check_name.x": "b"}}, "'check_name'"),
    ],
)
def test_merge_rejects_keys_outside_their_prefix(
    core: dict[str, Any], modules: dict[str, dict[str, str]], problem: str
) -> None:
    with pytest.raises(TextsError, match=problem):
        merge_catalogs("pl", core, modules)
