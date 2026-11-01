"""Integration tokens from `secrets.yaml` (spec §4.3, §13): a 0600 file, values for masking in logs.

Error messages never contain the file content: PyYAML puts the line with the error (often the one
with the token) into `str(exc)`, and pydantic appends `input_value`. That is why from a YAML error
we take only the line number, from a validation error only the location and description, and the
name of an unknown key is replaced with a fixed string (without a space after the colon the token
becomes the key name).
"""

import dataclasses
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, get_args

import yaml
from pydantic import BaseModel, Field, ValidationError

from zerknij.core.model import FieldError, error_lines, field_errors
from zerknij.core.model import Strict as _Strict
from zerknij.core.sections import S, SecretsModel, SectionSpec
from zerknij.platform import private_files

if TYPE_CHECKING:
    from zerknij.config import Config

_UNKNOWN_KEY = "(nieznany klucz)"


class SecretsError(Exception):
    """Secrets file error with a message readable by a human, without the file content."""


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


def _models_in(annotation: Any) -> list[type[BaseModel]]:
    """Models inside a field annotation (`X | None`, `list[X]`, …)."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return [annotation]
    return [model for arg in get_args(annotation) for model in _models_in(arg)]


def _field_names(model: type[BaseModel]) -> set[str]:
    """Field names of the model and of the models nested in it."""
    names: set[str] = set()
    for name, field in model.model_fields.items():
        names.add(name)
        for nested in _models_in(field.annotation):
            names |= _field_names(nested)
    return names


def _known_keys(specs: list[SectionSpec[Any, Any]]) -> frozenset[str]:
    """Key names shown as they are in error locations; any other key is `_UNKNOWN_KEY`."""
    keys = {"version"}
    for spec in specs:
        assert spec.secrets_model is not None
        keys |= {spec.id, *_field_names(spec.secrets_model)}
    return frozenset(keys)


def _required(config: "Config", specs: list[SectionSpec[Any, Any]]) -> list[tuple[str, str]]:
    """(section id, field) pairs that the enabled config sections need in the secrets."""
    required: list[tuple[str, str]] = []
    for spec in specs:
        section_config = config.section(spec)
        if section_config is not None:
            required += [(spec.id, name) for name in spec.required_secrets(section_config)]
    return required


def _location(loc: tuple[int | str, ...], known: frozenset[str]) -> tuple[str, ...]:
    return tuple(str(part) if part in known else _UNKNOWN_KEY for part in loc)


def load_secrets(path: Path, config: "Config") -> Secrets:
    """Loads the secrets; sections required by the config must be present. Error: SecretsError.

    A v1 file is migrated in memory only (the file is not rewritten).
    """
    specs = _secrets_specs()
    required = _required(config, specs)
    names = [f"{section}.{name}" for section, name in required]
    try:
        private = private_files.is_private(path)
        permissions = "" if private else private_files.describe(path)
    except FileNotFoundError:
        if not required:
            return Secrets()
        raise SecretsError(
            f"Brak pliku {path} z tokenami (wymaga go sekcja {' i '.join(names)} "
            "w config.yaml; instrukcja w docs/setup.md)"
        ) from None
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    if not private:
        raise SecretsError(
            f"{path} ma uprawnienia {permissions}; wymagane {private_files.required()} "
            f"({private_files.fix_hint(path)})"
        )
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SecretsError(f"{path}: nie można odczytać pliku ({exc.strerror})") from None
    except UnicodeDecodeError:
        raise SecretsError(f"{path}: nie można odczytać pliku (kodowanie inne niż UTF-8)") from None
    secrets = _parse(path, text, specs)
    missing = [f"{error.path[0]}.{error.path[1]}" for error in missing_secrets(config, secrets)]
    if missing:
        raise SecretsError(f"{path}: brak sekcji {' i '.join(missing)} (wymaga jej config.yaml)")
    return secrets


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


def missing_secrets(
    config: "Config", secrets: Secrets, *, specs: list[SectionSpec[Any, Any]] | None = None
) -> list[FieldError]:
    """The secrets the enabled sections need and `secrets` lacks (`core.error.secret_required`)."""
    if specs is None:
        specs = _secrets_specs()
    return [
        FieldError(
            (section, name),
            "core.error.secret_required",
            {"section": section, "field": name},
            f"brak sekcji {section}.{name} (wymaga jej config.yaml)",
        )
        for section, name in _required(config, specs)
        if getattr(secrets.sections.get(section), name, None) is None
    ]


def validate_secrets_raw(
    raw: Mapping[str, Any],
    *,
    specs: list[SectionSpec[Any, Any]] | None = None,
) -> tuple[Secrets | None, list[FieldError]]:
    """Validate a raw secrets mapping (v1 is migrated in memory): the secrets, or the errors.

    `specs` are the sections with secrets (default: every known section that has a
    `secrets_model`). No error holds a value of the file: a key that no model knows is shown as
    `(nieznany klucz)` in the path, and a bad `version` (`core.error.secrets_version`, the only
    error then) has no parameters. The result is `(None, errors)` or `(secrets, [])`.
    """
    # Imported here: config_migration imports config, which imports this module.
    from zerknij.config_migration import migrate_secrets_1_to_2

    if specs is None:
        specs = _secrets_specs()
    version = raw.get("version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version not in (1, 2):
        # Without the value: it is file content.
        error = FieldError(
            ("version",),
            "core.error.secrets_version",
            {},
            "nieobsługiwana wersja pliku sekretów (obsługiwane: 1, 2)",
        )
        return None, [error]
    if version == 1:
        raw = migrate_secrets_1_to_2(raw)
    by_id = {spec.id: spec for spec in specs}
    known = _known_keys(specs)
    errors: list[FieldError] = []
    sections: dict[str, SecretsModel] = {}
    for key, value in raw.items():
        if key == "version":
            continue
        spec = by_id.get(key)
        if spec is None or spec.secrets_model is None:
            path = _location((key,), known)
            errors.append(FieldError(path, "extra_forbidden", {}, "Extra inputs are not permitted"))
            continue
        if value is None:
            continue  # an empty section is an absent one
        try:
            sections[key] = spec.secrets_model.model_validate(value)
        except ValidationError as exc:
            errors += [
                dataclasses.replace(error, path=_location(error.path, known))
                for error in field_errors(exc, (key,))
            ]
    if errors:
        return None, errors
    return Secrets(sections=sections), []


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
    secrets, errors = validate_secrets_raw(raw, specs=specs)
    if secrets is None:
        if errors[0].code == "core.error.secrets_version":
            raise SecretsError(f"{source}: {errors[0].message}")
        raise SecretsError("\n".join([f"{source}: błędy w pliku sekretów:", *error_lines(errors)]))
    return secrets
