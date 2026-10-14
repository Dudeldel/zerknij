"""`session.lock` action: screen lock through logind (the "Super+L" macro, decision 2026-10-06)."""

from zerknij.core.actions import ActionError, ActionRegistry, NoParams
from zerknij.platform.session_lock import SessionLockError
from zerknij.sources.session import SessionSource


def register_session_actions(registry: ActionRegistry, source: SessionSource) -> None:
    async def lock(_params: NoParams) -> dict[str, object]:
        try:
            await source.lock()
        except SessionLockError as exc:
            raise ActionError("unavailable", exc.message) from exc
        return {}

    registry.register("session.lock", NoParams, lock)
