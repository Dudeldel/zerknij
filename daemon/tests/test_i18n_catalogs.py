"""The shipped text catalogs: same keys in every language, canonical files, key prefixes."""

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.sample_modules import wizard_module
from zerknij.core.i18n import CORE_KEY_PREFIXES, LANGUAGES, Language, TextsError
from zerknij.core.modules import Module
from zerknij.core.setup import ActionStep, SetupSpec, required_text_keys
from zerknij.i18n import _read, core_catalog, load_texts, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.settings.api import core_model
from zerknij.settings.core_setup import CORE_SETUPS, core_setups
from zerknij.settings.schema_export import TAG_KEY, resolve_ref, section_schema
from zerknij.settings.shapes import Shape, shape_of

MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE)
IDS = [module.id for module in MODULES]


def _core_path(language: Language) -> Any:
    return files("zerknij.i18n") / f"{language}.json"


def _module_path(module: Module[Any, Any], language: Language) -> Any:
    return files(module.package) / "i18n" / f"{language}.json"


def _canonical(text: str) -> str:
    return json.dumps(json.loads(text), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def test_languages_have_the_same_keys() -> None:
    assert core_catalog("pl").keys() == core_catalog("en").keys()
    for module in MODULES:
        assert module_catalog(module, "pl").keys() == module_catalog(module, "en").keys(), module.id


def test_catalog_files_are_canonical() -> None:
    paths = [_core_path(language) for language in LANGUAGES]
    paths += [_module_path(module, language) for module in MODULES for language in LANGUAGES]
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert text == _canonical(text), str(path)


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_module_keys_carry_the_module_prefix(module: Module[Any, Any]) -> None:
    for language in LANGUAGES:
        keys = module_catalog(module, language)
        assert f"{module.id}.name" in keys
        assert all(key.startswith(f"{module.id}.") for key in keys)


def test_core_keys_use_core_prefixes() -> None:
    for language in LANGUAGES:
        assert all(key.startswith(CORE_KEY_PREFIXES) for key in core_catalog(language))


@pytest.mark.parametrize("module", MODULES, ids=IDS)
def test_module_name_matches_manifest(module: Module[Any, Any]) -> None:
    assert module_catalog(module, "pl")[f"{module.id}.name"] == module.name
    assert module_catalog(module, "en")[f"{module.id}.name"]


def test_template_has_catalogs() -> None:
    assert TEMPLATE_MODULE.package == "zerknij.modules._template"
    for language in LANGUAGES:
        assert _module_path(TEMPLATE_MODULE, language).is_file()


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_builtin_catalog_loads_together(language: Language) -> None:
    texts = load_texts(language)
    for module in BUILTIN_MODULES:
        assert texts.has(f"{module.id}.name")
    assert load_texts(language) is texts  # cached


def test_load_texts_for_a_module_without_catalogs_fails() -> None:
    import dataclasses

    broken = dataclasses.replace(BUILTIN_MODULES[0], package="zerknij.core")
    with pytest.raises(TextsError, match=r"zerknij\.core"):
        load_texts("pl", (broken,))


def test_duplicate_module_ids_are_rejected() -> None:
    with pytest.raises(TextsError, match="duplicate module ids"):
        load_texts("pl", (BUILTIN_MODULES[0], BUILTIN_MODULES[0]))


def test_duplicate_keys_in_a_catalog_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "pl.json"
    path.write_text('{"a.x": "1", "a.x": "2"}\n', encoding="utf-8")
    with pytest.raises(TextsError, match=r"duplicate key 'a\.x'"):
        _read(path, "test")


def test_a_catalog_must_be_a_flat_object_of_texts(tmp_path: Path) -> None:
    for content in ('["a"]', '{"a.x": 1}', "{", ""):
        path = tmp_path / "pl.json"
        path.write_text(content, encoding="utf-8")
        with pytest.raises(TextsError):
            _read(path, "test")


def _field_keys(node: dict[str, Any], root: dict[str, Any], path: tuple[str, ...]) -> list[str]:
    """The text-key paths of every field below `node`, as the panel's form description names them.

    List items and fixed-key map entries add nothing, a union variant adds its tag (and is a key
    itself); a field of no supported shape still has its own key.
    """
    node = resolve_ref(node, root)
    shape = shape_of(node, root)
    found: list[str] = []
    if shape is Shape.OBJECT:
        for name, field in node["properties"].items():
            found.append(".".join((*path, name)))
            found += _field_keys(field, root, (*path, name))
    elif shape is Shape.OBJECT_LIST:
        found += _field_keys(node["items"], root, path)
    elif shape is Shape.FIXED_KEY_MAP:
        found += _field_keys(node["additionalProperties"], root, path)
    elif shape in (Shape.OPTIONAL, Shape.CONSTANT_OR):
        for option in node["anyOf"]:
            if shape_of(option, root) not in (None, Shape.ENUM):
                found += _field_keys(option, root, path)
    elif shape is Shape.TAGGED_UNION_LIST:
        for variant in resolve_ref(node["items"], root)["oneOf"]:
            tagged = (*path, variant[TAG_KEY])
            found.append(".".join(tagged))
            found += _field_keys(variant, root, tagged)
    return found


def _section_field_keys() -> list[tuple[str, str]]:
    """`(prefix, path)` of every field of every section and secrets model, and the core keys."""
    keys: list[tuple[str, str]] = []
    for module in MODULES:
        for model in (module.section.model, module.section.secrets_model):
            if model is not None:
                schema = section_schema(model)
                keys += [(module.id, path) for path in _field_keys(schema, schema, ())]
    schema = section_schema(core_model())
    keys += [("core", path) for path in _field_keys(schema, schema, ())]
    return keys


def test_field_keys_cover_the_known_fields() -> None:
    keys = set(_section_field_keys())
    for expected in (
        ("google", "accounts.email"),
        ("mail", "accounts.webmail.url"),
        ("macros", "items.steps.launch.argv"),
        ("macros", "items.steps.browser.tab_group"),
        ("macros", "items.steps.action.params"),
        ("atlassian", "jira.api_token"),
        ("example", "api_token"),
        ("core", "ui.language"),
        ("core", "api.listen"),
    ):
        assert expected in keys


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_field_has_label_and_help(language: Language) -> None:
    catalogs = {module.id: module_catalog(module, language) for module in MODULES}
    catalogs["core"] = core_catalog(language)
    missing = [
        f"{prefix}.field.{path}.{suffix}"
        for prefix, path in _section_field_keys()
        for suffix in ("label", "help")
        if not catalogs[prefix].get(f"{prefix}.field.{path}.{suffix}", "").strip()
    ]
    assert missing == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_field_texts_name_known_fields(language: Language) -> None:
    """No label or help is left over for a field that does not exist (a rename, a typo)."""
    known = {f"{prefix}.field.{path}" for prefix, path in _section_field_keys()}
    catalogs = [core_catalog(language), *(module_catalog(m, language) for m in MODULES)]
    for catalog in catalogs:
        for key in catalog:
            if ".field." in key:
                field, value_mark, _ = key.rpartition(".value.")
                base = field if value_mark else key.rsplit(".", 1)[0]
                assert base in known, key


def _wizards() -> list[tuple[str, SetupSpec, dict[Language, dict[str, str]]]]:
    """Every wizard with the catalogs its texts are in: the modules', the core's and the sample's
    (so the check runs on a wizard of every step kind)."""
    found: list[tuple[str, SetupSpec, dict[Language, dict[str, str]]]] = []
    for module in (*MODULES, wizard_module()):
        if module.setup is not None:
            catalogs = {language: module_catalog(module, language) for language in LANGUAGES}
            found.append((module.id, module.setup, catalogs))
    # The core's: today's, and the board wizard with the installer's firmware steps.
    for key, spec in (*CORE_SETUPS.items(), *core_setups(firmware=True).items()):
        found.append((key, spec, {language: core_catalog(language) for language in LANGUAGES}))
    return found


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_wizard_step_has_texts(language: Language) -> None:
    wizards = _wizards()
    assert "sample" in [owner for owner, _, _ in wizards]
    missing = [
        key
        for owner, spec, catalogs in wizards
        for key in required_text_keys(owner, spec)
        if not catalogs[language].get(key, "").strip()
    ]
    assert missing == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_every_action_button_has_its_text(language: Language) -> None:
    """A shared button text (`ActionStep.button`) may be the core's or the owner's."""
    core = core_catalog(language)
    missing = [
        f"{owner}.{step.key}: {step.button}"
        for owner, spec, catalogs in _wizards()
        for step in spec.steps
        if isinstance(step, ActionStep) and step.button is not None
        if not {**core, **catalogs[language]}.get(step.button, "").strip()
    ]
    assert missing == []
