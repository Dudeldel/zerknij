"""Claude: plan limits and ccusage statistics, Claude Code sessions from hooks, `POST
/hooks/claude`, `zerknij claude-hooks` and the settings panel's wizard (`setup.py`).

The sessions live in the module's own `claude_sessions` table of the state database, created at
build time (`CREATE TABLE IF NOT EXISTS`, so an existing database keeps its rows).
"""

import sqlite3
from typing import Any

import structlog

from zerknij.core.modules import EventSpec, Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.sections import SecretsModel
from zerknij.modules.claude.ccusage import CcusageClient
from zerknij.modules.claude.checks import claude_checks
from zerknij.modules.claude.config import CLAUDE_SECTION, ClaudeConfig
from zerknij.modules.claude.hooks import CLAUDE_HOOKS_COMMAND
from zerknij.modules.claude.routes import claude_hook_routes
from zerknij.modules.claude.sessions import ClaudeSessionsSource
from zerknij.modules.claude.sessions_logic import FINISHED, NEEDS_INPUT, ClaudeSessionsData
from zerknij.modules.claude.setup import CLAUDE_SETUP, ClaudeSetupState
from zerknij.modules.claude.store import ClaudeSessionStore
from zerknij.modules.claude.usage import AnthropicUsageClient, ClaudeUsageData, ClaudeUsageSource

__all__ = ["CLAUDE_SECTION", "MODULE"]

log = structlog.get_logger(__name__)


# N from `data`, i.e. after the list is trimmed to `api.max_items`.
def _sessions_count(data: dict[str, Any]) -> int:
    return len(data["sessions"])


def _build(ctx: ModuleContext[ClaudeConfig, SecretsModel]) -> ModuleParts:
    table = ClaudeSessionStore(ctx.db.connection)
    try:
        table.create()
    except sqlite3.Error as exc:
        # The database is a cache: the sessions still work in memory (the source logs each
        # failed read and write).
        log.warning("claude_session_table_failed", error=type(exc).__name__)
    sessions = ClaudeSessionsSource(
        ctx.store, ctx.events, table, ctx.clock, max_items=ctx.max_items
    )
    usage = ClaudeUsageSource(
        AnthropicUsageClient(ctx.http()),
        ctx.config,
        ctx.clock,
        stats=CcusageClient(ctx.config.ccusage_command),
        mask=ctx.mask,
    )
    return ModuleParts(
        sources=[sessions, usage],
        routes=claude_hook_routes(sessions.handle_hook),
        checks=claude_checks(
            ctx.config,
            clock=ctx.clock,
            http_factory=ctx.http,
            mask=ctx.mask,
            client_url=ctx.client_url,
        ),
        setup_state=ClaudeSetupState(sessions, ctx.mask),
    )


MODULE: Module[ClaudeConfig, SecretsModel] = Module(
    id="claude",
    name="Claude",
    package=__name__,
    section=CLAUDE_SECTION,
    build=_build,
    topics=(
        TopicSpec("claude_sessions", ClaudeSessionsData, lock="counter", count=_sessions_count),
        TopicSpec("claude_usage", ClaudeUsageData),
    ),
    # No fields while locked: the project name is content.
    events=(EventSpec(FINISHED), EventSpec(NEEDS_INPUT)),
    commands=(CLAUDE_HOOKS_COMMAND,),
    setup=CLAUDE_SETUP,
)
