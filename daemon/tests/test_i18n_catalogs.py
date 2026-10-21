"""The shipped text catalogs: same keys in every language, canonical files, key prefixes."""

import json
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from zerknij.core.i18n import CORE_KEY_PREFIXES, LANGUAGES, Language, TextsError
from zerknij.core.modules import Module
from zerknij.i18n import _read, core_catalog, load_texts, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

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
