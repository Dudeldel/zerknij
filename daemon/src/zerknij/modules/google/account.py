"""Google account in the daemon: token file, refresh and secret masking (spec §4.3, §11).

The daemon only reads the token file (written by `zerknij auth google`). The file is reloaded
when it changes, so a new token works without a restart. A refreshed access token lives only
in memory. File and refresh problems are a `SourceFailure` with a constant message that says
how to fix it; the token server's response content goes at most to the log.
"""

import asyncio
import os
from collections.abc import Callable, Collection, Mapping
from pathlib import Path
from typing import Any

import requests
import structlog
from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from zerknij.core.errors import SourceFailure
from zerknij.core.http import TOTAL_TIMEOUT_S
from zerknij.core.topics import ErrorKind
from zerknij.modules.google.auth import GoogleTokenError, read_token_file
from zerknij.modules.google.config import GoogleAccountName
from zerknij.platform import private_files

log = structlog.get_logger(__name__)

# (connect, read) for each request to the token server, like spec §11 for HTTP.
REFRESH_HTTP_TIMEOUT = (5, 10)

Refresh = Callable[[Credentials], None]
Mask = Callable[[str], None]  # adds a runtime secret to the log masker, or removes it
FileKey = tuple[int, int, int]


class _TimeoutRequest(Request):
    """google-auth's `Request` that imposes `REFRESH_HTTP_TIMEOUT` on every request.

    `Credentials.refresh` does not pass a timeout, and the google-auth default is 120 s.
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
    """Refresh through google-auth with a single `requests` session (a new one when none is
    given)."""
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
    """One Google account (`work` or `private`), shared by all of its topics.

    `mask` and `unmask` add the token file's secrets and refreshed access tokens to the log
    masker and remove the replaced ones (`ModuleContext.mask`/`unmask` in the daemon).
    """

    def __init__(
        self,
        name: GoogleAccountName,
        email: str,
        token_path: Path,
        *,
        mask: Mask,
        unmask: Mask,
        refresh: Refresh | None = None,
        refresh_timeout_s: float = TOTAL_TIMEOUT_S,
    ) -> None:
        self.name: GoogleAccountName = name
        self._email = email
        self._token_path = token_path
        self._mask = mask
        self._unmask = unmask
        self._refresh = refresh if refresh is not None else default_refresh()
        self._refresh_timeout_s = refresh_timeout_s
        self._file_key: FileKey | None = None
        self._info: dict[str, Any] | None = None
        self._credentials: Credentials | None = None
        # Token rejected by the API (`invalidate`): the next `access_token` will refresh it.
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
        """Forces a refresh on the next `access_token` (e.g. after HTTP 401)."""
        if self._credentials is not None:
            self._rejected_token = self._credentials.token

    async def access_token(self, scopes: Collection[str]) -> str:
        """A valid access token with scopes `scopes`; refreshes it when needed."""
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
                    # Refreshing the previous token file does not concern `credentials`:
                    # after it, the next round checks and, if needed, refreshes ours.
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
            message += f", uruchom zerknij auth google --account {self.name}"
        return SourceFailure(ErrorKind.AUTH, message)

    def _forget(self) -> None:
        self._file_key = None
        self._info = None
        self._credentials = None
        self._rejected_token = None

    def _checked_credentials(self, scopes: Collection[str]) -> Credentials:
        """File checks on every call; loading when the file changed."""
        try:
            status = os.stat(self._token_path)
            private = private_files.is_private(self._token_path)
            permissions = "" if private else private_files.describe(self._token_path)
        except FileNotFoundError:
            self._forget()
            raise self._auth_failure("brak tokenu") from None
        except OSError:
            self._forget()
            raise self._auth_failure("nieczytelny plik tokenu") from None
        if not private:
            self._forget()
            raise self._mode_failure(permissions)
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

    def _mode_failure(self, permissions: str) -> SourceFailure:
        return self._auth_failure(
            f"plik token-{self.name}.json ma uprawnienia {permissions}, "
            f"wymagane {private_files.required()}",
            fix=False,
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
        except ValueError:  # e.g. a bad `expiry` format
            raise self._auth_failure("nieczytelny plik tokenu") from None
        secrets = [info["refresh_token"], info["client_secret"]]
        token = info.get("token")
        if isinstance(token, str) and token:
            secrets.append(token)
        for secret in secrets:
            self._mask(secret)
        if old_token and old_token not in secrets:
            self._unmask(old_token)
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
        # Everyone waiting receives the result; when everyone timed out, nobody does. Without this,
        # asyncio reports "Task exception was never retrieved".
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
            self._mask(new_token)
        if old_token and old_token != new_token:
            self._unmask(old_token)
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
    """Description for the log; secrets are masked by the log processor."""
    return f"{type(exc).__name__}: {exc}"
