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

from zerknij.core.model import Strict as _Strict
from zerknij.core.sections import C, SectionSpec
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
        raise ValueError(f"api.listen musi mieć postać host:port, jest {listen!r}")
    return match["v6"] or match["host"], int(match["port"])


class ApiConfig(_Strict):
    listen: str = "127.0.0.1:8765"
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
            raise ValueError(
                f"api.listen={self.listen!r} nie jest adresem lokalnym; "
                "ustaw api.allow_lan: true, jeśli to zamierzone"
            )
        return self


class PrivacyConfig(_Strict):
    show_counts: bool = True


class LoggingConfig(_Strict):
    level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"


class UiConfig(_Strict):
    """Display client: directory with the built `index.html`, served under `/ui/`."""

    dir: Path | None = None

    @field_validator("dir")
    @classmethod
    def _check_dir(cls, value: Path | None) -> Path | None:
        if value is None:
            return None
        value = value.expanduser()
        if not value.is_absolute():
            raise ValueError("ui.dir musi być ścieżką bezwzględną (albo zaczynać się od ~)")
        return value


class DisplayUsbConfig(_Strict):
    """Display board over USB (`/dev/ttyACM*`, 303a:1001).

    With `false` the daemon does not touch serial ports or sysfs.
    """

    enabled: bool = True


# Sections not owned by a module yet: none since the macros moved; F1 removes this transition.
UNMIGRATED_SECTIONS: tuple[SectionSpec[Any, Any], ...] = ()


def known_sections() -> tuple[SectionSpec[Any, Any], ...]:
    """Every section a config may have: the unmigrated ones, then the built-in modules'."""
    return UNMIGRATED_SECTIONS + tuple(m.section for m in BUILTIN_MODULES)


class Config(_Strict):
    """Core keys as fields; every other top-level key is a section (`config_from_raw`)."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    version: Literal[2] = 2
    api: ApiConfig = Field(default_factory=ApiConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    display_usb: DisplayUsbConfig = Field(default_factory=DisplayUsbConfig)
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
_UNMIGRATED_IDS = frozenset(spec.id for spec in UNMIGRATED_SECTIONS)


def _error_lines(exc: ValidationError, prefix: tuple[str, ...] = ()) -> list[str]:
    lines = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in (*prefix, *err["loc"])) or "(całość)"
        lines.append(f"  - {loc}: {err['msg'].removeprefix('Value error, ')}")
    return lines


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
    # Imported here: config_migration imports ConfigError from this module.
    from zerknij.config_migration import CONFIG_VERSION, config_version, migrate_config_1_to_2

    try:
        version = config_version(raw)
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    if version == 1:
        raw = migrate_config_1_to_2(raw)
    elif version != CONFIG_VERSION:
        raise ConfigError(
            f"{source}: nieobsługiwana wersja konfiguracji {version} "
            f"(obsługiwana: {CONFIG_VERSION})"
        )
    specs = {spec.id: spec for spec in (known_sections() if sections is None else sections)}
    lines: list[str] = []
    config: Config | None = None
    try:
        config = Config.model_validate({k: v for k, v in raw.items() if k in _CORE_KEYS})
    except ValidationError as exc:
        lines += _error_lines(exc)
    models: dict[str, BaseModel] = {}
    switched_off: set[str] = set()
    for key, value in raw.items():
        if key in _CORE_KEYS:
            continue
        spec = specs.get(key)
        if spec is None:
            lines.append(f"  - {key}: nieznany klucz")
            continue
        if isinstance(value, Mapping) and "enabled" in value:
            # The switch belongs to every section, not to its model; a switched-off section's
            # other keys are kept in the file but not validated.
            switch = value["enabled"]
            value = {k: v for k, v in value.items() if k != "enabled"}
            try:
                enabled = _ENABLED.validate_python(switch)
            except ValidationError as exc:
                lines += _error_lines(exc, (key, "enabled"))
            else:
                if not enabled and key in _UNMIGRATED_IDS:
                    # Hand-wired code still expects these sections; lifts as each one moves.
                    lines.append(f"  - {key}.enabled: wyłączanie tej sekcji jeszcze nieobsługiwane")
                    continue
                if not enabled:
                    switched_off.add(key)
                    continue
        if value is None and not spec.default_enabled:
            continue  # an empty optional section is an absent one
        try:
            models[key] = spec.model.model_validate(value)
        except ValidationError as exc:
            lines += _error_lines(exc, (key,))
    if lines or config is None:
        raise ConfigError("\n".join([f"{source}: błędy konfiguracji:", *lines]))
    return config.model_copy(update={"sections": models, "switched_off": frozenset(switched_off)})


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
