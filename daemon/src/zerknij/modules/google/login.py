"""`zerknij auth google --account <account>`: OAuth consent and saving the token (spec §4.3, §4.4,
§14).

The output never contains an access token, refresh token or `client_secret`. Error messages do not
quote the Google server's response, only the exception class name.
"""

import argparse
import base64
import json
import os
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, get_args

from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError
from oauthlib.oauth2 import AccessDeniedError, OAuth2Error

from zerknij import paths
from zerknij.core.modules import CommandContext, CommandSpec, ModuleConfigError
from zerknij.modules.google.auth import (
    required_scopes,
    topics_using,
    write_token_file,
)
from zerknij.modules.google.config import GOOGLE_SECTION, GoogleAccountName
from zerknij.platform import private_files

CONSENT_TIMEOUT_S = 300
PERMISSIONS_URL = "https://myaccount.google.com/permissions"
RELAX_SCOPE_ENV = "OAUTHLIB_RELAX_TOKEN_SCOPE"
PROMPT_MESSAGE = "Otwieram przeglądarkę. Jeśli się nie otworzyła, wejdź na ten adres:\n{url}"
# The library sends this page as text/plain without a character encoding, so ASCII only.
SUCCESS_MESSAGE = "Zerknij: zgoda zapisana. Wynik jest w terminalu, mozesz zamknac te karte."

FlowFactory = Callable[[Path, Sequence[str]], Any]


def _fail(message: str, code: int = 1) -> int:
    print(message, file=sys.stderr)
    return code


# One relaxed exchange at a time: the wizard runs them in worker threads, and the variable is
# process-wide.
_RELAX_LOCK = threading.Lock()


@contextmanager
def relaxed_token_scope() -> Iterator[None]:
    """Partial consent does not end with an oauthlib exception; we check the granted scopes
    ourselves.
    """
    with _RELAX_LOCK:
        previous = os.environ.get(RELAX_SCOPE_ENV)
        os.environ[RELAX_SCOPE_ENV] = "1"
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop(RELAX_SCOPE_ENV, None)
            else:
                os.environ[RELAX_SCOPE_ENV] = previous


def _id_token_claims(id_token: object) -> dict[str, Any] | None:
    """ID token content without signature verification: it came straight from the token server
    over TLS.
    """
    if not isinstance(id_token, str):
        return None
    parts = id_token.split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    try:
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except ValueError:  # binascii.Error, JSONDecodeError and UnicodeDecodeError
        return None
    return claims if isinstance(claims, dict) else None


def _granted(credentials: Any) -> list[str]:
    granted = credentials.granted_scopes
    if isinstance(granted, str):
        return granted.split()
    return [scope for scope in granted or () if isinstance(scope, str)]


def _non_empty_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


ConsentProblem = Literal["no_refresh_token", "missing_scopes", "no_identity", "other_email"]


@dataclass(frozen=True)
class ConsentResult:
    """What a finished consent gave: `problem` is None when the token can be saved (`info`).

    `missing`: the requested scopes not granted (`missing_scopes`); `email`: the signed-in
    address (also for `other_email`).
    """

    problem: ConsentProblem | None
    missing: tuple[str, ...] = ()
    email: str | None = None
    info: dict[str, Any] | None = None


def check_consent(credentials: Any, scopes: Sequence[str], expected_email: str) -> ConsentResult:
    """The checks of a consent (`auth google` and the panel's wizard): a refresh token, every
    requested scope granted, an ID token with the address and the account id, the address equal
    to `expected_email`. With no problem, `info` is the token file's content."""
    if not credentials.refresh_token:
        return ConsentResult("no_refresh_token")
    granted = _granted(credentials)
    missing = tuple(scope for scope in scopes if scope not in granted)
    if missing:
        return ConsentResult("missing_scopes", missing=missing)
    claims = _id_token_claims(credentials.id_token) or {}
    email = _non_empty_str(claims.get("email"))
    subject = _non_empty_str(claims.get("sub"))
    if email is None or subject is None:
        return ConsentResult("no_identity")
    if email.casefold() != expected_email.casefold():
        return ConsentResult("other_email", email=email)
    info = json.loads(credentials.to_json())
    info["scopes"] = sorted(set(granted))
    info["email"] = email
    info["sub"] = subject
    return ConsentResult(None, email=email, info=info)


def auth_google(
    account: GoogleAccountName,
    ctx: CommandContext,
    *,
    flow_factory: FlowFactory = InstalledAppFlow.from_client_secrets_file,
) -> int:
    """OAuth consent for an account and saving the token; returns the exit code."""
    retry = f"Uruchom ponownie: zerknij auth google --account {account}"
    config_file = paths.config_file()
    try:
        config = ctx.load_config()
    except ModuleConfigError as exc:
        return _fail(str(exc), 2)
    google = config.section(GOOGLE_SECTION)
    if google is None or account not in google.accounts:
        return _fail(f"{config_file}: brak google.accounts.{account} (wzór: docs/setup.md)", 2)
    topics = topics_using(google, account)
    if not topics:
        return _fail(
            f"{config_file}: żaden z tematów calendar, chat, tasks nie używa konta {account}; "
            f"dodaj google.calendar, google.chat lub google.tasks z account: {account}",
            2,
        )
    expected_email = google.accounts[account].email

    client_file = paths.google_client_file(account)
    try:
        correct = private_files.has_mode(client_file, 0o600)
        permissions = "" if correct else private_files.describe(client_file)
    except FileNotFoundError:
        return _fail(
            f"Brak pliku klienta OAuth {client_file}. Pobierz JSON klienta typu Desktop app "
            "z konsoli Google Cloud i zapisz go pod tą ścieżką z dostępem tylko dla właściciela "
            "(docs/setup.md)."
        )
    except OSError as exc:
        return _fail(f"{client_file}: nie można odczytać pliku ({exc.strerror})")
    if not correct:
        return _fail(
            f"{client_file} ma uprawnienia {permissions}; wymagane {private_files.required()}: "
            f"{private_files.fix_hint(client_file)}"
        )

    scopes = required_scopes(google, account)
    try:
        flow = flow_factory(client_file, list(scopes))
    except (ValueError, OSError) as exc:
        return _fail(
            f"{client_file} nie jest poprawnym plikiem klienta OAuth typu Desktop app "
            f"({type(exc).__name__}); pobierz go ponownie (docs/setup.md)."
        )

    try:
        with relaxed_token_scope():
            # Any: the `Credentials` methods (e.g. to_json) have no type annotations.
            credentials: Any = flow.run_local_server(
                host="127.0.0.1",
                port=0,
                open_browser=True,
                timeout_seconds=CONSENT_TIMEOUT_S,
                login_hint=expected_email,
                prompt="consent",
                access_type="offline",
                authorization_prompt_message=PROMPT_MESSAGE,
                success_message=SUCCESS_MESSAGE,
            )
    except WSGITimeoutError:
        return _fail(f"Brak odpowiedzi z przeglądarki w 5 min; nic nie zapisano. {retry}")
    except AccessDeniedError:
        return _fail(f"Odmówiono zgody w przeglądarce; nic nie zapisano. {retry}")
    except OAuth2Error as exc:
        return _fail(
            f"Logowanie nie powiodło się ({type(exc).__name__}); nic nie zapisano. {retry}"
        )
    except OSError as exc:  # also requests exceptions (they inherit from OSError)
        return _fail(f"Błąd połączenia podczas logowania ({type(exc).__name__}); {retry}")
    except KeyboardInterrupt:
        return _fail("Przerwano; nic nie zapisano.")

    consent = check_consent(credentials, scopes, expected_email)
    match consent.problem:
        case "no_refresh_token":
            return _fail(
                "Google nie zwrócił refresh tokenu. Usuń dostęp aplikacji Zerknij na "
                f"{PERMISSIONS_URL} i powtórz logowanie. {retry}"
            )
        case "missing_scopes":
            lines = "\n".join(f"  - {scope}" for scope in consent.missing)
            return _fail(
                f"Nie przyznano wszystkich uprawnień, nic nie zapisano. Brakuje:\n{lines}\n"
                f"Na ekranie zgody zaznacz wszystkie uprawnienia. {retry}"
            )
        case "no_identity":
            return _fail(f"Google nie zwrócił tokenu ID z adresem i identyfikatorem konta. {retry}")
        case "other_email":
            return _fail(
                f"Zalogowano jako {consent.email}, a google.accounts.{account}.email to "
                f"{expected_email}. Nic nie zapisano. Wybierz właściwe konto w przeglądarce "
                f"albo popraw config. {retry}"
            )
    info, email = consent.info, consent.email
    assert info is not None and email is not None  # no problem: both set
    token_file = paths.google_token_file(account)
    try:
        write_token_file(token_file, info)
    except OSError as exc:
        return _fail(f"{token_file}: nie można zapisać tokenu ({exc.strerror})")

    refresh_commands = "\n".join(
        f"  uv run zerknij action source.refresh '{json.dumps({'topic': topic})}'"
        for topic in topics
    )
    print(
        f"Zapisano token konta {account} ({email}) w {token_file}.\n"
        "Działający daemon weźmie go przy najbliższym odczycie tematu, a od razu po:\n"
        f"{refresh_commands}"
    )
    return 0


def _configure_auth_google(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--account", required=True, choices=get_args(GoogleAccountName))


def run_auth_google(args: argparse.Namespace, ctx: CommandContext) -> int:
    """`zerknij auth google --account <account>`."""
    return auth_google(args.account, ctx)


AUTH_GOOGLE_COMMAND = CommandSpec(
    name="google",
    help="zgoda OAuth konta Google i zapis tokenu",
    configure=_configure_auth_google,
    run=run_auth_google,
    parent="auth",
)
