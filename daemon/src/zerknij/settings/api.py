"""The settings API behind the panel's guard: schema, config read and validation (plan S10).

- `GET /api/v1/settings/schema`: everything the panel renders from, built once per daemon on the
  first request (the catalog, the section schemas, the actions' parameter schemas).
- `GET /api/v1/settings/config`: both files as they are, with their revision; secret fields only
  as `set` or `unset`, and of the secrets files' other keys only the fields the models know.
- `POST /api/v1/settings/validate`: the posted config and the secrets file with the posted changes
  applied in memory, checked as the daemon checks them at start (only `secrets.yaml` is read).

The schema's `state`, `runs` and `reason` describe the running process (the config it started
with and what the loader made of it), while `/config` describes the files now: the panel takes a
section's on/off state for editing from `/config` (S12, S13), and the schema's for "runs now".

Error bodies come in two shapes:

- a file that cannot be read or parsed: 409 `{error: {code, params}}` (catalog code and params);
- a malformed request (400) and the guard's rejections (401, 403):
  `{ok: false, error: {code, message}}`, as the rest of the API.

No response holds a secret value: secret fields are never read into a response, and the values
of posted secret changes are never echoed (error parameters that would quote one are masked) or
logged.
"""

import asyncio
import copy
import datetime
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from aiohttp import web
from aiohttp.typedefs import Handler
from pydantic import BaseModel, ValidationError, create_model

from zerknij.api.server import error_response
from zerknij.config import Config, validate_config_raw
from zerknij.config_migration import migrate_secrets_1_to_2
from zerknij.core.actions import ActionRegistry
from zerknij.core.i18n import LANGUAGES, Texts
from zerknij.core.loader import Resolution
from zerknij.core.model import FieldError, Strict
from zerknij.core.modules import Module
from zerknij.core.sections import SectionSpec
from zerknij.i18n import load_texts
from zerknij.modules.macros import MACRO_LOOK
from zerknij.platform.service import ServiceInstaller
from zerknij.secrets import missing_secrets, validate_secrets_raw
from zerknij.settings.files import (
    RawFiles,
    SettingsFileError,
    read_raw_files,
    read_raw_secrets,
)
from zerknij.settings.schema_export import is_secret, object_schema, secret_paths, section_schema

__all__ = [
    "CONFIG_PATH",
    "CORE_KEYS",
    "MASK",
    "READONLY_KEYS",
    "SCHEMA_PATH",
    "VALIDATE_PATH",
    "SecretChange",
    "SettingsApi",
    "apply_secret_changes",
    "core_model",
]

SCHEMA_PATH = "/api/v1/settings/schema"
CONFIG_PATH = "/api/v1/settings/config"
VALIDATE_PATH = "/api/v1/settings/validate"

# The core keys of `config.yaml` the panel's "Rdzeń" card edits (plan, note 18).
CORE_KEYS: tuple[str, ...] = ("api", "privacy", "logging", "ui", "display_usb")
# Changing these would cut the panel off its daemon (plan, note 17).
READONLY_KEYS: tuple[str, ...] = ("api.listen", "api.allow_lan")
# Sections with their own editor instead of the generic form (spec: the contract's exception).
EDITORS: Mapping[str, Literal["form", "macros"]] = {"macros": "macros"}
# What an error parameter becomes when it would quote a posted secret change.
MASK = "***"
BAD_REQUEST_MESSAGE = "Niepoprawne żądanie API ustawień"


def core_model() -> type[BaseModel]:
    """A model of the core keys alone (`Config` without its internal fields and `version`)."""
    fields: dict[str, Any] = {
        name: (field.annotation, field)
        for name, field in Config.model_fields.items()
        if name in CORE_KEYS
    }
    return create_model("CoreConfig", __base__=Strict, **fields)


@dataclass(frozen=True)
class SecretChange:
    """One change of a `secrets.yaml` field: `set` it to `value`, or `remove` it."""

    section: str
    path: tuple[str, ...]
    op: Literal["set", "remove"]
    value: str | None = None

    def __repr__(self) -> str:  # the value stays out of any log or traceback
        return f"SecretChange({self.section!r}, {self.path!r}, {self.op!r})"


def apply_secret_changes(
    raw_secrets: Mapping[str, Any], changes: Sequence[SecretChange]
) -> dict[str, Any]:
    """A copy of the raw (v2) secrets with `changes` applied in order.

    `set` creates the mappings on the way (replacing anything else there); `remove` deletes the
    field and the mappings it leaves empty, the section included.
    """
    result = copy.deepcopy(dict(raw_secrets))
    for change in changes:
        keys = (change.section, *change.path)
        if change.op == "set":
            node: dict[str, Any] = result
            for key in keys[:-1]:
                child = node.get(key)
                if not isinstance(child, dict):
                    child = node[key] = {}
                node = child
            node[keys[-1]] = change.value
            continue
        chain: list[dict[str, Any]] = [result]
        for key in keys[:-1]:
            child = chain[-1].get(key)
            if not isinstance(child, dict):
                break
            chain.append(child)
        else:
            chain[-1].pop(keys[-1], None)
            for depth in range(len(chain) - 1, 0, -1):
                if chain[depth]:
                    break
                del chain[depth - 1][keys[depth - 1]]
    return result


def _v2_secrets(raw: Mapping[str, Any]) -> dict[str, Any]:
    """The raw secrets in the v2 layout (a v1 file migrated in memory, as validation does)."""
    if raw.get("version", 1) == 1:
        return migrate_secrets_1_to_2(raw)
    return dict(raw)


def _jsonable(value: Any) -> Any:
    """A YAML value as JSON: dates as ISO text, other non-JSON values as their `str`."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, list | tuple):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, datetime.date):
        return value.isoformat()
    return str(value)


def _field_paths(
    node: dict[str, Any], root: dict[str, Any], prefix: tuple[str, ...] = ()
) -> set[tuple[str, ...]]:
    """Every leaf field path of an object schema, through nested and optional objects."""
    paths: set[tuple[str, ...]] = set()
    for name, field in node["properties"].items():
        nested = object_schema(field, root)
        if nested is not None and not is_secret(field, root):
            paths |= _field_paths(nested, root, (*prefix, name))
        else:
            paths.add((*prefix, name))
    return paths


def _known_values(
    node: dict[str, Any], root: dict[str, Any], raw: Mapping[str, Any]
) -> dict[str, Any]:
    """The fields of `raw` the schema knows and that are not secrets (unknown keys left out)."""
    values: dict[str, Any] = {}
    for name, field in node["properties"].items():
        if name not in raw or is_secret(field, root):
            continue
        value = raw[name]
        nested = object_schema(field, root)
        if nested is None:
            values[name] = _jsonable(value)
        elif isinstance(value, Mapping):
            values[name] = _known_values(nested, root, value)
        elif value is None:
            values[name] = None
    return values


def _value_at(raw: Any, path: str) -> Any:
    for key in path.split("."):
        if not isinstance(raw, Mapping):
            return None
        raw = raw.get(key)
    return raw


class _BadRequest(Exception):
    pass


@dataclass(frozen=True)
class _SecretsSection:
    spec: SectionSpec[Any, Any]
    schema: dict[str, Any]
    secret_fields: tuple[str, ...]
    paths: frozenset[tuple[str, ...]]


class SettingsApi:
    """The handlers of the read API, over the running daemon's modules, config and actions."""

    def __init__(
        self,
        *,
        modules: Sequence[Module[Any, Any]],
        config: Config,
        resolution: Resolution,
        built: Sequence[str],
        registry: ActionRegistry,
        service: ServiceInstaller | None,
        config_path: Path,
        secrets_path: Path,
        instance: str,
    ) -> None:
        self._modules = tuple(modules)
        self._config = config
        self._resolution = resolution
        self._built = frozenset(built)
        self._registry = registry
        self._service = service
        self._config_path = config_path
        self._secrets_path = secrets_path
        self.instance = instance
        self._schema: dict[str, Any] | None = None
        self._restart: Literal["service", "manual"] | None = None
        self._secrets_sections: tuple[_SecretsSection, ...] | None = None
        self._lock = asyncio.Lock()

    def routes(self, protect: Callable[[Handler], Handler]) -> list[web.RouteDef]:
        """The API's routes, each wrapped by `protect` (the guard's, for JSON)."""
        return [
            web.get(SCHEMA_PATH, protect(self.schema)),
            web.get(CONFIG_PATH, protect(self.config)),
            web.post(VALIDATE_PATH, protect(self.validate)),
        ]

    # --- schema ---------------------------------------------------------------------------------

    async def schema(self, _request: web.Request) -> web.StreamResponse:
        async with self._lock:
            if self._restart is None:
                self._restart = await self._restart_mode()
            if self._schema is None:
                self._schema = self._build_schema()
        return web.json_response({**self._schema, "restart": self._restart})

    async def _restart_mode(self) -> Literal["service", "manual"]:
        if self._service is None:
            return "manual"
        runs = await asyncio.to_thread(self._service.runs_this_process)
        return "service" if runs else "manual"

    def _build_schema(self) -> dict[str, Any]:
        language = self._config.ui.language
        texts = load_texts(language, self._modules)
        reasons = {d.module.id: d.reason for d in self._resolution.disabled}
        sections = []
        for module in self._modules:
            spec = module.section
            if spec.id in self._config.switched_off:
                state = "off"
            elif spec.id in self._config.sections:
                state = "on"
            else:
                state = "absent"
            reason = reasons.get(module.id)
            secrets_model = spec.secrets_model
            sections.append(
                {
                    "id": module.id,
                    "name": _name(texts, module),
                    "default_enabled": spec.default_enabled,
                    "state": state,
                    "runs": module.id in self._built,
                    "reason": None if reason is None else reason.to_json(),
                    "required": _has_required_fields(spec.model),
                    "schema": section_schema(spec.model),
                    "secrets_schema": None
                    if secrets_model is None
                    else section_schema(secrets_model),
                    "secret_fields": [] if secrets_model is None else secret_paths(secrets_model),
                    "editor": EDITORS.get(module.id, "form"),
                    "setup": None,
                }
            )
        actions = [
            {"name": name, "params_schema": section_schema(self._registry.params_model(name))}
            for name in self._registry.names()
        ]
        look = MACRO_LOOK
        return {
            "instance": self.instance,
            "language": language,
            "languages": list(LANGUAGES),
            "texts": texts.entries(),
            "core": {
                "schema": section_schema(core_model()),
                "readonly": list(READONLY_KEYS),
                "setup": None,
            },
            "sections": sections,
            "actions": actions,
            "macro_look": {
                "icons": list(look.icons),
                "colors": list(look.colors),
                "favorites_max": look.favorites_max,
                "id_pattern": look.id_pattern,
                "builtin_ids": list(look.builtin_ids),
                "step_kinds": list(look.step_kinds),
            },
        }

    # --- config ---------------------------------------------------------------------------------

    def _secrets_specs(self) -> tuple[_SecretsSection, ...]:
        if self._secrets_sections is None:
            found = []
            for module in self._modules:
                model = module.section.secrets_model
                if model is None:
                    continue
                schema = section_schema(model)
                found.append(
                    _SecretsSection(
                        module.section,
                        schema,
                        tuple(secret_paths(model)),
                        frozenset(_field_paths(schema, schema)),
                    )
                )
            self._secrets_sections = tuple(found)
        return self._secrets_sections

    def _read(self) -> RawFiles:
        return read_raw_files(self._config_path, self._secrets_path)

    async def config(self, _request: web.Request) -> web.StreamResponse:
        try:
            files = await asyncio.to_thread(self._read)
        except SettingsFileError as exc:
            return web.json_response({"error": exc.to_json()}, status=409)
        raw_secrets = _v2_secrets(files.secrets)
        secrets: dict[str, Any] = {}
        for section in self._secrets_specs():
            raw = raw_secrets.get(section.spec.id)
            raw = raw if isinstance(raw, Mapping) else {}
            secrets[section.spec.id] = {
                "values": _known_values(section.schema, section.schema, raw),
                "secret_fields": {
                    path: "unset" if _value_at(raw, path) is None else "set"
                    for path in section.secret_fields
                },
            }
        return web.json_response(
            {"revision": files.revision, "config": _jsonable(files.config), "secrets": secrets}
        )

    # --- validate -------------------------------------------------------------------------------

    def _changes(self, body: Any) -> tuple[dict[str, Any], list[SecretChange]]:
        if not isinstance(body, dict) or not isinstance(body.get("config"), dict):
            raise _BadRequest
        items = body.get("secret_changes", [])
        if not isinstance(items, list):
            raise _BadRequest
        sections = {section.spec.id: section for section in self._secrets_specs()}
        changes: list[SecretChange] = []
        for item in items:
            if not isinstance(item, dict) or set(item) - {"section", "path", "op", "value"}:
                raise _BadRequest
            name, path = item.get("section"), item.get("path")
            section = sections.get(name) if isinstance(name, str) else None
            if (
                section is None
                or not isinstance(path, list)
                or not all(isinstance(part, str) for part in path)
                or tuple(path) not in section.paths
            ):
                raise _BadRequest
            op, value = item.get("op"), item.get("value")
            if op == "set" and isinstance(value, str):
                changes.append(SecretChange(section.spec.id, tuple(path), "set", value))
            elif op == "remove" and value is None:
                changes.append(SecretChange(section.spec.id, tuple(path), "remove"))
            else:
                raise _BadRequest
        return body["config"], changes

    def _errors(self, raw_config: dict[str, Any], raw_secrets: dict[str, Any]) -> list[FieldError]:
        specs = [module.section for module in self._modules]
        config, errors = validate_config_raw(raw_config, sections=specs)
        secrets_specs = [section.spec for section in self._secrets_specs()]
        secrets, secrets_errors = validate_secrets_raw(raw_secrets, specs=secrets_specs)
        errors += [_prefixed(error) for error in secrets_errors]
        if config is not None and secrets is not None:
            missing = missing_secrets(config, secrets, specs=secrets_specs)
            errors += [_prefixed(error) for error in missing]
        return errors

    async def validate(self, request: web.Request) -> web.StreamResponse:
        try:
            raw_config, changes = self._changes(await request.json())
        except (ValueError, RecursionError, _BadRequest):
            # `RecursionError`: JSON nested deeper than the parser's recursion limit.
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        try:
            file_secrets = await asyncio.to_thread(read_raw_secrets, self._secrets_path)
        except SettingsFileError as exc:
            return web.json_response({"error": exc.to_json()}, status=409)
        raw_secrets = apply_secret_changes(_v2_secrets(file_secrets), changes)
        try:
            errors = self._errors(raw_config, raw_secrets)
        except RecursionError:
            # A config nested deep enough for the copies and checks to hit the recursion limit.
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        hidden = [change.value for change in changes if change.value]
        payload = [_masked(error, hidden).to_json() for error in errors]
        return web.json_response({"ok": not payload, "errors": payload})


def _name(texts: Texts, module: Module[Any, Any]) -> str:
    """The module's name in the catalog's language (its manifest name without a catalog entry)."""
    key = f"{module.id}.name"
    return texts.text(key) if texts.has(key) else module.name


def _has_required_fields(model: type[BaseModel]) -> bool:
    """Whether an empty section (`<id>: {}`) is invalid, so turning it on needs input first."""
    try:
        model.model_validate({})
    except ValidationError:
        return True
    return False


def _prefixed(error: FieldError) -> FieldError:
    return FieldError(("secrets", *error.path), error.code, error.params, error.message)


def _mask_text(text: str, hidden: Sequence[str]) -> str:
    return MASK if any(value in text for value in hidden) else text


def _masked(error: FieldError, hidden: Sequence[str]) -> FieldError:
    """`error` with every path part and parameter that quotes a hidden value masked."""
    if not hidden:
        return error
    path = tuple(_mask_text(part, hidden) if isinstance(part, str) else part for part in error.path)
    params = {
        name: [_mask_text(item, hidden) for item in value]
        if isinstance(value, list)
        else _mask_text(value, hidden)
        if isinstance(value, str)
        else value
        for name, value in error.params.items()
    }
    return FieldError(path, error.code, params, _mask_text(error.message, hidden))
