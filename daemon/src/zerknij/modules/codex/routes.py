"""`POST /hooks/codex` endpoint: input of Codex CLI hooks.

The hook body carries content (`prompt`, `last_assistant_message`, `tool_input`,
`tool_response`, the transcript path, the model). The daemon takes from it only the three
`CodexHook` fields. The rest does not leave `parse_hook`: it does not reach the database, logs,
topics, events, exceptions or responses. The route itself (token, body limit, responses, logs) is
the shared one from `api/hook_route.py`.
"""

from collections.abc import Callable

from aiohttp import web

from zerknij.api.hook_route import decode_object, event_and_session, hook_routes, short_text
from zerknij.modules.codex.sessions_logic import CodexHook

HOOK_PATH = "/hooks/codex"

MAX_CWD_CHARS = 4096


def parse_hook(body: bytes) -> CodexHook:
    """The three `CodexHook` fields from the hook body; the rest of the body is discarded. Raises
    `HookRejected`.
    """
    payload = decode_object(body)
    event, session_id = event_and_session(payload)
    return CodexHook(
        event=event,
        session_id=session_id,
        cwd=short_text(payload.get("cwd"), MAX_CWD_CHARS),
    )


def codex_hook_routes(sink: Callable[[CodexHook], None]) -> list[web.RouteDef]:
    """The `POST /hooks/codex` route for `build_app(extra_routes=…)`; `sink` receives every hook.

    Log events: `codex_hook`, `codex_hook_rejected`, `codex_hook_failed`.
    """
    return hook_routes(HOOK_PATH, parse_hook, sink, log_name="codex")
