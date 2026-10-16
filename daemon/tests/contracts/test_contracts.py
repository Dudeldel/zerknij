"""Service contracts shared between modules: names, moved symbols and structural conformance."""

import re
from collections.abc import Sequence

from zerknij.contracts.atlassian import (
    BRANCH_INFO,
    DEFAULT_TICKET_REGEX,
    JIRA_SEARCH,
    TICKET_KEY_PATTERN,
    BranchInfo,
    JiraIssue,
    JiraSearch,
    quote_jql,
    ticket_from_branch,
)
from zerknij.contracts.browser import (
    BROWSER_TABS,
    MEET_JOIN,
    TAB_GROUP_COLORS,
    URL_OPENER,
    BrowserTabs,
    MeetJoin,
    UrlOpener,
)
from zerknij.modules.browser.hub import BrowserHub, ExtensionUrlOpener


def test_service_key_names() -> None:
    assert URL_OPENER.name == "UrlOpener"
    assert BROWSER_TABS.name == "BrowserTabs"
    assert MEET_JOIN.name == "MeetJoin"
    assert JIRA_SEARCH.name == "JiraSearch"
    assert BRANCH_INFO.name == "BranchInfo"


def test_browser_hub_and_opener_satisfy_the_protocols() -> None:
    # Documents the intent only (CI runs `mypy src`, not tests); the `TYPE_CHECKING` guard in
    # `zerknij/modules/browser/hub.py` is what enforces it.
    def check(hub: BrowserHub, opener: ExtensionUrlOpener) -> None:
        tabs: BrowserTabs = hub
        meet: MeetJoin = hub
        url_opener: UrlOpener = opener
        assert tabs is not None and meet is not None and url_opener is not None

    assert callable(check)


def test_atlassian_protocols_are_structural() -> None:
    class Search:
        available = True
        site: str | None = "https://x.atlassian.net"

        async def search(self, jql: str) -> list[JiraIssue]:
            return []

        async def check_statuses(self, names: Sequence[str]) -> str | None:
            return None

    class Branch:
        pattern = re.compile(r"(?P<ticket>[A-Z]+-\d+)")

        def ticket_from_branch(self, branch: str) -> str | None:
            return None

        def branch_actions(self) -> frozenset[str]:
            return frozenset({"branch.open_ticket"})

    search: JiraSearch = Search()
    branch: BranchInfo = Branch()
    assert search.available and branch.branch_actions() == {"branch.open_ticket"}


def test_moved_helpers_unchanged() -> None:
    assert quote_jql('a"b\\c') == '"a\\"b\\\\c"'
    assert "orange" in TAB_GROUP_COLORS and len(TAB_GROUP_COLORS) == 9
    assert set(JiraIssue.model_fields) == {
        "key",
        "summary",
        "status",
        "type",
        "priority",
        "project",
        "url",
        "updated_at",
    }


def test_ticket_helpers_shared_by_atlassian_and_macros() -> None:
    default = re.compile(DEFAULT_TICKET_REGEX)
    assert DEFAULT_TICKET_REGEX == r"^([A-Z][A-Z0-9]+-\d+)"
    assert TICKET_KEY_PATTERN == r"^[A-Z][A-Z0-9_]+-[0-9]+$"
    assert ticket_from_branch("DEMO-7-x", default) == "DEMO-7"
    assert ticket_from_branch("main", default) is None
    # A custom pattern that captures something else than a key gives no ticket.
    assert ticket_from_branch("demo-7", re.compile(r"^(.+)$")) is None
