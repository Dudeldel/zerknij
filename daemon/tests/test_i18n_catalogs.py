"""The shipped text catalogs: same keys in every language, canonical files, key prefixes."""

import json
import re
from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest

from tests.helpers.sample_modules import wizard_module
from zerknij.catalog import full_catalog
from zerknij.core.i18n import CORE_KEY_PREFIXES, LANGUAGES, Language, TextsError
from zerknij.core.modules import Module
from zerknij.core.setup import ActionStep, SetupSpec, required_text_keys
from zerknij.core.topics import TopicStatus
from zerknij.i18n import _read, core_catalog, load_texts, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE
from zerknij.settings.api import core_model
from zerknij.settings.core_setup import CORE_SETUPS, core_setups
from zerknij.settings.layout_editor import LayoutEditorPayload, editor_payload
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


# type -> its Polish name (layout editor plan, "Widget icons and names")
WIDGET_NAMES: dict[str, str] = {
    "meeting_next": "Najbliższe spotkanie",
    "meetings_today": "Spotkania dziś",
    "tasks": "Zadania",
    "weather_now": "Pogoda teraz",
    "weather_hours": "Pogoda na godziny",
    "mail": "Poczta",
    "chats": "Czaty",
    "messenger": "Komunikator",
    "jira": "Jira",
    "bitbucket": "Bitbucket",
    "agent_usage": "Zużycie agenta",
    "agent_sessions": "Sesje agenta",
    "cpu": "Procesor",
    "memory": "Pamięć",
    "temperature": "Temperatura",
    "network": "Sieć",
    "disk": "Dysk",
    "processes": "Procesy",
    "player": "Odtwarzacz",
    "mic": "Mikrofon",
    "macros": "Makra",
    "list": "Lista",
    "value": "Wartość",
    "counter": "Licznik",
}
LAYOUT_TEXTS: dict[str, str] = {
    "panel.layout.option.app": "Aplikacja",
    "panel.layout.option.agent": "Agent",
    "panel.layout.option.topic": "Temat",
    "panel.layout.value.messenger": "Messenger",
    "panel.layout.value.whatsapp": "WhatsApp",
    "panel.layout.value.claude": "Claude",
    "panel.layout.value.codex": "Codex",
    "panel.layout.bar.mail": "Poczta",
    "panel.layout.bar.chats": "Czaty",
    "panel.layout.bar.messengers": "Komunikatory",
    "panel.layout.bar.jira": "Jira",
    "panel.layout.bar.bitbucket": "Bitbucket",
    "panel.layout.bar.counter": "Licznik: {topic}",
}


def _editor_payload() -> LayoutEditorPayload:
    """The editor's catalog with every topic on (so every option value and bar entry is in)."""
    return editor_payload(full_catalog(), BUILTIN_MODULES, lambda topic: TopicStatus.OK)


def test_every_widget_has_a_name() -> None:
    """A core widget's name is in the core catalogs, a module widget's in its module's."""
    widgets = _editor_payload().widgets
    assert {widget.type for widget in widgets} == set(WIDGET_NAMES)
    for widget in widgets:
        if widget.module is None:
            assert widget.text_key == f"panel.layout.widget.{widget.type}"
            catalogs = {language: core_catalog(language) for language in LANGUAGES}
        else:
            assert widget.text_key == f"{widget.module}.widget.{widget.type}"
            module = next(m for m in BUILTIN_MODULES if m.id == widget.module)
            catalogs = {language: module_catalog(module, language) for language in LANGUAGES}
        assert catalogs["pl"].get(widget.text_key) == WIDGET_NAMES[widget.type]
        assert catalogs["en"].get(widget.text_key, "").strip(), widget.text_key


def test_layout_option_and_bar_texts() -> None:
    payload = _editor_payload()
    keys = {option.text_key for widget in payload.widgets for option in widget.options}
    keys |= {
        value.text_key
        for widget in payload.widgets
        for option in widget.options
        for value in option.values
        if value.text_key is not None
    }
    keys |= {entry.text_key for entry in payload.bar}
    keys.add("panel.layout.bar.counter")  # no built-in module has a counter view
    assert keys == set(LAYOUT_TEXTS)
    polish, english = core_catalog("pl"), core_catalog("en")
    assert {key: polish.get(key) for key in keys} == LAYOUT_TEXTS
    for key in keys:
        assert english.get(key, "").strip(), key
    assert "{topic}" in english["panel.layout.bar.counter"]


# key -> its Polish text (layout editor plan, "Page texts")
PAGE_TEXTS: dict[str, str] = {
    "panel.layout": "Układ",
    "panel.layout.bar_label": "Pasek",
    "panel.layout.add_counter": "+ licznik",
    "panel.layout.add_screen": "+ ekran",
    "panel.layout.screen_new": "Ekran {n}",
    "panel.layout.screen_settings": "Ustawienia ekranu",
    "panel.layout.screen_name": "Nazwa",
    "panel.layout.screen_icon": "Ikona",
    "panel.layout.screen_color": "Kolor",
    "panel.layout.color_none": "bez koloru",
    "panel.layout.remove_screen": "Usuń ekran",
    "panel.layout.palette": "Przeciągnij na siatkę",
    "panel.layout.module_off": "moduł wyłączony",
    "panel.layout.no_topics": "brak tematów z tym widokiem",
    "panel.layout.unknown_widget": "nieznany widget",
    "panel.layout.misplaced": "Widget nachodzi na inny albo wychodzi poza siatkę",
    "panel.layout.size": "Rozmiar {size}, od {min} do {max}",
    "panel.layout.choose": "— wybierz —",
    "panel.layout.remove": "Usuń",
    "panel.layout.close": "Zamknij",
    "panel.layout.default_note": "Układ domyślny (złożony z włączonych modułów)",
    "panel.layout.restore_default": "Przywróć domyślny",
    "panel.layout.malformed": (
        "Klucz layout w config.yaml ma postać, której edytor nie obsługuje. "
        "Popraw go ręcznie albo przywróć układ domyślny."
    ),
    "panel.layout.refused.outside": "Widget wychodzi poza siatkę",
    "panel.layout.refused.overlap": "Tu stoi już inny widget",
    "panel.layout.refused.size": "Ten widget nie może mieć takiego rozmiaru",
    "panel.layout.refused.screens": "Ekranów może być od 1 do 8",
    "panel.layout.refused.bar": "Pasek ma najwyżej 6 liczników",
    "panel.saved_reloaded": "Zapisano, ekrany przeładowane",
}


def test_layout_page_texts() -> None:
    """The page's texts in both languages, with the same placeholders."""
    polish, english = core_catalog("pl"), core_catalog("en")
    assert {key: polish.get(key) for key in PAGE_TEXTS} == PAGE_TEXTS
    for key, text in PAGE_TEXTS.items():
        assert english.get(key, "").strip(), key
        assert set(re.findall(r"\{(\w+)\}", english[key])) == set(re.findall(r"\{(\w+)\}", text))
