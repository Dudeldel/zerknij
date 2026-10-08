import asyncio
from typing import Any

import pytest
import structlog
from pydantic import BaseModel, ConfigDict, field_validator

from deskstation.core.actions import ActionError, ActionRegistry


class EchoParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str


async def echo(params: EchoParams) -> dict[str, Any]:
    return {"text": params.text}


@pytest.fixture
def registry() -> ActionRegistry:
    registry = ActionRegistry()
    registry.register("echo", EchoParams, echo)
    return registry


async def invoke_error(
    registry: ActionRegistry, name: str, params: dict[str, Any], *, active: bool = True
) -> ActionError:
    with pytest.raises(ActionError) as info:
        await registry.invoke(name, params, active=active)
    return info.value


async def test_invoke_returns_handler_result(registry: ActionRegistry) -> None:
    assert await registry.invoke("echo", {"text": "hej"}, active=True) == {"text": "hej"}
    assert registry.names() == ["echo"]


async def test_locked_rejects_every_action(registry: ActionRegistry) -> None:
    assert (await invoke_error(registry, "echo", {"text": "x"}, active=False)).code == "locked"
    assert (await invoke_error(registry, "nieznana", {}, active=False)).code == "locked"
    assert (await invoke_error(registry, "echo", {}, active=False)).code == "locked"


async def test_locked_never_runs_handler(registry: ActionRegistry) -> None:
    calls: list[EchoParams] = []

    async def record(params: EchoParams) -> dict[str, Any]:
        calls.append(params)
        return {}

    registry.register("record", EchoParams, record)
    await invoke_error(registry, "record", {"text": "x"}, active=False)
    assert calls == []


async def test_unknown_action(registry: ActionRegistry) -> None:
    assert (await invoke_error(registry, "nieznana", {})).code == "unknown_action"


async def test_invalid_params_names_the_field(registry: ActionRegistry) -> None:
    error = await invoke_error(registry, "echo", {})
    assert error.code == "invalid_params"
    assert error.message.startswith("text:")


async def test_timeout(registry: ActionRegistry) -> None:
    async def slow(_params: EchoParams) -> dict[str, Any]:
        await asyncio.sleep(1)
        return {}

    registry.register("slow", EchoParams, slow, timeout_s=0.01)
    error = await invoke_error(registry, "slow", {"text": "x"})
    assert error.code == "timeout"
    assert error.message == "slow: przekroczono 0.01 s"


async def test_unexpected_exception_becomes_failed_without_its_text(
    registry: ActionRegistry,
) -> None:
    async def boom(_params: EchoParams) -> dict[str, Any]:
        raise RuntimeError("GET https://api.example/x?token=SEKRET")

    registry.register("boom", EchoParams, boom)
    with structlog.testing.capture_logs() as logs:
        error = await invoke_error(registry, "boom", {"text": "x"})
    assert error.code == "failed"
    assert "RuntimeError" in error.message
    assert "SEKRET" not in error.message
    assert logs == [
        {"event": "action_failed", "action": "boom", "log_level": "error", "exc_info": True}
    ]


async def test_broken_params_validator_becomes_failed(registry: ActionRegistry) -> None:
    class Broken(BaseModel):
        text: str

        @field_validator("text")
        @classmethod
        def check(cls, value: str) -> str:
            raise TypeError("błąd w walidatorze")

    registry.register("broken", Broken, echo)
    error = await invoke_error(registry, "broken", {"text": "x"})
    assert error.code == "failed"
    assert "TypeError" in error.message
    assert "błąd w walidatorze" not in error.message


async def test_action_error_passes_through(registry: ActionRegistry) -> None:
    async def missing(_params: EchoParams) -> dict[str, Any]:
        raise ActionError("not_found", "Brak elementu")

    registry.register("missing", EchoParams, missing)
    assert (await invoke_error(registry, "missing", {"text": "x"})).code == "not_found"


def test_duplicate_registration_raises(registry: ActionRegistry) -> None:
    with pytest.raises(ValueError, match="echo"):
        registry.register("echo", EchoParams, echo)
