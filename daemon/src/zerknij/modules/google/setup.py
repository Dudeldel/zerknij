"""The settings panel's Google wizard (plan S17): the user's own OAuth client, one account per run.

The info steps walk through the Google Cloud console (project, APIs, the Chat app a Workspace
account needs, consent screen "In production" per live check LG1, a "Desktop app" client);
`account` takes the account name (kept for the later steps, `Input.keep`), its address and the
client JSON, written to `paths.google_client_file` with mode 600; `features` puts the calendar,
chat and tasks on that account; `consent` runs the OAuth consent through the panel's callback
(LG2) and writes the token file as `zerknij auth google` does; `save` writes the section.

Neither the client secret, nor the authorization code, nor a token reaches a line, a log or an
exception text: the lines are constants with the account name, the address and scope names.
"""

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

from google_auth_oauthlib.flow import Flow
from oauthlib.oauth2 import OAuth2Error
from pydantic import ValidationError

from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    ChooseStep,
    FormStep,
    InfoStep,
    Input,
    Link,
    OAuthBegin,
    OAuthStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
)
from zerknij.core.topics import ErrorKind
from zerknij.modules.google.auth import (
    ClientJsonError,
    client_file_ready,
    parse_client_json,
    required_scopes,
    topics_using,
    write_client_file,
    write_token_file,
)
from zerknij.modules.google.config import (
    CalendarConfig,
    ChatConfig,
    GoogleAccountConfig,
    GoogleAccountName,
    GoogleSection,
    TasksConfig,
)
from zerknij.modules.google.login import check_consent, relaxed_token_scope

__all__ = [
    "GOOGLE_SETUP",
    "apply_features",
    "feature_options",
    "finish_consent",
    "start_consent",
    "submit_account",
]

PROJECT_URL = "https://console.cloud.google.com/projectcreate"
API_URLS = {
    "calendar": "https://console.cloud.google.com/apis/library/calendar-json.googleapis.com",
    "chat": "https://console.cloud.google.com/apis/library/chat.googleapis.com",
    "tasks": "https://console.cloud.google.com/apis/library/tasks.googleapis.com",
}
# The Chat app a Workspace account needs for the Chat API (without it: HTTP 404; docs/setup.md).
CHAT_APP_URL = "https://console.cloud.google.com/apis/api/chat.googleapis.com/hangouts-chat"
AUDIENCE_URL = "https://console.cloud.google.com/auth/audience"
CLIENTS_URL = "https://console.cloud.google.com/auth/clients"

ACCOUNTS: tuple[GoogleAccountName, ...] = get_args(GoogleAccountName)
# The code exchange gives up before the engine's 30 s (its thread would otherwise hang on).
TOKEN_TIMEOUT_S = 20
FEATURES = ("calendar", "chat", "tasks")
# A feature section without `account` uses its model's default.
_DEFAULT_ACCOUNT: dict[str, GoogleAccountName] = {
    "calendar": CalendarConfig.model_fields["account"].default,
    "chat": ChatConfig.model_fields["account"].default,
    "tasks": TasksConfig.model_fields["account"].default,
}

# A consent that cannot start: constant texts, shown through the engine (`SourceFailure`).
NO_ACCOUNT_MESSAGE = "Nie wybrano konta: wróć do kroku Konto"
DRAFT_INVALID_MESSAGE = "Konto albo funkcje nie są gotowe: wróć do kroków Konto i Funkcje"
CLIENT_NEEDED_MESSAGE = (
    "Brak pliku klienta OAuth tego konta (dostępnego tylko dla właściciela): wróć do kroku Konto"
)
CLIENT_INVALID_MESSAGE = (
    "Plik klienta OAuth nie jest klientem typu Desktop app: wróć do kroku Konto"
)

ACCOUNT_NAME = "google.check_name.account"
CLIENT_PROBLEMS: dict[str, Message] = {
    "invalid": Message("google.setup.account.client_invalid"),
    "web": Message("google.setup.account.client_web"),
}
FEATURE_LABELS: dict[str, Message] = {
    "calendar": Message("google.setup.features.calendar"),
    "chat": Message("google.setup.features.chat"),
    "tasks": Message("google.setup.features.tasks"),
}
CONSENT_NAME = "google.setup.consent.title"
FEATURES_NAME = "google.setup.features.title"


def _line(ok: bool, message: Message, account: str) -> Check:
    return Check.from_message(ACCOUNT_NAME, ok, message, name_params={"account": account})


def _account(ctx: SetupContext) -> GoogleAccountName | None:
    """The account this run sets up (the `account` step's kept input)."""
    value = ctx.inputs.get("account")
    for name in ACCOUNTS:
        if value == name:
            return name
    return None


def _no_account() -> StepOutcome:
    line = Check.from_message(FEATURES_NAME, False, Message("google.setup.no_account"))
    return StepOutcome(ok=False, lines=(line,))


def _drafted_email(ctx: SetupContext, account: str) -> str | None:
    accounts = ctx.draft.get("accounts")
    entry = accounts.get(account) if isinstance(accounts, Mapping) else None
    email = entry.get("email") if isinstance(entry, Mapping) else None
    return email if isinstance(email, str) and email else None


async def submit_account(ctx: SetupContext) -> StepOutcome:
    """The account, its address (the drafted one when left empty) and the client JSON (the saved
    client file when left empty), written with mode 600."""
    account = _account(ctx)
    if account is None:
        return StepOutcome(
            ok=False,
            lines=(Check.from_message(ACCOUNT_NAME, False, Message("google.setup.no_account")),),
        )
    raw_email = ctx.inputs.get("email")
    email = raw_email.strip() if isinstance(raw_email, str) else ""
    email = email or (_drafted_email(ctx, account) or "")
    try:
        GoogleAccountConfig(email=email)
    except ValidationError:
        return StepOutcome(
            ok=False, lines=(_line(False, Message("google.setup.account.bad_email"), account),)
        )
    client_file = paths.google_client_file(account)
    text = ctx.inputs.get("client_json")
    lines: list[Check] = []
    if isinstance(text, str) and text.strip():
        try:
            parse_client_json(text)
        except ClientJsonError as exc:
            return StepOutcome(
                ok=False, lines=(_line(False, CLIENT_PROBLEMS[exc.problem], account),)
            )
        try:
            await asyncio.to_thread(write_client_file, client_file, text.encode("utf-8"))
        except OSError as exc:
            reason = exc.strerror or type(exc).__name__
            line = _line(
                False,
                Message(
                    "google.setup.account.client_write",
                    {"path": str(client_file), "reason": reason},
                ),
                account,
            )
            return StepOutcome(ok=False, lines=(line,))
        lines.append(
            _line(
                True,
                Message("google.setup.account.client_saved", {"path": str(client_file)}),
                account,
            )
        )
    else:
        if not await asyncio.to_thread(client_file_ready, client_file):
            return StepOutcome(
                ok=False,
                lines=(_line(False, Message("google.setup.account.client_needed"), account),),
            )
        lines.append(
            _line(
                True,
                Message("google.setup.account.client_kept", {"path": str(client_file)}),
                account,
            )
        )
    return StepOutcome(ok=True, lines=tuple(lines), draft={f"accounts.{account}.email": email})


def _feature_account(ctx: SetupContext, feature: str) -> str | None:
    """The account a drafted feature uses, or None when the feature is off."""
    section = ctx.draft.get(feature)
    if not isinstance(section, Mapping):
        return None
    account = section.get("account", _DEFAULT_ACCOUNT[feature])
    return account if isinstance(account, str) else None


async def feature_options(ctx: SetupContext) -> tuple[Option, ...]:
    """The calendar, chat and tasks; chosen where the draft has them on this account."""
    account = _account(ctx)
    return tuple(
        Option(
            FEATURE_LABELS[feature],
            feature,
            selected=account is not None and _feature_account(ctx, feature) == account,
        )
        for feature in FEATURES
    )


async def apply_features(ctx: SetupContext) -> StepOutcome:
    """Chosen features move to this account; features of this account left unchosen go."""
    account = _account(ctx)
    if account is None:
        return _no_account()
    chosen = ctx.inputs.get("chosen")
    picked = {item for item in chosen if item in FEATURES} if isinstance(chosen, list) else set()
    if not picked:
        none = Message("google.setup.features.none_chosen")
        return StepOutcome(ok=False, lines=(Check.from_message(FEATURES_NAME, False, none),))
    draft: dict[str, Any] = {}
    for feature in FEATURES:
        if feature in picked:
            draft[f"{feature}.account"] = account
        elif _feature_account(ctx, feature) == account:
            draft[feature] = None
    return StepOutcome(ok=True, draft=draft)


@dataclass(frozen=True)
class _Pending:
    """What `finish_consent` gets back: the flow (it holds the PKCE verifier) and the request."""

    flow: Any
    account: GoogleAccountName
    email: str
    scopes: tuple[str, ...]


def _consent_line(ok: bool, message: Message) -> Check:
    return Check.from_message(CONSENT_NAME, ok, message)


async def start_consent(ctx: SetupContext, redirect_uri: str, state: str) -> OAuthBegin:
    """The consent URL for this account's scopes (from the drafted features), with the account's
    address as the login hint."""
    account = _account(ctx)
    if account is None:
        raise SourceFailure(ErrorKind.CONFIG, NO_ACCOUNT_MESSAGE)
    try:
        google = GoogleSection.model_validate(dict(ctx.draft))
    except ValidationError:
        raise SourceFailure(ErrorKind.CONFIG, DRAFT_INVALID_MESSAGE) from None
    if account not in google.accounts or not topics_using(google, account):
        raise SourceFailure(ErrorKind.CONFIG, DRAFT_INVALID_MESSAGE)
    client_file = paths.google_client_file(account)
    if not await asyncio.to_thread(client_file_ready, client_file):
        raise SourceFailure(ErrorKind.CONFIG, CLIENT_NEEDED_MESSAGE)
    email = google.accounts[account].email
    # The token file is live before the save: it keeps the scopes the saved config needs too, so
    # the running topics of this account do not lose theirs.
    saved = ctx.config if isinstance(ctx.config, GoogleSection) else None
    scopes = required_scopes(google, account)
    scopes += tuple(s for s in required_scopes(saved, account) if s not in scopes)
    flow = await asyncio.to_thread(_flow, client_file, scopes, redirect_uri)
    url, _ = flow.authorization_url(
        access_type="offline", prompt="consent", login_hint=email, state=state
    )
    return OAuthBegin(url=url, pending=_Pending(flow, account, email, scopes))


def _flow(client_file: Path, scopes: Sequence[str], redirect_uri: str) -> Any:
    try:
        return Flow.from_client_secrets_file(
            str(client_file),
            scopes=list(scopes),
            redirect_uri=redirect_uri,
            autogenerate_code_verifier=True,
        )
    except (ValueError, OSError):
        raise SourceFailure(ErrorKind.CONFIG, CLIENT_INVALID_MESSAGE) from None


async def finish_consent(
    ctx: SetupContext, pending: object, query: Mapping[str, str]
) -> StepOutcome:
    """The code for tokens (in a thread), the checks of `auth google`, then the token file."""
    denied = StepOutcome(ok=False, lines=(_consent_line(False, Message("check.oauth_denied")),))
    if not isinstance(pending, _Pending):
        return denied
    code = query.get("code")
    if not code:
        return denied
    try:
        credentials = await asyncio.to_thread(_fetch, pending.flow, code)
    except (OAuth2Error, OSError) as exc:  # requests' errors are OSErrors too
        failed = Message("google.setup.consent.failed", {"error": type(exc).__name__})
        return StepOutcome(ok=False, lines=(_consent_line(False, failed),))
    consent = check_consent(credentials, pending.scopes, pending.email)
    problem: Message | None = None
    match consent.problem:
        case "no_refresh_token":
            problem = Message("google.setup.consent.no_refresh_token")
        case "missing_scopes":
            names = [scope.rsplit("/", 1)[-1] for scope in consent.missing]
            problem = Message("google.setup.consent.missing_scopes", {"scopes": names})
        case "no_identity":
            problem = Message("google.setup.consent.no_identity")
        case "other_email":
            params = {"email": consent.email or "", "expected": pending.email}
            problem = Message("google.setup.consent.other_email", params)
    if problem is not None:
        return StepOutcome(ok=False, lines=(_consent_line(False, problem),))
    assert consent.info is not None  # no problem: the token file's content
    token_file = paths.google_token_file(pending.account)
    try:
        await asyncio.to_thread(write_token_file, token_file, consent.info)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        unwritten = Message(
            "google.setup.consent.token_write", {"path": str(token_file), "reason": reason}
        )
        return StepOutcome(ok=False, lines=(_consent_line(False, unwritten),))
    saved = Message("google.setup.consent.saved", {"email": pending.email, "path": str(token_file)})
    return StepOutcome(ok=True, lines=(_consent_line(True, saved),))


def _fetch(flow: Any, code: str) -> Any:
    # Partial consent ends in `check_consent`, not in an oauthlib exception.
    with relaxed_token_scope():
        flow.fetch_token(code=code, timeout=TOKEN_TIMEOUT_S)
    return flow.credentials


GOOGLE_SETUP = SetupSpec(
    steps=(
        InfoStep("project", links=(Link("google.setup.project.link", PROJECT_URL),)),
        InfoStep(
            "apis",
            links=tuple(
                Link(f"google.setup.apis.{feature}", url) for feature, url in API_URLS.items()
            ),
        ),
        InfoStep("chat_app", links=(Link("google.setup.chat_app.link", CHAT_APP_URL),)),
        InfoStep("consent_screen", links=(Link("google.setup.consent_screen.link", AUDIENCE_URL),)),
        InfoStep("client", links=(Link("google.setup.client.link", CLIENTS_URL),)),
        FormStep(
            "account",
            inputs=(
                Input("account", "select", options=ACCOUNTS, keep=True),
                Input("email", "text"),
                Input("client_json", "textarea", upload=True),
            ),
            submit=submit_account,
        ),
        ChooseStep("features", feature_options, multiple=True, apply=apply_features),
        OAuthStep("consent", start_consent, finish_consent),
        SaveStep("save"),
    )
)
