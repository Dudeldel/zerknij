"""The settings API behind the panel's guard: schema, config read and validation (plan S10).

- `GET /api/v1/settings/schema`: everything the panel renders from, built once per daemon on the
  first request (the catalog, the section schemas, the actions' parameter schemas).
- `GET /api/v1/settings/config`: both files as they are, with their revision; secret fields only
  as `set` or `unset`, and of the secrets files' other keys only the fields the models know.
- `POST /api/v1/settings/validate`: the posted config and the secrets file with the posted changes
  applied in memory, checked as the daemon checks them at start (only `secrets.yaml` is read).
- `PUT /api/v1/settings/config` (S11): the same check, then both files written (`save.py`) and
  `{ok: true, restart: "restarting" | "reloaded" | "manual" | "none"}`; the restart (`restart.py`)
  is scheduled only after the response is written. `restarting` also carries the answering
  daemon's `instance`, so the panel waits for another one (not for one that differs from what it
  read at load). `reloaded` (layout editor spec §6): no save replaced the secrets since the start
  and the saved config differs from the one the daemon runs with only in `layout`, so the new
  layout was handed to the layout source and nothing restarts (in `manual` mode too). A stale
  revision is 409 `config_changed`, validation errors 400 `{ok: false, errors}`, a failed write
  500 `write_failed` (constant texts).
- `GET /api/v1/settings/layout` (layout editor spec §6): the layout editor's catalog
  (`layout_editor.py`: the composed default layout, the widget types and the bar entries), built
  per request from the store; the `layout` key itself the panel reads from `/config`.
- `GET /api/v1/settings/status` (S14): the last status report (`status.py`), or
  `{checked_at: null}` before the first run; `POST` runs the checks (or joins the run in progress)
  and returns the new report.
- `POST /api/v1/settings/setup/<owner>/<step>` (S15): the wizards (`wizard.py`); a section's
  `setup` in the schema is its wizard's JSON (null without one), `core.setup` maps each core key
  with a wizard (`core_setup.py`) to its JSON.

The schema's `state`, `runs` and `reason` describe the running process (the config it started
with and what the loader made of it), while `/config` describes the files now: the panel takes a
section's on/off state for editing from `/config` (S12, S13), and the schema's for "runs now".

Error bodies come in two shapes:

- a file that cannot be read or parsed, or (on a save) is a symlink: 409 `{error: {code, params}}`
  (catalog code and params);
- a malformed request (400), `config_changed` (409), `write_failed` (500) and the guard's
  rejections (401, 403): `{ok: false, error: {code, message}}`, as the rest of the API.

No response holds a secret value: secret fields are never read into a response, and the values
of posted secret changes are never echoed (error parameters that would quote one are masked) or
logged.
"""

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import structlog
from aiohttp import web
from aiohttp.abc import AbstractStreamWriter
from aiohttp.typedefs import Handler
from aiohttp.web_request import BaseRequest
from pydantic import BaseModel, ValidationError, create_model

from zerknij.api.server import error_response
from zerknij.catalog import TopicCatalog
from zerknij.config import Config
from zerknij.core.actions import ActionRegistry
from zerknij.core.i18n import LANGUAGES, Texts
from zerknij.core.loader import Resolution
from zerknij.core.model import FieldError, Strict
from zerknij.core.modules import Module
from zerknij.core.sections import SectionSpec
from zerknij.core.topics import TopicStatus
from zerknij.i18n import load_texts
from zerknij.layout.config import CarouselConfig, LayoutConfig
from zerknij.modules.macros import MACRO_LOOK
from zerknij.platform.service import ServiceInstaller
from zerknij.settings.core_setup import core_setups
from zerknij.settings.files import (
    RawFiles,
    SettingsFileError,
    jsonable,
    read_raw_files,
    read_raw_secrets,
)
from zerknij.settings.layout_editor import editor_payload
from zerknij.settings.payload import MASK, mask_text, strict_loads
from zerknij.settings.restart import Restarter, layout_only
from zerknij.settings.save import (
    CONFIG_CHANGED_MESSAGE,
    WRITE_FAILED_MESSAGE,
    Conflict,
    Rejected,
    SaveFailed,
    SecretChange,
    SettingsWriter,
    apply_secret_changes,
    same_data,
    v2_secrets,
    validate_files,
)
from zerknij.settings.schema_export import is_secret, object_schema, secret_paths, section_schema
from zerknij.settings.status import StatusBoard, report_to_json
from zerknij.settings.wizard import WizardEngine, WizardEnv, WizardOwner

__all__ = [
    "CONFIG_PATH",
    "CORE_KEYS",
    "LAYOUT_PATH",
    "MASK",
    "READONLY_KEYS",
    "SCHEMA_PATH",
    "STATUS_PATH",
    "VALIDATE_PATH",
    "SettingsApi",
    "core_model",
]

log = structlog.get_logger()

SCHEMA_PATH = "/api/v1/settings/schema"
CONFIG_PATH = "/api/v1/settings/config"
VALIDATE_PATH = "/api/v1/settings/validate"
STATUS_PATH = "/api/v1/settings/status"
LAYOUT_PATH = "/api/v1/settings/layout"

# The core keys of `config.yaml` the panel's "Rdzeń" card edits (plan, note 18).
CORE_KEYS: tuple[str, ...] = ("api", "privacy", "logging", "ui", "display_usb", "carousel")
# Changing these would cut the panel off its daemon (plan, note 17).
READONLY_KEYS: tuple[str, ...] = ("api.listen", "api.allow_lan")
# Sections with their own editor instead of the generic form (spec: the contract's exception).
EDITORS: Mapping[str, Literal["form", "macros"]] = {"macros": "macros"}
BAD_REQUEST_MESSAGE = "Niepoprawne żądanie API ustawień"


def core_model() -> type[BaseModel]:
    """A model of the core keys alone (`Config` without its internal fields and `version`)."""
    fields: dict[str, Any] = {
        name: (field.annotation, field)
        for name, field in Config.model_fields.items()
        if name in CORE_KEYS
    }
    return create_model("CoreConfig", __base__=Strict, **fields)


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
            values[name] = jsonable(value)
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
    """The settings API's handlers, over the running daemon's modules, config and actions."""

    def __init__(
        self,
        *,
        modules: Sequence[Module[Any, Any]],
        catalog: TopicCatalog,
        topic_state: Callable[[str], TopicStatus | None],
        config: Config,
        resolution: Resolution,
        built: Sequence[str],
        registry: ActionRegistry,
        service: ServiceInstaller | None,
        config_path: Path,
        secrets_path: Path,
        instance: str,
        request_stop: Callable[[], None],
        status: StatusBoard,
        request_restart: Callable[[], None] | None = None,
        wizard_env: WizardEnv,
        firmware: bool = False,
        reload_layout: Callable[[LayoutConfig | None, CarouselConfig], None] | None = None,
    ) -> None:
        """`catalog`: the daemon's topic and widget catalog; `topic_state`: a registered topic's
        status in the store (None: not registered), for the layout editor's availability.
        `firmware`: the daemon can flash the installer's firmware (the board wizard's firmware
        steps). `reload_layout`: hands new `layout` and `carousel` keys to the running layout
        source (a save that changes only those then answers `reloaded`; without it every written
        save restarts)."""
        self._modules = tuple(modules)
        self._catalog = catalog
        self._topic_state = topic_state
        self._config = config
        self._resolution = resolution
        self._built = frozenset(built)
        self._registry = registry
        self._service = service
        self._config_path = config_path
        self._secrets_path = secrets_path
        self.instance = instance
        self._request_stop = request_stop
        self._request_restart = request_restart
        self._reload_layout = reload_layout
        # A written save replaced `secrets.yaml` since the start: the daemon runs older secrets, so
        # no later save is layout-only either (it waits for the restart, plan note 9).
        self._secrets_pending = False
        self.status = status
        self._writer = SettingsWriter(
            config_path, secrets_path, sections=[module.section for module in self._modules]
        )
        self._schema: dict[str, Any] | None = None
        self._restarter: Restarter | None = None
        self._secrets_sections: tuple[_SecretsSection, ...] | None = None
        self._lock = asyncio.Lock()
        # The core wizards as registered when the daemon starts.
        self._core_setups = core_setups(firmware=firmware)
        self.wizard = WizardEngine(self._wizard_owners(), wizard_env, self.save_section)

    def routes(self, protect: Callable[[Handler], Handler]) -> list[web.RouteDef]:
        """The API's routes, each wrapped by `protect` (the guard's, for JSON)."""
        return [
            web.get(SCHEMA_PATH, protect(self.schema)),
            web.get(CONFIG_PATH, protect(self.config)),
            web.post(VALIDATE_PATH, protect(self.validate)),
            web.put(CONFIG_PATH, protect(self.save)),
            web.get(LAYOUT_PATH, protect(self.layout)),
            web.get(STATUS_PATH, protect(self.status_report)),
            web.post(STATUS_PATH, protect(self.check_status)),
            *self.wizard.routes(protect),
        ]

    def _wizard_owners(self) -> list[WizardOwner]:
        owners = []
        for module in self._modules:
            if module.setup is None:
                continue
            secrets = {s.spec.id: s for s in self._secrets_specs()}.get(module.id)
            owners.append(
                WizardOwner(
                    module.id,
                    module.setup,
                    module.section,
                    secret_paths=frozenset() if secrets is None else secrets.paths,
                    secret_fields=frozenset()
                    if secrets is None
                    else frozenset(secrets.secret_fields),
                )
            )
        owners += [WizardOwner(key, spec, None) for key, spec in self._core_setups.items()]
        return owners

    async def close(self) -> None:
        """Cancel a pending restart and a status run (the daemon is stopping)."""
        await self.status.close()
        if self._restarter is not None:
            await self._restarter.close()

    # --- schema ---------------------------------------------------------------------------------

    async def schema(self, _request: web.Request) -> web.StreamResponse:
        restarter = await self._get_restarter()
        async with self._lock:
            if self._schema is None:
                self._schema = self._build_schema()
        return web.json_response({**self._schema, "restart": restarter.mode()})

    async def _get_restarter(self) -> Restarter:
        """The restarter, with `runs_this_process()` asked once (it may run a command)."""
        async with self._lock:
            if self._restarter is None:
                service = self._service
                runs = (
                    False if service is None else await asyncio.to_thread(service.runs_this_process)
                )
                self._restarter = Restarter(
                    service,
                    runs_as_service=runs,
                    request_stop=self._request_stop,
                    request_restart=self._request_restart,
                )
            return self._restarter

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
                    "setup": None if module.setup is None else module.setup.to_json(),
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
                "setup": {key: spec.to_json() for key, spec in self._core_setups.items()},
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
        raw_secrets = v2_secrets(files.secrets)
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
            {"revision": files.revision, "config": jsonable(files.config), "secrets": secrets}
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
                if value:  # an empty value means "unchanged"
                    changes.append(SecretChange(section.spec.id, tuple(path), "set", value))
            elif op == "remove" and value is None:
                changes.append(SecretChange(section.spec.id, tuple(path), "remove"))
            else:
                raise _BadRequest
        return body["config"], changes

    def _errors(self, raw_config: dict[str, Any], raw_secrets: dict[str, Any]) -> list[FieldError]:
        return validate_files(
            raw_config, raw_secrets, sections=[module.section for module in self._modules]
        )

    async def validate(self, request: web.Request) -> web.StreamResponse:
        try:
            raw_config, changes = self._changes(await request.json(loads=strict_loads))
        except (ValueError, RecursionError, _BadRequest):
            # `RecursionError`: JSON nested deeper than the parser's recursion limit.
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        try:
            file_secrets = await asyncio.to_thread(read_raw_secrets, self._secrets_path)
        except SettingsFileError as exc:
            return web.json_response({"error": exc.to_json()}, status=409)
        raw_secrets = apply_secret_changes(v2_secrets(file_secrets), changes)
        try:
            errors = self._errors(raw_config, raw_secrets)
        except RecursionError:
            # A config nested deep enough for the copies and checks to hit the recursion limit.
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        hidden = [change.value for change in changes if change.value]
        payload = [_masked(error, hidden).to_json() for error in errors]
        return web.json_response({"ok": not payload, "errors": payload})

    # --- layout editor --------------------------------------------------------------------------

    async def layout(self, _request: web.Request) -> web.StreamResponse:
        payload = editor_payload(self._catalog, self._modules, self._topic_state)
        return web.json_response(payload.model_dump(mode="json"))

    # --- status ---------------------------------------------------------------------------------

    async def status_report(self, _request: web.Request) -> web.StreamResponse:
        last = self.status.last
        return web.json_response({"checked_at": None} if last is None else report_to_json(last))

    async def check_status(self, _request: web.Request) -> web.StreamResponse:
        return web.json_response(report_to_json(await self.status.refresh()))

    # --- save -----------------------------------------------------------------------------------

    async def save(self, request: web.Request) -> web.StreamResponse:
        try:
            body = await request.json(loads=strict_loads)
            raw_config, changes = self._changes(body)
            expected = body.get("revision")
            if not isinstance(expected, str):
                raise _BadRequest
        except (ValueError, RecursionError, _BadRequest):
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        return await self._write(raw_config, changes, expected)

    async def save_section(
        self, owner: str, draft: dict[str, Any], changes: list[SecretChange], base: Any
    ) -> web.StreamResponse:
        """A wizard's save: `draft` at the key `owner` of the config as it is now, `changes` to
        the secrets, then as `PUT /config`. `base` is that key as the panel read it: when the
        file holds something else now (a hand edit, plan note 19), nothing is written and the
        answer is 409 `config_changed`; a change of another key is no conflict."""
        try:
            files = await asyncio.to_thread(self._read)
        except SettingsFileError as exc:
            return web.json_response({"error": exc.to_json()}, status=409)
        if not same_data(jsonable(files.config.get(owner)), base):
            return error_response("config_changed", CONFIG_CHANGED_MESSAGE, status=409)
        return await self._write({**files.config, owner: draft}, changes, files.revision)

    async def _write(
        self, raw_config: dict[str, Any], changes: list[SecretChange], expected: str
    ) -> web.StreamResponse:
        try:
            # The writer's lock is held in its thread, so a cancelled request cannot let the next
            # save in before this one is done.
            result = await asyncio.to_thread(self._writer.save, raw_config, changes, expected)
        except SettingsFileError as exc:
            return web.json_response({"error": exc.to_json()}, status=409)
        except SaveFailed as exc:
            log.error("settings_save_failed", step=exc.step, path=str(exc.path), reason=exc.reason)
            return error_response("write_failed", WRITE_FAILED_MESSAGE, status=500)
        except RecursionError:
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        if isinstance(result, Conflict):
            return error_response("config_changed", CONFIG_CHANGED_MESSAGE, status=409)
        if isinstance(result, Rejected):
            hidden = [change.value for change in changes if change.value]
            payload = [_masked(error, hidden).to_json() for error in result.errors]
            return web.json_response({"ok": False, "errors": payload}, status=400)
        if not result.changed:
            return web.json_response({"ok": True, "restart": "none"})
        self._secrets_pending |= result.secrets_changed
        saved = result.config
        if (
            self._reload_layout is not None
            and saved is not None
            and not self._secrets_pending
            and layout_only(self._config, saved)
        ):
            self._reload_layout(saved.layout, saved.carousel)
            # Keeps the API's copy of the running config accurate.
            self._config = self._config.model_copy(
                update={"layout": saved.layout, "carousel": saved.carousel}
            )
            log.info("settings_layout_reloaded")
            return web.json_response({"ok": True, "restart": "reloaded"})
        restarter = await self._get_restarter()
        if restarter.mode() == "manual":
            return web.json_response({"ok": True, "restart": "manual"})
        return _ThenResponse(
            text=json.dumps({"ok": True, "restart": "restarting", "instance": self.instance}),
            content_type="application/json",
            then=restarter.schedule,
        )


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


def _masked(error: FieldError, hidden: Sequence[str]) -> FieldError:
    """`error` with every path part and parameter that quotes a hidden value masked."""
    if not hidden:
        return error
    path = tuple(mask_text(part, hidden) if isinstance(part, str) else part for part in error.path)
    params = {
        name: [mask_text(item, hidden) for item in value]
        if isinstance(value, list)
        else mask_text(value, hidden)
        if isinstance(value, str)
        else value
        for name, value in error.params.items()
    }
    return FieldError(path, error.code, params, mask_text(error.message, hidden))


class _ThenResponse(web.Response):
    """A response that calls `then` once it is written to the client (or failed to be).

    aiohttp writes the returned response after the handler (and the guard, which adds headers)
    returns; `write_eof` is the last step, so `then` runs only after the whole body was handed to
    the transport. A client that is gone by then still gets `then`: the files are saved already.
    """

    def __init__(self, *, then: Callable[[], None], **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._then: Callable[[], None] | None = then

    async def prepare(self, request: BaseRequest) -> AbstractStreamWriter | None:
        try:
            return await super().prepare(request)
        except BaseException:
            self._fire()
            raise

    async def write_eof(self, data: bytes = b"") -> None:
        try:
            await super().write_eof(data)
        finally:
            self._fire()

    def _fire(self) -> None:
        then, self._then = self._then, None
        if then is not None:
            then()
