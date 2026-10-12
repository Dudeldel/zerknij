"""Jira actions and `branch.open_ticket` (spec §9, §10.3).

The client sends only the action name and the ticket key. Addresses are built from the config and
the validated key (`TICKET_KEY_PATTERN`), so nothing from the parameters goes into a URL unchecked.
No `SourceFailure` leaves an action: the registry would turn it into "nieoczekiwany błąd"
(unexpected error).
"""

import re
from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from zerknij.actions.branch import TICKET_KEY_PATTERN, branch_ticket
from zerknij.config import BranchConfig, JiraConfig
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.errors import SourceFailure
from zerknij.core.supervisor import Supervisor
from zerknij.integrations.atlassian import ResourceNotFound, shape_failure
from zerknij.integrations.chrome import UrlOpener
from zerknij.integrations.jira import (
    PARSE_ERROR_EVENT,
    SERVICE,
    JiraClient,
    issue_url,
)
from zerknij.integrations.launcher import LaunchError

BRANCH_KEY = "@branch"
MAX_KEY_LENGTH = 32
# `fullmatch`, not `match`: `$` in `re` lets a trailing `\n` through, and the key ends up in a URL
# path.
_KEY = re.compile(TICKET_KEY_PATTERN)

# `Field(pattern=...)` uses the Rust engine, in which `$` means only the end of the text.
TicketKey = Annotated[str, Field(pattern=TICKET_KEY_PATTERN, max_length=MAX_KEY_LENGTH)]


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: TicketKey


def _checked_key_or_branch(value: str) -> str:
    if value != BRANCH_KEY and (len(value) > MAX_KEY_LENGTH or _KEY.fullmatch(value) is None):
        raise ValueError("oczekiwany klucz ticketu albo @branch")
    return value


class TransitionsParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str

    _check_key = field_validator("key")(_checked_key_or_branch)


class TransitionParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str
    # Rust regex as above: a trailing `\n` will not pass; `[0-9]`, because `\d` matches Unicode
    # digits.
    transition_id: Annotated[str, Field(pattern=r"^[0-9]{1,10}$")]

    _check_key = field_validator("key")(_checked_key_or_branch)


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _failure_to_error(exc: SourceFailure, key: str) -> ActionError:
    if isinstance(exc, ResourceNotFound):
        return ActionError(
            "not_found", f"{SERVICE}: nie ma ticketu {key} albo brak do niego dostępu"
        )
    return ActionError("failed", exc.message)


def register_jira_actions(
    registry: ActionRegistry,
    *,
    client: JiraClient,
    config: JiraConfig,
    branch: BranchConfig,
    dev_repo: Path | None,
    opener: UrlOpener,
    supervisor: Supervisor,
) -> None:
    async def resolve(key: str) -> str:
        return await branch_ticket(dev_repo, branch.pattern) if key == BRANCH_KEY else key

    async def open_ticket(key: str) -> None:
        try:
            await opener.open(issue_url(config.site, key))
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc

    async def allowed_transitions(key: str) -> list[dict[str, str]]:
        """Ticket transitions after the `transitions_allowed` filter (by transition name)."""
        try:
            entries = await client.transitions(key)
            found = [_parse_transition(entry) for entry in entries]
        except SourceFailure as exc:
            raise _failure_to_error(exc, key) from exc
        except (KeyError, TypeError, AttributeError) as exc:
            raise _failure_to_error(
                shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT), key
            ) from exc
        if config.transitions_allowed:
            found = [item for item in found if item["name"] in config.transitions_allowed]
        return found

    async def open_(params: OpenParams) -> dict[str, Any]:
        await open_ticket(params.key)
        return {}

    async def transitions(params: TransitionsParams) -> dict[str, Any]:
        key = await resolve(params.key)
        return {"key": key, "transitions": await allowed_transitions(key)}

    async def transition(params: TransitionParams) -> dict[str, Any]:
        key = await resolve(params.key)
        chosen = next(
            (item for item in await allowed_transitions(key) if item["id"] == params.transition_id),
            None,
        )
        if chosen is None:
            raise ActionError(
                "not_found",
                f"{SERVICE}: przejście {params.transition_id} nie jest dostępne dla {key}",
            )
        try:
            await client.transition(key, chosen["id"])
        except SourceFailure as exc:
            raise _failure_to_error(exc, key) from exc
        supervisor.refresh("jira")
        return {"key": key, "status": chosen["to_status"]}

    async def open_ticket_from_branch(_params: NoParams) -> dict[str, Any]:
        key = await branch_ticket(dev_repo, branch.pattern)
        await open_ticket(key)
        return {"key": key}

    registry.register("jira.open", OpenParams, open_)
    registry.register("jira.transitions", TransitionsParams, transitions)
    registry.register("jira.transition", TransitionParams, transition)
    registry.register("branch.open_ticket", NoParams, open_ticket_from_branch)


def _parse_transition(entry: Any) -> dict[str, str]:
    """`{id, name, to_status}` from a response entry; a wrong shape is KeyError/TypeError."""
    transition_id, name, to_status = entry["id"], entry["name"], entry["to"]["name"]
    if not all(isinstance(value, str) for value in (transition_id, name, to_status)):
        raise TypeError("transition")
    return {"id": transition_id, "name": name, "to_status": to_status}
