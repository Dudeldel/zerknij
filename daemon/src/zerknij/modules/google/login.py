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
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, get_args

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


@contextmanager
def _relaxed_token_scope() -> Iterator[None]:
    """Partial consent does not end with an oauthlib exception; we check the granted scopes
    ourselves.
    """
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
            "z konsoli Google Cloud i zapisz go pod tą ścieżką z trybem 600 (docs/setup.md)."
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
        with _relaxed_token_scope():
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

    if not credentials.refresh_token:
        return _fail(
            "Google nie zwrócił refresh tokenu. Usuń dostęp aplikacji Zerknij na "
            f"{PERMISSIONS_URL} i powtórz logowanie. {retry}"
        )
    granted = _granted(credentials)
    missing = [scope for scope in scopes if scope not in granted]
    if missing:
        lines = "\n".join(f"  - {scope}" for scope in missing)
        return _fail(
            f"Nie przyznano wszystkich uprawnień, nic nie zapisano. Brakuje:\n{lines}\n"
            f"Na ekranie zgody zaznacz wszystkie uprawnienia. {retry}"
        )
    claims = _id_token_claims(credentials.id_token) or {}
    email = _non_empty_str(claims.get("email"))
    subject = _non_empty_str(claims.get("sub"))
    if email is None or subject is None:
        return _fail(f"Google nie zwrócił tokenu ID z adresem i identyfikatorem konta. {retry}")
    if email.casefold() != expected_email.casefold():
        return _fail(
            f"Zalogowano jako {email}, a google.accounts.{account}.email to {expected_email}. "
            f"Nic nie zapisano. Wybierz właściwe konto w przeglądarce albo popraw config. {retry}"
        )

    info = json.loads(credentials.to_json())
    info["scopes"] = sorted(set(granted))
    info["email"] = email
    info["sub"] = subject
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
