"""Integration tokens from `secrets.yaml` (spec §4.3, §13): a 0600 file, values for masking in logs.

Error messages never contain the file content: PyYAML puts the line with the error (often the one
with the token) into `str(exc)`, and pydantic appends `input_value`. That is why from a YAML error
we take only the line number, from a validation error only the location and description, and the
name of an unknown key is replaced with a fixed string (without a space after the colon the token
becomes the key name).
"""

import base64
import re
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import httpx
import yaml
from pydantic import Field, SecretStr, ValidationError, field_validator

from zerknij.core.model import Strict as _Strict
from zerknij.core.sections import S, SecretsModel, SectionSpec

if TYPE_CHECKING:
    from zerknij.config import Config

_NO_WHITESPACE_RE = re.compile(r"\S+")
_UNKNOWN_KEY = "(nieznany klucz)"


class SecretsError(Exception):
    """Secrets file error with a message readable by a human, without the file content."""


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


class Secrets(_Strict):
    """Secrets by section id, each validated with the section's `secrets_model`."""

    version: Literal[2] = 2
    sections: dict[str, SecretsModel] = Field(default_factory=dict)

    def section(self, spec: SectionSpec[Any, S]) -> S | None:
        """The section's secrets, or None when the file has none (or the section has no secrets)."""
        model = self.sections.get(spec.id)
        if model is None or spec.secrets_model is None:
            return None
        if not isinstance(model, spec.secrets_model):
            raise TypeError(
                f"sekrety sekcji {spec.id} to {type(model).__name__}, "
                f"oczekiwano {spec.secrets_model.__name__}"
            )
        return model

    def mask_values(self) -> list[str]:
        """Values for `logging_setup.masker` from every section."""
        return [value for model in self.sections.values() for value in model.mask_values()]


def _secrets_specs() -> list[SectionSpec[Any, Any]]:
    # Imported here: config imports the secrets models from this module.
    from zerknij.config import known_sections

    return [spec for spec in known_sections() if spec.secrets_model is not None]


def _known_keys(specs: list[SectionSpec[Any, Any]]) -> frozenset[str]:
    keys = {"version", *AtlassianCredentials.model_fields}
    for spec in specs:
        assert spec.secrets_model is not None
        keys |= {spec.id, *spec.secrets_model.model_fields}
    return frozenset(keys)


def _required(config: "Config", specs: list[SectionSpec[Any, Any]]) -> list[tuple[str, str]]:
    """(section id, field) pairs that the enabled config sections need in the secrets."""
    required: list[tuple[str, str]] = []
    for spec in specs:
        section_config = config.section(spec)
        if section_config is not None:
            required += [(spec.id, name) for name in spec.required_secrets(section_config)]
    return required


def _location(loc: tuple[int | str, ...], known: frozenset[str]) -> str:
    parts = [str(part) if part in known else _UNKNOWN_KEY for part in loc]
    return ".".join(parts) or "(całość)"


def load_secrets(path: Path, config: "Config") -> Secrets:
    """Loads the secrets; sections required by the config must be present. Error: SecretsError.

    A v1 file is migrated in memory only (the file is not rewritten).
    """
    specs = _secrets_specs()
    required = _required(config, specs)
    names = [f"{section}.{name}" for section, name in required]
    try:
        mode = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        if not required:
            return Secrets()
        raise SecretsError(
            f"Brak pliku {path} z tokenami (wymaga go sekcja {' i '.join(names)} "
            "w config.yaml; instrukcja w docs/setup.md)"
        ) from None
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    check_secrets_mode(path, mode)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    except UnicodeDecodeError:
        raise SecretsError(f"{path}: nie można odczytać pliku (kodowanie inne niż UTF-8)") from None
    secrets = _parse(path, text, specs)
    missing = [
        f"{section}.{name}"
        for section, name in required
        if getattr(secrets.sections.get(section), name, None) is None
    ]
    if missing:
        raise SecretsError(f"{path}: brak sekcji {' i '.join(missing)} (wymaga jej config.yaml)")
    return secrets


def check_secrets_mode(path: Path, mode: int) -> None:
    """Secrets readable or writable by anyone but the owner are an error."""
    if mode & 0o077:
        raise SecretsError(f"{path} ma uprawnienia {mode:o}; wymagane 600 (chmod 600 {path})")


def _parse(path: Path, text: str, specs: list[SectionSpec[Any, Any]]) -> Secrets:
    return secrets_from_raw(parse_secrets_text(path, text), source=str(path), specs=specs)


def parse_secrets_text(path: Path, text: str) -> dict[str, Any]:
    """The raw top-level mapping of a secrets file's text (empty file: `{}`). Error: SecretsError
    without the file content.
    """
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" (linia {mark.line + 1})" if mark is not None else ""
        raise SecretsError(f"{path}: niepoprawny YAML{where}") from None
    except ValueError:
        # The PyYAML constructor raises a plain ValueError for a value that looks like a bad date
        # (e.g. `2026-13-45`); its text may contain a fragment of the value, so without it.
        raise SecretsError(f"{path}: niepoprawny YAML") from None
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise SecretsError(f"{path}: oczekiwano mapy na najwyższym poziomie")
    return raw


def secrets_from_raw(
    raw: Mapping[str, Any],
    *,
    source: str,
    specs: list[SectionSpec[Any, Any]] | None = None,
) -> Secrets:
    """Validate a raw secrets mapping (v1 is migrated in memory); every error in one SecretsError.

    `source` names the file in errors; `specs` are the sections with secrets (default: every
    known section that has a `secrets_model`).
    """
    # Imported here: config_migration imports config, which imports this module.
    from zerknij.config_migration import migrate_secrets_1_to_2

    if specs is None:
        specs = _secrets_specs()
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version not in (1, 2):
        # Without the value: it is file content.
        raise SecretsError(f"{source}: nieobsługiwana wersja pliku sekretów (obsługiwane: 1, 2)")
    if version == 1:
        raw = migrate_secrets_1_to_2(raw)
    by_id = {spec.id: spec for spec in specs}
    known = _known_keys(specs)
    lines: list[str] = []
    sections: dict[str, SecretsModel] = {}
    for key, value in raw.items():
        if key == "version":
            continue
        spec = by_id.get(key)
        if spec is None or spec.secrets_model is None:
            lines.append(f"  - {_location((key,), known)}: Extra inputs are not permitted")
            continue
        if value is None:
            continue  # an empty section is an absent one
        try:
            sections[key] = spec.secrets_model.model_validate(value)
        except ValidationError as exc:
            for err in exc.errors(include_input=False, include_context=False, include_url=False):
                msg = err["msg"].removeprefix("Value error, ")
                lines.append(f"  - {_location((key, *err['loc']), known)}: {msg}")
    if lines:
        raise SecretsError("\n".join([f"{source}: błędy w pliku sekretów:", *lines]))
    return Secrets(sections=sections)
