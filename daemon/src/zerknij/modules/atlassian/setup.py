"""The Atlassian wizard: Jira site and token, statuses, Bitbucket workspace and token, repos.

Credentials are the ones typed in this run (`SetupContext.draft_secrets`), field by field over the
saved ones, so a check works with a saved token too; they go only into the clients' Basic auth.

Which Jira base a token works with (the user's decision of 2026-10-23, in place of the live check
LA1): a token with scopes only through the `api.atlassian.com` gateway, a classic token through the
site. `check_jira` takes the site's cloud id from `/_edge/tenant_info` (asked without credentials),
reads the statuses through the gateway and, on success, drafts `jira.api_base`; when the gateway
refuses the token (401/403) it tries the site and, on success, drafts `jira.api_base` away.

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
    ChooseStep,
    FormStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
)
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian.bitbucket import BitbucketClient
from zerknij.modules.atlassian.jira import SERVICE as JIRA_SERVICE
from zerknij.modules.atlassian.jira import JiraClient
from zerknij.modules.atlassian.secrets import AtlassianCredentials, AtlassianSecrets

log = structlog.get_logger(__name__)

GATEWAY = "https://api.atlassian.com/ex/jira/"
TENANT_INFO_PATH = "/_edge/tenant_info"
_CLOUD_ID = re.compile(r"[A-Za-z0-9-]{1,64}", re.ASCII)
_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*", re.ASCII)

type Part = Literal["jira", "bitbucket"]


# Catalog keys of the check steps' lines (their titles).
JIRA_CHECK = "atlassian.setup.jira_check.title"
BITBUCKET_CHECK = "atlassian.setup.bitbucket_check.title"


def _jira(ok: bool, message: Message) -> StepOutcome:
    return StepOutcome(ok=ok, lines=(Check.from_message(JIRA_CHECK, ok, message),))


def _bitbucket(ok: bool, message: Message) -> StepOutcome:
    return StepOutcome(ok=ok, lines=(Check.from_message(BITBUCKET_CHECK, ok, message),))


def _shown(exc: SourceFailure) -> Message:
    """A client's failure: its message is built from constants (what `health` shows)."""
    return Message("check.message", {"message": exc.message})


def _part(ctx: SetupContext, part: Part) -> Mapping[str, Any]:
    raw = ctx.draft.get(part)
    return raw if isinstance(raw, Mapping) else {}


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


def _texts(value: object) -> set[str]:
    return {item for item in value if isinstance(item, str)} if isinstance(value, list) else set()


def _workspace(ctx: SetupContext) -> str | None:
    value = _part(ctx, "bitbucket").get("workspace")
    return value if isinstance(value, str) and _SLUG.fullmatch(value) else None


def _credentials(ctx: SetupContext, part: Part) -> AtlassianCredentials | None:
    """The typed e-mail and token, each over the saved one; None when one is missing or invalid."""
    raw = ctx.draft_secrets.get(part)
    typed: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    saved = getattr(ctx.secrets, part) if isinstance(ctx.secrets, AtlassianSecrets) else None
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


async def check_jira(ctx: SetupContext) -> StepOutcome:
    site = _base_url(_part(ctx, "jira").get("site"))
    if site is None:
        return _jira(False, Message("atlassian.setup.jira_check.no_site"))
    credentials = _credentials(ctx, "jira")
    if credentials is None:
        return _jira(False, Message("atlassian.setup.no_credentials"))
    async with ctx.http() as http:
        try:
            cloud = await _cloud_id(http, site)
        except SourceFailure as exc:
            return _jira(False, _shown(exc))
        if cloud is None:
            return _jira(False, Message("atlassian.setup.jira_check.no_cloud"))
        gateway = f"{GATEWAY}{cloud}"
        try:
            names = await JiraClient(http, api_url=gateway, credentials=credentials).status_names()
        except SourceFailure as exc:
            if exc.kind != ErrorKind.AUTH:
                return _jira(False, _shown(exc))
        else:
            scoped = Message("atlassian.setup.jira_check.scoped", {"count": len(names)})
            return replace(_jira(True, scoped), draft={"jira.api_base": gateway})
        # Refused by the gateway: a classic token works through the site.
        try:
            names = await JiraClient(http, api_url=site, credentials=credentials).status_names()
        except SourceFailure as exc:
            if exc.kind == ErrorKind.AUTH:
                return _jira(False, Message("atlassian.setup.jira_check.refused"))
            return _jira(False, _shown(exc))
    classic = Message("atlassian.setup.jira_check.classic", {"count": len(names)})
    return replace(_jira(True, classic), draft={"jira.api_base": None})


async def status_options(ctx: SetupContext) -> tuple[Option, ...]:
    """Jira's status names through the drafted base (`api_base`, else the site); the drafted
    `jira.statuses` are chosen. A client error propagates (the engine shows its message)."""
    jira = _part(ctx, "jira")
    site = _base_url(jira.get("site"))
    credentials = _credentials(ctx, "jira")
    if site is None or credentials is None:
        return ()
    base = _base_url(jira.get("api_base")) or site
    async with ctx.http() as http:
        names = await JiraClient(http, api_url=base, credentials=credentials).status_names()
    chosen = jira.get("statuses")
    saved = _texts(chosen)
    return tuple(Option(name, name, selected=name in saved) for name in names)


async def check_bitbucket(ctx: SetupContext) -> StepOutcome:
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


async def repo_options(ctx: SetupContext) -> tuple[Option, ...]:
    """The workspace's repos by name; the drafted `bitbucket.repos` are chosen."""
    workspace = _workspace(ctx)
    credentials = _credentials(ctx, "bitbucket")
    if workspace is None or credentials is None:
        return ()
    async with ctx.http() as http:
        repos = await BitbucketClient(http, credentials=credentials).workspace_repos(workspace)
    chosen = _part(ctx, "bitbucket").get("repos")
    saved = _texts(chosen)
    ordered = sorted(dict.fromkeys(repos), key=str.casefold)
    return tuple(Option(repo, repo, selected=repo in saved) for repo in ordered)


SETUP = SetupSpec(
    steps=(
        FormStep("jira", fields=("jira.site",), secret_fields=("jira.email", "jira.api_token")),
        CheckStep("jira_check", check_jira),
        ChooseStep("statuses", status_options, field="jira.statuses", multiple=True),
        FormStep(
            "bitbucket",
            fields=("bitbucket.workspace",),
            secret_fields=("bitbucket.email", "bitbucket.api_token"),
        ),
        CheckStep("bitbucket_check", check_bitbucket),
        ChooseStep("repos", repo_options, field="bitbucket.repos", multiple=True),
        SaveStep("save"),
    )
)
