"""Konto Google w daemonie: plik tokenu, odświeżanie i maskowanie sekretów (spec §4.3, §11).

Daemon tylko czyta plik tokenu (zapisuje go `deskstation auth google`). Plik jest wczytywany
ponownie, gdy się zmieni, więc nowy token działa bez restartu. Odświeżony access token żyje
tylko w pamięci. Problemy z plikiem i odświeżeniem to `SourceFailure` ze stałym komunikatem,
który wskazuje, jak to naprawić; treść odpowiedzi serwera tokenów trafia najwyżej do logu.
"""

import asyncio
import os
import stat
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

import requests
import structlog
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from deskstation.config import GoogleAccountName
from deskstation.core.errors import SourceFailure
from deskstation.core.topics import ErrorKind
from deskstation.integrations.google_auth import GoogleTokenError, read_token_file
from deskstation.integrations.http_client import TOTAL_TIMEOUT_S
from deskstation.logging_setup import masker

log = structlog.get_logger(__name__)

# (połączenie, odczyt) na każde zapytanie do serwera tokenów, jak spec §11 dla HTTP.
REFRESH_HTTP_TIMEOUT = (5, 10)

Refresh = Callable[[Credentials], None]
FileKey = tuple[int, int, int]


class _TimeoutRequest(Request):
    """`Request` z google-auth, który każdemu zapytaniu narzuca `REFRESH_HTTP_TIMEOUT`.

    `Credentials.refresh` nie przekazuje limitu czasu, a domyślny z google-auth to 120 s.
    """

    def __call__(
        self,
        url: str,
        method: str = "GET",
        body: Any = None,
        headers: Mapping[str, str] | None = None,
        timeout: object = None,
        **kwargs: Any,
    ) -> Any:
        return super().__call__(  # type: ignore[no-untyped-call]
            url, method=method, body=body, headers=headers, timeout=REFRESH_HTTP_TIMEOUT, **kwargs
        )


def default_refresh(session: requests.Session | None = None) -> Refresh:
    """Odświeżenie przez google-auth z jedną sesją `requests` (nowa, gdy nie podano)."""
    request = _TimeoutRequest(session)

    def refresh(credentials: Credentials) -> None:
        credentials.refresh(request)  # type: ignore[no-untyped-call]

    return refresh


def _is_invalid_grant(exc: RefreshError) -> bool:
    details = exc.args[1] if len(exc.args) > 1 else None
    if isinstance(details, Mapping):
        return details.get("error") == "invalid_grant"
    texts = (arg for arg in exc.args[:2] if isinstance(arg, str))
    return any(text.startswith("invalid_grant") for text in texts)


class GoogleAccount:
    """Jedno konto Google (`work` albo `private`), wspólne dla wszystkich jego tematów."""

    def __init__(
        self,
        name: GoogleAccountName,
        email: str,
        token_path: Path,
        *,
        refresh: Refresh | None = None,
        refresh_timeout_s: float = TOTAL_TIMEOUT_S,
    ) -> None:
        self.name: GoogleAccountName = name
        self._email = email
        self._token_path = token_path
        self._refresh = refresh if refresh is not None else default_refresh()
        self._refresh_timeout_s = refresh_timeout_s
        self._file_key: FileKey | None = None
        self._info: dict[str, Any] | None = None
        self._credentials: Credentials | None = None
        # Token odrzucony przez API (`invalidate`): następne `access_token` go odświeży.
        self._rejected_token: str | None = None
        self._refresh_task: asyncio.Task[None] | None = None
        self._refresh_for: Credentials | None = None

    @property
    def sub(self) -> str:
        sub = self._info.get("sub") if self._info is not None else None
        if not isinstance(sub, str) or not sub:
            raise self._auth_failure("brak identyfikatora użytkownika w tokenie")
        return sub

    @property
    def granted_scopes(self) -> frozenset[str]:
        if self._info is None:
            return frozenset()
        return frozenset(self._info["scopes"])

    def invalidate(self) -> None:
        """Wymusza odświeżenie przy następnym `access_token` (np. po HTTP 401)."""
        if self._credentials is not None:
            self._rejected_token = self._credentials.token

    async def access_token(self, scopes: Collection[str]) -> str:
        """Ważny access token z zakresami `scopes`; odświeża go, gdy trzeba."""
        credentials = self._checked_credentials(scopes)
        try:
            async with asyncio.timeout(self._refresh_timeout_s):
                while True:
                    task = self._refresh_task
                    if task is None:
                        if not self._needs_refresh(credentials):
                            break
                        task = self._start_refresh(credentials)
                    own = self._refresh_for is credentials
                    try:
                        await asyncio.shield(task)
                    except Exception:
                        if own:
                            raise
                    # Odświeżenie poprzedniego pliku tokenu nie dotyczy `credentials`:
                    # po nim kolejne okrążenie sprawdza i w razie potrzeby odświeża nasze.
                    if own:
                        break
        except TimeoutError:
            raise SourceFailure(
                ErrorKind.NETWORK, f"Google ({self.name}): przekroczono czas odświeżania tokenu"
            ) from None
        token: str | None = credentials.token
        if not token:
            raise self._auth_failure("odświeżenie tokenu odrzucone", fix=True)
        return token

    def _auth_failure(self, problem: str, *, fix: bool = True) -> SourceFailure:
        message = f"Google ({self.name}): {problem}"
        if fix:
            message += f", uruchom deskstation auth google --account {self.name}"
        return SourceFailure(ErrorKind.AUTH, message)

    def _forget(self) -> None:
        self._file_key = None
        self._info = None
        self._credentials = None
        self._rejected_token = None

    def _checked_credentials(self, scopes: Collection[str]) -> Credentials:
        """Kontrole pliku przy każdym wywołaniu; wczytanie, gdy plik się zmienił."""
        try:
            status = os.stat(self._token_path)
        except FileNotFoundError:
            self._forget()
            raise self._auth_failure("brak tokenu") from None
        except OSError:
            self._forget()
            raise self._auth_failure("nieczytelny plik tokenu") from None
        mode = stat.S_IMODE(status.st_mode)
        if mode & 0o077:
            self._forget()
            raise self._mode_failure(mode)
        key = (status.st_ino, status.st_mtime_ns, status.st_size)
        if self._credentials is None or key != self._file_key:
            self._load(key)
        assert self._info is not None and self._credentials is not None
        if str(self._info["email"]).casefold() != self._email.casefold():
            raise self._auth_failure(
                f"token dla innego adresu niż google.accounts.{self.name}.email"
            )
        if not set(scopes) <= self.granted_scopes:
            raise self._auth_failure("token bez wymaganych uprawnień")
        return self._credentials

    def _mode_failure(self, mode: int) -> SourceFailure:
        return self._auth_failure(
            f"plik token-{self.name}.json ma uprawnienia {mode:o}, wymagane 600", fix=False
        )

    def _load(self, key: FileKey) -> None:
        old_token = self._credentials.token if self._credentials is not None else None
        self._forget()
        try:
            info = read_token_file(self._token_path)
        except GoogleTokenError as exc:
            if exc.problem == "missing":
                raise self._auth_failure("brak tokenu") from None
            if exc.problem == "mode" and exc.mode is not None:
                raise self._mode_failure(exc.mode) from None
            raise self._auth_failure("nieczytelny plik tokenu") from None
        try:
            credentials = Credentials.from_authorized_user_info(  # type: ignore[no-untyped-call]
                info, scopes=info["scopes"]
            )
        except ValueError:  # np. zły format `expiry`
            raise self._auth_failure("nieczytelny plik tokenu") from None
        secrets = [info["refresh_token"], info["client_secret"]]
        token = info.get("token")
        if isinstance(token, str) and token:
            secrets.append(token)
        masker.add(*secrets)
        if old_token and old_token not in secrets:
            masker.remove(old_token)
        self._file_key = key
        self._info = info
        self._credentials = credentials
        log.info("google_token_loaded", account=self.name)

    def _needs_refresh(self, credentials: Credentials) -> bool:
        if not credentials.valid:
            return True
        return self._rejected_token is not None and credentials.token == self._rejected_token

    def _start_refresh(self, credentials: Credentials) -> asyncio.Task[None]:
        task = asyncio.create_task(self._run_refresh(credentials))
        # Wynik odbiera każdy czekający; gdy wszyscy przekroczyli limit, nikt. Bez tego
        # asyncio zgłasza „Task exception was never retrieved”.
        task.add_done_callback(lambda done: done.cancelled() or done.exception())
        self._refresh_task = task
        self._refresh_for = credentials
        return task

    async def _run_refresh(self, credentials: Credentials) -> None:
        old_token: str | None = credentials.token
        try:
            await asyncio.to_thread(self._refresh, credentials)
        except RefreshError as exc:
            log.warning("google_refresh_failed", account=self.name, error=_describe(exc))
            raise self._refresh_failure(exc) from None
        except TransportError as exc:
            log.warning("google_refresh_failed", account=self.name, error=_describe(exc))
            raise SourceFailure(
                ErrorKind.NETWORK,
                f"Google ({self.name}): błąd połączenia przy odświeżaniu tokenu "
                f"({type(exc).__name__})",
            ) from None
        finally:
            self._refresh_task = None
            self._refresh_for = None
        new_token: str | None = credentials.token
        if new_token:
            masker.add(new_token)
        if old_token and old_token != new_token:
            masker.remove(old_token)
        if credentials is self._credentials:
            self._rejected_token = None
        log.info("google_token_refreshed", account=self.name)

    def _refresh_failure(self, exc: RefreshError) -> SourceFailure:
        if _is_invalid_grant(exc):
            return self._auth_failure("token unieważniony (invalid_grant)")
        if exc.retryable:
            return SourceFailure(
                ErrorKind.NETWORK, f"Google ({self.name}): serwer tokenów niedostępny"
            )
        return self._auth_failure("odświeżenie tokenu odrzucone")


def _describe(exc: Exception) -> str:
    """Opis do logu; sekrety maskuje procesor logów."""
    return f"{type(exc).__name__}: {exc}"
