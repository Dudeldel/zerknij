"""Small sample modules and a config for them, for tests of the module machinery."""

import asyncio
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any
from urllib.parse import urlencode

from pydantic import SecretStr

from zerknij.config import Config, config_from_raw
from zerknij.core.checks import Check
from zerknij.core.i18n import Message
from zerknij.core.model import Strict
from zerknij.core.modules import Module, ModuleContext, ModuleParts, ServiceKey, TopicSpec
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.core.setup import (
    ActionStep,
    CheckStep,
    ChooseStep,
    CopyValue,
    FormStep,
    InfoStep,
    Input,
    Link,
    OAuthBegin,
    OAuthStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.platform.base import Capability


class SampleConfig(Strict):
    level: int = 1
    signed_in: bool = False


def _build(_ctx: Any) -> ModuleParts:
    return ModuleParts()


def sample_module(
    id: str,
    *,
    build: Callable[[ModuleContext[Any, Any]], ModuleParts] = _build,
    topics: Sequence[TopicSpec] = (),
    default_enabled: bool = False,
    requires_platform: Iterable[Capability] = (),
    provides: Sequence[ServiceKey[Any]] = (),
    requires: Sequence[ServiceKey[Any]] = (),
    optional_requires: Sequence[ServiceKey[Any]] = (),
) -> Module[Any, Any]:
    return Module(
        id=id,
        name=id.capitalize(),
        package=__name__,
        section=SectionSpec(id, SampleConfig, default_enabled=default_enabled),
        build=build,
        topics=tuple(topics),
        requires_platform=frozenset(requires_platform),
        provides=tuple(provides),
        requires=tuple(requires),
        optional_requires=tuple(optional_requires),
    )


def sample_config(modules: Sequence[Module[Any, Any]], *, sections: Iterable[str]) -> Config:
    """A config with an empty section for each id in `sections`, knowing all `modules`."""
    return config_from_raw(
        {"version": 2, **{id: {} for id in sections}},
        source="test",
        sections=[module.section for module in modules],
    )


# --- a sample wizard ---------------------------------------------------------------------------

# The sample wizard's module id; its texts are in `tests/helpers/sample_texts/i18n/`.
WIZARD_ID = "sample"
SAMPLE_TEXTS = "tests.helpers.sample_texts"


class SampleSecrets(SecretsModel):
    token: SecretStr | None = None
    user: str | None = None  # a non-secret field of the secrets model


class SampleWizard:
    """The sample wizard's handlers: each records its context and answers a fixed outcome.

    `errors[key]` makes a step's handler raise, `delays[key]` makes it sleep first; `ready` is
    what the wait step polls; `echo` makes the check quote the typed token (a careless handler).
    `state` is the running module's `setup_state`.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, SetupContext]] = []
        self.finished: list[tuple[object, dict[str, str]]] = []
        self.errors: dict[str, BaseException] = {}
        self.delays: dict[str, float] = {}
        self.ready = False
        self.echo = False
        self.state = object()

    async def _enter(self, key: str, ctx: SetupContext) -> None:
        self.calls.append((key, ctx))
        if key in self.delays:
            await asyncio.sleep(self.delays[key])
        if key in self.errors:
            raise self.errors[key]

    def contexts(self, key: str) -> list[SetupContext]:
        return [ctx for called, ctx in self.calls if called == key]

    async def intro_values(self, ctx: SetupContext) -> tuple[CopyValue, ...]:
        await self._enter("intro", ctx)
        return (
            CopyValue(Message("sample.setup.intro.path"), "/opt/sample"),
            CopyValue(Message("sample.setup.intro.token"), "shown-once-token", secret=True),
        )

    async def details(self, ctx: SetupContext) -> StepOutcome:
        await self._enter("details", ctx)
        line = Check("sample.setup.details.title", True, "sample.setup.details.ok")
        return StepOutcome(ok=True, lines=(line,), draft={"level": 3})

    async def probe(self, ctx: SetupContext) -> StepOutcome:
        await self._enter("probe", ctx)
        token = ctx.draft_secrets.get("token")
        params = {"token": token} if self.echo and isinstance(token, str) else {}
        if token == "wrong":
            line = Check("sample.setup.probe.title", False, "sample.setup.probe.bad", params)
            return StepOutcome(ok=False, lines=(line,))
        line = Check("sample.setup.probe.title", True, "sample.setup.probe.ok", params)
        return StepOutcome(ok=True, lines=(line,))

    async def act(self, ctx: SetupContext) -> StepOutcome:
        await self._enter("act", ctx)
        return StepOutcome(
            ok=True, values=(CopyValue(Message("sample.setup.act.done"), "sample --done"),)
        )

    async def pick_options(self, ctx: SetupContext) -> tuple[Option, ...]:
        await self._enter("pick", ctx)
        return (Option("One", 1), Option(Message("sample.setup.pick.two"), 2, selected=True))

    async def tag_options(self, ctx: SetupContext) -> tuple[Option, ...]:
        await self._enter("tags", ctx)
        query = ctx.inputs.get("query")
        tags = ("alpha", "beta", "gamma")
        return tuple(Option(tag, tag) for tag in tags if isinstance(query, str) and query in tag)

    async def apply_tags(self, ctx: SetupContext) -> StepOutcome:
        await self._enter("tags", ctx)
        chosen = ctx.inputs.get("chosen")
        count = len(chosen) if isinstance(chosen, list) else 0
        return StepOutcome(ok=True, draft={"level": count, "old": None})

    async def start(self, ctx: SetupContext, redirect_uri: str, state: str) -> OAuthBegin:
        await self._enter("consent", ctx)
        query = urlencode({"state": state, "redirect_uri": redirect_uri})
        return OAuthBegin(f"https://auth.example.com/authorize?{query}", {"verifier": "v-1"})

    async def finish(
        self, ctx: SetupContext, pending: object, query: Mapping[str, str]
    ) -> StepOutcome:
        await self._enter("consent_finish", ctx)
        self.finished.append((pending, dict(query)))
        line = Check("sample.setup.consent.title", True, "sample.setup.consent.ok")
        return StepOutcome(ok=True, lines=(line,), draft={"signed_in": True})

    async def wait_ready(self, ctx: SetupContext) -> WaitOutcome:
        await self._enter("ready", ctx)
        if self.ready:
            return WaitOutcome(
                done=True, line=Check("sample.setup.ready.title", True, "sample.setup.ready.ok")
            )
        return WaitOutcome(done=False)


def sample_setup(wizard: SampleWizard | None = None) -> SetupSpec:
    """A wizard with one step of each kind (two `choose`: by field and by handler)."""
    w = wizard if wizard is not None else SampleWizard()
    return SetupSpec(
        steps=(
            InfoStep(
                "intro",
                links=(Link("sample.setup.intro.docs", "https://example.com/docs"),),
                values=w.intro_values,
            ),
            FormStep(
                "details",
                fields=("level",),
                secret_fields=("token",),
                inputs=(
                    Input("note", "text"),
                    Input("flavour", "select", options=("sweet", "sour"), keep=True),
                    Input("blob", "textarea", upload=True),
                ),
                links=(Link("sample.setup.details.create", "https://example.com/tokens", "token"),),
                submit=w.details,
            ),
            CheckStep("probe", w.probe),
            ActionStep("act", w.act),
            ChooseStep("pick", w.pick_options, field="level"),
            ChooseStep("tags", w.tag_options, multiple=True, search=True, apply=w.apply_tags),
            OAuthStep("consent", w.start, w.finish),
            SaveStep("save"),
            WaitStep("ready", w.wait_ready),
        )
    )


def wizard_module(
    wizard: SampleWizard | None = None, *, requires_platform: Iterable[Capability] = ()
) -> Module[Any, Any]:
    """The `sample` module with the sample wizard; its `setup_state` is `wizard.state`."""
    w = wizard if wizard is not None else SampleWizard()

    def build(_ctx: Any) -> ModuleParts:
        return ModuleParts(setup_state=w.state)

    return Module(
        id=WIZARD_ID,
        name="Próbka",
        package=SAMPLE_TEXTS,
        section=SectionSpec(WIZARD_ID, SampleConfig, secrets_model=SampleSecrets),
        build=build,
        requires_platform=frozenset(requires_platform),
        setup=sample_setup(w),
    )
