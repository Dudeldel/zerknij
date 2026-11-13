"""Manifest of the module template, asserted field by field."""

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import TopicSpec
from zerknij.modules import TEMPLATE_MODULE
from zerknij.modules._template import MODULE, example_list
from zerknij.modules._template.config import EXAMPLE_SECTION, ExampleConfig
from zerknij.modules._template.secrets import ExampleSecrets
from zerknij.modules._template.source import ExampleData, example_count


def test_manifest() -> None:
    assert TEMPLATE_MODULE is MODULE
    assert MODULE.id == "example"
    assert MODULE.name == "Przykład"
    assert MODULE.section is EXAMPLE_SECTION
    assert EXAMPLE_SECTION.id == "example"
    assert EXAMPLE_SECTION.model is ExampleConfig
    assert EXAMPLE_SECTION.default_enabled is False
    assert EXAMPLE_SECTION.secrets_model is ExampleSecrets
    assert EXAMPLE_SECTION.required_secrets(ExampleConfig()) == ("api_token",)
    assert MODULE.topics == (
        TopicSpec(
            "example",
            ExampleData,
            lock="counter",
            count=example_count,
            views={"list": example_list},
        ),
    )
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == (URL_OPENER,)
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()


def test_counter() -> None:
    assert example_count({"count": 7, "items": []}) == 7
