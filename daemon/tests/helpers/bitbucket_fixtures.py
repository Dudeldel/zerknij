"""Synthetic Bitbucket data (shape from the REST API 2.0 docs); no real PRs."""

from typing import Any

from pydantic import SecretStr

from zerknij.modules.atlassian.config import BitbucketConfig
from zerknij.modules.atlassian.secrets import AtlassianCredentials

WORKSPACE = "demo-ws"
REPOS = ["alpha", "beta"]
MY_UUID = "{11111111-1111-1111-1111-111111111111}"
OTHER_UUID = "{22222222-2222-2222-2222-222222222222}"
CREDENTIALS = AtlassianCredentials(
    email="ktos@example.invalid", api_token=SecretStr("test-token-bb-123")
)


def user_body(uuid: str = MY_UUID) -> dict[str, Any]:
    return {"type": "user", "uuid": uuid, "display_name": "Autor Testowy", "account_id": "SEKRET"}


def participant(uuid: str, *, approved: bool = False, state: str | None = None) -> dict[str, Any]:
    return {
        "type": "participant",
        "role": "REVIEWER",
        "approved": approved,
        "state": state,
        "user": {"type": "user", "uuid": uuid, "display_name": "Recenzent Testowy"},
    }


def pull_request(
    number: int,
    *,
    title: str | None = None,
    participants: list[dict[str, Any]] | None = None,
    reviewers: int = 1,
    updated_on: str = "2026-09-29T08:00:00.123456+00:00",
    draft: bool = False,
    comment_count: int = 0,
) -> dict[str, Any]:
    return {
        "type": "pullrequest",
        "id": number,
        "title": f"Tytuł PR {number}" if title is None else title,
        "draft": draft,
        "comment_count": comment_count,
        "author": {"type": "user", "display_name": "Autor Testowy"},
        "source": {"branch": {"name": f"feature/DEMO-{number}-opis"}},
        "destination": {"branch": {"name": "main"}},
        "created_on": "2026-09-28T07:30:00.000000+00:00",
        "updated_on": updated_on,
        "reviewers": [
            {"type": "user", "uuid": f"{{aaaaaaaa-0000-0000-0000-{n:012d}}}"}
            for n in range(reviewers)
        ],
        "participants": [] if participants is None else participants,
        "links": {"html": {"href": "https://bitbucket.org/SEKRET/SEKRET/pull-requests/999"}},
    }


def pr_page(values: list[dict[str, Any]], next_url: str | None = None) -> dict[str, Any]:
    page: dict[str, Any] = {"pagelen": 50, "page": 1, "size": len(values), "values": values}
    if next_url is not None:
        page["next"] = next_url
    return page


def bitbucket_config(**overrides: Any) -> BitbucketConfig:
    values: dict[str, Any] = {"workspace": WORKSPACE, "repos": list(REPOS)}
    values.update(overrides)
    return BitbucketConfig(**values)


def repo_page(slugs: list[str], next_url: str | None = None) -> dict[str, Any]:
    """A workspace repo list page (`fields=values.slug,next`)."""
    page: dict[str, Any] = {"values": [{"slug": slug} for slug in slugs]}
    if next_url is not None:
        page["next"] = next_url
    return page
