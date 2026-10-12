"""Macro results and `macros` topic data (spec §5.4, §10.1)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel


class ErrorBody(BaseModel):
    """Step or macro error, as in `action_result`: the message only from constants (§11)."""

    code: str
    message: str


class StepResult(BaseModel):
    index: int
    ok: bool
    skipped: bool
    error: ErrorBody | None


class MacroResult(BaseModel):
    """Macro result; `steps` has only the executed steps (hence `index`)."""

    ok: bool
    steps: list[StepResult]


class LastRun(BaseModel):
    at: datetime
    ok: bool
    error: ErrorBody | None


class MacroInfo(BaseModel):
    id: str
    label: str
    icon: str | None
    color: str | None
    running: bool
    last_run: LastRun | None


class MacrosData(BaseModel):
    macros: list[MacroInfo]
    favorites: list[str]


@dataclass(frozen=True)
class MacroOutcome:
    """End of a macro. `result` goes to `action_result` and `macro.finished`; `None` on failure."""

    ok: bool
    result: dict[str, Any] | None
    error: ErrorBody | None


class Macro(Protocol):
    id: str
    label: str
    icon: str | None
    color: str | None

    async def run(self) -> MacroOutcome: ...
