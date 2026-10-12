"""Bitbucket actions `bitbucket.open` and `branch.open_pr` (spec §9, §10.3).

The client sends only the PR `id` (`<repo>#<number>`). The daemon takes the address to open from its
own state of the `bitbucket` topic or builds it from the `origin` of the `dev_repo` repo; nothing
from the parameters goes into the URL. No `SourceFailure` leaves an action: the registry would turn
it into "nieoczekiwany błąd" (unexpected error).
"""

from pathlib import Path
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field

from zerknij.actions.branch import dev_branch, dev_remote
from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.errors import SourceFailure
from zerknij.core.store import StateStore
from zerknij.integrations.atlassian import ResourceNotFound
from zerknij.integrations.bitbucket import BitbucketClient, new_pr_url, pr_url
from zerknij.integrations.chrome import UrlOpener
from zerknij.integrations.launcher import LaunchError

TOPIC = "bitbucket"
# pydantic's regex engine (Rust): `$` is only the end of the text (without a trailing `\n`), and
# `[0-9]` instead of `\d`, which matches Unicode digits.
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
        """Address of the PR with the given `id` from the topic (also `stale`); `None` when it is
        not there.
        """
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
        # The default `match` (origin + path) would hit the page of a new PR of another branch; the
        # full address with `source=<branch>` targets the tab for that branch (decision 1).
        new_url = new_pr_url(workspace, repo, branch)
        await open_url(new_url, match=new_url)
        return {"id": None}

    registry.register("bitbucket.open", OpenParams, open_)
    registry.register("branch.open_pr", NoParams, open_pr)
