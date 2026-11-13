"""Validation errors as codes with parameters: custom codes, their texts, pydantic's own codes.

Every validator raises `custom_error(code, message, **params)`; the code has a text in both
languages whose Polish version renders exactly what the CLI prints. `validate_config_raw` and
`validate_secrets_raw` give the same errors as `config_from_raw` and `secrets_from_raw` print.
"""

import ast
import json
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, get_args

import pytest
from pydantic import BaseModel, Field, ValidationError

import zerknij
from zerknij.config import (
    Config,
    ConfigError,
    config_from_raw,
    known_sections,
    validate_config_raw,
)
from zerknij.core.i18n import Message, Texts
from zerknij.core.model import FieldError, custom_error, error_lines, field_errors
from zerknij.i18n import core_catalog, load_texts, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.secrets import (
    Secrets,
    SecretsError,
    missing_secrets,
    secrets_from_raw,
    validate_secrets_raw,
)
from zerknij.settings.files import CONFIG_UNREADABLE, SECRETS_UNREADABLE
from zerknij.settings.save import SYMLINK

SRC = Path(zerknij.__file__).resolve().parent
EXAMPLE_SECTION = TEMPLATE_MODULE.section
SECTIONS = [*known_sections(), EXAMPLE_SECTION]
MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE)
PL = load_texts("pl", MODULES)
EN = load_texts("en", MODULES)
VALIDATOR_FILES = [
    SRC / "config.py",
    SRC / "layout" / "config.py",
    *sorted(SRC.glob("modules/*/config.py")),
    *sorted(SRC.glob("modules/*/secrets.py")),
    SRC / "modules" / "browser" / "watch.py",
]

HTTPS = "https://example.com"
LAYOUT_SCREEN = {"name": "A", "icon": "home", "widgets": []}
ACCOUNT = {"email": "a@example.com"}
MAIL = {"email": "a@example.com", "label": "A", "webmail": "gmail"}
STANDUP = {"repos": ["/tmp"], "author_email": "a@example.com"}


def _macro(*steps: Any, **fields: Any) -> dict[str, Any]:
    return {"macros": {"items": [{"id": "a", "label": "A", "steps": list(steps), **fields}]}}


def _step(kind: str, **fields: Any) -> dict[str, Any]:
    return _macro({kind: fields})


def _tab_group(**fields: Any) -> dict[str, Any]:
    return _step("browser.tab_group", **{"title": "T", "color": "blue", "urls": [HTTPS], **fields})


def _jira(**fields: Any) -> dict[str, Any]:
    return {"atlassian": {"jira": {"site": HTTPS, "statuses": ["a"], **fields}}}


def _bitbucket(**fields: Any) -> dict[str, Any]:
    return {"atlassian": {"bitbucket": {"workspace": "w", "repos": ["r"], **fields}}}


# One invalid config per custom code; the code must be among the errors it gives.
CONFIG_CASES: dict[str, dict[str, Any]] = {
    "core.error.listen_format": {"api": {"listen": "nohost"}},
    "core.error.listen_not_local": {"api": {"listen": "10.0.0.5:8765"}},
    "core.error.ui_dir_absolute": {"ui": {"dir": "relative/dir"}},
    "core.error.unknown_key": {"nope": 1},
    "core.error.layout_outside": {
        "layout": {
            "bar": [],
            "screens": [
                {**LAYOUT_SCREEN, "widgets": [{"type": "x", "at": [5, 0], "size": [2, 1]}]}
            ],
        }
    },
    "core.error.layout_overlap": {
        "layout": {
            "bar": [],
            "screens": [
                {
                    **LAYOUT_SCREEN,
                    "widgets": [
                        {"type": "x", "at": [0, 0], "size": [1, 1]},
                        {"type": "x", "at": [0, 0], "size": [1, 1]},
                    ],
                }
            ],
        }
    },
    "core.error.layout_screens": {"layout": {"bar": [], "screens": []}},
    "core.error.layout_bar": {"layout": {"bar": ["nope"], "screens": [LAYOUT_SCREEN]}},
    "core.error.layout_icon": {
        "layout": {"bar": [], "screens": [{**LAYOUT_SCREEN, "icon": "nope"}]}
    },
    "core.error.layout_color": {
        "layout": {"bar": [], "screens": [{**LAYOUT_SCREEN, "color": "nope"}]}
    },
    "core.error.layout_size": {
        "layout": {
            "bar": [],
            "screens": [
                {**LAYOUT_SCREEN, "widgets": [{"type": "cpu", "at": [0, 0], "size": [1, 1]}]}
            ],
        }
    },
    "core.error.config_version": {"version": 3},
    "core.error.config_version_type": {"version": "2"},
    "atlassian.error.https_base_url": _jira(site="http://example.com"),
    "atlassian.error.statuses": _jira(statuses=[]),
    "atlassian.error.workspace_slug": _bitbucket(workspace="a b"),
    "atlassian.error.repos_empty": _bitbucket(repos=[]),
    "atlassian.error.repo_slug": _bitbucket(repos=["-bad"]),
    "atlassian.error.repo_duplicate": _bitbucket(repos=["r", "r"]),
    "atlassian.error.regex_invalid": {"atlassian": {"branch": {"ticket_regex": "("}}},
    "atlassian.error.ticket_regex_group": {"atlassian": {"branch": {"ticket_regex": "abc"}}},
    "browser.error.chrome_command": {"browser": {"chrome_command": []}},
    "browser.error.regex_invalid": {"browser": {"unread_regex": "("}},
    "browser.error.unread_regex_group": {"browser": {"unread_regex": "abc"}},
    "browser.error.watch_pattern": {"browser": {"watch": {"messenger": ["http://example.com/"]}}},
    "claude.error.ccusage_command": {"claude": {"ccusage_command": []}},
    "codex.error.codex_command": {"codex": {"codex_command": []}},
    "discord.error.command": {"discord": {"command": []}},
    "google.error.invalid_email": {"google": {"accounts": {"work": {"email": "bad"}}}},
    "google.error.remind_minutes_duplicate": {
        "google": {"accounts": {"work": ACCOUNT}, "calendar": {"remind_minutes": [5, 5]}}
    },
    "google.error.url_template": {
        "google": {"accounts": {"work": ACCOUNT}, "chat": {"url_space": "http://example.com/{id}"}}
    },
    "google.error.lists": {
        "google": {"accounts": {"private": ACCOUNT}, "tasks": {"lists": []}},
    },
    "google.error.account_missing": {
        "google": {"accounts": {"private": ACCOUNT}, "calendar": {}},
    },
    "mail.error.webmail_url": {
        "mail": {"accounts": [{**MAIL, "webmail": {"url": "http://example.com"}}]}
    },
    "mail.error.invalid_email": {"mail": {"accounts": [{**MAIL, "email": "bad"}]}},
    "mail.error.label_blank": {"mail": {"accounts": [{**MAIL, "label": " "}]}},
    "mail.error.email_duplicate": {
        "mail": {"accounts": [MAIL, {**MAIL, "email": "A@example.com"}]}
    },
    "media.error.player_name": {"media": {"player": "bad name"}},
    "example.error.web_url": {"example": {"url": "ftp://example.com"}},
    "macros.error.repos_paths": {"macros": {"standup": {**STANDUP, "repos": ["relative"]}}},
    "macros.error.invalid_email": {"macros": {"standup": {**STANDUP, "author_email": "bad"}}},
    "macros.error.status_blank": {"macros": {"standup": {**STANDUP, "from_status": " "}}},
    "macros.error.exclude_branches": {
        "macros": {"standup": {**STANDUP, "exclude_branches": ["refs/x"]}}
    },
    "macros.error.workdays": {"macros": {"standup": {**STANDUP, "workdays": []}}},
    "macros.error.argv": _step("launch", argv=[]),
    "macros.error.skip_if_running": _step("launch", argv=["x"], skip_if_running="a" * 16),
    "macros.error.env_name": _step("launch", argv=["x"], env={"1x": "v"}),
    "macros.error.tab_group_title": _tab_group(title=""),
    "macros.error.tab_group_color": _tab_group(color="nope"),
    "macros.error.tab_group_urls": _tab_group(urls=[]),
    "macros.error.tab_url": _step("browser.tabs", tabs=["ftp://example.com"]),
    "macros.error.tab_title": _step("browser.tabs", tabs=[{"url": HTTPS, "title": ""}]),
    "macros.error.tabs_count": _step("browser.tabs", tabs=[]),
    "macros.error.cwd": _step("terminal", tabs=[{"cwd": "relative"}]),
    "macros.error.tab_command": _step("terminal", tabs=[{"cwd": "/tmp", "command": " "}]),
    "macros.error.action_name": _step("action", name="Bad"),
    "macros.error.wait_timeout": _step("wait", seconds=5, timeout_s=3),
    "macros.error.macro_id": {"macros": {"items": [{"id": "Bad Id", "label": "A", "steps": []}]}},
    "macros.error.macro_id_reserved": {
        "macros": {"items": [{"id": "standup", "label": "A", "steps": []}]}
    },
    "macros.error.macro_label": _macro({"wait": {"seconds": 1}}, label=""),
    "macros.error.macro_icon": _macro({"wait": {"seconds": 1}}, icon="nope"),
    "macros.error.macro_color": _macro({"wait": {"seconds": 1}}, color="nope"),
    "macros.error.favorite_duplicate": {"macros": {"board": {"favorites": ["standup", "standup"]}}},
    "macros.error.macro_duplicate": {
        "macros": {
            "items": [
                {"id": "a", "label": "A", "steps": [{"wait": {"seconds": 1}}]},
                {"id": "a", "label": "B", "steps": [{"wait": {"seconds": 1}}]},
            ]
        }
    },
    "macros.error.favorite_unknown": {"macros": {"board": {"favorites": ["missing"]}}},
    "macros.error.invalid_step": _macro({"nope": {}}),
}
# Codes of the secrets file: raw secrets and the way to get the error.
SECRETS_CASES: dict[str, dict[str, Any]] = {
    "atlassian.error.no_whitespace": {"atlassian": {"jira": {"email": "a b", "api_token": "t"}}},
    "core.error.secrets_version": {"version": 3},
}
# Not a validator's: the config needs a secret the file lacks.
OTHER_CODES = {"core.error.secret_required"}
# Not a validator's either: the settings panel cannot read a file (`zerknij.settings.files`) or
# will not write a symlinked one (`zerknij.settings.save`).
FILE_CODES = {CONFIG_UNREADABLE, SECRETS_UNREADABLE, SYMLINK}


def _consts(tree: ast.Module) -> dict[str, str]:
    return {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    }


def source_codes() -> set[str]:
    """Codes the validators raise: the first argument of `custom_error` and the discriminator's."""
    codes: set[str] = set()
    for path in VALIDATOR_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        consts = _consts(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "custom_error":
                first = node.args[0]
                if isinstance(first, ast.Constant):
                    codes.add(first.value)
                elif isinstance(first, ast.Name):
                    codes.add(consts[first.id])
            if isinstance(node, ast.keyword) and node.arg == "custom_error_type":
                assert isinstance(node.value, ast.Name)
                codes.add(consts[node.value.id])
    return codes


def _message(error: FieldError) -> Message:
    return Message(error.code, error.params)


def _config_errors(raw: Mapping[str, Any]) -> list[FieldError]:
    config, errors = validate_config_raw({"version": 2, **raw}, sections=SECTIONS)
    assert (config is None) == bool(errors)
    return errors


def _errors_of(code: str) -> list[FieldError]:
    if code == "core.error.secret_required":
        config, errors = validate_config_raw(
            {"version": 2, "atlassian": _jira()["atlassian"]}, sections=SECTIONS
        )
        assert config is not None and not errors
        return missing_secrets(config, Secrets())
    if code in SECRETS_CASES:
        secrets, errors = validate_secrets_raw(SECRETS_CASES[code])
        assert secrets is None
        return errors
    raw = CONFIG_CASES[code]
    if code == "core.error.config_version" or code == "core.error.config_version_type":
        config, errors = validate_config_raw(raw, sections=SECTIONS)
        assert config is None
        return errors
    return _config_errors(raw)


def test_the_table_has_every_custom_code() -> None:
    assert set(CONFIG_CASES) | set(SECRETS_CASES) | OTHER_CODES == (
        source_codes()
        | {
            "core.error.secret_required",
            "core.error.unknown_key",
            "core.error.config_version",
            "core.error.config_version_type",
            "core.error.secrets_version",
        }
    )


@pytest.mark.parametrize("code", [*CONFIG_CASES, *SECRETS_CASES, *OTHER_CODES])
def test_custom_codes(code: str) -> None:
    errors = [error for error in _errors_of(code) if error.code == code]
    assert errors, code
    for error in errors:
        assert PL.render(_message(error)) == error.message
        assert EN.render(_message(error))  # the same parameters fill the English text
        assert all(isinstance(v, str | int | list) for v in error.params.values())
        json.dumps(error.to_json())


def test_a_custom_error_is_a_value_error_with_its_text() -> None:
    error = custom_error("x.error.y", "got {a} and {b}", a="1", b=2)
    assert isinstance(error, ValueError)
    assert str(error) == "got 1 and 2"
    assert error.type == "x.error.y"


def test_a_custom_error_reaches_field_errors_without_the_input() -> None:
    config, errors = validate_config_raw(
        {"version": 2, "api": {"listen": "SENTINEL"}}, sections=SECTIONS
    )
    assert config is None
    (error,) = errors
    assert error.path == ("api",)
    assert error.code == "core.error.listen_format"
    assert error.to_json() == {
        "path": ["api"],
        "code": "core.error.listen_format",
        "params": {"listen": "'SENTINEL'"},
    }


@pytest.mark.parametrize(
    "bound", [30.0, 0.5, 1e-7, 1e22, 2.0**60, 123456789.125, -0.0, 1.5e300, -1e-9], ids=repr
)
def test_a_float_param_is_written_as_pydantic_writes_it(bound: float) -> None:
    class Model(BaseModel):
        x: float = Field(ge=bound)

    with pytest.raises(ValidationError) as info:
        Model(x=-1e308)
    (error,) = field_errors(info.value)
    assert error.code == "greater_than_equal"
    (text,) = error.params.values()
    assert isinstance(text, str)
    assert error.message == f"Input should be greater than or equal to {text}"
    assert (
        PL.render(Message(f"error.{error.code}", error.params))
        == f"Wartość musi być nie mniejsza niż {text}"
    )


def test_params_are_strings_safe_ints_and_lists_only() -> None:
    from zerknij.core.model import _param

    assert _param(True) == "True"
    assert _param(2**60) == str(2**60)
    assert _param(-(2**53 - 1)) == -(2**53 - 1)
    assert _param(7) == 7
    assert _param(("a", "b")) == ["a", "b"]
    assert _param(object) == str(object)


def test_field_errors_leave_out_exceptions_and_inputs() -> None:
    class Model(BaseModel):
        x: int

    try:
        Model.model_validate({"x": "SENTINEL"})
    except ValidationError as exc:
        (error,) = field_errors(exc, ("p",))
    assert error.path == ("p", "x")
    assert error.code == "int_parsing"
    assert "SENTINEL" not in repr(error)


def test_every_custom_code_has_both_texts() -> None:
    codes = (
        source_codes()
        | set(CONFIG_CASES)
        | set(SECRETS_CASES)
        | OTHER_CODES
        | FILE_CODES
        | {"core.error.unknown_key"}
    )
    for texts in (PL, EN):
        assert all(texts.has(code) for code in codes), sorted(c for c in codes if not texts.has(c))
    # No text of a code that no validator raises.
    keys = {key for key in core_catalog("pl") if key.startswith("core.error.")}
    keys |= {key for module in MODULES for key in module_catalog(module, "pl") if ".error." in key}
    assert keys == codes


def test_no_value_error_in_validators() -> None:
    assert len(VALIDATOR_FILES) > 12
    for path in VALIDATOR_FILES:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Raise) and node.exc is not None:
                target = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
                assert getattr(target, "id", "") != "ValueError", f"{path}:{node.lineno}"
            if isinstance(node, ast.Name | ast.alias):
                name = node.id if isinstance(node, ast.Name) else node.name
                assert name != "value_error", f"{path}:{node.lineno}"
    assert "value_error" not in (SRC / "core" / "model.py").read_text(encoding="utf-8")


# --- pydantic's own codes ---------------------------------------------------------------------


def _models_in(annotation: Any) -> Iterator[type[BaseModel]]:
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        yield annotation
    for arg in get_args(annotation):
        yield from _models_in(arg)


def _model_tree(root: type[BaseModel]) -> list[type[BaseModel]]:
    found: dict[type[BaseModel], None] = {}

    def walk(model: type[BaseModel]) -> None:
        if model in found:
            return
        found[model] = None
        for info in model.model_fields.values():
            for nested in _models_in(info.annotation):
                walk(nested)

    walk(root)
    return list(found)


# What a YAML value can be, wrong for most fields: a type, a bound or a length, a literal.
JUNK: list[Any] = [
    None,
    True,
    "x",
    "",
    "__bad__",
    "a" * 100_000,
    0,
    -(10**9),
    10**9,
    1.5,
    float("inf"),
    float("nan"),
    b"x",
    [],
    [None],
    ["x"],
    ["__bad__"],
    [""],
    [[]],
    [{}],
    [10**9],
    [-(10**9)],
    [{}] * 1000,
    {},
    {"x": None},
    {"__bad__": {}},
    {"__bad__": "x"},
    {"__bad__": 1, "x": [None]},
]


def _invalid_inputs(model: type[BaseModel], fields: Sequence[str]) -> Iterator[Any]:
    yield from JUNK  # the whole model
    yield {}  # a required field missing
    yield {"__unknown__": 1}  # an unknown key
    for name in fields:
        for junk in JUNK:
            yield {name: junk}


def _config_models() -> list[tuple[type[BaseModel], list[str]]]:
    core = [name for name in Config.model_fields if name not in ("sections", "switched_off")]
    roots: list[type[BaseModel]] = [Config]
    for spec in SECTIONS:
        roots.append(spec.model)
        if spec.secrets_model is not None:
            roots.append(spec.secrets_model)
    models = [model for root in roots for model in _model_tree(root)]
    unique = [model for model in dict.fromkeys(models) if model not in (Config, BaseModel)]
    return [(Config, core), *((model, list(model.model_fields)) for model in unique)]


def _reached() -> dict[str, list[FieldError]]:
    """Every pydantic error the junk gives, by type."""
    reached: dict[str, list[FieldError]] = {}
    for model, fields in _config_models():
        for data in _invalid_inputs(model, fields):
            try:
                model.model_validate(data)
            except ValidationError as exc:
                for error in field_errors(exc):
                    reached.setdefault(error.code, []).append(error)
    return reached


def test_reachable_pydantic_codes_have_texts() -> None:
    reached = _reached()
    # A good spread of the families the plan names; the others come with the models.
    for code in (
        "missing",
        "extra_forbidden",
        "string_type",
        "int_type",
        "float_type",
        "bool_type",
        "bool_parsing",
        "list_type",
        "dict_type",
        "greater_than_equal",
        "less_than_equal",
        "greater_than",
        "too_short",
        "too_long",
        "literal_error",
        "model_type",
    ):
        assert code in reached, code
    custom = {code for code in reached if ".error." in code}
    assert custom <= source_codes(), custom
    assert "value_error" not in reached
    builtin = sorted(code for code in reached if code not in custom)
    for texts in (PL, EN):
        missing = [code for code in builtin if not texts.has(f"error.{code}")]
        assert not missing, (texts.language, missing)
    # The context fills the text: a placeholder the context lacks is an error.
    for code in builtin:
        for error in reached[code][:50]:
            message = Message(f"error.{code}", error.params)
            for texts in (PL, EN):
                assert texts.render(message) != message.code, (code, error.params)
            # A number in the context is written as pydantic writes it in `msg`.
            for name, value in error.params.items():
                if isinstance(value, int) or name in ("ge", "gt", "le", "lt"):
                    assert str(value) in error.message, (code, name, error.message)
                    assert str(value) in PL.render(message)
    # The switch of a section (`enabled`) is a strict bool.
    (switch,) = [
        error
        for error in _config_errors({"media": {"enabled": "yes"}})
        if error.path == ("media", "enabled")
    ]
    assert switch.code == "bool_type"


# --- secrets ------------------------------------------------------------------------------------

SENTINEL = "SENTINEL-s3cret"
SECRET_JUNK: list[Any] = [
    SENTINEL,
    f"a {SENTINEL} b",
    [SENTINEL],
    {SENTINEL: SENTINEL},
    {"email": SENTINEL, SENTINEL: SENTINEL},
    [{SENTINEL: SENTINEL}],
    {SENTINEL: {SENTINEL: 1}},
    {"email": f"a {SENTINEL}", "api_token": f"to ken {SENTINEL}"},
    {"email": 1, "api_token": [SENTINEL]},
]


def _walk(section: str, model: type[BaseModel], where: tuple[str, ...]) -> Iterator[dict[str, Any]]:
    for name, info in model.model_fields.items():
        for junk in SECRET_JUNK:
            raw: Any = {name: junk}
            for key in reversed(where):
                raw = {key: raw}
            yield {section: raw}
        for nested in _models_in(info.annotation):
            yield from _walk(section, nested, (*where, name))


def _secret_cases() -> Iterator[dict[str, Any]]:
    """Raw secrets files with the sentinel in every kind of place of every secrets model."""
    for spec in SECTIONS:
        if spec.secrets_model is None:
            continue
        yield {SENTINEL: SENTINEL}
        yield {spec.id: {SENTINEL: SENTINEL}}
        for junk in SECRET_JUNK:
            yield {spec.id: junk}
        yield from _walk(spec.id, spec.secrets_model, ())


def test_secrets_errors_never_carry_values() -> None:
    seen: set[str] = set()
    cases = list(_secret_cases())
    assert len(cases) > 30
    for raw in cases:
        secrets, errors = validate_secrets_raw(raw, specs=[s for s in SECTIONS if s.secrets_model])
        for error in errors:
            seen.add(error.code)
            text = json.dumps([error.to_json(), error.message, list(error.path)])
            assert SENTINEL not in text, (raw, error)
            assert not any(isinstance(v, str) and SENTINEL in v for v in error.params.values())
        if secrets is None:
            with pytest.raises(SecretsError) as info:
                secrets_from_raw(raw, source="s", specs=[s for s in SECTIONS if s.secrets_model])
            assert SENTINEL not in str(info.value)
    assert {"extra_forbidden", "atlassian.error.no_whitespace"} <= seen


def test_a_secrets_path_shows_only_known_keys() -> None:
    raw = {SENTINEL: 1, "atlassian": {"jira": {"email": "a", "api_token": "t", SENTINEL: 1}}}
    _, errors = validate_secrets_raw(raw)
    assert [e.path for e in errors] == [
        ("(nieznany klucz)",),
        ("atlassian", "jira", "(nieznany klucz)"),
    ]


# --- the same errors as the CLI prints ------------------------------------------------------


MANY: dict[str, Any] = {
    "version": 2,
    "api": {"listen": "nohost", "max_items": 0},
    "logging": {"level": "LOUD"},
    "ui": {"dir": "rel", "language": "de"},
    "nope": {},
    "media": {"enabled": "yes", "player": "x"},
    "claude": {"ccusage_command": [], "usage_interval_s": 1},
    "browser": {"watch": {"messenger": ["bad", "https://a.b/"]}, "meet": {"camera": "maybe"}},
    "macros": {"board": {"favorites": ["zzz", "standup", "yyy"]}},
    "discord": {"extra": 1},
    "google": {},
}


@pytest.mark.parametrize(
    "raw",
    [MANY, *CONFIG_CASES.values(), {"version": 1, "nope": 1}, {"version": True}, {}],
    ids=["many", *CONFIG_CASES, "v1", "bool-version", "empty"],
)
def test_validate_config_raw_matches_config_from_raw(raw: Mapping[str, Any]) -> None:
    config, errors = validate_config_raw(raw, sections=SECTIONS)
    try:
        built = config_from_raw(raw, source="cfg", sections=SECTIONS)
    except ConfigError as exc:
        assert config is None and errors
        message = str(exc)
        if errors[0].code.startswith("core.error.config_version"):
            assert message == f"cfg: {errors[0].message}"
        else:
            assert message == "\n".join(["cfg: błędy konfiguracji:", *error_lines(errors)])
    else:
        assert config is not None and not errors
        assert built == config


def test_the_cli_text_of_a_config_with_many_errors() -> None:
    with pytest.raises(ConfigError) as info:
        config_from_raw(MANY, source="cfg", sections=SECTIONS)
    text = str(info.value)
    assert text.startswith("cfg: błędy konfiguracji:\n  - api.max_items: Input should be")
    assert "  - nope: nieznany klucz" in text
    assert "  - media.enabled: Input should be a valid boolean" in text
    assert "  - macros.board.favorites: nieznane makro zzz; nieznane makro yyy\n" in text
    assert "  - discord.extra: Extra inputs are not permitted" in text
    assert "  - ui.dir: ui.dir musi być ścieżką bezwzględną (albo zaczynać się od ~)" in text
    assert text.index("api.max_items") < text.index("nope") < text.index("claude.usage_interval_s")


def test_several_unknown_favorites_are_one_error_and_one_line() -> None:
    raw = {"macros": {"board": {"favorites": ["zzz", "standup", "yyy"]}}}
    (error,) = _config_errors(raw)
    assert error.path == ("macros", "board", "favorites")
    assert error.params == {"macro_ids": ["zzz", "yyy"]}
    assert error.to_json()["params"] == {"macro_ids": ["zzz", "yyy"]}
    assert error.message == "nieznane makro zzz; nieznane makro yyy"
    assert PL.render(_message(error)) == "nieznane makro zzz; nieznane makro yyy"
    assert EN.render(_message(error)) == "unknown macro zzz; unknown macro yyy"
    with pytest.raises(ConfigError) as info:
        config_from_raw({"version": 2, **raw}, source="cfg", sections=SECTIONS)
    assert str(info.value) == (
        "cfg: błędy konfiguracji:\n  - macros.board.favorites: "
        "nieznane makro zzz; nieznane makro yyy"
    )


def test_a_brace_in_a_favorite_is_not_filled_in() -> None:
    raw = {"macros": {"board": {"favorites": ["{macro_ids}", "q"]}}}
    (error,) = _config_errors(raw)
    assert error.message == "nieznane makro {macro_ids}; nieznane makro q"
    assert PL.render(_message(error)) == error.message


def test_the_secrets_texts_are_kept() -> None:
    with pytest.raises(SecretsError, match=r"^s: nieobsługiwana wersja pliku sekretów"):
        secrets_from_raw({"version": 3}, source="s")
    with pytest.raises(SecretsError) as info:
        secrets_from_raw(
            {"atlassian": {"jira": {"email": "a b", "api_token": "t"}}, "x": 1}, source="s"
        )
    assert str(info.value).splitlines() == [
        "s: błędy w pliku sekretów:",
        "  - atlassian.jira.email: musi być niepustym napisem bez białych znaków",
        "  - (nieznany klucz): Extra inputs are not permitted",
    ]


def test_missing_secrets_name_the_section_and_field() -> None:
    config, _ = validate_config_raw(
        {"version": 2, "atlassian": {**_jira()["atlassian"], **_bitbucket()["atlassian"]}},
        sections=SECTIONS,
    )
    assert config is not None
    errors = missing_secrets(config, Secrets())
    assert [e.path for e in errors] == [("atlassian", "jira"), ("atlassian", "bitbucket")]
    assert errors[0].to_json() == {
        "path": ["atlassian", "jira"],
        "code": "core.error.secret_required",
        "params": {"section": "atlassian", "field": "jira"},
    }
    texts: Texts = PL
    assert texts.render(_message(errors[0])) == errors[0].message
