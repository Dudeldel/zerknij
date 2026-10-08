"""Syntetyczny plik tokenu Google i atrapa odświeżania dla testów."""

import threading
from datetime import UTC, datetime, timedelta
from typing import Any

from google.oauth2.credentials import Credentials

from deskstation.integrations.google_auth import SCOPE_CALENDAR, SCOPES_IDENTITY

EMAIL = "a@example.com"
OLD_TOKEN = "ya29.syntetyczny-access"
REFRESH_TOKEN = "1//syntetyczny-refresh"
CLIENT_SECRET = "syntetyczny-sekret"


def expiry(delta: timedelta) -> str:
    """Czas wygaśnięcia w formacie `Credentials.to_json()`, przesunięty o `delta` od teraz."""
    return (datetime.now(UTC) + delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def token_info(**overrides: Any) -> dict[str, Any]:
    """Treść pliku tokenu konta `work` z ważnym przez godzinę tokenem i zakresem kalendarza."""
    info: dict[str, Any] = {
        "token": OLD_TOKEN,
        "refresh_token": REFRESH_TOKEN,
        "token_uri": "https://oauth2.googleapis.com/token",
        "client_id": "123-abc.apps.googleusercontent.com",
        "client_secret": CLIENT_SECRET,
        "scopes": sorted([*SCOPES_IDENTITY, SCOPE_CALENDAR]),
        "expiry": expiry(timedelta(hours=1)),
        "email": EMAIL,
        "sub": "1234567890",
    }
    info.update(overrides)
    return info


class FakeRefresh:
    """Atrapa odświeżenia: ustawia nowy token na godzinę albo rzuca `error`."""

    def __init__(self, error: Exception | None = None, gate: threading.Event | None = None) -> None:
        self.calls = 0
        self.error = error
        self.gate = gate

    def __call__(self, credentials: Credentials) -> None:
        self.calls += 1
        if self.gate is not None:
            self.gate.wait(timeout=5)
        if self.error is not None:
            raise self.error
        credentials.token = f"ya29.odswiezony-{self.calls}"
        credentials.expiry = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=1)
