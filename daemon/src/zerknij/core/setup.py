"""Setup wizards: the steps a module declares in `Module.setup` and what their handlers get.

A wizard (`SetupSpec`) is a sequence of steps the settings panel walks through. The steps are
declarative; a module writes only async Python handlers (in its `setup.py`), which the daemon's
wizard engine (`settings/wizard.py`) calls with a `SetupContext`. The panel renders every step
itself from the wizard's JSON (`SetupSpec.to_json`), which holds no handler.

Step kinds:

- `info`: text, links and, with `values`, values to copy (paths, commands; or a `StepOutcome`
  whose lines say why there are none);
- `form`: fields of the section (`fields`) and of its secrets model (`secret_fields`), as dotted
  paths, and `inputs` that are not config (a file to paste or upload); with `submit`, a handler
  checks them when the user moves on;
- `check`, `action`: a button that runs `handler` (a test of a connection; a side effect);
- `choose`: `options` lists what to choose from (with `search`, for a typed query of at least
  `min_query` characters), and the choice goes into `field`, or to the `apply` handler, which
  returns the draft changes; `options` may return `Choices` to add lines (why the list is empty);
- `oauth`: `start` returns the authorization URL, `finish` handles the redirect back;
- `save`: saves the draft (and restarts the daemon); the wizard resumes at the next step;
- `wait`: the panel polls `handler` every `interval_s` until it says done.

Texts (the module's catalog, or the core's for a core wizard): `<owner>.setup.<step>.title`
(required) and `.body` (optional); an input's label `<owner>.setup.<step>.<input>` and a select
option's `<owner>.setup.<step>.<input>.<option>`; a link's `label_key` is any catalog key; an
action's button `<owner>.setup.<step>.button` (optional, default "Sprawdź"), or a shared text
named by `ActionStep.button`.

Handlers never get or return secret values in logs: a `CopyValue(secret=True)` and an
`OAuthBegin.pending` are left out of their reprs, as are the typed secrets of a context.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal
from urllib.parse import urlsplit

from zerknij.core.checks import Check
from zerknij.core.i18n import Message

if TYPE_CHECKING:
    import httpx

    from zerknij.core.clock import Clock
    from zerknij.core.i18n import Language
    from zerknij.core.modules import ServiceKey
    from zerknij.core.store import StateStore
    from zerknij.platform.base import Platform

__all__ = [
    "JSON",
    "ActionStep",
    "CheckStep",
    "Choices",
    "ChooseStep",
    "CopyValue",
    "FormStep",
    "InfoStep",
    "InfoValues",
    "Input",
    "Link",
    "OAuthBegin",
    "OAuthFinish",
    "OAuthStart",
    "OAuthStep",
    "Option",
    "OptionsHandler",
    "SaveStep",
    "SetupContext",
    "SetupSpec",
    "Step",
    "StepHandler",
    "StepOutcome",
    "WaitHandler",
    "WaitOutcome",
    "WaitStep",
    "required_text_keys",
]

type JSON = bool | int | float | str | list[JSON] | dict[str, JSON] | None

KEY = re.compile(r"[a-z][a-z0-9_]*", re.ASCII)
# A dotted field path of a section (`jira.site`).
FIELD_PATH = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)*", re.ASCII)
# A catalog key (`wizard.show_token`, `mail.setup.token.button`).
TEXT_KEY = re.compile(r"[a-z][a-z0-9_]*(\.[a-z0-9_]+)+", re.ASCII)
# Text suffixes of a step's own keys, so no input may take them.
STEP_TEXTS = frozenset({"title", "body", "button"})


@dataclass(frozen=True)
class CopyValue:
    """A value the panel shows with a "Kopiuj" button; a `secret` one only once, on request."""

    label: Message
    value: str
    secret: bool = False

    def __repr__(self) -> str:
        value = "***" if self.secret else repr(self.value)
        return f"CopyValue({self.label!r}, {value}, secret={self.secret})"


@dataclass(frozen=True)
class StepOutcome:
    """What a step handler returns: whether the step passed, its lines (✔/✘ with hints), draft
    changes (dotted path -> new value, `None` deletes) and values to copy."""

    ok: bool
    lines: tuple[Check, ...] = ()
    draft: Mapping[str, JSON] = field(default_factory=dict)
    values: tuple[CopyValue, ...] = ()


@dataclass(frozen=True)
class WaitOutcome:
    """One poll of a `wait` step: done or not yet, with a line to show."""

    done: bool
    line: Check | None = None


@dataclass(frozen=True)
class Option:
    """One choice: a label (a catalog message, or text as it is, e.g. a place name)."""

    label: Message | str
    value: JSON
    selected: bool = False


@dataclass(frozen=True)
class Choices:
    """What an options handler may return instead of bare options: the options with lines to
    show (e.g. a step that is skipped); with lines, an empty list is not "nothing found"."""

    options: tuple[Option, ...]
    lines: tuple[Check, ...] = ()


@dataclass(frozen=True)
class OAuthBegin:
    """`url`: where the panel sends the browser; `pending`: what `finish` gets back (e.g. the PKCE
    verifier), kept in the daemon's memory only."""

    url: str
    pending: object = field(repr=False)


@dataclass(frozen=True)
class SetupContext:
    """What a handler gets: the owner, the wizard's draft and what the daemon offers.

    - `draft`: the owner's raw config section as drafted in the panel;
    - `draft_secrets`: the raw secrets typed in this run (only what was typed; never stored);
    - `inputs`: the step's form inputs, `query` (a choose search), `chosen` (a choose apply) and
      `started_at` (when the panel entered a wait step, ISO 8601 text);
    - `secrets`: the saved secrets model of the section as the daemon loaded it, or None;
    - `config`: the saved section model as the daemon loaded it, or None (absent, switched off);
    - `state`: the running module's `ModuleParts.setup_state`, or None when it does not run (for
      the core key `display_usb`, the daemon's `FirmwareFlasher`, or None without one);
    - `disabled`: why the module does not run (the loader's reason, e.g. no section, as at the
      start of the daemon), or None while it runs (and for a core key);
    - `http`: a factory of HTTP clients (close each one, e.g. `async with ctx.http() as c`);
    - `client_url`: the daemon's address for local clients; `language`: the panel's language.
    """

    owner: str
    draft: Mapping[str, Any]
    draft_secrets: Mapping[str, Any] = field(repr=False)
    inputs: Mapping[str, JSON] = field(repr=False)
    secrets: object | None = field(repr=False)
    config: object | None = field(repr=False)
    state: object | None
    http: Callable[[], httpx.AsyncClient] = field(repr=False)
    platform: Platform = field(repr=False)
    services: Mapping[ServiceKey[Any], object] = field(repr=False)
    store: StateStore = field(repr=False)
    clock: Clock = field(repr=False)
    client_url: str
    language: Language
    disabled: Message | None = None


StepHandler = Callable[[SetupContext], Awaitable[StepOutcome]]
# Values to copy, or an outcome (its values, or a failed line: e.g. a missing directory).
InfoValues = Callable[[SetupContext], Awaitable[tuple[CopyValue, ...] | StepOutcome]]
OptionsHandler = Callable[[SetupContext], Awaitable[tuple[Option, ...] | Choices]]
WaitHandler = Callable[[SetupContext], Awaitable[WaitOutcome]]
# (context, redirect_uri, state) -> the URL to send the browser to.
OAuthStart = Callable[[SetupContext, str, str], Awaitable[OAuthBegin]]
# (context of the start, `OAuthBegin.pending`, the redirect's query) -> the step's outcome.
OAuthFinish = Callable[[SetupContext, object, Mapping[str, str]], Awaitable[StepOutcome]]


def _check_key(key: str, what: str) -> None:
    if not isinstance(key, str) or KEY.fullmatch(key) is None:
        raise ValueError(f"{what} key {key!r} must match [a-z][a-z0-9_]*")


def _check_paths(paths: tuple[str, ...], what: str) -> None:
    for path in paths:
        if not isinstance(path, str) or FIELD_PATH.fullmatch(path) is None:
            raise ValueError(f"{what} {path!r} is not a dotted field path")


@dataclass(frozen=True)
class _Step:
    key: str

    kind: ClassVar[str]

    def __post_init__(self) -> None:
        _check_key(self.key, "step")

    def to_json(self) -> dict[str, Any]:
        return {"kind": self.kind, "key": self.key, **self._fields()}

    def _fields(self) -> dict[str, Any]:
        return {}

    def text_keys(self, prefix: str) -> list[str]:
        """The required catalog keys of this step's texts (`prefix`: `<owner>.setup.<key>`)."""
        return [f"{prefix}.title"]


@dataclass(frozen=True)
class Link:
    """A link opened in a new tab. In a form step, `field` (one of the step's fields or secret
    fields) puts it next to that field (e.g. where to create a token); without one it stands above
    the form."""

    label_key: str
    url: str
    field: str | None = None

    def __post_init__(self) -> None:
        parts = urlsplit(self.url)
        if parts.scheme not in ("http", "https") or not parts.netloc:
            raise ValueError(f"link url {self.url!r} must be http(s) with a host")
        if self.field is not None:
            _check_paths((self.field,), "link field")


@dataclass(frozen=True)
class InfoStep(_Step):
    links: tuple[Link, ...] = ()
    values: InfoValues | None = None

    kind: ClassVar[str] = "info"

    def __post_init__(self) -> None:
        super().__post_init__()
        if any(link.field is not None for link in self.links):
            raise ValueError(f"info step {self.key!r}: a link field belongs to a form step")

    def _fields(self) -> dict[str, Any]:
        return {
            "links": [{"label_key": link.label_key, "url": link.url} for link in self.links],
            "values": self.values is not None,
        }

    def text_keys(self, prefix: str) -> list[str]:
        return [*super().text_keys(prefix), *(link.label_key for link in self.links)]


@dataclass(frozen=True)
class Input:
    """A form input that is not a config field: text, a text area (`upload`: or a file read into
    it), or a select of fixed `options`. `keep`: the panel sends its value with every later step's
    request too (in `ctx.inputs`, e.g. which account the wizard sets up), and keeps it across a
    restart and an OAuth trip; so only for text or a select, never for a secret."""

    key: str
    kind: Literal["text", "textarea", "select"]
    options: tuple[str, ...] = ()
    upload: bool = False
    keep: bool = False

    def __post_init__(self) -> None:
        _check_key(self.key, "input")
        if self.key in STEP_TEXTS:
            raise ValueError(f"input key {self.key!r} is a step text")
        if self.kind not in ("text", "textarea", "select"):
            raise ValueError(f"input {self.key!r}: unknown kind {self.kind!r}")
        if (self.kind == "select") != bool(self.options):
            raise ValueError(f"input {self.key!r}: options belong to (and only to) a select")
        for option in self.options:
            _check_key(option, "option")
        if len(set(self.options)) != len(self.options):
            raise ValueError(f"input {self.key!r}: duplicate options")
        if self.upload and self.kind != "textarea":
            raise ValueError(f"input {self.key!r}: upload needs a textarea")
        if self.keep and self.kind == "textarea":
            raise ValueError(f"input {self.key!r}: a textarea is not kept (it may hold a secret)")


@dataclass(frozen=True)
class FormStep(_Step):
    fields: tuple[str, ...] = ()
    secret_fields: tuple[str, ...] = ()
    inputs: tuple[Input, ...] = ()
    links: tuple[Link, ...] = ()
    submit: StepHandler | None = None

    kind: ClassVar[str] = "form"

    def __post_init__(self) -> None:
        super().__post_init__()
        if not (self.fields or self.secret_fields or self.inputs):
            raise ValueError(f"form step {self.key!r} is empty")
        _check_paths(self.fields, "field")
        _check_paths(self.secret_fields, "secret field")
        keys = [item.key for item in self.inputs]
        if len(set(keys)) != len(keys):
            raise ValueError(f"form step {self.key!r}: duplicate input keys")
        paths = {*self.fields, *self.secret_fields}
        for link in self.links:
            if link.field is not None and link.field not in paths:
                raise ValueError(
                    f"form step {self.key!r}: link field {link.field!r} not in the form"
                )

    def _fields(self) -> dict[str, Any]:
        return {
            "fields": list(self.fields),
            "secret_fields": list(self.secret_fields),
            "inputs": [
                {
                    "key": item.key,
                    "kind": item.kind,
                    "options": list(item.options),
                    "upload": item.upload,
                    "keep": item.keep,
                }
                for item in self.inputs
            ],
            "links": [
                {"label_key": link.label_key, "url": link.url, "field": link.field}
                for link in self.links
            ],
            "submit": self.submit is not None,
        }

    def text_keys(self, prefix: str) -> list[str]:
        keys = [*super().text_keys(prefix), *(link.label_key for link in self.links)]
        for item in self.inputs:
            keys.append(f"{prefix}.{item.key}")
            keys += [f"{prefix}.{item.key}.{option}" for option in item.options]
        return keys


@dataclass(frozen=True)
class CheckStep(_Step):
    handler: StepHandler

    kind: ClassVar[str] = "check"


@dataclass(frozen=True)
class ActionStep(_Step):
    """`button`: a catalog key for the button shared between wizards (e.g. the core's
    `wizard.show_token`); without it the button reads `<owner>.setup.<step>.button`, or
    "Sprawdź"."""

    handler: StepHandler
    button: str | None = None

    kind: ClassVar[str] = "action"

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.button is not None and (
            not isinstance(self.button, str) or TEXT_KEY.fullmatch(self.button) is None
        ):
            raise ValueError(f"action step {self.key!r}: button {self.button!r} is no catalog key")

    def _fields(self) -> dict[str, Any]:
        return {"button": self.button}


@dataclass(frozen=True)
class ChooseStep(_Step):
    options: OptionsHandler
    field: str | None = None
    multiple: bool = False
    search: bool = False
    apply: StepHandler | None = None
    # With `search`: the shortest query that is searched (shorter ones find nothing to report).
    min_query: int = 1

    kind: ClassVar[str] = "choose"

    def __post_init__(self) -> None:
        super().__post_init__()
        if isinstance(self.min_query, bool) or not isinstance(self.min_query, int):
            raise ValueError(f"choose step {self.key!r}: min_query must be an integer")
        if self.min_query < 1:
            raise ValueError(f"choose step {self.key!r}: min_query must be at least 1")
        if (self.field is None) == (self.apply is None):
            raise ValueError(f"choose step {self.key!r} needs exactly one of field or apply")
        if self.field is not None:
            _check_paths((self.field,), "field")

    def _fields(self) -> dict[str, Any]:
        return {
            "field": self.field,
            "multiple": self.multiple,
            "search": self.search,
            "min_query": self.min_query,
            "apply": self.apply is not None,
        }


@dataclass(frozen=True)
class OAuthStep(_Step):
    start: OAuthStart
    finish: OAuthFinish

    kind: ClassVar[str] = "oauth"


@dataclass(frozen=True)
class SaveStep(_Step):
    kind: ClassVar[str] = "save"


@dataclass(frozen=True)
class WaitStep(_Step):
    handler: WaitHandler
    interval_s: float = 2.0

    kind: ClassVar[str] = "wait"

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.interval_s > 0:
            raise ValueError(f"wait step {self.key!r}: interval_s must be positive")

    def _fields(self) -> dict[str, Any]:
        return {"interval_s": self.interval_s}


type Step = (
    InfoStep | FormStep | CheckStep | ActionStep | ChooseStep | OAuthStep | SaveStep | WaitStep
)


@dataclass(frozen=True)
class SetupSpec:
    """A module's (or a core key's) wizard: its steps in order, keys unique."""

    steps: tuple[Step, ...]

    def __post_init__(self) -> None:
        if not self.steps:
            raise ValueError("a wizard with no steps")
        keys = [step.key for step in self.steps]
        if len(set(keys)) != len(keys):
            raise ValueError(f"duplicate step keys in {keys}")

    def step(self, key: str) -> Step | None:
        return next((step for step in self.steps if step.key == key), None)

    def to_json(self) -> dict[str, Any]:
        """The wizard as the panel gets it: each step's kind, key and static fields."""
        return {"steps": [step.to_json() for step in self.steps]}


def required_text_keys(owner: str, spec: SetupSpec) -> list[str]:
    """Every catalog key the wizard of `owner` must have (titles, input and option labels,
    link labels)."""
    return [key for step in spec.steps for key in step.text_keys(f"{owner}.setup.{step.key}")]
