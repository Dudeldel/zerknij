"""Codex: plan limits from a short-lived `codex app-server` (`codex_usage`).

The module never reads Codex's login: the app-server does, in its own process.
"""

from zerknij.core.modules import Module, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.sections import SecretsModel
from zerknij.modules.codex.appserver import AppServerClient
from zerknij.modules.codex.checks import codex_checks
from zerknij.modules.codex.config import CODEX_SECTION, CodexConfig
from zerknij.modules.codex.usage import CodexUsageData, CodexUsageSource

__all__ = ["CODEX_SECTION", "MODULE"]


def _build(ctx: ModuleContext[CodexConfig, SecretsModel]) -> ModuleParts:
    client = AppServerClient(ctx.config.codex_command, codex_home=ctx.config.codex_home)
    return ModuleParts(
        sources=[CodexUsageSource(client, ctx.config)],
        checks=codex_checks(ctx.config, client_url=ctx.client_url),
    )


MODULE: Module[CodexConfig, SecretsModel] = Module(
    id="codex",
    name="Codex",
    section=CODEX_SECTION,
    build=_build,
    topics=(TopicSpec("codex_usage", CodexUsageData),),
)
