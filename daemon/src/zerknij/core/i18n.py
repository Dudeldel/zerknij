"""Texts in the supported languages: a message (code and parameters) and its renderer.

A catalog is a flat `{key: text}` mapping per language. A text has placeholders:

- `{name}`: the parameter `name`; an `int` is written in decimal, a nested `Message` is rendered
  recursively in the same language, a list is joined with `, `;
- `{name|SEP}`: the same, a list joined with `SEP` (any characters but `}`; on a non-list
  parameter the separator is ignored);
- `{{` and `}}`: a literal `{` and `}`.

Anything else with a brace stays literal. Floats, dates and octal modes are formatted by the
caller into a `str`. The JS renderer of the panel follows this grammar and these rules exactly;
the cases both sides pass are in `tests/fixtures/i18n_vectors.json`.

Failure rules (a JS twin must copy them):

- a placeholder whose parameter is missing raises `TextsError` (also inside a nested message);
- a parameter that is not a `str`, an `int`, a `Message` or a list raises `TextsError`: `bool`,
  floats and `None` included; an `int` outside the JS safe-integer range, +-(2^53 - 1), too;
- a list item that is not a `str` or a `Message` raises `TextsError`;
- a code missing from the catalog renders as the code itself (and is logged once), whatever the
  parameters.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal

import structlog

log = structlog.get_logger(__name__)

Language = Literal["pl", "en"]
LANGUAGES: tuple[Language, ...] = ("pl", "en")
DEFAULT_LANGUAGE: Language = "pl"

# Keys of the core catalogs start with one of these; a module's keys start with `<module id>.`.
CORE_KEY_PREFIXES: tuple[str, ...] = (
    "panel.",
    "wizard.",
    "error.",
    "core.",
    "check.",
    "check_name.",
    "disabled.",
    "display_usb.",
)

type Param = str | int | Message | Sequence[str | Message]

# The largest `int` the JS renderer reads without a loss: 2^53 - 1.
MAX_SAFE_INT = 2**53 - 1
DEFAULT_SEPARATOR = ", "
# One token per match, tried left to right: an escaped brace or a placeholder.
_TOKEN = re.compile(r"\{\{|\}\}|\{([A-Za-z_][A-Za-z0-9_]*)(?:\|([^}]*))?\}")


class TextsError(Exception):
    """A catalog that does not load, or a message that cannot be rendered."""


@dataclass(frozen=True)
class Message:
    """A text to show, as a catalog key with its parameters (rendered per language)."""

    code: str
    params: Mapping[str, Param] = field(default_factory=dict)

    # Parameters may hold lists, so a message is not hashable.
    __hash__: ClassVar[None] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        # A plain copy (lists become tuples): the caller's dict and lists do not change what the
        # message renders, and `deepcopy`, `pickle` and pydantic still work on it.
        copied = {
            name: value
            if isinstance(value, str | Message) or not isinstance(value, Sequence)
            else tuple(value)
            for name, value in self.params.items()
        }
        object.__setattr__(self, "params", copied)

    def to_json(self) -> dict[str, Any]:
        return {"code": self.code, "params": params_to_json(self.params)}


def params_to_json(params: Mapping[str, Param]) -> dict[str, Any]:
    """Parameters as JSON: nested messages as `{code, params}`, lists as lists."""
    return {name: _param_json(value) for name, value in params.items()}


def _param_json(value: Param) -> Any:
    if isinstance(value, Message):
        return value.to_json()
    if isinstance(value, str | int):
        return value
    return [item.to_json() if isinstance(item, Message) else item for item in value]


class Texts:
    """The catalog of one language, with the renderer."""

    def __init__(self, language: Language, entries: Mapping[str, str]) -> None:
        self.language = language
        self._entries = dict(entries)
        self._reported: set[str] = set()

    def has(self, key: str) -> bool:
        return key in self._entries

    def text(self, key: str) -> str:
        """The raw text of `key`; `KeyError` when missing."""
        return self._entries[key]

    def entries(self) -> dict[str, str]:
        """Every key with its raw text (a copy), e.g. for the panel to render on its own."""
        return dict(self._entries)

    def render(self, message: Message) -> str:
        template = self._entries.get(message.code)
        if template is None:
            if message.code not in self._reported:
                self._reported.add(message.code)
                log.warning("i18n_missing_key", key=message.code, language=self.language)
            return message.code
        return _TOKEN.sub(lambda match: self._expand(message, match), template)

    def _expand(self, message: Message, match: re.Match[str]) -> str:
        token = match.group(0)
        if token == "{{":
            return "{"
        if token == "}}":
            return "}"
        name = match.group(1)
        if name not in message.params:
            raise TextsError(f"{message.code}: missing parameter {name!r}")
        separator = DEFAULT_SEPARATOR if match.group(2) is None else match.group(2)
        return self._value(message, name, message.params[name], separator)

    def _value(self, message: Message, name: str, value: object, separator: str) -> str:
        if isinstance(value, Message):
            return self.render(value)
        if isinstance(value, str):
            return value
        if isinstance(value, int) and not isinstance(value, bool):
            if abs(value) > MAX_SAFE_INT:
                raise TextsError(f"{message.code}: unsupported value for parameter {name!r}")
            return str(value)
        if isinstance(value, Sequence):
            return separator.join(self._item(message, name, item) for item in value)
        raise TextsError(f"{message.code}: unsupported value for parameter {name!r}")

    def _item(self, message: Message, name: str, item: object) -> str:
        if isinstance(item, Message):
            return self.render(item)
        if isinstance(item, str):
            return item
        raise TextsError(f"{message.code}: unsupported list item in parameter {name!r}")


def merge_catalogs(
    language: Language,
    core: Mapping[str, str],
    modules: Mapping[str, Mapping[str, str]],
) -> Texts:
    """The core catalog and the module catalogs (by module id) as one `Texts`.

    Core keys must carry a core prefix and a module's keys the prefix `<id>.`, which must not be
    a core prefix (so no key can be in two catalogs).
    """
    entries: dict[str, str] = {}

    def add(owner: str, key: str, text: object, prefixes: tuple[str, ...]) -> None:
        if not key.startswith(prefixes):
            raise TextsError(
                f"{language}: {owner} key {key!r} lacks the prefix {' or '.join(prefixes)}"
            )
        if not isinstance(text, str):
            raise TextsError(f"{language}: {owner} key {key!r} is not text")
        entries[key] = text

    for key, text in core.items():
        add("core", key, text, CORE_KEY_PREFIXES)
    for module_id, catalog in modules.items():
        if f"{module_id}." in CORE_KEY_PREFIXES:
            raise TextsError(f"{language}: module id {module_id!r} collides with a core key prefix")
        for key, text in catalog.items():
            add(f"module {module_id}", key, text, (f"{module_id}.",))
    return Texts(language, entries)
