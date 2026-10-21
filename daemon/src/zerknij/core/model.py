"""Base pydantic model shared by the config and the module sections, and its error helpers.

A validator that rejects a value raises `custom_error(code, message, **params)`: the error's type
is the code (`<module id>.error.<name>`, `core.error.<name>` in the core), `message` is the Polish
CLI text and the parameters are what the text shows. The panel renders the same error from the
text catalogs by code; the catalog text equals `message` with its braces written for the catalog
grammar (`zerknij.core.i18n`).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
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
    model: str, *errors: tuple[tuple[str, ...], PydanticCustomError]
) -> ValidationError:
    """A validation error of `model` with each error at its `loc` inside the model.

    For model validators, which have no location of their own: each error is placed at the
    field it is about (e.g. `macros.board.favorites` in the config error).
    """
    return ValidationError.from_exception_data(
        model, [InitErrorDetails(type=error, loc=loc, input=None) for loc, error in errors]
    )


type Loc = tuple[str | int, ...]
type ParamValue = str | int | float | list[str]


@dataclass(frozen=True)
class FieldError:
    """One validation error as the panel gets it: where, which code, its parameters.

    `message` is the text the CLI prints after the location (pydantic's, or the Polish one of a
    custom code). `params` come from the error's context only, never from the input.
    """

    path: Loc
    code: str
    params: Mapping[str, ParamValue] = field(default_factory=dict)
    message: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"path": list(self.path), "code": self.code, "params": dict(self.params)}


def _param(value: Any) -> ParamValue:
    if isinstance(value, str | int | float):
        return value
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
