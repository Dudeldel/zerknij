"""Synthetic Jira data (shape from the REST API v3 docs); no real tickets."""

from collections.abc import Iterable
from typing import Any

from pydantic import SecretStr

from zerknij.modules.atlassian.config import JiraConfig
from zerknij.modules.atlassian.secrets import AtlassianCredentials

SITE = "https://demo.atlassian.net"
GATEWAY = "https://api.atlassian.com/ex/jira/00000000-0000-0000-0000-000000000000"
CREDENTIALS = AtlassianCredentials(
    email="ktos@example.invalid", api_token=SecretStr("test-token-jira-123")
)
STATUSES = ["Draft", "To Dev", "In Dev"]
ALL_STATUSES = ["Draft", "To Dev", "In Dev", "To Test", "To Review", "In Test", "Closed"]


def issue(
    key: str,
    *,
    summary: str | None = None,
    status: str = "In Dev",
    issuetype: str = "Task",
    priority: str | None = "Medium",
    project: str = "DEMO",
    updated: str = "2026-09-29T10:21:00.000+0200",
) -> dict[str, Any]:
    return {
        "id": "10001",
        "key": key,
        "fields": {
            "summary": f"Opis ticketu {key}" if summary is None else summary,
            "status": {"name": status},
            "issuetype": {"name": issuetype},
            "priority": None if priority is None else {"name": priority},
            "project": {"key": project, "name": f"Projekt {project}"},
            "updated": updated,
        },
    }


def search_page(issues: list[dict[str, Any]], next_token: str | None = None) -> dict[str, Any]:
    page: dict[str, Any] = {"issues": issues}
    if next_token is not None:
        page["nextPageToken"] = next_token
    return page


def status_list(names: Iterable[str]) -> list[dict[str, Any]]:
    return [
        {"id": str(index), "name": name, "description": "SEKRET", "statusCategory": {"key": "new"}}
        for index, name in enumerate(names, start=1)
    ]


def jira_config(**overrides: Any) -> JiraConfig:
    values: dict[str, Any] = {"site": SITE, "statuses": list(STATUSES)}
    values.update(overrides)
    return JiraConfig(**values)


def transitions_body(*items: tuple[str, str, str]) -> dict[str, Any]:
    """Response of `GET /issue/{key}/transitions`; items are `(id, name, to_status)`."""
    return {
        "expand": "transitions",
        "transitions": [
            {
                "id": transition_id,
                "name": name,
                "hasScreen": False,
                "to": {"id": "10", "name": to_status, "description": "SEKRET"},
            }
            for transition_id, name, to_status in items
        ],
    }
