"""Base pydantic model shared by the config and the module sections."""

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    """Unknown fields are errors (a typo does not pass silently); instances are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)
