"""The shapes contract: every built-in section renders in the panel from the supported shapes.

Spec "Forms from module schemas": a new module whose section has a field outside the shapes fails
here. `macros` is the one exception (its own editor); its `standup` and `board` parts are checked,
and its two key/value fields are pinned (plan, note 2).
"""

import importlib
import inspect
import json
import os
import pkgutil
from pathlib import Path
from typing import Any, Literal

import pytest
from pydantic import BaseModel, Field, SecretStr

import zerknij.actions
import zerknij.modules
from tests.settings.conftest import OpenApi
from tests.test_app import WEATHER
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules._template import MODULE as TEMPLATE
from zerknij.modules.macros import MACRO_LOOK
from zerknij.modules.macros.config import MacroBoardConfig, StandupConfig
from zerknij.settings.api import SCHEMA_PATH, core_model
from zerknij.settings.schema_export import secret_paths, section_schema
from zerknij.settings.shapes import Shape, shape_of, unsupported_paths

FIXTURE = Path(__file__).parents[1] / "settings_ui" / "fixtures" / "schema.json"


def test_every_builtin_section_renders_from_shapes() -> None:
    for module in BUILTIN_MODULES:
        schema = section_schema(module.section.model)
        if module.id == "macros":
            assert unsupported_paths(schema) == [
                "items[].steps[].launch.env",
                "items[].steps[].action.params",
            ]
            continue
        assert unsupported_paths(schema) == [], module.id
    for part in (StandupConfig, MacroBoardConfig):
        assert unsupported_paths(section_schema(part)) == [], part.__name__


def test_core_keys_render() -> None:
    assert unsupported_paths(section_schema(core_model())) == []


def test_secrets_models_render() -> None:
    models = [m.section.secrets_model for m in BUILTIN_MODULES if m.section.secrets_model]
    assert models  # atlassian
    for model in models:
        assert unsupported_paths(section_schema(model)) == [], model.__name__


def test_template_renders() -> None:
    assert unsupported_paths(section_schema(TEMPLATE.section.model)) == []
    assert TEMPLATE.section.secrets_model is not None
    assert unsupported_paths(section_schema(TEMPLATE.section.secrets_model)) == []
    assert secret_paths(TEMPLATE.section.secrets_model) == ["api_token"]


def _params_models() -> list[type[BaseModel]]:
    """Every action parameter model (`*Params`) of the modules and the core actions."""
    found: dict[str, type[BaseModel]] = {}
    packages = (zerknij.modules, zerknij.actions)
    names = ["zerknij.core.actions"] + [
        info.name
        for package in packages
        for info in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
    ]
    for name in names:
        module = importlib.import_module(name)
        for attribute, value in vars(module).items():
            if (
                inspect.isclass(value)
                and issubclass(value, BaseModel)
                and attribute.endswith("Params")
                and value.__module__ == name
            ):
                found[f"{name}.{attribute}"] = value
    return list(found.values())


async def test_action_params_render(open_api: OpenApi) -> None:
    models = _params_models()
    assert len(models) >= 10
    for model in models:
        assert unsupported_paths(section_schema(model)) == [], model.__name__
    # And what a running daemon registers (also models not named `*Params`).
    body = await (await open_api(weather=WEATHER)).json(SCHEMA_PATH)
    for action in body["actions"]:
        assert unsupported_paths(action["params_schema"]) == [], action["name"]


class _Nested(BaseModel):
    name: str


class _Sample(BaseModel):
    counts: dict[str, int] = Field(default_factory=dict)
    title: str = "x"
    nested: list[_Nested] = Field(default_factory=list)
    tags: list[dict[str, str]] = Field(default_factory=list)


def test_unsupported_shape_is_reported() -> None:
    assert unsupported_paths(section_schema(_Sample)) == ["counts", "tags"]


class _Shapes(BaseModel):
    text: str
    path: Path
    count: int = Field(ge=1)
    ratio: float
    flag: bool
    level: Literal["a", "b"]
    names: list[str]
    days: list[Literal["mon", "tue"]]
    minutes: list[int]
    items: list[_Nested]
    nested: _Nested
    token: SecretStr
    maybe: int | None = None
    accounts: dict[Literal["work", "private"], _Nested]
    lists: Literal["all"] | list[str] = "all"


def test_shapes_of_sample_fields() -> None:
    schema = section_schema(_Shapes)
    shapes = {name: shape_of(field, schema) for name, field in schema["properties"].items()}
    assert shapes == {
        "text": Shape.STRING,
        "path": Shape.PATH,
        "count": Shape.INTEGER,
        "ratio": Shape.NUMBER,
        "flag": Shape.BOOLEAN,
        "level": Shape.ENUM,
        "names": Shape.STRING_LIST,
        "days": Shape.STRING_LIST,
        "minutes": Shape.NUMBER_LIST,
        "items": Shape.OBJECT_LIST,
        "nested": Shape.OBJECT,
        "token": Shape.SECRET,
        "maybe": Shape.OPTIONAL,
        "accounts": Shape.FIXED_KEY_MAP,
        "lists": Shape.CONSTANT_OR,
    }
    assert set(shapes.values()) | {Shape.TAGGED_UNION_LIST} == set(Shape)


def _fixture(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """The schemas the panel's JS tests read, with machine-independent factory defaults."""
    monkeypatch.setenv("HOME", "/home/user")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/home/user/.claude")

    def entry(module_id: str, spec: Any) -> dict[str, Any]:
        secrets = spec.secrets_model
        return {
            "id": module_id,
            "schema": section_schema(spec.model),
            "secrets_schema": None if secrets is None else section_schema(secrets),
            "secret_fields": [] if secrets is None else secret_paths(secrets),
            "editor": "macros" if module_id == "macros" else "form",
        }

    return {
        "core": {
            "schema": section_schema(core_model()),
            "readonly": ["api.listen", "api.allow_lan"],
        },
        "sections": [entry(m.id, m.section) for m in BUILTIN_MODULES],
        "template": entry(TEMPLATE.id, TEMPLATE.section),
        "macro_look": {
            "icons": list(MACRO_LOOK.icons),
            "colors": list(MACRO_LOOK.colors),
            "favorites_max": MACRO_LOOK.favorites_max,
            "id_pattern": MACRO_LOOK.id_pattern,
            "builtin_ids": list(MACRO_LOOK.builtin_ids),
            "step_kinds": list(MACRO_LOOK.step_kinds),
        },
    }


def test_schema_fixture_is_current(monkeypatch: pytest.MonkeyPatch) -> None:
    text = json.dumps(_fixture(monkeypatch), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
    if os.environ.get("ZERKNIJ_UPDATE_FIXTURES") == "1":
        FIXTURE.parent.mkdir(exist_ok=True)
        FIXTURE.write_text(text, encoding="utf-8")
    assert FIXTURE.read_text(encoding="utf-8") == text, (
        "the schema fixture is out of date: ZERKNIJ_UPDATE_FIXTURES=1 uv run pytest "
        "tests/settings/test_shapes_contract.py"
    )
