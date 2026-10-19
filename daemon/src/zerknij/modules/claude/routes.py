"""`POST /hooks/claude` endpoint (spec §7.12, §12): input of Claude Code hooks.

The hook body carries content (`prompt`, `message`, `tool_input`, `tool_response`, the transcript
path). The daemon takes from it only the five `ClaudeHook` fields. The rest does not leave
`parse_hook`: it does not reach the database, logs, topics, events, exceptions or responses. The
route itself (token, body limit, responses, logs) is the shared one from `api/hook_route.py`.
"""

from collections.abc import Callable

from aiohttp import web

from zerknij.api.hook_route import decode_object, event_and_session, hook_routes, short_text
from zerknij.modules.claude.sessions_logic import ClaudeHook

HOOK_PATH = "/hooks/claude"

MAX_CWD_CHARS = 4096
MAX_SOURCE_CHARS = 32
MAX_NOTIFICATION_TYPE_CHARS = 64


def parse_hook(body: bytes) -> ClaudeHook:
    """The five `ClaudeHook` fields from the hook body; the rest of the body is discarded. Raises
    `HookRejected`.
    """
    payload = decode_object(body)
    event, session_id = event_and_session(payload)
    source = None
    if event == "SessionStart":
        source = short_text(payload.get("source"), MAX_SOURCE_CHARS)
    notification_type = None
    if event == "Notification":
        notification_type = short_text(
            payload.get("notification_type"), MAX_NOTIFICATION_TYPE_CHARS
        )
    return ClaudeHook(
        event=event,
        session_id=session_id,
        cwd=short_text(payload.get("cwd"), MAX_CWD_CHARS),
        source=source,
        notification_type=notification_type,
    )


def claude_hook_routes(sink: Callable[[ClaudeHook], None]) -> list[web.RouteDef]:
    """The `POST /hooks/claude` route for `build_app(extra_routes=…)`; `sink` receives every hook.

    Log events: `claude_hook`, `claude_hook_rejected`, `claude_hook_failed`.
    """
    return hook_routes(HOOK_PATH, parse_hook, sink, log_name="claude")
