"""`zerknij auth google` with a fake OAuth flow (no browser and no network)."""

import base64
import datetime
import json
import os
import stat
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import WSGITimeoutError
from oauthlib.oauth2 import AccessDeniedError, InvalidGrantError

from zerknij import paths
from zerknij.cli import command_context
from zerknij.modules.google.auth import (
    SCOPE_CALENDAR,
    SCOPE_TASKS,
    SCOPES_CHAT,
    SCOPES_IDENTITY,
    read_token_file,
    write_token_file,
)
from zerknij.modules.google.login import auth_google, relaxed_token_scope
from zerknij.platform import private_files

ACCESS_TOKEN = "ya29.SYNTETYCZNY-ACCESS-TOKEN"
REFRESH_TOKEN = "1//SYNTETYCZNY-REFRESH-TOKEN"
CLIENT_SECRET = "GOCSPX-SYNTETYCZNY-SEKRET"
SECRETS = (ACCESS_TOKEN, REFRESH_TOKEN, CLIENT_SECRET)
WORK_EMAIL = "jan.kowalski@example.com"
WORK_SCOPES = [*SCOPES_IDENTITY, SCOPE_CALENDAR, *SCOPES_CHAT]
RELAX = "OAUTHLIB_RELAX_TOKEN_SCOPE"

CONFIG = f"""\
google:
  accounts:
    work: {{email: {WORK_EMAIL}}}
    private: {{email: jan@example.org}}
calendar:
  account: work
chat:
  account: work
tasks:
  account: private
"""


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def id_token(claims: dict[str, Any]) -> str:
    header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    return f"{header}.{b64(json.dumps(claims).encode())}.{b64(b'niepodpisany')}"


def credentials(
    *,
    refresh_token: str | None = REFRESH_TOKEN,
    granted: Sequence[str] | None = tuple(WORK_SCOPES),
    claims: dict[str, Any] | None = None,
    raw_id_token: str | None = None,
) -> Credentials:
    if claims is None:
        claims = {"email": "Jan.Kowalski@Example.com", "sub": "1234567890", "aud": "x"}
    result = Credentials(
        ACCESS_TOKEN,
        refresh_token=refresh_token,
        id_token=raw_id_token if raw_id_token is not None else id_token(claims),
        token_uri="https://oauth2.googleapis.com/token",
        client_id="123-abc.apps.googleusercontent.com",
        client_secret=CLIENT_SECRET,
        scopes=list(WORK_SCOPES),
        granted_scopes=None if granted is None else list(granted),
    )
    result.expiry = datetime.datetime(2026, 10, 1, 12, 0, 0)
    return result


class FakeFlow:
    def __init__(self, result: Credentials | BaseException) -> None:
        self.result = result
        self.kwargs: dict[str, Any] | None = None
        self.relax_during_call: str | None = None

    def run_local_server(self, **kwargs: Any) -> Credentials:
        self.kwargs = kwargs
        self.relax_during_call = os.environ.get(RELAX)
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


class FakeFactory:
    def __init__(self, result: Credentials | BaseException) -> None:
        self.flow = FakeFlow(result)
        self.calls: list[tuple[Path, list[str]]] = []

    def __call__(self, client_file: Path, scopes: Sequence[str]) -> FakeFlow:
        self.calls.append((client_file, list(scopes)))
        return self.flow


@pytest.fixture
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "cfg"
    (directory / "google").mkdir(parents=True, mode=0o700)
    (directory / "config.yaml").write_text(CONFIG, encoding="utf-8")
    for account in ("work", "private"):
        client = directory / "google" / f"client-{account}.json"
        client.write_text(json.dumps({"installed": {"client_secret": CLIENT_SECRET}}))
        private_files.restrict(client)
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(directory))
    monkeypatch.delenv(RELAX, raising=False)
    return directory


def assert_no_secrets(capsys: pytest.CaptureFixture[str]) -> str:
    captured = capsys.readouterr()
    output = captured.out + captured.err
    for secret in SECRETS:
        assert secret not in output
    return output


@pytest.mark.linux_only  # asserts the file mode too
def test_success_writes_token_file(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    factory = FakeFactory(credentials())
    assert auth_google("work", command_context(), flow_factory=factory) == 0
    output = assert_no_secrets(capsys)

    assert factory.calls == [(paths.google_client_file("work"), WORK_SCOPES)]
    kwargs = factory.flow.kwargs
    assert kwargs is not None
    message = kwargs.pop("authorization_prompt_message")
    success = kwargs.pop("success_message")
    assert "{url}" in message
    assert success.isascii() and success
    assert kwargs == {
        "host": "127.0.0.1",
        "port": 0,
        "open_browser": True,
        "timeout_seconds": 300,
        "login_hint": WORK_EMAIL,
        "prompt": "consent",
        "access_type": "offline",
    }
    assert factory.flow.relax_during_call == "1"
    assert RELAX not in os.environ

    token_file = paths.google_token_file("work")
    assert stat.S_IMODE(token_file.stat().st_mode) == 0o600
    info = read_token_file(token_file)
    assert info["token"] == ACCESS_TOKEN
    assert info["refresh_token"] == REFRESH_TOKEN
    assert info["client_secret"] == CLIENT_SECRET
    assert info["client_id"] == "123-abc.apps.googleusercontent.com"
    assert info["token_uri"] == "https://oauth2.googleapis.com/token"
    assert info["expiry"] == "2026-10-01T12:00:00Z"
    assert info["scopes"] == sorted(WORK_SCOPES)
    assert info["email"] == "Jan.Kowalski@Example.com"
    assert info["sub"] == "1234567890"

    assert str(token_file) in output
    assert "Jan.Kowalski@Example.com" in output
    assert """uv run zerknij action source.refresh '{"topic": "calendar"}'""" in output
    assert """uv run zerknij action source.refresh '{"topic": "chat"}'""" in output
    assert '"tasks"' not in output


def test_private_account_asks_for_tasks_scope(config_dir: Path) -> None:
    granted = [*SCOPES_IDENTITY, SCOPE_TASKS]
    factory = FakeFactory(
        credentials(granted=granted, claims={"email": "jan@example.org", "sub": "9"})
    )
    assert auth_google("private", command_context(), flow_factory=factory) == 0
    assert factory.calls == [(paths.google_client_file("private"), granted)]
    assert read_token_file(paths.google_token_file("private"))["scopes"] == sorted(granted)


def test_previous_relax_value_is_restored(
    config_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(RELAX, "0")
    factory = FakeFactory(WSGITimeoutError("timeout"))
    assert auth_google("work", command_context(), flow_factory=factory) == 1
    assert factory.flow.relax_during_call == "1"
    assert os.environ[RELAX] == "0"


MISSING = "https://www.googleapis.com/auth/chat.messages.readonly"


@pytest.mark.parametrize("existing", [False, True])
def test_partial_consent_writes_nothing(
    config_dir: Path, capsys: pytest.CaptureFixture[str], existing: bool
) -> None:
    token_file = paths.google_token_file("work")
    if existing:
        write_token_file(token_file, {"stary": "token"})
    before = token_file.read_bytes() if existing else None
    granted = [scope for scope in WORK_SCOPES if scope != MISSING]
    assert (
        auth_google(
            "work", command_context(), flow_factory=FakeFactory(credentials(granted=granted))
        )
        == 1
    )
    output = assert_no_secrets(capsys)
    assert MISSING in output
    assert "chat.spaces.readonly" not in output
    if existing:
        assert token_file.read_bytes() == before
    else:
        assert not token_file.exists()


def test_missing_granted_scopes_counts_as_partial_consent(
    config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        auth_google("work", command_context(), flow_factory=FakeFactory(credentials(granted=None)))
        == 1
    )
    assert MISSING in assert_no_secrets(capsys)
    assert not paths.google_token_file("work").exists()


def test_other_account_email(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    creds = credentials(claims={"email": "ktos@example.net", "sub": "1"})
    assert auth_google("work", command_context(), flow_factory=FakeFactory(creds)) == 1
    output = assert_no_secrets(capsys)
    assert (
        f"Zalogowano jako ktos@example.net, a google.accounts.work.email to {WORK_EMAIL}" in output
    )
    assert not paths.google_token_file("work").exists()


def test_missing_refresh_token(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        auth_google(
            "work", command_context(), flow_factory=FakeFactory(credentials(refresh_token=None))
        )
        == 1
    )
    assert "https://myaccount.google.com/permissions" in assert_no_secrets(capsys)
    assert not paths.google_token_file("work").exists()


@pytest.mark.parametrize(
    ("claims", "raw"),
    [
        ({"email": WORK_EMAIL}, None),
        ({"sub": "1"}, None),
        ({"email": WORK_EMAIL, "sub": ""}, None),
        (None, "bez-kropek"),
        (None, "a.!!!.c"),
        (None, f"a.{b64(b'[1, 2]')}.c"),
    ],
)
def test_missing_or_broken_id_token(
    config_dir: Path,
    capsys: pytest.CaptureFixture[str],
    claims: dict[str, Any] | None,
    raw: str | None,
) -> None:
    creds = credentials(claims=claims, raw_id_token=raw)
    assert auth_google("work", command_context(), flow_factory=FakeFactory(creds)) == 1
    assert "tokenu ID" in assert_no_secrets(capsys)
    assert not paths.google_token_file("work").exists()


def test_no_id_token_at_all(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    creds = credentials()
    creds._id_token = None
    assert auth_google("work", command_context(), flow_factory=FakeFactory(creds)) == 1
    assert "tokenu ID" in assert_no_secrets(capsys)


def test_browser_timeout(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        auth_google("work", command_context(), flow_factory=FakeFactory(WSGITimeoutError("x"))) == 1
    )
    assert "Brak odpowiedzi z przeglądarki w 5 min" in capsys.readouterr().err
    assert not paths.google_token_file("work").exists()


@pytest.mark.parametrize(
    "error",
    [
        AccessDeniedError(description="SERWER-TRESC"),
        InvalidGrantError(description="SERWER-TRESC"),
        ConnectionError("SERWER-TRESC"),
    ],
)
def test_oauth_errors_hide_server_text(
    config_dir: Path, capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    assert auth_google("work", command_context(), flow_factory=FakeFactory(error)) == 1
    output = assert_no_secrets(capsys)
    assert "SERWER-TRESC" not in output
    assert output.strip()
    assert not paths.google_token_file("work").exists()


@pytest.mark.linux_only  # Linux mode in the message
def test_client_file_with_wrong_mode(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = paths.google_client_file("work")
    client.chmod(0o644)
    factory = FakeFactory(credentials())
    assert auth_google("work", command_context(), flow_factory=factory) == 1
    assert f"chmod 600 {client}" in capsys.readouterr().err
    assert factory.calls == []


@pytest.mark.windows_only
def test_client_file_with_inherited_acl(
    config_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client = paths.google_client_file("work")
    plain = client.with_name("plain.json")
    plain.write_bytes(client.read_bytes())  # the directory's inherited ACL
    os.replace(plain, client)
    factory = FakeFactory(credentials())
    assert auth_google("work", command_context(), flow_factory=factory) == 1
    err = capsys.readouterr().err
    assert (
        f"{client} ma uprawnienia z dostępem dla innych (ACL); wymagane tylko dla właściciela"
        in err
    )
    assert f'icacls "{client}" /inheritance:r /grant:r ' in err
    assert factory.calls == []


def test_missing_client_file(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = paths.google_client_file("work")
    client.unlink()
    factory = FakeFactory(credentials())
    assert auth_google("work", command_context(), flow_factory=factory) == 1
    err = capsys.readouterr().err
    assert str(client) in err and "docs/setup.md" in err
    assert factory.calls == []


def test_broken_client_file(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def factory(client_file: Path, scopes: Sequence[str]) -> Any:
        raise ValueError(f"Client secrets must be for a web or installed app: {CLIENT_SECRET}")

    assert auth_google("work", command_context(), flow_factory=factory) == 1
    assert str(paths.google_client_file("work")) in assert_no_secrets(capsys)


def test_missing_account_in_config(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (config_dir / "config.yaml").write_text(
        "google:\n  accounts:\n    work: {email: a@example.com}\ncalendar: {}\n", encoding="utf-8"
    )
    factory = FakeFactory(credentials())
    assert auth_google("private", command_context(), flow_factory=factory) == 2
    assert "google.accounts.private" in capsys.readouterr().err
    assert factory.calls == []


def test_account_without_topics(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (config_dir / "config.yaml").write_text(
        "google:\n  accounts:\n    work: {email: a@example.com}\n", encoding="utf-8"
    )
    factory = FakeFactory(credentials())
    assert auth_google("work", command_context(), flow_factory=factory) == 2
    assert capsys.readouterr().err == (
        f"{config_dir / 'config.yaml'}: żaden z tematów calendar, chat, tasks nie używa konta work;"
        " dodaj google.calendar, google.chat lub google.tasks z account: work\n"
    )
    assert factory.calls == []


def test_config_error(config_dir: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (config_dir / "config.yaml").write_text("chat: {}\n", encoding="utf-8")
    assert auth_google("work", command_context(), flow_factory=FakeFactory(credentials())) == 2
    assert "chat.account" in capsys.readouterr().err


def test_relaxed_token_scope_lets_one_exchange_in_at_a_time() -> None:
    # The wizard's exchanges run in worker threads; the variable is process-wide.
    entered = threading.Event()
    release = threading.Event()
    seen: list[str | None] = []

    def first() -> None:
        with relaxed_token_scope():
            entered.set()
            release.wait(5)

    def second() -> None:
        with relaxed_token_scope():
            seen.append(os.environ.get(RELAX))

    one = threading.Thread(target=first)
    one.start()
    assert entered.wait(5)
    two = threading.Thread(target=second)
    two.start()
    two.join(0.2)
    assert two.is_alive()  # waits for the first
    release.set()
    one.join(5)
    two.join(5)
    assert seen == ["1"]
    assert os.environ.get(RELAX) is None
