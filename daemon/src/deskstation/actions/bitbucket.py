"""Akcje Bitbucketa `bitbucket.open` i `branch.open_pr` (spec §9, §10.3).

Klient przysyła tylko `id` PR-a (`<repo>#<nr>`). Adres do otwarcia daemon bierze z własnego stanu
tematu `bitbucket` albo buduje z `origin` repo `dev_repo`; nic z parametrów nie trafia do URL-a.
Żaden `SourceFailure` nie wychodzi z akcji: rejestr zamieniłby go na „nieoczekiwany błąd”.
"""

from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from deskstation.actions.branch import dev_branch, dev_remote
from deskstation.core.actions import ActionError, ActionRegistry
from deskstation.core.errors import SourceFailure
from deskstation.core.store import StateStore
from deskstation.integrations.atlassian import ResourceNotFound
from deskstation.integrations.bitbucket import BitbucketClient, new_pr_url, pr_url
from deskstation.integrations.chrome import UrlOpener
from deskstation.integrations.launcher import LaunchError

TOPIC = "bitbucket"
# Silnik regex pydantica (Rust): `$` to tylko koniec tekstu (bez końcowego `\n`), a `[0-9]` zamiast
# `\d`, które pasuje do cyfr Unicode.
PrId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*#[0-9]{1,10}$")]


class OpenParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: PrId


class NoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")


def register_bitbucket_actions(
    registry: ActionRegistry,
    *,
    client: BitbucketClient,
    store: StateStore,
    dev_repo: Path | None,
    opener: UrlOpener,
) -> None:
    async def open_url(url: str, *, match: str | None = None) -> None:
        try:
            await opener.open(url, match=match)
        except LaunchError as exc:
            raise ActionError("failed", str(exc)) from exc

    def known_url(pr_id: str) -> str | None:
        """Adres PR-a o danym `id` z tematu (także `stale`); `None`, gdy go tam nie ma."""
        state = store.get(TOPIC)
        if state is None or state.data is None:
            return None
        for entry in state.data.get("reviews", []):
            if entry.get("id") == pr_id:
                url = entry.get("url")
                return url if isinstance(url, str) else None
        return None

    async def open_(params: OpenParams) -> dict[str, Any]:
        url = known_url(params.id)
        if url is None:
            raise ActionError("not_found", f"Nie ma PR {params.id} w temacie {TOPIC}")
        await open_url(url)
        return {}

    async def open_pr(_params: NoParams) -> dict[str, Any]:
        branch = await dev_branch(dev_repo)
        remote = await dev_remote(dev_repo)
        workspace, repo = remote.workspace, remote.repo
        try:
            numbers = await client.open_prs_for_branch(workspace, repo, branch)
        except ResourceNotFound as exc:
            raise ActionError(
                "not_found", f"Bitbucket: nie ma repo {workspace}/{repo} albo brak do niego dostępu"
            ) from exc
        except SourceFailure as exc:
            raise ActionError("failed", exc.message) from exc
        if numbers:
            await open_url(pr_url(workspace, repo, numbers[0]))
            return {"id": f"{repo}#{numbers[0]}"}
        # Domyślne `match` (pochodzenie + ścieżka) trafiłoby w stronę nowego PR-a innej gałęzi;
        # pełny adres z `source=<gałąź>` celuje w kartę dla tej gałęzi (decyzja 1).
        new_url = new_pr_url(workspace, repo, branch)
        await open_url(new_url, match=new_url)
        return {"id": None}

    registry.register("bitbucket.open", OpenParams, open_)
    registry.register("branch.open_pr", NoParams, open_pr)
