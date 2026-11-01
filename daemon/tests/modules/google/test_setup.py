"""The settings panel's Google wizard: client JSON, account, features and the OAuth consent (no
browser and no network: the consent's token exchange is a fake flow)."""

import dataclasses
import json
import stat
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from oauthlib.oauth2 import InvalidGrantError
from structlog.testing import capture_logs

from tests.helpers.setup_context import setup_context
from tests.modules.google.test_login import (
    CLIENT_SECRET,
    REFRESH_TOKEN,
    SECRETS,
    WORK_EMAIL,
    WORK_SCOPES,
    credentials,
)
from zerknij import paths
from zerknij.core.errors import SourceFailure
from zerknij.core.setup import (
    ChooseStep,
    FormStep,
    InfoStep,
    Input,
    OAuthStep,
    SaveStep,
    SetupContext,
    StepOutcome,
)
from zerknij.modules.google import MODULE
from zerknij.modules.google.auth import (
    SCOPE_TASKS,
    ClientJsonError,
    parse_client_json,
    read_token_file,
)
from zerknij.modules.google.config import GoogleSection
from zerknij.modules.google.setup import (
    CLIENT_NEEDED_MESSAGE,
    DRAFT_INVALID_MESSAGE,
    GOOGLE_SETUP,
    NO_ACCOUNT_MESSAGE,
    apply_features,
    feature_options,
    finish_consent,
    start_consent,
    submit_account,
)
from zerknij.platform import private_files

CLIENT_ID = "123-abc.apps.googleusercontent.com"
REDIRECT = "http://127.0.0.1:18765/settings/oauth/callback"
STATE = "stan-z-panelu"


def client_json(kind: str = "installed", **changes: Any) -> str:
    client = {
        "client_id": CLIENT_ID,
        "project_id": "zerknij-test",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_secret": CLIENT_SECRET,
        "redirect_uris": ["http://localhost"],
        **changes,
    }
    return json.dumps({kind: {key: value for key, value in client.items() if value is not None}})


@pytest.fixture(autouse=True)
def config_dir(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "config"
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(path))
    return path


def ctx(**fields: Any) -> SetupContext:
    return setup_context("google", **fields)


def lines_text(outcome: StepOutcome) -> str:
    return json.dumps([dataclasses.asdict(line) for line in outcome.lines], ensure_ascii=False)


def codes(outcome: StepOutcome) -> list[tuple[bool, str]]:
    return [(line.ok, line.code) for line in outcome.lines]


def saved_client(account: str = "work") -> Path:
    path = paths.google_client_file(account)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(client_json(), encoding="utf-8")
    private_files.restrict(path)
    return path


# --- the manifest ---------------------------------------------------------------------------------


def test_manifest_has_the_wizard() -> None:
    assert MODULE.setup is GOOGLE_SETUP
    steps = GOOGLE_SETUP.steps
    assert [(type(step), step.key) for step in steps] == [
        (InfoStep, "project"),
        (InfoStep, "apis"),
        (InfoStep, "chat_app"),
        (InfoStep, "consent_screen"),
        (InfoStep, "client"),
        (FormStep, "account"),
        (ChooseStep, "features"),
        (OAuthStep, "consent"),
        (SaveStep, "save"),
    ]
    account = steps[5]
    assert isinstance(account, FormStep)
    assert account.inputs == (
        Input("account", "select", options=("work", "private"), keep=True),
        Input("email", "text"),
        Input("client_json", "textarea", upload=True),
    )


# --- the client JSON ------------------------------------------------------------------------------


def test_a_desktop_client_is_accepted() -> None:
    assert parse_client_json(client_json()).client_id == CLIENT_ID


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("nie json", "invalid"),
        ("[]", "invalid"),
        ("{}", "invalid"),
        (client_json("web"), "web"),
        (client_json(client_secret=None), "invalid"),
        (client_json(client_id=""), "invalid"),
        (client_json(token_uri=7), "invalid"),
        (client_json(redirect_uris=["https://example.com/cb"]), "invalid"),
        (client_json(redirect_uris=None), "invalid"),
    ],
)
def test_a_client_json_that_is_not_a_desktop_client(text: str, problem: str) -> None:
    with pytest.raises(ClientJsonError) as error:
        parse_client_json(text)
    assert error.value.problem == problem
    assert CLIENT_SECRET not in str(error.value)


# --- the account step -----------------------------------------------------------------------------


async def test_account_writes_the_client_file_with_mode_600() -> None:
    inputs = {"account": "work", "email": f" {WORK_EMAIL} ", "client_json": client_json()}
    outcome = await submit_account(ctx(inputs=inputs))
    assert outcome.ok
    assert outcome.draft == {"accounts.work.email": WORK_EMAIL}
    client = paths.google_client_file("work")
    assert private_files.has_mode(client, 0o600)
    if sys.platform == "linux":  # Windows: the directory keeps its inherited ACL
        assert stat.S_IMODE(client.parent.stat().st_mode) == 0o700
    assert json.loads(client.read_text(encoding="utf-8"))["installed"]["client_id"] == CLIENT_ID
    assert codes(outcome) == [(True, "google.setup.account.client_saved")]
    assert CLIENT_SECRET not in lines_text(outcome)


async def test_account_keeps_the_saved_address_and_client() -> None:
    saved_client("private")
    draft = {"accounts": {"private": {"email": "jan@example.org"}}}
    outcome = await submit_account(ctx(draft=draft, inputs={"account": "private"}))
    assert outcome.ok
    assert outcome.draft == {"accounts.private.email": "jan@example.org"}
    assert codes(outcome) == [(True, "google.setup.account.client_kept")]


async def test_account_problems() -> None:
    assert codes(await submit_account(ctx(inputs={"email": WORK_EMAIL}))) == [
        (False, "google.setup.no_account")
    ]
    bad = await submit_account(ctx(inputs={"account": "work", "email": "nie-adres"}))
    assert codes(bad) == [(False, "google.setup.account.bad_email")]
    no_client = await submit_account(ctx(inputs={"account": "work", "email": WORK_EMAIL}))
    assert codes(no_client) == [(False, "google.setup.account.client_needed")]
    web = {"account": "work", "email": WORK_EMAIL, "client_json": client_json("web")}
    assert codes(await submit_account(ctx(inputs=web))) == [
        (False, "google.setup.account.client_web")
    ]
    assert not paths.google_client_file("work").exists()


async def test_a_saved_client_with_a_wide_mode_is_not_used() -> None:
    client = saved_client()
    content = client.read_bytes()
    client.unlink()
    client.write_bytes(content)  # Linux: the umask's 0644; Windows: the directory's ACL
    assert not private_files.is_private(client)
    outcome = await submit_account(ctx(inputs={"account": "work", "email": WORK_EMAIL}))
    assert codes(outcome) == [(False, "google.setup.account.client_needed")]


# --- the features step ----------------------------------------------------------------------------


async def test_features_chosen_where_the_draft_has_them_on_this_account() -> None:
    # `tasks` without `account` uses its default (private); `chat` is on work.
    draft = {"chat": {"account": "work"}, "tasks": {}}
    work = await feature_options(ctx(draft=draft, inputs={"account": "work"}))
    assert [(option.value, option.selected) for option in work] == [
        ("calendar", False),
        ("chat", True),
        ("tasks", False),
    ]
    private = await feature_options(ctx(draft=draft, inputs={"account": "private"}))
    assert [option.selected for option in private] == [False, False, True]


async def test_features_move_to_this_account_and_unticked_ones_go() -> None:
    draft = {"calendar": {"account": "work", "remind_minutes": [5]}, "chat": {"account": "work"}}
    inputs = {"account": "private", "chosen": ["calendar", "tasks"]}
    outcome = await apply_features(ctx(draft=draft, inputs=inputs))
    assert outcome.ok
    # Chat stays on the other account; the calendar keeps its other settings.
    assert outcome.draft == {"calendar.account": "private", "tasks.account": "private"}
    inputs = {"account": "work", "chosen": ["chat"]}
    outcome = await apply_features(ctx(draft=draft, inputs=inputs))
    assert outcome.draft == {"chat.account": "work", "calendar": None}


async def test_features_need_one_and_an_account() -> None:
    none = await apply_features(ctx(inputs={"account": "work", "chosen": ["sms"]}))
    assert codes(none) == [(False, "google.setup.features.none_chosen")]
    assert codes(await apply_features(ctx(inputs={"chosen": ["chat"]}))) == [
        (False, "google.setup.no_account")
    ]


# --- the consent ----------------------------------------------------------------------------------

DRAFT = {"accounts": {"work": {"email": WORK_EMAIL}}, "calendar": {}, "chat": {"account": "work"}}


async def begin(draft: dict[str, Any] = DRAFT) -> Any:
    return await start_consent(ctx(draft=draft, inputs={"account": "work"}), REDIRECT, STATE)


async def test_consent_url_asks_for_this_accounts_scopes() -> None:
    saved_client()
    begun = await begin()
    url = urlsplit(begun.url)
    query = {key: values[0] for key, values in parse_qs(url.query).items()}
    assert (url.scheme, url.netloc) == ("https", "accounts.google.com")
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT
    assert query["state"] == STATE
    assert query["login_hint"] == WORK_EMAIL
    assert (query["access_type"], query["prompt"]) == ("offline", "consent")
    assert query["code_challenge_method"] == "S256" and query["code_challenge"]
    assert query["scope"].split() == WORK_SCOPES
    assert CLIENT_SECRET not in begun.url
    assert CLIENT_SECRET not in repr(begun)


async def test_consent_keeps_the_scopes_the_saved_config_needs() -> None:
    # The token is live before the save: tasks, saved on work, keep their scope even when the
    # draft takes them off this account.
    saved_client()
    saved = GoogleSection.model_validate(
        {"accounts": {"work": {"email": WORK_EMAIL}}, "tasks": {"account": "work"}}
    )
    context = ctx(draft=DRAFT, config=saved, inputs={"account": "work"})
    begun = await start_consent(context, REDIRECT, STATE)
    scope = parse_qs(urlsplit(begun.url).query)["scope"][0].split()
    assert scope == [*WORK_SCOPES, SCOPE_TASKS]
    assert begun.pending.scopes == (*WORK_SCOPES, SCOPE_TASKS)


@pytest.mark.parametrize(
    ("draft", "inputs", "message"),
    [
        (DRAFT, {}, NO_ACCOUNT_MESSAGE),
        (
            {"accounts": {"work": {"email": "zły"}}, "chat": {}},
            {"account": "work"},
            DRAFT_INVALID_MESSAGE,
        ),
        ({"accounts": {"work": {"email": WORK_EMAIL}}}, {"account": "work"}, DRAFT_INVALID_MESSAGE),
        (DRAFT, {"account": "private"}, DRAFT_INVALID_MESSAGE),
    ],
)
async def test_consent_cannot_start(
    draft: dict[str, Any], inputs: dict[str, Any], message: str
) -> None:
    saved_client()
    with pytest.raises(SourceFailure) as error:
        await start_consent(ctx(draft=draft, inputs=inputs), REDIRECT, STATE)
    assert error.value.message == message


async def test_consent_needs_the_client_file() -> None:
    with pytest.raises(SourceFailure) as error:
        await begin()
    assert error.value.message == CLIENT_NEEDED_MESSAGE


class FakeFlow:
    """The flow's token exchange: `credentials` after `fetch_token`, or an error."""

    def __init__(self, result: Any) -> None:
        self.result = result
        self.codes: list[str] = []

    def fetch_token(self, *, code: str, timeout: float) -> None:
        assert timeout <= 20  # gives up before the engine's 30 s
        self.codes.append(code)
        if isinstance(self.result, BaseException):
            raise self.result

    @property
    def credentials(self) -> Any:
        return self.result


async def finish(result: Any, query: dict[str, str] | None = None) -> tuple[StepOutcome, Any]:
    saved_client()
    pending = dataclasses.replace((await begin()).pending, flow=FakeFlow(result))
    with capture_logs() as logs:
        outcome = await finish_consent(ctx(), pending, query or {"code": "4/kod", "state": STATE})
    text = lines_text(outcome) + json.dumps(logs, default=str)
    assert not any(secret in text for secret in (*SECRETS, "4/kod"))
    return outcome, pending.flow


async def test_consent_writes_the_token_file() -> None:
    outcome, flow = await finish(credentials())
    assert flow.codes == ["4/kod"]
    assert outcome.ok
    assert codes(outcome) == [(True, "google.setup.consent.saved")]
    token = paths.google_token_file("work")
    assert private_files.has_mode(token, 0o600)
    info = read_token_file(token)
    assert (info["email"], info["sub"], info["refresh_token"]) == (
        "Jan.Kowalski@Example.com",
        "1234567890",
        REFRESH_TOKEN,
    )


@pytest.mark.parametrize(
    ("result", "code"),
    [
        (credentials(refresh_token=None), "google.setup.consent.no_refresh_token"),
        (credentials(granted=WORK_SCOPES[:3]), "google.setup.consent.missing_scopes"),
        (credentials(claims={"aud": "x"}), "google.setup.consent.no_identity"),
        (
            credentials(claims={"email": "ktos@example.com", "sub": "1"}),
            "google.setup.consent.other_email",
        ),
        (InvalidGrantError(description=f"zły kod {REFRESH_TOKEN}"), "google.setup.consent.failed"),
        (OSError("połączenie"), "google.setup.consent.failed"),
    ],
)
async def test_consent_problems_write_nothing(result: Any, code: str) -> None:
    outcome, _ = await finish(result)
    assert codes(outcome) == [(False, code)]
    assert not paths.google_token_file("work").exists()


async def test_missing_scopes_are_named_without_their_urls() -> None:
    outcome, _ = await finish(credentials(granted=WORK_SCOPES[:3]))
    (line,) = outcome.lines
    assert line.params["scopes"] == tuple(scope.rsplit("/", 1)[-1] for scope in WORK_SCOPES[3:])


async def test_a_callback_without_a_code_is_denied() -> None:
    outcome, flow = await finish(credentials(), {"state": STATE})
    assert codes(outcome) == [(False, "check.oauth_denied")]
    assert flow.codes == []
