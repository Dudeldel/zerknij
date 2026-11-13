"""Base pydantic model shared by the config and the module sections, and its error helpers.

A validator that rejects a value raises `custom_error(code, message, **params)`: the error's type
is the code (`<module id>.error.<name>`, `core.error.<name>` in the core), `message` is the Polish
CLI text and the parameters are what the text shows. The panel renders the same error from the
text catalogs by code; the catalog text equals `message` with its braces written for the catalog
grammar (`zerknij.core.i18n`).
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError


class Strict(BaseModel):
    """Unknown fields are errors (a typo does not pass silently); instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Joined(list[str]):
    """A list parameter for `custom_error`: pydantic fills it into `message` joined by `sep`.

    The catalog text writes the same join as `{name|SEP}`. Pydantic fills a placeholder with
    the `str` of the value in one pass, so a `{name}` inside an item stays as it is.
    """

    def __init__(self, items: Iterable[str], sep: str = ", ") -> None:
        super().__init__(items)
        self.sep = sep

    def __str__(self) -> str:
        return self.sep.join(self)


def custom_error(code: str, message: str, **params: str | int | Joined) -> PydanticCustomError:
    """A validation error of type `code` whose text is `message` with its `{param}` filled in.

    pydantic fills `{name}` by plain replacement and has no escapes: a literal brace in `message`
    stays as it is (the catalog text writes it `{{`). Put parameters that hold user input last,
    so that a `{name}` inside an input is not filled in by a later parameter. A secrets model
    never passes a value as a parameter.
    """
    return PydanticCustomError(code, message, dict(params))


def located_error(
    model: str, *errors: tuple[tuple[str | int, ...], PydanticCustomError]
) -> ValidationError:
    """A validation error of `model` with each error at its `loc` inside the model.

    For model validators, which have no location of their own: each error is placed at the
    field it is about (e.g. `macros.board.favorites` in the config error); a `loc` item may be a
    list index (`layout.screens.0.widgets.2`).
    """
    return ValidationError.from_exception_data(
        model, [InitErrorDetails(type=error, loc=loc, input=None) for loc, error in errors]
    )


type Loc = tuple[str | int, ...]
type ParamValue = str | int | list[str]

# The largest `int` the JS renderer reads without a loss (as in `zerknij.core.i18n`).
_MAX_SAFE_INT = 2**53 - 1


@dataclass(frozen=True)
class FieldError:
    """One validation error as the panel gets it: where, which code, its parameters.

    `message` is the text the CLI prints after the location (pydantic's, or the Polish one of a
    custom code). `params` come from the error's context only, never from the input.
    """

    path: Loc
    code: str
    params: Mapping[str, ParamValue]
    message: str

    def to_json(self) -> dict[str, Any]:
        return {"path": list(self.path), "code": self.code, "params": dict(self.params)}


def error_lines(errors: Sequence[FieldError]) -> list[str]:
    """The lines of a CLI error list: `  - <path>: <message>`, in order."""
    return [
        f"  - {'.'.join(str(part) for part in error.path) or '(całość)'}: {error.message}"
        for error in errors
    ]


def _float_text(value: float) -> str:
    """A float as pydantic prints it in `msg`: `30.0` is `30`, `1e-07` is `0.0000001`."""
    if not math.isfinite(value):
        return str(value)
    return format(Decimal(repr(value)), "f").removesuffix(".0")


def _param(value: Any) -> ParamValue:
    """A `ctx` value as a parameter `Texts` renders: `str`, safe `int` or a list of `str`.

    A float is written as pydantic writes it in `msg`; a `bool`, an unsafe `int` and anything
    else become a `str`.
    """
    if isinstance(value, str):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value if abs(value) <= _MAX_SAFE_INT else str(value)
    if isinstance(value, float):
        return _float_text(value)
    if isinstance(value, list | tuple) and all(isinstance(item, str) for item in value):
        return list(value)
    return str(value)


def field_errors(exc: ValidationError, prefix: Sequence[str | int] = ()) -> list[FieldError]:
    """The errors of `exc`, in pydantic's order, each at `prefix` plus its location.

    Without the input values and URLs. A `ctx` entry that is an exception (what a plain `ValueError`
    in a validator leaves there) is left out; any other non-JSON value becomes its `str`.
    """
    result: list[FieldError] = []
    for err in exc.errors(include_input=False, include_url=False):
        params = {
            name: _param(value)
            for name, value in (err.get("ctx") or {}).items()
            if not isinstance(value, BaseException)
        }
        result.append(
            FieldError(
                path=(*prefix, *err["loc"]),
                code=err["type"],
                params=params,
                message=err["msg"].removeprefix("Value error, "),
            )
        )
    return result
