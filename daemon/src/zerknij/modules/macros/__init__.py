"""Macros (spec §10): the engine with the `macros` topic, steps, built-in macros and `macro.run`."""

from functools import partial
from typing import Any

from zerknij.contracts.atlassian import BRANCH_INFO, JIRA_SEARCH
from zerknij.contracts.browser import BROWSER_TABS
from zerknij.core.modules import (
    DefaultPlacement,
    EventSpec,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.privacy import is_active
from zerknij.core.sections import SecretsModel
from zerknij.core.store import StateStore
from zerknij.modules.macros.actions import register_macro_actions
from zerknij.modules.macros.checks import macros_checks
from zerknij.modules.macros.config import (
    BUILTIN_MACRO_IDS,
    MACRO_ID_PATTERN,
    MACROS_SECTION,
    STEP_KINDS,
    MacrosSection,
)
from zerknij.modules.macros.engine import TOPIC, MacroEngine
from zerknij.modules.macros.look import FAVORITES_MAX, MACRO_COLORS, MACRO_ICONS, MacroLook
from zerknij.modules.macros.model import MacrosData
from zerknij.modules.macros.standup import StandupMacro, ticket_pattern
from zerknij.modules.macros.steps import (
    StepsMacro,
    branch_macros,
    settings_macro,
    step_executors,
)
from zerknij.platform.base import Capability

__all__ = ["MACROS_SECTION", "MACRO_LOOK", "MODULE", "MacroLook"]

# For the settings panel's macro editor: the look vocabulary and the shape of macro ids.
MACRO_LOOK = MacroLook(
    icons=MACRO_ICONS,
    colors=MACRO_COLORS,
    favorites_max=FAVORITES_MAX,
    id_pattern=MACRO_ID_PATTERN,
    builtin_ids=BUILTIN_MACRO_IDS,
    step_kinds=STEP_KINDS,
)


def _topic_data(store: StateStore) -> dict[str, Any] | None:
    """Current `data` of the `macros` topic (after startup also restored from the database)."""
    state = store.get(TOPIC)
    return None if state is None else state.data


def _build(ctx: ModuleContext[MacrosSection, SecretsModel]) -> ModuleParts:
    section = ctx.config
    tabs = ctx.optional_service(BROWSER_TABS)
    branch = ctx.optional_service(BRANCH_INFO)
    jira = ctx.optional_service(JIRA_SEARCH)
    launcher, terminal = ctx.platform.launcher, ctx.platform.terminal
    executors = step_executors(ctx.registry, launcher=launcher, terminal=terminal, tabs=tabs)

    def active() -> bool:
        """Session state before every macro step (spec §10.1, decision 2)."""
        return is_active(ctx.store.get("session"))

    engine = MacroEngine(
        publish=partial(ctx.store.publish, TOPIC),
        events=ctx.events,
        clock=ctx.clock,
        initial=partial(_topic_data, ctx.store),
        favorites=section.board.favorites if section.board is not None else None,
    )
    for macro in section.items:
        engine.add(
            StepsMacro(
                macro.id,
                macro.label,
                macro.steps,
                executors,
                active=active,
                icon=macro.icon,
                color=macro.color,
            )
        )
    if section.standup is not None:
        engine.add(
            StandupMacro(
                section.standup, jira=jira, ticket_regex=ticket_pattern(branch), clock=ctx.clock
            )
        )
    branch_actions = branch.branch_actions() if branch is not None else frozenset()
    for builtin in branch_macros(branch_actions, executors, active=active):
        engine.add(builtin)
    engine.add(settings_macro(executors, active=active))
    register_macro_actions(ctx.registry, engine)
    return ModuleParts(
        checks=macros_checks(
            section,
            launcher=launcher,
            terminal=terminal,
            available=executors.keys(),
            branch=branch,
            jira=jira,
        ),
        # The engine publishes the topic: `last_run` restored from the database, then each run.
        on_start=[engine.start],
        # Cancels running macros, at most `CLOSE_TIMEOUT_S` (spec §11 budget).
        on_stop=[engine.close],
    )


MODULE: Module[MacrosSection, SecretsModel] = Module(
    id="macros",
    name="Makra",
    package=__name__,
    section=MACROS_SECTION,
    build=_build,
    topics=(TopicSpec(TOPIC, MacrosData),),
    widgets=(
        WidgetSpec(
            "macros",
            fixed_topics("macros"),
            (2, 2),
            (6, 4),
            defaults=(DefaultPlacement("macros", 0),),
            icon="bolt",
        ),
    ),
    events=(EventSpec("macro.finished", frozenset({"id", "ok"})),),
    optional_platform=frozenset({Capability.AppLauncher, Capability.Terminal}),
    optional_requires=(BROWSER_TABS, BRANCH_INFO, JIRA_SEARCH),
)
