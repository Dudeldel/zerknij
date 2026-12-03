"""`GET /api/v1/settings/schema`: sections, schemas, texts, actions and the macro look (plan S10)."""

import re
from typing import Any

import pytest

from tests.helpers.service import FakeServiceInstaller
from tests.settings.conftest import OpenApi
from tests.test_app import NO_BUS, WEATHER, private_bus_platform
from zerknij.config import UiConfig
from zerknij.i18n import load_texts
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.browser.config import BrowserConfig
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.macros.config import BUILTIN_MACRO_IDS, MACRO_ID_PATTERN, STEP_KINDS
from zerknij.modules.macros.look import FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS
from zerknij.settings.api import SCHEMA_PATH
from zerknij.settings.core_setup import BOARD_SETUP
from zerknij.settings.schema_export import resolve_ref

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


def section(body: dict[str, Any], section_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(s for s in body["sections"] if s["id"] == section_id)
    return found


async def test_sections_in_registry_order_with_state(open_api: OpenApi) -> None:
    api = await open_api(weather=WEATHER, discord={"enabled": False})
    body = await api.json(SCHEMA_PATH)
    assert [s["id"] for s in body["sections"]] == [m.id for m in BUILTIN_MODULES]
    weather, discord, atlassian = (section(body, i) for i in ("weather", "discord", "atlassian"))
    browser, mic, macros = (section(body, i) for i in ("browser", "mic", "macros"))
    assert (weather["state"], weather["runs"], weather["reason"]) == ("on", True, None)
    assert (discord["state"], discord["runs"]) == ("off", False)
    assert discord["reason"] == {"code": "disabled.switched_off", "params": {}}
    assert (atlassian["state"], atlassian["runs"]) == ("absent", False)
    assert atlassian["reason"] == {
        "code": "disabled.no_section",
        "params": {"section": "atlassian"},
    }
    assert (browser["state"], browser["runs"], browser["default_enabled"]) == ("absent", True, True)
    assert weather["default_enabled"] is False
    # Required fields: turning the section on needs input first.
    assert (weather["required"], atlassian["required"], mic["required"]) == (True, False, False)
    assert section(body, "google")["required"] is True  # `accounts` needs an entry
    assert [s["editor"] for s in body["sections"]].count("macros") == 1
    assert (macros["editor"], weather["editor"]) == ("macros", "form")
    assert weather["name"] == load_texts("pl").text("weather.name")
    # A module's wizard as its manifest declares it; null without one.
    wizards = {m.id: m.setup.to_json() if m.setup else None for m in BUILTIN_MODULES}
    assert {s["id"]: s["setup"] for s in body["sections"]} == wizards
    assert section(body, "claude")["setup"] is not None
    assert body["core"]["setup"] == {"display_usb": BOARD_SETUP.to_json()}
    assert weather["setup"] == {
        "steps": [
            {
                "kind": "choose",
                "key": "place",
                "field": None,
                "multiple": False,
                "search": True,
                "min_query": 2,
                "apply": True,
            },
            {"kind": "save", "key": "save"},
        ]
    }
    assert weather["schema"]["required"] == ["latitude", "longitude"]


async def test_defaults_from_factories_are_exported(open_api: OpenApi) -> None:
    body = await (await open_api()).json(SCHEMA_PATH)
    claude = section(body, "claude")["schema"]["properties"]
    defaults = ClaudeConfig()
    assert claude["ccusage_command"]["default"] == defaults.ccusage_command
    assert claude["credentials_file"]["default"] == str(defaults.credentials_file)
    browser = section(body, "browser")["schema"]["properties"]
    assert browser["chrome_command"]["default"] is None  # the platform's browser
    assert browser["watch"]["default"] == BrowserConfig().watch.model_dump(mode="json")
    assert browser["meet"]["default"] == {"microphone": False, "camera": False}

    # Every field with a default has it in the schema.
    def walk(node: Any, root: dict[str, Any]) -> list[str]:
        missing = []
        if isinstance(node, dict):
            if "properties" in node:
                required = set(node.get("required", []))
                missing += [
                    n
                    for n, f in node["properties"].items()
                    if n not in required and "default" not in f
                ]
            for value in node.values():
                missing += walk(value, root)
        elif isinstance(node, list):
            for item in node:
                missing += walk(item, root)
        return missing

    for item in body["sections"]:
        for schema in (item["schema"], item["secrets_schema"]):
            if schema is not None:
                assert walk(schema, schema) == [], item["id"]
    assert walk(body["core"]["schema"], body["core"]["schema"]) == []


async def test_tagged_union_is_annotated(open_api: OpenApi) -> None:
    body = await (await open_api()).json(SCHEMA_PATH)
    schema = section(body, "macros")["schema"]
    macro = resolve_ref(schema["properties"]["items"]["items"], schema)
    items = macro["properties"]["steps"]["items"]
    assert items["x-zerknij-tags"] == list(STEP_KINDS)
    assert [variant["x-zerknij-tag"] for variant in items["oneOf"]] == list(STEP_KINDS)
    launch = resolve_ref(items["oneOf"][0], schema)
    assert launch["required"] == ["argv"]


async def test_secret_fields_listed(open_api: OpenApi) -> None:
    body = await (await open_api()).json(SCHEMA_PATH)
    atlassian = section(body, "atlassian")
    assert atlassian["secret_fields"] == ["jira.api_token", "bitbucket.api_token"]
    secrets_schema = atlassian["secrets_schema"]
    credentials = secrets_schema["$defs"]["AtlassianCredentials"]["properties"]
    assert credentials["api_token"]["x-zerknij-secret"] is True
    assert "x-zerknij-secret" not in credentials["email"]  # shown and edited as usual (note 14)
    for other in body["sections"]:
        if other["id"] != "atlassian":
            assert (other["secrets_schema"], other["secret_fields"]) == (None, []), other["id"]


async def test_texts_follow_the_language(open_api: OpenApi) -> None:
    polish = await (await open_api()).json(SCHEMA_PATH)
    english = await (await open_api(ui=UiConfig(language="en"))).json(SCHEMA_PATH)
    assert (polish["language"], english["language"]) == ("pl", "en")
    assert polish["languages"] == english["languages"] == ["pl", "en"]
    assert polish["texts"] == load_texts("pl").entries()
    assert english["texts"] == load_texts("en").entries()
    assert english["texts"].keys() == polish["texts"].keys()
    assert any(key.startswith("weather.") for key in english["texts"])  # module catalogs merged
    assert section(english, "weather")["name"] == load_texts("en").text("weather.name")
    assert section(english, "discord")["reason"] == section(polish, "discord")["reason"]


async def test_actions_with_params_schemas(open_api: OpenApi) -> None:
    api = await open_api(weather=WEATHER)
    body = await api.json(SCHEMA_PATH)
    actions = {action["name"]: action["params_schema"] for action in body["actions"]}
    assert list(actions) == api.daemon.registry.names()
    assert {"session.lock", "source.refresh", "macro.run", "mic.set_mute"} <= actions.keys()
    assert actions["session.lock"]["properties"] == {}
    assert actions["session.lock"]["additionalProperties"] is False
    assert actions["source.refresh"]["required"] == ["topic"]
    assert actions["mic.set_mute"]["properties"]["muted"]["type"] == "boolean"


async def test_macro_look_matches_the_macros_module(open_api: OpenApi) -> None:
    look = (await (await open_api()).json(SCHEMA_PATH))["macro_look"]
    assert look == {
        "icons": list(MACRO_ICONS),
        "colors": list(MACRO_COLORS),
        "favorites_max": FAVORITES_MAX,
        "id_pattern": MACRO_ID_PATTERN,
        "builtin_ids": list(BUILTIN_MACRO_IDS),
        "step_kinds": list(STEP_KINDS),
    }
    pattern = re.compile(look["id_pattern"])
    assert all(pattern.fullmatch(macro_id) for macro_id in look["builtin_ids"])
    assert pattern.fullmatch("Bad id") is None


async def test_core_readonly_keys(open_api: OpenApi) -> None:
    core = (await (await open_api()).json(SCHEMA_PATH))["core"]
    assert core["readonly"] == ["api.listen", "api.allow_lan"]
    schema = core["schema"]
    assert list(schema["properties"]) == [
        "api",
        "privacy",
        "logging",
        "ui",
        "display_usb",
        "carousel",
    ]
    api = resolve_ref(schema["properties"]["api"], schema)
    assert {"listen", "allow_lan"} <= api["properties"].keys()
    assert schema["additionalProperties"] is False


async def test_instance_changes_per_daemon(open_api: OpenApi) -> None:
    first = await open_api()
    second = await open_api()
    one = await first.json(SCHEMA_PATH)
    assert (await first.json(SCHEMA_PATH))["instance"] == one["instance"]
    assert one["instance"] == first.daemon.instance
    assert (await second.json(SCHEMA_PATH))["instance"] != one["instance"]
    # No service manager runs these daemons (the fake `systemctl` fails).
    assert one["restart"] == "manual"


async def test_restart_mode_from_the_service(open_api: OpenApi) -> None:
    service = FakeServiceInstaller(runs=True)
    api = await open_api(platform=private_bus_platform(NO_BUS, service=service))
    assert (await api.json(SCHEMA_PATH))["restart"] == "service"
    not_service = FakeServiceInstaller(runs=False)
    api = await open_api(platform=private_bus_platform(NO_BUS, service=not_service))
    assert (await api.json(SCHEMA_PATH))["restart"] == "manual"
    api = await open_api(platform=private_bus_platform(NO_BUS, service=None))
    assert (await api.json(SCHEMA_PATH))["restart"] == "manual"
