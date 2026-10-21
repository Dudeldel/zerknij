"""Atlassian credentials in `secrets.yaml` (section `atlassian`: `jira`, `bitbucket`)."""

import base64
import re

import httpx
from pydantic import SecretStr, field_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel

_NO_WHITESPACE_RE = re.compile(r"\S+")


class AtlassianCredentials(Strict):
    email: str
    api_token: SecretStr

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if not _NO_WHITESPACE_RE.fullmatch(value):
            raise custom_error(
                "atlassian.error.no_whitespace", "musi być niepustym napisem bez białych znaków"
            )
        return value

    @field_validator("api_token")
    @classmethod
    def _check_api_token(cls, value: SecretStr) -> SecretStr:
        if not _NO_WHITESPACE_RE.fullmatch(value.get_secret_value()):
            raise custom_error(
                "atlassian.error.no_whitespace", "musi być niepustym napisem bez białych znaków"
            )
        return value

    def basic_auth(self) -> httpx.BasicAuth:
        return httpx.BasicAuth(self.email, self.api_token.get_secret_value())

    def basic_token(self) -> str:
        """`base64(email:api_token)`, exactly as in httpx's `Authorization: Basic …` header."""
        userpass = f"{self.email}:{self.api_token.get_secret_value()}".encode()
        return base64.b64encode(userpass).decode("ascii")


class AtlassianSecrets(SecretsModel):
    jira: AtlassianCredentials | None = None
    bitbucket: AtlassianCredentials | None = None

    def mask_values(self) -> list[str]:
        """E-mail, token and their Basic form for each credential."""
        values: list[str] = []
        for creds in (self.jira, self.bitbucket):
            if creds is not None:
                values += [creds.email, creds.api_token.get_secret_value(), creds.basic_token()]
        return values
