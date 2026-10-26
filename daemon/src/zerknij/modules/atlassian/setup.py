"""The Atlassian wizard: Jira site and token, statuses, Bitbucket workspace and token, repos.

Either part may be left out: an empty `jira.site` (or `bitbucket.workspace`) in its form removes
that subsection from the draft, and its check and choice steps pass as skipped; leaving out both is
refused at the Bitbucket form.

Credentials are the ones typed in this run (`SetupContext.draft_secrets`), field by field over the
saved ones, and go only into the clients' Basic auth. The saved Jira credentials are used only for
the saved site's host (`SetupContext.config`), so a changed site never gets the saved token; the
draft's `api_base` is used only when it is the gateway address of a cloud id.

Which Jira base a token works with (the user's decision of 2026-10-23, in place of the live check
LA1): a token with scopes only through the `api.atlassian.com` gateway, a classic token through the
site. `check_jira` takes the site's cloud id from `/_edge/tenant_info` (asked without credentials),
reads the statuses through the gateway and, on success, drafts `jira.api_base`; when the gateway
refuses the token (401/403), or the site gives no cloud id, it tries the site and, on success,
drafts `jira.api_base` away.

Lines are built from constants and the clients' constant-only `SourceFailure` messages: never a
response body, an e-mail or a token.
"""

import asyncio
import re
from collections.abc import Mapping
from dataclasses import replace
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
import structlog
from pydantic import ValidationError

from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.http import TIMEOUT, TOTAL_TIMEOUT_S
from zerknij.core.http_errors import transport_failure
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    CheckStep,
    Choices,
    ChooseStep,
    FormStep,
    Link,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
)
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian.bitbucket import BitbucketClient
from zerknij.modules.atlassian.config import AtlassianSection
from zerknij.modules.atlassian.jira import SERVICE as JIRA_SERVICE
from zerknij.modules.atlassian.jira import JiraClient
from zerknij.modules.atlassian.secrets import AtlassianCredentials, AtlassianSecrets

log = structlog.get_logger(__name__)

GATEWAY = "https://api.atlassian.com/ex/jira/"
TENANT_INFO_PATH = "/_edge/tenant_info"
# Where both tokens are made ("Create API token with scopes"), linked next to each token field.
TOKENS_URL = "https://id.atlassian.com/manage-profile/security/api-tokens"
CREATE_TOKEN = "atlassian.setup.create_token"
_CLOUD_ID = re.compile(r"[A-Za-z0-9-]{1,64}", re.ASCII)
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*", re.ASCII)

type Part = Literal["jira", "bitbucket"]


# Catalog keys of the check steps' lines (their titles).
JIRA_CHECK = "atlassian.setup.jira_check.title"
BITBUCKET_CHECK = "atlassian.setup.bitbucket_check.title"
# What an options step says when its form's data is gone (e.g. a reload dropped typed secrets).
JIRA_MISSING = "Jira: brak adresu witryny albo e-maila i tokenu; wróć do kroku Jira"
BITBUCKET_MISSING = "Bitbucket: brak workspace'u albo e-maila i tokenu; wróć do kroku Bitbucket"


def _jira(ok: bool, message: Message) -> StepOutcome:
    return StepOutcome(ok=ok, lines=(Check.from_message(JIRA_CHECK, ok, message),))


def _bitbucket(ok: bool, message: Message) -> StepOutcome:
    return StepOutcome(ok=ok, lines=(Check.from_message(BITBUCKET_CHECK, ok, message),))


def _shown(exc: SourceFailure) -> Message:
    """A client's failure: its message is built from constants (what `health` shows)."""
    return Message("check.message", {"message": exc.message})


def _skipped(ctx: SetupContext, part: Part) -> bool:
    """Whether the draft leaves `part` out (its form's site or workspace was left empty)."""
    return not isinstance(ctx.draft.get(part), Mapping)


def _part(ctx: SetupContext, part: Part) -> Mapping[str, Any]:
    raw = ctx.draft.get(part)
    return raw if isinstance(raw, Mapping) else {}


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _base_url(value: object) -> str | None:
    """`https://host[/path]` without credentials, query, fragment and trailing `/`, else None."""
    if not isinstance(value, str) or "?" in value or "#" in value:
        return None
    try:
        parts = urlsplit(value)
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
        return None
    return value.rstrip("/")


def _host(url: str) -> str | None:
    return urlsplit(url).hostname


def _gateway(value: object) -> str | None:
    """The drafted `api_base` when it is exactly the gateway address of a cloud id, else None."""
    if not isinstance(value, str) or not value.startswith(GATEWAY):
        return None
    cloud = value.removeprefix(GATEWAY)
    return value if _CLOUD_ID.fullmatch(cloud) is not None else None


def _texts(value: object) -> set[str]:
    return {item for item in value if isinstance(item, str)} if isinstance(value, list) else set()


def _chosen(ctx: SetupContext) -> list[str] | None:
    """A non-empty list of names chosen in a choice step, else None."""
    chosen = ctx.inputs.get("chosen")
    if not isinstance(chosen, list) or not chosen:
        return None
    if not all(isinstance(item, str) for item in chosen):
        return None
    return [item for item in chosen if isinstance(item, str)]


def _workspace(ctx: SetupContext) -> str | None:
    value = _part(ctx, "bitbucket").get("workspace")
    return value if isinstance(value, str) and _SLUG.fullmatch(value) else None


def _saved(ctx: SetupContext, part: Part, site: str | None) -> AtlassianCredentials | None:
    """The saved credentials of `part`; Jira's only for the saved site's host."""
    saved = getattr(ctx.secrets, part) if isinstance(ctx.secrets, AtlassianSecrets) else None
    if saved is None or part == "bitbucket":  # Bitbucket has one fixed host
        return saved
    config = ctx.config
    if not isinstance(config, AtlassianSection) or config.jira is None or site is None:
        return None
    return saved if _host(config.jira.site) == _host(site) else None


def _credentials(
    ctx: SetupContext, part: Part, site: str | None = None
) -> AtlassianCredentials | None:
    """The typed e-mail and token, each over the saved one; None when one is missing or invalid."""
    raw = ctx.draft_secrets.get(part)
    typed: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    saved = _saved(ctx, part, site)
    email = typed.get("email") or (saved.email if saved is not None else None)
    token = typed.get("api_token") or (
        saved.api_token.get_secret_value() if saved is not None else None
    )
    if not isinstance(email, str) or not isinstance(token, str):
        return None
    try:
        return AtlassianCredentials.model_validate({"email": email, "api_token": token})
    except ValidationError:  # its text quotes the input: dropped
        return None


async def _cloud_id(http: httpx.AsyncClient, site: str) -> str | None:
    """The site's cloud id from `tenant_info` (no credentials sent), or None when the site gives
    none; a connection error is the usual `SourceFailure`."""
    url = f"https://{urlsplit(site).hostname}{TENANT_INFO_PATH}"
    try:
        async with asyncio.timeout(TOTAL_TIMEOUT_S):
            response = await http.get(url, timeout=TIMEOUT, follow_redirects=False)
    except (httpx.RequestError, TimeoutError) as exc:
        raise transport_failure(exc, JIRA_SERVICE) from exc
    try:
        body = response.json() if response.status_code == 200 else None
    except ValueError:
        body = None
    cloud = body.get("cloudId") if isinstance(body, dict) else None
    if not isinstance(cloud, str) or _CLOUD_ID.fullmatch(cloud) is None:
        log.warning("jira_tenant_info_unusable", status=response.status_code)
        return None
    return cloud


async def submit_jira(ctx: SetupContext) -> StepOutcome:
    """An empty site leaves Jira out: the `jira` subsection goes from the draft."""
    if _skipped(ctx, "jira") or _blank(_part(ctx, "jira").get("site")):
        return StepOutcome(ok=True, draft={"jira": None})
    return StepOutcome(ok=True)


async def check_jira(ctx: SetupContext) -> StepOutcome:
    if _skipped(ctx, "jira"):
        return _jira(True, Message("atlassian.setup.skipped"))
    site = _base_url(_part(ctx, "jira").get("site"))
    if site is None:
        return _jira(False, Message("atlassian.setup.jira_check.no_site"))
    credentials = _credentials(ctx, "jira", site)
    if credentials is None:
        return _jira(False, Message("atlassian.setup.no_credentials"))
    async with ctx.http() as http:
        no_cloud: Message | None = None
        try:
            cloud = await _cloud_id(http, site)
        except SourceFailure as exc:
            cloud, no_cloud = None, _shown(exc)
        if cloud is None:
            no_cloud = no_cloud or Message("atlassian.setup.jira_check.no_cloud")
        else:
            gateway = f"{GATEWAY}{cloud}"
            client = JiraClient(http, api_url=gateway, credentials=credentials)
            try:
                names = await client.status_names()
            except SourceFailure as exc:
                if exc.kind != ErrorKind.AUTH:
                    return _jira(False, _shown(exc))
            else:
                scoped = Message("atlassian.setup.jira_check.scoped", {"count": len(names)})
                return replace(_jira(True, scoped), draft={"jira.api_base": gateway})
        # No gateway for this site, or the gateway refused the token: a classic token works
        # through the site.
        try:
            names = await JiraClient(http, api_url=site, credentials=credentials).status_names()
        except SourceFailure as exc:
            if no_cloud is not None:
                return _jira(False, no_cloud)
            if exc.kind == ErrorKind.AUTH:
                return _jira(False, Message("atlassian.setup.jira_check.refused"))
            return _jira(False, _shown(exc))
    classic = Message("atlassian.setup.jira_check.classic", {"count": len(names)})
    return replace(_jira(True, classic), draft={"jira.api_base": None})


async def status_options(ctx: SetupContext) -> tuple[Option, ...] | Choices:
    """Jira's status names through the drafted gateway base, else the site; the drafted
    `jira.statuses` are chosen. A client error propagates (the engine shows its message)."""
    if _skipped(ctx, "jira"):
        skipped = Message("atlassian.setup.skipped")
        return Choices((), (Check.from_message("atlassian.setup.statuses.title", True, skipped),))
    jira = _part(ctx, "jira")
    site = _base_url(jira.get("site"))
    credentials = _credentials(ctx, "jira", site)
    if site is None or credentials is None:
        raise SourceFailure(ErrorKind.CONFIG, JIRA_MISSING)
    base = _gateway(jira.get("api_base")) or site
    async with ctx.http() as http:
        names = await JiraClient(http, api_url=base, credentials=credentials).status_names()
    saved = _texts(jira.get("statuses"))
    return tuple(Option(name, name, selected=name in saved) for name in names)


async def apply_statuses(ctx: SetupContext) -> StepOutcome:
    if _skipped(ctx, "jira"):
        return StepOutcome(ok=True)
    chosen = _chosen(ctx)
    if chosen is None:
        none = Message("atlassian.setup.statuses.none_chosen")
        line = Check.from_message("atlassian.setup.statuses.title", False, none)
        return StepOutcome(ok=False, lines=(line,))
    return StepOutcome(ok=True, draft={"jira.statuses": list(chosen)})


async def submit_bitbucket(ctx: SetupContext) -> StepOutcome:
    """An empty workspace leaves Bitbucket out, unless Jira is left out too."""
    if not _skipped(ctx, "bitbucket") and not _blank(_part(ctx, "bitbucket").get("workspace")):
        return StepOutcome(ok=True)
    if _skipped(ctx, "jira"):
        none = Message("atlassian.setup.nothing_left")
        line = Check.from_message("atlassian.setup.bitbucket.title", False, none)
        return StepOutcome(ok=False, lines=(line,))
    return StepOutcome(ok=True, draft={"bitbucket": None})


async def check_bitbucket(ctx: SetupContext) -> StepOutcome:
    if _skipped(ctx, "bitbucket"):
        return _bitbucket(True, Message("atlassian.setup.skipped"))
    workspace = _workspace(ctx)
    if workspace is None:
        return _bitbucket(False, Message("atlassian.setup.bitbucket_check.no_workspace"))
    credentials = _credentials(ctx, "bitbucket")
    if credentials is None:
        return _bitbucket(False, Message("atlassian.setup.no_credentials"))
    async with ctx.http() as http:
        client = BitbucketClient(http, credentials=credentials)
        try:
            await client.user_uuid()
            repos = await client.workspace_repos(workspace)
        except SourceFailure as exc:
            return _bitbucket(False, _shown(exc))
    if not repos:
        return _bitbucket(False, Message("atlassian.setup.bitbucket_check.no_repos"))
    return _bitbucket(True, Message("atlassian.setup.bitbucket_check.ok", {"count": len(repos)}))


async def repo_options(ctx: SetupContext) -> tuple[Option, ...] | Choices:
    """The workspace's repos by name; the drafted `bitbucket.repos` are chosen."""
    if _skipped(ctx, "bitbucket"):
        skipped = Message("atlassian.setup.skipped")
        return Choices((), (Check.from_message("atlassian.setup.repos.title", True, skipped),))
    workspace = _workspace(ctx)
    credentials = _credentials(ctx, "bitbucket")
    if workspace is None or credentials is None:
        raise SourceFailure(ErrorKind.CONFIG, BITBUCKET_MISSING)
    async with ctx.http() as http:
        repos = await BitbucketClient(http, credentials=credentials).workspace_repos(workspace)
    saved = _texts(_part(ctx, "bitbucket").get("repos"))
    ordered = sorted(dict.fromkeys(repos), key=str.casefold)
    return tuple(Option(repo, repo, selected=repo in saved) for repo in ordered)


async def apply_repos(ctx: SetupContext) -> StepOutcome:
    if _skipped(ctx, "bitbucket"):
        return StepOutcome(ok=True)
    chosen = _chosen(ctx)
    if chosen is None:
        none = Message("atlassian.setup.repos.none_chosen")
        line = Check.from_message("atlassian.setup.repos.title", False, none)
        return StepOutcome(ok=False, lines=(line,))
    return StepOutcome(ok=True, draft={"bitbucket.repos": list(chosen)})


SETUP = SetupSpec(
    steps=(
        FormStep(
            "jira",
            fields=("jira.site",),
            secret_fields=("jira.email", "jira.api_token"),
            links=(Link(CREATE_TOKEN, TOKENS_URL, field="jira.api_token"),),
            submit=submit_jira,
        ),
        CheckStep("jira_check", check_jira),
        ChooseStep("statuses", status_options, multiple=True, apply=apply_statuses),
        FormStep(
            "bitbucket",
            fields=("bitbucket.workspace",),
            secret_fields=("bitbucket.email", "bitbucket.api_token"),
            links=(Link(CREATE_TOKEN, TOKENS_URL, field="bitbucket.api_token"),),
            submit=submit_bitbucket,
        ),
        CheckStep("bitbucket_check", check_bitbucket),
        ChooseStep("repos", repo_options, multiple=True, apply=apply_repos),
        SaveStep("save"),
    )
)
