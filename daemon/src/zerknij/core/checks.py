"""Result of one `zerknij doctor` check: catalog codes with parameters, rendered per language.

`name` and `code` (and `hint_code`) are catalog keys (`check_name.*`, `check.*` or a module's
`<id>.*`), `params` fill their placeholders (see `zerknij.core.i18n`). Text that comes from a
runtime failure (a `SourceFailure`, a platform error) is passed through `check.message`.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar

from zerknij.core.i18n import Message, Param, Texts, params_to_json


def _copy_params(params: Mapping[str, Param]) -> dict[str, Param]:
    return {
        name: value
        if isinstance(value, str | Message) or not isinstance(value, Sequence)
        else tuple(value)
        for name, value in params.items()
    }


@dataclass(frozen=True)
class Check:
    name: str
    ok: bool
    code: str
    params: Mapping[str, Param] = field(default_factory=dict)
    hint_code: str | None = None
    hint_params: Mapping[str, Param] = field(default_factory=dict)
    name_params: Mapping[str, Param] = field(default_factory=dict)

    # Parameters may hold lists, so a check is not hashable (as `Message`).
    __hash__: ClassVar[None] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        # Plain copies (lists become tuples), so the caller's dicts and lists cannot change what
        # the check renders.
        for attribute in ("params", "hint_params", "name_params"):
            object.__setattr__(self, attribute, _copy_params(getattr(self, attribute)))

    @classmethod
    def from_message(
        cls, name: str, ok: bool, message: Message, name_params: Mapping[str, Param] | None = None
    ) -> "Check":
        """A line whose detail is `message` (e.g. the reason a module is disabled)."""
        return cls(name, ok, message.code, message.params, name_params=name_params or {})


@dataclass(frozen=True)
class CheckLine:
    """A check as text: what `zerknij doctor` prints, in one language."""

    name: str
    ok: bool
    detail: str
    hint: str | None


def render_check(check: Check, texts: Texts) -> CheckLine:
    hint = None
    if check.hint_code is not None:
        hint = texts.render(Message(check.hint_code, check.hint_params))
    return CheckLine(
        name=texts.render(Message(check.name, check.name_params)),
        ok=check.ok,
        detail=texts.render(Message(check.code, check.params)),
        hint=hint,
    )


def check_to_json(check: Check) -> dict[str, Any]:
    """A check as the settings panel renders it (nested messages as `{code, params}`)."""
    return {
        "name": check.name,
        "name_params": params_to_json(check.name_params),
        "ok": check.ok,
        "code": check.code,
        "params": params_to_json(check.params),
        "hint_code": check.hint_code,
        "hint_params": params_to_json(check.hint_params),
    }
