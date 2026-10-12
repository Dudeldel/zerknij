"""Wyniki makr i dane tematu `macros` (spec §5.4, §10.1)."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel


class ErrorBody(BaseModel):
    """Błąd kroku albo makra, jak w `action_result`: komunikat tylko ze stałych (§11)."""

    code: str
    message: str


class StepResult(BaseModel):
    index: int
    ok: bool
    skipped: bool
    error: ErrorBody | None


class MacroResult(BaseModel):
    """Wynik makra; `steps` ma tylko wykonane kroki (stąd `index`)."""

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
    """Koniec makra. `result` trafia do `action_result` i `macro.finished`; `None` przy awarii."""

    ok: bool
    result: dict[str, Any] | None
    error: ErrorBody | None


class Macro(Protocol):
    id: str
    label: str
    icon: str | None
    color: str | None

    async def run(self) -> MacroOutcome: ...
