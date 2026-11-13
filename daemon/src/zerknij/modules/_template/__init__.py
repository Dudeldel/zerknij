"""Module template (manifest id `example`): copy this package to start a new module.

Here the contributor changes the manifest (id, name, topics, lock policy, services, platform
capabilities) and what `_build` assembles from the context. The template is never registered in
`BUILTIN_MODULES`; `zerknij.modules.TEMPLATE_MODULE` names it for the tests.
"""

from functools import partial

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import Module, ModuleConfigError, ModuleContext, ModuleParts, TopicSpec
from zerknij.core.preview import preview
from zerknij.core.views import MAX_ITEMS, TEXT_CHARS, ListItem, ListView, ViewAction
from zerknij.modules._template.actions import OPEN_ACTION, register_example_actions
from zerknij.modules._template.checks import check_example
from zerknij.modules._template.client import ExampleClient
from zerknij.modules._template.config import EXAMPLE_SECTION, ExampleConfig
from zerknij.modules._template.secrets import ExampleSecrets
from zerknij.modules._template.source import ExampleData, ExampleSource, example_count

__all__ = ["EXAMPLE_SECTION", "MODULE"]


def example_list(data: ExampleData) -> ListView:
    """The `list` view for the generic `list` widget: each item with a tap that opens it.

    Texts are cut to the view's limits (a longer text makes the view an error). The publisher adds
    `count` itself, from `example_count`, because the topic is a counter.
    """
    return ListView(
        header="Przykład",
        items=[
            ListItem(
                title=preview(item.title, TEXT_CHARS),
                action=ViewAction(name=OPEN_ACTION, params={"id": item.id}),
            )
            for item in data.items[:MAX_ITEMS]
        ],
    )


def _build(ctx: ModuleContext[ExampleConfig, ExampleSecrets]) -> ModuleParts:
    # `load_secrets` enforces `required_secrets`; this narrows the type (and covers a `Daemon`
    # built without secrets).
    if ctx.secrets is None:
        raise ModuleConfigError("Brak sekcji example w secrets.yaml")
    client = ExampleClient(ctx.http(), ctx.config.url, ctx.secrets.api_token)
    register_example_actions(ctx.registry, store=ctx.store, opener=ctx.service(URL_OPENER))
    return ModuleParts(
        sources=[
            ExampleSource(
                client, ctx.config, max_items=ctx.max_items, seen=ctx.seen, events=ctx.events
            )
        ],
        checks=[partial(check_example, client)],
    )


MODULE: Module[ExampleConfig, ExampleSecrets] = Module(
    id="example",
    name="Przykład",
    package=__name__,
    section=EXAMPLE_SECTION,
    build=_build,
    topics=(
        TopicSpec(
            "example",
            ExampleData,
            lock="counter",
            count=example_count,
            views={"list": example_list},
        ),
    ),
    # Platform capabilities go here: `requires_platform=frozenset({Capability.AppLauncher})`
    # (from `zerknij.platform.base`) disables the module on a platform without one, and the
    # module then reads it from `ctx.platform`.
    requires=(URL_OPENER,),
)
