"""Tokeny integracji z `secrets.yaml` (spec §4.3, §13): plik 0600, wartości do maskowania w logach.

Komunikaty błędów nigdy nie zawierają treści pliku: PyYAML wkleja do `str(exc)` linię z błędem
(często tę z tokenem), a pydantic dokleja `input_value`. Dlatego z błędu YAML bierzemy tylko
numer linii, z błędu walidacji tylko położenie i opis, a nazwę nieznanego klucza zastępujemy
stałym napisem (bez spacji po dwukropku token staje się nazwą klucza).
"""

import base64
import re
import stat
from pathlib import Path

import httpx
import yaml
from pydantic import SecretStr, ValidationError, field_validator

from deskstation.config import Config, _Strict

_NO_WHITESPACE_RE = re.compile(r"\S+")
_UNKNOWN_KEY = "(nieznany klucz)"


class SecretsError(Exception):
    """Błąd pliku sekretów z komunikatem czytelnym dla człowieka, bez treści pliku."""


class AtlassianCredentials(_Strict):
    email: str
    api_token: SecretStr

    @field_validator("email")
    @classmethod
    def _check_email(cls, value: str) -> str:
        if not _NO_WHITESPACE_RE.fullmatch(value):
            raise ValueError("musi być niepustym napisem bez białych znaków")
        return value

    @field_validator("api_token")
    @classmethod
    def _check_api_token(cls, value: SecretStr) -> SecretStr:
        if not _NO_WHITESPACE_RE.fullmatch(value.get_secret_value()):
            raise ValueError("musi być niepustym napisem bez białych znaków")
        return value

    def basic_auth(self) -> httpx.BasicAuth:
        return httpx.BasicAuth(self.email, self.api_token.get_secret_value())

    def basic_token(self) -> str:
        """`base64(email:api_token)`, dokładnie jak w nagłówku `Authorization: Basic …` httpx."""
        userpass = f"{self.email}:{self.api_token.get_secret_value()}".encode()
        return base64.b64encode(userpass).decode("ascii")


class Secrets(_Strict):
    jira: AtlassianCredentials | None = None
    bitbucket: AtlassianCredentials | None = None

    def sections(self) -> list[str]:
        return [name for name in ("jira", "bitbucket") if getattr(self, name) is not None]

    def mask_values(self) -> list[str]:
        """Wartości do `logging_setup.masker`: e-mail, token i ich postać Basic."""
        values: list[str] = []
        for creds in (self.jira, self.bitbucket):
            if creds is not None:
                values += [creds.email, creds.api_token.get_secret_value(), creds.basic_token()]
        return values


_KNOWN_KEYS = frozenset(Secrets.model_fields) | frozenset(AtlassianCredentials.model_fields)


def _required_sections(config: Config) -> list[str]:
    return [
        name
        for name, section in (("jira", config.jira), ("bitbucket", config.bitbucket))
        if section is not None
    ]


def _location(loc: tuple[int | str, ...]) -> str:
    parts = [str(part) if part in _KNOWN_KEYS else _UNKNOWN_KEY for part in loc]
    return ".".join(parts) or "(całość)"


def load_secrets(path: Path, config: Config) -> Secrets:
    """Wczytuje sekrety; sekcje wymagane przez config muszą być obecne. Błąd: SecretsError."""
    required = _required_sections(config)
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        if not required:
            return Secrets()
        raise SecretsError(
            f"Brak pliku {path} z tokenami Atlassian (wymaga go sekcja {' i '.join(required)} "
            "w config.yaml; instrukcja w docs/setup.md)"
        ) from None
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    if mode & 0o077:
        raise SecretsError(f"{path} ma uprawnienia {mode:o}; wymagane 600 (chmod 600 {path})")
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    except UnicodeDecodeError:
        raise SecretsError(f"{path}: nie można odczytać pliku (kodowanie inne niż UTF-8)") from None
    secrets = _parse(path, text)
    missing = [name for name in required if getattr(secrets, name) is None]
    if missing:
        raise SecretsError(f"{path}: brak sekcji {' i '.join(missing)} (wymaga jej config.yaml)")
    return secrets


def _parse(path: Path, text: str) -> Secrets:
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (linia {mark.line + 1})" if mark is not None else ""
        raise SecretsError(f"{path}: niepoprawny YAML{where}") from None
    except ValueError:
        # Konstruktor PyYAML rzuca zwykły ValueError dla wartości wyglądającej jak zła data
        # (np. `2026-13-45`); jego treść może zawierać fragment wartości, więc bez niej.
        raise SecretsError(f"{path}: niepoprawny YAML") from None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SecretsError(f"{path}: oczekiwano mapy na najwyższym poziomie")
    try:
        return Secrets.model_validate(raw)
    except ValidationError as exc:
        lines = [f"{path}: błędy w pliku sekretów:"]
        for err in exc.errors(include_input=False, include_context=False, include_url=False):
            msg = err["msg"].removeprefix("Value error, ")
            lines.append(f"  - {_location(err['loc'])}: {msg}")
        raise SecretsError("\n".join(lines)) from None
