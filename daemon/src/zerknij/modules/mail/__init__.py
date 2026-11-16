"""Thunderbird: the extension hub, the `mail` topic and the `mail.open` action."""

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import (
    DefaultPlacement,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.sections import SecretsModel
from zerknij.modules.mail.actions import register_mail_actions
from zerknij.modules.mail.config import MAIL_SECTION, MailConfig
from zerknij.modules.mail.hub import MailHub
from zerknij.modules.mail.setup import MAIL_SETUP
from zerknij.modules.mail.source import MailData, MailSource, _mail_count

__all__ = ["MAIL_SECTION", "MODULE"]


def _build(ctx: ModuleContext[MailConfig, SecretsModel]) -> ModuleParts:
    hub = MailHub(ctx.clock)
    source = MailSource(hub, ctx.config, seen=ctx.seen, events=ctx.events, max_items=ctx.max_items)
    register_mail_actions(
        ctx.registry, store=ctx.store, opener=ctx.service(URL_OPENER), config=ctx.config
    )
    return ModuleParts(sources=[source], hubs=[hub], setup_state=hub)


MODULE: Module[MailConfig, SecretsModel] = Module(
    id="mail",
    name="Poczta",
    package=__name__,
    section=MAIL_SECTION,
    build=_build,
    # M5 (Thunderbird): sum of unread in the Odebrane (Inbox) folders of the accounts from the
    # config.
    topics=(TopicSpec("mail", MailData, lock="counter", count=_mail_count),),
    widgets=(
        WidgetSpec(
            "mail",
            fixed_topics("mail"),
            (3, 2),
            (6, 4),
            defaults=(DefaultPlacement("comm", 0),),
            icon="mail",
        ),
    ),
    requires=(URL_OPENER,),
    # Enables the module, waits for the add-on, then chooses the accounts it reports.
    setup=MAIL_SETUP,
)
