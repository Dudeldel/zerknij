"""Loading and validation of config.yaml (spec §13). Unknown keys are an error."""

import ipaddress
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from zerknij.core.i18n import DEFAULT_LANGUAGE, Language
from zerknij.core.model import FieldError, custom_error, error_lines, field_errors
from zerknij.core.model import Strict as _Strict
from zerknij.core.modules import DEFAULT_LISTEN
from zerknij.core.sections import C, SectionSpec
from zerknij.layout.config import CarouselConfig, LayoutConfig
from zerknij.modules import BUILTIN_MODULES

_LISTEN_RE = re.compile(
    r"(?:\[(?P<v6>[0-9A-Fa-f:.]+)\]|(?P<host>[^:\[\]]+)):(?P<port>\d{1,5})", re.ASCII
)
_WILDCARD_TO_LOOPBACK = {"0.0.0.0": "127.0.0.1", "::": "::1"}


class ConfigError(Exception):
    """Configuration error with a message readable by a human."""


def _split_listen(listen: str) -> tuple[str, int]:
    """Split host:port (IPv6 in square brackets); ValueError on a malformed value."""
    match = _LISTEN_RE.fullmatch(listen)
    if match is None or int(match["port"]) > 65535:
        raise custom_error(
            "core.error.listen_format",
            "api.listen musi mieć postać host:port, jest {listen}",
            listen=repr(listen),
        )
    return match["v6"] or match["host"], int(match["port"])


class ApiConfig(_Strict):
    listen: str = DEFAULT_LISTEN
    allow_lan: bool = False
    max_items: int = Field(default=20, ge=1, le=100)

    @property
    def host(self) -> str:
        return _split_listen(self.listen)[0]

    @property
    def port(self) -> int:
        return _split_listen(self.listen)[1]

    @property
    def client_url(self) -> str:
        """Address the local CLI uses to connect to the daemon."""
        host = _WILDCARD_TO_LOOPBACK.get(self.host, self.host)
        if ":" in host:
            host = f"[{host}]"
        return f"http://{host}:{self.port}"

    @model_validator(mode="after")
    def _check_listen(self) -> "ApiConfig":
        host = _split_listen(self.listen)[0]
        try:
            loopback = ipaddress.ip_address(host).is_loopback
        except ValueError:
            loopback = host.lower() == "localhost"
        if not loopback and not self.allow_lan:
            raise custom_error(
                "core.error.listen_not_local",
                "api.listen={listen} nie jest adresem lokalnym; "
                "ustaw api.allow_lan: true, jeśli to zamierzone",
                listen=repr(self.listen),
            )
        return self


class PrivacyConfig(_Strict):
    show_counts: bool = True


class LoggingConfig(_Strict):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class UiConfig(_Strict):
    """Display client: directory with the built `index.html`, served under `/ui/`."""

    dir: Path | None = None
    language: Language = DEFAULT_LANGUAGE

    @field_validator("dir")
    @classmethod
    def _check_dir(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        value = value.expanduser()
        if not value.is_absolute():
            raise custom_error(
                "core.error.ui_dir_absolute",
                "ui.dir musi być ścieżką bezwzględną (albo zaczynać się od ~)",
            )
        return value


class DisplayUsbConfig(_Strict):
    """Display board over USB (`/dev/ttyACM*`, 303a:1001).

    With `false` the daemon does not touch serial ports or sysfs.
    """

    enabled: bool = True


def known_sections() -> tuple[SectionSpec[Any, Any], ...]:
    """Every section a config may have: the built-in modules', in registry order."""
    return tuple(m.section for m in BUILTIN_MODULES)


class Config(_Strict):
    """Core keys as fields; every other top-level key is a section (`config_from_raw`)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    version: Literal[2] = 2
    api: ApiConfig = Field(default_factory=ApiConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    display_usb: DisplayUsbConfig = Field(default_factory=DisplayUsbConfig)
    carousel: CarouselConfig = Field(default_factory=CarouselConfig)
    # Screens of widgets for the display; None is the default layout. Not in the panel's forms.
    layout: LayoutConfig | None = None
    # Validated section models by section id (internal; not a YAML key).
    sections: dict[str, BaseModel] = Field(default_factory=dict)
    # Ids of sections with `enabled: false` (internal; not a YAML key).
    switched_off: frozenset[str] = frozenset()

    def section(self, spec: SectionSpec[C, Any]) -> C | None:
        """The section's model; its defaults when absent and enabled by default, else None.

        Also None for a section switched off with `enabled: false`.
        """
        if spec.id in self.switched_off:
            return None
        model = self.sections.get(spec.id)
        if model is None:
            return spec.model() if spec.default_enabled else None
        if not isinstance(model, spec.model):
            raise TypeError(
                f"section {spec.id} holds {type(model).__name__}, not {spec.model.__name__}"
            )
        return model


_CORE_KEYS = frozenset(Config.model_fields) - {"sections", "switched_off"}
_ENABLED = TypeAdapter(StrictBool)
# A bad `version` is reported alone, as a whole-config message.
_VERSION_CODES = frozenset({"core.error.config_version", "core.error.config_version_type"})


def _key(key: object) -> str | int:
    return key if isinstance(key, str | int) and not isinstance(key, bool) else str(key)


def config_version_error(version: int) -> FieldError:
    """`core.error.config_version`: a config version that is not the supported one (also the
    settings panel's refusal to write version 1)."""
    # Imported here: config_migration imports ConfigError from this module.
    from zerknij.config_migration import CONFIG_VERSION

    return FieldError(
        ("version",),
        "core.error.config_version",
        {"version": str(version), "supported": CONFIG_VERSION},
        f"nieobsługiwana wersja konfiguracji {version} (obsługiwana: {CONFIG_VERSION})",
    )


def validate_config_raw(
    raw: Mapping[str, Any],
    *,
    sections: Sequence[SectionSpec[Any, Any]] | None = None,
) -> tuple[Config | None, list[FieldError]]:
    """Validate a raw config (v1 is migrated in memory): the config, or every error as a code.

    `sections` are the known sections (default `known_sections()`). A bad `version` is the only
    error returned (`core.error.config_version`, `core.error.config_version_type`); the others
    come in the order the CLI prints them. The result is `(None, errors)` or `(config, [])`.
    """
    # Imported here: config_migration imports ConfigError from this module.
    from zerknij.config_migration import CONFIG_VERSION, config_version, migrate_config_1_to_2

    try:
        version = config_version(raw)
    except ConfigError as exc:
        error = FieldError(
            ("version",),
            "core.error.config_version_type",
            {"version": repr(raw["version"])},
            str(exc),
        )
        return None, [error]
    if version == 1:
        raw = migrate_config_1_to_2(raw)
    elif version != CONFIG_VERSION:
        return None, [config_version_error(version)]
    specs = {spec.id: spec for spec in (known_sections() if sections is None else sections)}
    errors: list[FieldError] = []
    config: Config | None = None
    try:
        config = Config.model_validate({k: v for k, v in raw.items() if k in _CORE_KEYS})
    except ValidationError as exc:
        errors += field_errors(exc)
    models: dict[str, BaseModel] = {}
    switched_off: set[str] = set()
    for key, value in raw.items():
        if key in _CORE_KEYS:
            continue
        spec = specs.get(key)
        if spec is None:
            errors.append(FieldError((_key(key),), "core.error.unknown_key", {}, "nieznany klucz"))
            continue
        if isinstance(value, Mapping) and "enabled" in value:
            # The switch belongs to every section, not to its model; a switched-off section's
            # other keys are kept in the file but not validated.
            switch = value["enabled"]
            value = {k: v for k, v in value.items() if k != "enabled"}
            try:
                enabled = _ENABLED.validate_python(switch)
            except ValidationError as exc:
                errors += field_errors(exc, (key, "enabled"))
            else:
                if not enabled:
                    switched_off.add(key)
                    continue
        if value is None and not spec.default_enabled:
            continue  # an empty optional section is an absent one
        try:
            models[key] = spec.model.model_validate(value)
        except ValidationError as exc:
            errors += field_errors(exc, (key,))
    if errors or config is None:
        return None, errors
    return config.model_copy(
        update={"sections": models, "switched_off": frozenset(switched_off)}
    ), []


def config_from_raw(
    raw: Mapping[str, Any],
    *,
    source: str,
    sections: Sequence[SectionSpec[Any, Any]] | None = None,
) -> Config:
    """Validate a raw config (v1 is migrated in memory); every error in one ConfigError.

    `source` names the config in errors; `sections` are the known sections
    (default `known_sections()`).
    """
    config, errors = validate_config_raw(raw, sections=sections)
    if config is None or errors:
        if errors and errors[0].code in _VERSION_CODES:
            raise ConfigError(f"{source}: {errors[0].message}")
        raise ConfigError("\n".join([f"{source}: błędy konfiguracji:", *error_lines(errors)]))
    return config


def load_config(path: Path) -> Config:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ConfigError(f"Brak pliku konfiguracji {path} (wzór: config.example.yaml)") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{path}: nie można odczytać pliku: {exc}") from exc
    return config_from_raw(parse_config_text(path, text), source=str(path))


def parse_config_text(path: Path, text: str) -> dict[str, Any]:
    """The raw top-level mapping of a config file's text (empty file: `{}`). Error: ConfigError."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: niepoprawny YAML: {exc}") from exc
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: oczekiwano mapy na najwyższym poziomie")
    return raw
