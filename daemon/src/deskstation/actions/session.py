"""Akcja `session.lock`: blokada ekranu przez logind (makro „Super+L”, decyzja 2026-10-06)."""

from deskstation.core.actions import ActionError, ActionRegistry, NoParams
from deskstation.sources.session import SessionLockError, SessionSource


def register_session_actions(registry: ActionRegistry, source: SessionSource) -> None:
    async def lock(_params: NoParams) -> dict[str, object]:
        try:
            await source.lock()
        except SessionLockError as exc:
            raise ActionError("unavailable", exc.message) from exc
        return {}

    registry.register("session.lock", NoParams, lock)
