"""Codex: plan limits from a short-lived `codex app-server` (`codex_usage`), and Codex CLI
sessions from hooks through `POST /hooks/codex` (`codex_sessions`), enriched by a passive
connection to the Codex daemon's socket (questions that fire no hook) where the system has Unix
socket clients (not on Windows: hooks only, W15).

The module never reads Codex's login: the app-server does, in its own process. The sessions live
in the module's own `codex_sessions` table of the state database, created at build time
(`CREATE TABLE IF NOT EXISTS`, so an existing database keeps its rows).
"""

import sqlite3
from typing import Any

import structlog

from zerknij.core.modules import EventSpec, Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.sections import SecretsModel
from zerknij.modules.codex.appserver import AppServerClient, client_version
from zerknij.modules.codex.checks import codex_checks
from zerknij.modules.codex.config import CODEX_SECTION, CodexConfig
from zerknij.modules.codex.hooks import CODEX_HOOKS_COMMAND
from zerknij.modules.codex.routes import codex_hook_routes
from zerknij.modules.codex.sessions import CodexSessionsSource
from zerknij.modules.codex.sessions_logic import FINISHED, NEEDS_INPUT, CodexSessionsData
from zerknij.modules.codex.setup import CODEX_SETUP
from zerknij.modules.codex.store import CodexSessionStore
from zerknij.modules.codex.usage import CodexUsageData, CodexUsageSource
from zerknij.modules.codex.watcher import daemon_socket
from zerknij.platform.sockets import unix_socket_clients

__all__ = ["CODEX_SECTION", "MODULE"]

log = structlog.get_logger(__name__)


# N from `data`, i.e. after the list is trimmed to `api.max_items`.
def _sessions_count(data: dict[str, Any]) -> int:
    return len(data["sessions"])


def _build(ctx: ModuleContext[CodexConfig, SecretsModel]) -> ModuleParts:
    table = CodexSessionStore(ctx.db.connection)
    try:
        table.create()
    except sqlite3.Error as exc:
        # The database is a cache: the sessions still work in memory (the source logs each
        # failed read and write).
        log.warning("codex_session_table_failed", error=type(exc).__name__)
    sessions = CodexSessionsSource(
        ctx.store,
        ctx.events,
        table,
        ctx.clock,
        max_items=ctx.max_items,
        # No watcher without Unix socket clients (Windows, W15's LX2): sessions from hooks only.
        daemon_socket=daemon_socket(ctx.config.home()) if unix_socket_clients() else None,
        client_version=client_version(),
    )
    client = AppServerClient(ctx.config.codex_command, codex_home=ctx.config.codex_home)
    return ModuleParts(
        sources=[sessions, CodexUsageSource(client, ctx.config)],
        routes=codex_hook_routes(sessions.handle_hook),
        checks=codex_checks(ctx.config, client_url=ctx.client_url),
    )


MODULE: Module[CodexConfig, SecretsModel] = Module(
    id="codex",
    name="Codex",
    package=__name__,
    section=CODEX_SECTION,
    build=_build,
    topics=(
        TopicSpec("codex_sessions", CodexSessionsData, lock="counter", count=_sessions_count),
        TopicSpec("codex_usage", CodexUsageData),
    ),
    # No fields while locked: the project name is content.
    events=(EventSpec(FINISHED), EventSpec(NEEDS_INPUT)),
    commands=(CODEX_HOOKS_COMMAND,),
    setup=CODEX_SETUP,
)
