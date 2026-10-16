"""Base pydantic model shared by the config and the module sections, and its error helpers."""

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import InitErrorDetails, PydanticCustomError


class Strict(BaseModel):
    """Unknown fields are errors (a typo does not pass silently); instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


def value_error(message: str) -> PydanticCustomError:
    """A `value_error` with exactly `message` as its text."""
    return PydanticCustomError("value_error", "{message}", {"message": message})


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
