"""Manifest of the Atlassian module, asserted field by field."""

from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import DefaultPlacement, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.atlassian import ATLASSIAN_SECTION, MODULE, _bitbucket_count, _jira_count
from zerknij.modules.atlassian.bitbucket import BitbucketData
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.jira import JiraData
from zerknij.modules.atlassian.secrets import AtlassianSecrets
from zerknij.modules.atlassian.setup import SETUP


def test_manifest() -> None:
    assert MODULE.id == "atlassian"
    assert MODULE.name == "Atlassian"
    assert MODULE.section is ATLASSIAN_SECTION
    assert ATLASSIAN_SECTION.id == "atlassian"
    assert ATLASSIAN_SECTION.model is AtlassianSection
    assert ATLASSIAN_SECTION.default_enabled is False
    assert ATLASSIAN_SECTION.secrets_model is AtlassianSecrets
    assert MODULE.topics == (
        TopicSpec("jira", JiraData, lock="counter", count=_jira_count),
        TopicSpec("bitbucket", BitbucketData, lock="counter", count=_bitbucket_count),
    )
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == (JIRA_SEARCH, BRANCH_INFO)
    assert MODULE.requires == (URL_OPENER,)
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is SETUP


def test_counters() -> None:
    # All tickets (sum of `counts`), not the trimmed `issues`; all PRs in the topic.
    assert _jira_count({"issues": [], "counts": {"Draft": 2, "In Dev": 3}}) == 5
    assert _bitbucket_count({"reviews": [{}, {}, {}]}) == 3


def test_required_secrets_follow_the_configured_parts() -> None:
    required = ATLASSIAN_SECTION.required_secrets
    assert required(AtlassianSection()) == ()
    assert required(AtlassianSection.model_validate({"jira": JIRA})) == ("jira",)
    assert required(AtlassianSection.model_validate({"jira": JIRA, "bitbucket": BITBUCKET})) == (
        "jira",
        "bitbucket",
    )


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


JIRA = {"site": "https://demo.atlassian.net", "statuses": ["Draft"]}
BITBUCKET = {"workspace": "demo-ws", "repos": ["alpha"]}


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("jira", ("jira",), (2, 3), (6, 4), None, (DefaultPlacement("work", 0),)),
        ("bitbucket", ("bitbucket",), (2, 3), (6, 4), None, (DefaultPlacement("work", 1),)),
    ]
