"""Action registry (spec §9): parameter validation, blocking outside `active`, error codes."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import structlog
from pydantic import BaseModel, ConfigDict, ValidationError

log = structlog.get_logger(__name__)

ACTION_TIMEOUT_S = 30.0

Handler = Callable[[Any], Awaitable[dict[str, Any]]]


class NoParams(BaseModel):
    """Parameters of an action without parameters: every key is an error."""

    model_config = ConfigDict(extra="forbid")


class ActionError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class _Action:
    params_model: type[BaseModel]
    handler: Handler
    timeout_s: float


def _failed(name: str, exc: Exception) -> ActionError:
    """Unexpected exception: traceback only to the log, the client gets the type name (spec §11,
    §12).
    """
    log.exception("action_failed", action=name)
    return ActionError("failed", f"{name}: nieoczekiwany błąd ({type(exc).__name__})")


class ActionRegistry:
    def __init__(self) -> None:
        self._actions: dict[str, _Action] = {}

    def register(
        self,
        name: str,
        params_model: type[BaseModel],
        handler: Handler,
        *,
        timeout_s: float = ACTION_TIMEOUT_S,
    ) -> None:
        if name in self._actions:
            raise ValueError(f"Akcja {name} już zarejestrowana")
        self._actions[name] = _Action(params_model, handler, timeout_s)

    def names(self) -> list[str]:
        return sorted(self._actions)

    def params_model(self, name: str) -> type[BaseModel]:
        """The parameter model of the action `name`; `KeyError` when it is not registered."""
        return self._actions[name].params_model

    async def invoke(self, name: str, params: dict[str, Any], *, active: bool) -> dict[str, Any]:
        if not active:
            raise ActionError("locked", "Komputer jest zablokowany")
        action = self._actions.get(name)
        if action is None:
            raise ActionError("unknown_action", f"Nieznana akcja: {name}")
        try:
            parsed = action.params_model.model_validate(params)
        except ValidationError as exc:
            first = exc.errors()[0]
            loc = ".".join(str(part) for part in first["loc"]) or "params"
            raise ActionError("invalid_params", f"{loc}: {first['msg']}") from exc
        except Exception as exc:
            raise _failed(name, exc) from exc
        try:
            return await asyncio.wait_for(action.handler(parsed), timeout=action.timeout_s)
        except ActionError:
            raise
        except TimeoutError as exc:
            raise ActionError("timeout", f"{name}: przekroczono {action.timeout_s:g} s") from exc
        except Exception as exc:
            raise _failed(name, exc) from exc
