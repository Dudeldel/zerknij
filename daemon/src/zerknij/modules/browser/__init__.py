"""Chrome: the extension hub, the URL opener with the Chrome fallback, messengers and Meet."""

from typing import Any, Literal

from zerknij.contracts.browser import BROWSER_TABS, MEET_JOIN, URL_OPENER
from zerknij.core.model import Strict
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
from zerknij.core.sections import SecretsModel
from zerknij.modules.browser.config import BROWSER_SECTION, BrowserConfig
from zerknij.modules.browser.hub import BrowserHub, ExtensionUrlOpener
from zerknij.modules.browser.messengers import (
    MessengersData,
    MessengersSource,
    _messengers_count,
    register_messengers_actions,
)
from zerknij.modules.browser.opener import NO_BROWSER_MESSAGE, ChromeOpener
from zerknij.modules.browser.setup import BROWSER_SETUP
from zerknij.platform.base import Capability

__all__ = ["BROWSER_SECTION", "MODULE", "NO_BROWSER_MESSAGE"]


def _build(ctx: ModuleContext[BrowserConfig, SecretsModel]) -> ModuleParts:
    launcher = ctx.platform.launcher
    assert launcher is not None  # `requires_platform`
    # Tests substitute `ChromeOpener` in this module (the fallback without the extension).
    fallback = ChromeOpener(launcher, ctx.config.chrome_command)
    # `launch_browser`: Chrome starts with the first address of the group as when opening (M7).
    hub = BrowserHub(
        clock=ctx.clock, browser=ctx.config, events=ctx.events, launch_browser=fallback.open
    )
    opener = ExtensionUrlOpener(hub, fallback)
    register_messengers_actions(ctx.registry, opener)

    def last_data() -> dict[str, Any] | None:
        state = ctx.store.get("messengers")
        return None if state is None else state.data

    return ModuleParts(
        sources=[MessengersSource(hub, ctx.config, initial=last_data)],
        services={URL_OPENER: opener, BROWSER_TABS: hub, MEET_JOIN: hub},
        hubs=[hub],
        setup_state=hub,
    )


class MessengerOptions(Strict):
    """Options of the `messenger` widget: which messenger it shows."""

    app: Literal["messenger", "whatsapp"]


MODULE: Module[BrowserConfig, SecretsModel] = Module(
    id="browser",
    name="Przeglądarka",
    package=__name__,
    section=BROWSER_SECTION,
    build=_build,
    # M4: sum of unread counts from the tab titles of both messengers.
    topics=(TopicSpec("messengers", MessengersData, lock="counter", count=_messengers_count),),
    widgets=(
        WidgetSpec(
            "messenger",
            fixed_topics("messengers"),
            (3, 1),
            (6, 4),
            MessengerOptions,
            defaults=(
                DefaultPlacement("comm", 2, {"app": "messenger"}),
                DefaultPlacement("comm", 3, {"app": "whatsapp"}),
            ),
            icon="chat",
        ),
    ),
    # No locked fields: stripped while locked.
    events=(EventSpec("meet.autojoin_failed"),),
    requires_platform=frozenset({Capability.AppLauncher}),
    provides=(URL_OPENER, BROWSER_TABS, MEET_JOIN),
    # Loads the extension, shows the token for its options, waits until it connects.
    setup=BROWSER_SETUP,
)
