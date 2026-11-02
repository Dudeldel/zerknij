"""The wizard engine behind `POST /api/v1/settings/setup/<owner>/<step>` (plan S15).

An owner is a module with a `setup` or a core key of `CORE_SETUPS`. The panel keeps the wizard's
state (the step, the draft section, the secrets typed in this run, plan note 27) and sends it with
each request: `{op, draft, draft_secrets, inputs}`. The op must fit the step's kind:

| kind | ops | answer |
|---|---|---|
| info | `values` (with a `values` handler) | `{ok, values, lines}` (also from an outcome) |
| form | `submit` (with a `submit` handler) | an outcome |
| check, action | `run` | an outcome |
| choose | `options`; `apply` (with an `apply` handler) | `{ok, options, lines}`; an outcome |
| oauth | `start`; `result` | `{ok, url}` or `{ok: false, lines}`; `{status, outcome}` |
| wait | `poll` | `{done, line}` |
| save | `save` | the answer of `PUT /api/v1/settings/config` |

An outcome is `{ok, lines, draft, values}` (`StepOutcome`). An empty option list comes with one
line `check.nothing_found` (for a search step only after a query of `min_query` characters), unless
the handler returned `Choices` with lines of its own. A handler that raises or
runs out of time (`SETUP_HANDLER_TIMEOUT_S`, a poll `WAIT_POLL_TIMEOUT_S`) gives one line
`check.setup_failed` with the exception's class name, which is all that is logged; a
`SourceFailure` gives its constant-only message through `check.message` instead. Typed secret
values are masked (`MASK`) wherever a handler's answer would quote one in text shown to the user,
except in a value the handler marks secret (a deliberate "Pokaż token", plan note 9). A draft
change or an option value that quotes one fails the step instead (`ValueError`): masked, it would
be written to the config.

`save` also carries `base`: the owner's key as the panel read it from `config.yaml` (null when
absent). When the file holds something else at that key now (a hand edit, plan note 19), nothing is
written and the answer is 409 `config_changed`; otherwise the draft goes to that key of the config
as it is now (a hand edit of another key is kept) and the typed secrets become secret changes, then
the save runs as the PUT does.

OAuth (plan note 8): `start` makes a `state` (32 random bytes) and the redirect URI
`http://127.0.0.1:<port>/settings/oauth/callback`, calls the step's `start` and keeps a
`PendingOAuth` (by the SHA-256 of its state, in memory only) bound to the panel session that
started it; at most `MAX_PENDING_OAUTH` per session (the oldest dropped), each for `OAUTH_TTL_S`.
The callback (`complete`, no cookie: the provider redirects cross-site) takes the entry by its
state, once, runs `finish` (an `error` parameter gives `check.oauth_denied` instead) and keeps the
outcome for that session, where `result` hands it over once. Neither the state, nor the query (the
authorization code), nor what `finish` got is logged.
"""

import asyncio
import hashlib
import math
import secrets
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from aiohttp import web
from aiohttp.typedefs import Handler
from multidict import MultiMapping

from zerknij.api.server import error_response
from zerknij.core.checks import Check, check_to_json
from zerknij.core.clock import Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.i18n import Language, Message
from zerknij.core.modules import ServiceKey
from zerknij.core.sections import SectionSpec
from zerknij.core.setup import (
    JSON,
    Choices,
    ChooseStep,
    CopyValue,
    FormStep,
    InfoStep,
    OAuthBegin,
    OAuthStep,
    Option,
    SetupContext,
    SetupSpec,
    Step,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.store import StateStore
from zerknij.platform.base import Platform
from zerknij.settings.access import OAUTH_CALLBACK_PATH, PANEL_HOST, SESSION_KEY, local_port
from zerknij.settings.payload import contains_hidden, mask_json, strict_loads
from zerknij.settings.save import SecretChange

__all__ = [
    "MAX_PENDING_OAUTH",
    "OAUTH_TTL_S",
    "SETUP_HANDLER_TIMEOUT_S",
    "SETUP_PATH",
    "WAIT_POLL_TIMEOUT_S",
    "PendingOAuth",
    "WizardEngine",
    "WizardEnv",
    "WizardOwner",
]

log = structlog.get_logger()

SETUP_PATH = "/api/v1/settings/setup/{owner}/{step}"
SETUP_HANDLER_TIMEOUT_S = 30
WAIT_POLL_TIMEOUT_S = 10
OAUTH_TTL_S = 600
MAX_PENDING_OAUTH = 4  # per panel session

NOT_FOUND_MESSAGE = "Nie ma takiego kreatora ani kroku"
BAD_REQUEST_MESSAGE = "Niepoprawne żądanie kreatora"
BAD_OP_MESSAGE = "Ta operacja nie pasuje do kroku kreatora"
BODY_KEYS = frozenset({"op", "draft", "draft_secrets", "inputs", "base"})
_STATE_MAX_LENGTH = 128
_JSON_MAX_DEPTH = 64

# Handed to the panel's save path: (owner, draft section, secret changes, base) -> the PUT's
# answer (`SettingsApi.save_section`).
SaveSection = Callable[
    [str, dict[str, Any], list[SecretChange], Any], Awaitable[web.StreamResponse]
]


@dataclass(frozen=True)
class WizardOwner:
    """A wizard and where its config lives: a module's section, or a core key (`section` None).

    `secret_paths`: every field path of the section's secrets model (what may be typed);
    `secret_fields`: the dotted paths of its `SecretStr` fields (what is masked).
    """

    id: str
    spec: SetupSpec
    section: SectionSpec[Any, Any] | None
    secret_paths: frozenset[tuple[str, ...]] = frozenset()
    secret_fields: frozenset[str] = frozenset()


@dataclass(frozen=True)
class WizardEnv:
    """What the running daemon gives the handlers (`SetupContext`)."""

    http: Callable[[], httpx.AsyncClient]
    platform: Platform
    services: Mapping[ServiceKey[Any], object]
    store: StateStore
    clock: Clock
    client_url: str
    language: Language
    # The saved secrets of a section (`Secrets.section`), or None.
    secrets: Callable[[SectionSpec[Any, Any]], object | None]
    # The saved section model (`Config.section`), or None.
    config: Callable[[SectionSpec[Any, Any]], object | None]
    # What an owner's handlers get as `ctx.state`: a running module's `ModuleParts.setup_state`,
    # the firmware flasher for the core key `display_usb`, or None.
    state: Callable[[str], object | None]
    # Why a module does not run (the loader's reason), or None while it runs.
    disabled: Callable[[str], Message | None] = lambda _owner: None


@dataclass(frozen=True)
class PendingOAuth:
    """A started authorization: `state` is the SHA-256 of the state the URL carries."""

    state: bytes = field(repr=False)
    session: str = field(repr=False)
    owner: str
    step: str
    pending: object = field(repr=False)
    context: SetupContext = field(repr=False)
    created: float  # clock.monotonic()
    hidden: tuple[str, ...] = field(default=(), repr=False)  # the run's typed secrets


@dataclass(frozen=True)
class _Result:
    outcome: dict[str, Any]
    created: float


class _OAuthTable:
    """Pending authorizations by the digest of their state, and finished outcomes by session."""

    def __init__(self, clock: Clock) -> None:
        self._clock = clock
        self._pending: dict[bytes, PendingOAuth] = {}  # insertion order: oldest first
        self._results: dict[tuple[str, str, str], _Result] = {}

    def add(self, entry: PendingOAuth) -> None:
        self._purge()
        self._results.pop((entry.session, entry.owner, entry.step), None)
        mine = [digest for digest, kept in self._pending.items() if kept.session == entry.session]
        for digest in mine[: max(0, len(mine) - MAX_PENDING_OAUTH + 1)]:
            del self._pending[digest]
        self._pending[entry.state] = entry

    def take(self, state: str) -> PendingOAuth | None:
        """The entry of a valid, unexpired `state`; gone afterwards (single use)."""
        self._purge()
        if not state or not state.isascii() or len(state) > _STATE_MAX_LENGTH:
            return None
        return self._pending.pop(_digest(state), None)

    def finish(self, entry: PendingOAuth, outcome: dict[str, Any]) -> None:
        key = (entry.session, entry.owner, entry.step)
        self._results[key] = _Result(outcome, self._clock.monotonic())

    def result(self, session: str, owner: str, step: str) -> dict[str, Any] | None:
        """The finished outcome of this session's authorization, handed over once."""
        self._purge()
        found = self._results.pop((session, owner, step), None)
        return None if found is None else found.outcome

    def _purge(self) -> None:
        cutoff = self._clock.monotonic() - OAUTH_TTL_S
        for digest in [d for d, entry in self._pending.items() if entry.created <= cutoff]:
            del self._pending[digest]
        for key in [k for k, result in self._results.items() if result.created <= cutoff]:
            del self._results[key]


def _digest(state: str) -> bytes:
    return hashlib.sha256(state.encode("ascii")).digest()


class _BadRequest(Exception):
    pass


@dataclass(frozen=True)
class _Call:
    op: str
    draft: dict[str, Any]
    draft_secrets: dict[str, Any] = field(repr=False)
    inputs: dict[str, Any] = field(repr=False)
    changes: tuple[SecretChange, ...]
    hidden: tuple[str, ...] = field(repr=False)
    base: Any = None


@dataclass(frozen=True)
class _Failed:
    line: dict[str, Any]


def _ops(step: Step) -> frozenset[str]:
    match step:
        case InfoStep():
            return frozenset({"values"} if step.values is not None else ())
        case FormStep():
            return frozenset({"submit"} if step.submit is not None else ())
        case ChooseStep():
            return frozenset({"options", "apply"} if step.apply is not None else {"options"})
        case OAuthStep():
            return frozenset({"start", "result"})
        case WaitStep():
            return frozenset({"poll"})
        case _:
            return frozenset({"save"} if step.kind == "save" else {"run"})


class WizardEngine:
    """Runs the wizards' steps for the panel (module docstring)."""

    def __init__(self, owners: Sequence[WizardOwner], env: WizardEnv, save: SaveSection) -> None:
        self._owners = {owner.id: owner for owner in owners}
        self._env = env
        self._save = save
        self._oauth = _OAuthTable(env.clock)

    def routes(self, protect: Callable[[Handler], Handler]) -> list[web.RouteDef]:
        return [web.post(SETUP_PATH, protect(self.handle))]

    # --- requests -------------------------------------------------------------------------------

    async def handle(self, request: web.Request) -> web.StreamResponse:
        owner = self._owners.get(request.match_info["owner"])
        step = owner.spec.step(request.match_info["step"]) if owner is not None else None
        if owner is None or step is None:
            return error_response("not_found", NOT_FOUND_MESSAGE, status=404)
        try:
            call = self._parse(owner, await request.json(loads=strict_loads))
        except (ValueError, RecursionError, _BadRequest):
            return error_response("bad_request", BAD_REQUEST_MESSAGE, status=400)
        if call.op not in _ops(step):
            return error_response("bad_op", BAD_OP_MESSAGE, status=400)
        if call.op == "save":
            return await self._save(owner.id, call.draft, list(call.changes), call.base)
        session = request[SESSION_KEY]
        if call.op == "result":
            outcome = self._oauth.result(session, owner.id, step.key)
            status = "pending" if outcome is None else "done"
            return web.json_response({"status": status, "outcome": outcome})
        ctx = self._context(owner, call)
        if call.op == "start":
            assert isinstance(step, OAuthStep)
            return web.json_response(await self._start(request, owner, step, ctx, call))
        return web.json_response(await self._answer(owner, step, ctx, call))

    def _parse(self, owner: WizardOwner, body: Any) -> _Call:
        if not isinstance(body, dict) or set(body) - BODY_KEYS:
            raise _BadRequest
        op = body.get("op")
        draft = body.get("draft", {})
        raw_secrets = body.get("draft_secrets", {})
        inputs = body.get("inputs", {})
        if not isinstance(op, str) or not all(
            isinstance(part, dict) for part in (draft, raw_secrets, inputs)
        ):
            raise _BadRequest
        if op == "save" and "base" not in body:
            raise _BadRequest  # without it a hand edit of the section would be overwritten
        typed: dict[tuple[str, ...], str] = {}
        _leaves(raw_secrets, (), typed)
        if any(path not in owner.secret_paths for path in typed):
            raise _BadRequest
        typed = {path: value for path, value in typed.items() if value}  # empty: not typed
        nested: dict[str, Any] = {}
        for path, value in typed.items():
            node = nested
            for key in path[:-1]:
                node = node.setdefault(key, {})
            node[path[-1]] = value
        changes = tuple(SecretChange(owner.id, path, "set", value) for path, value in typed.items())
        hidden = tuple(
            value for path, value in typed.items() if ".".join(path) in owner.secret_fields
        )
        return _Call(op, draft, nested, inputs, changes, hidden, body.get("base"))

    def _context(self, owner: WizardOwner, call: _Call) -> SetupContext:
        env = self._env
        return SetupContext(
            owner=owner.id,
            draft=call.draft,
            draft_secrets=call.draft_secrets,
            inputs=call.inputs,
            secrets=env.secrets(owner.section) if owner.section is not None else None,
            config=env.config(owner.section) if owner.section is not None else None,
            state=env.state(owner.id),
            http=env.http,
            platform=env.platform,
            services=env.services,
            store=env.store,
            clock=env.clock,
            client_url=env.client_url,
            language=env.language,
            disabled=env.disabled(owner.id) if owner.section is not None else None,
        )

    async def _answer(
        self, owner: WizardOwner, step: Step, ctx: SetupContext, call: _Call
    ) -> dict[str, Any]:
        hidden = call.hidden
        match step, call.op:
            case InfoStep(values=values), "values" if values is not None:
                got = await self._run(owner, step, lambda: values(ctx), _info_json, hidden)
                if isinstance(got, _Failed):
                    return {"ok": False, "values": [], "lines": [got.line]}
                return got
            case ChooseStep(options=options), "options":
                found = await self._run(owner, step, lambda: options(ctx), _choices_json, hidden)
                if isinstance(found, _Failed):
                    return {"ok": False, "options": [], "lines": [found.line]}
                listed, lines = found
                if not listed and not lines and _searched(step, call.inputs):
                    lines = [_step_line(owner.id, step.key, Message("check.nothing_found"))]
                return {"ok": True, "options": listed, "lines": lines}
            case WaitStep(handler=wait), "poll":
                polled = await self._run(
                    owner, step, lambda: wait(ctx), _wait_json, hidden, poll=True
                )
                if isinstance(polled, _Failed):
                    return {"done": False, "line": polled.line}
                return polled
        handler = _outcome_handler(step, call.op)
        return await self._outcome(owner, step, lambda: handler(ctx), hidden)

    async def _outcome(
        self,
        owner: WizardOwner,
        step: Step,
        make: Callable[[], Awaitable[Any]],
        hidden: Sequence[str],
    ) -> dict[str, Any]:
        got = await self._run(owner, step, make, _outcome_json, hidden)
        if isinstance(got, _Failed):
            return {"ok": False, "lines": [got.line], "draft": {}, "values": []}
        return got

    async def _run[T](
        self,
        owner: WizardOwner,
        step: Step,
        make: Callable[[], Awaitable[Any]],
        convert: Callable[[Any, Sequence[str]], T],
        hidden: Sequence[str],
        *,
        poll: bool = False,
    ) -> T | _Failed:
        """Calls a handler within its time and converts its answer; any exception (a timeout, a
        wrong answer) becomes the step's `check.setup_failed` line, logged by its class only.

        A `SourceFailure` (a client's error, e.g. from an options handler, which has no lines of
        its own) shows its message through `check.message`: integrations build it from constants
        only, as it is what `health` shows while locked; a typed secret in it is masked anyway.
        """
        limit = WAIT_POLL_TIMEOUT_S if poll else SETUP_HANDLER_TIMEOUT_S
        try:
            async with asyncio.timeout(limit):
                answer = await make()
            return convert(answer, hidden)
        except Exception as exc:
            error = type(exc).__name__
            log.warning("setup_step_failed", owner=owner.id, step=step.key, error=error)
            if isinstance(exc, SourceFailure):
                failed = Message("check.message", {"message": exc.message})
                return _Failed(mask_json(_step_line(owner.id, step.key, failed), hidden))
            failed = Message("check.setup_failed", {"error": error})
            return _Failed(_step_line(owner.id, step.key, failed))

    # --- OAuth ----------------------------------------------------------------------------------

    async def _start(
        self,
        request: web.Request,
        owner: WizardOwner,
        step: OAuthStep,
        ctx: SetupContext,
        call: _Call,
    ) -> dict[str, Any]:
        port = local_port(request)
        assert port is not None  # the guard checked it
        state = secrets.token_urlsafe(32)
        redirect_uri = f"http://{PANEL_HOST}:{port}{OAUTH_CALLBACK_PATH}"
        begun = await self._run(
            owner, step, lambda: step.start(ctx, redirect_uri, state), _begin, call.hidden
        )
        if isinstance(begun, _Failed):
            return {"ok": False, "lines": [begun.line]}
        self._oauth.add(
            PendingOAuth(
                state=_digest(state),
                session=request[SESSION_KEY],
                owner=owner.id,
                step=step.key,
                pending=begun.pending,
                context=ctx,
                created=self._env.clock.monotonic(),
                hidden=call.hidden,
            )
        )
        return {"ok": True, "url": begun.url}

    async def complete(self, query: MultiMapping[str]) -> str | None:
        """The OAuth callback: the owner whose step it finished, or None for an unknown, used or
        expired state."""
        states = query.getall("state", [])
        entry = self._oauth.take(states[0]) if len(states) == 1 else None
        if entry is None:
            log.debug("setup_oauth_unknown_state")
            return None
        owner = self._owners[entry.owner]
        step = owner.spec.step(entry.step)
        assert isinstance(step, OAuthStep)
        params: dict[str, str] = {}
        for key, value in query.items():
            params.setdefault(key, value)
        if "error" in params:
            outcome: dict[str, Any] = {
                "ok": False,
                "lines": [_step_line(owner.id, step.key, Message("check.oauth_denied"))],
                "draft": {},
                "values": [],
            }
        else:
            pending, context = entry.pending, entry.context
            outcome = await self._outcome(
                owner, step, lambda: step.finish(context, pending, params), entry.hidden
            )
        self._oauth.finish(entry, outcome)
        log.info("setup_oauth_finished", owner=owner.id, step=step.key, ok=outcome["ok"])
        return entry.owner


def _outcome_handler(step: Step, op: str) -> Callable[[SetupContext], Awaitable[StepOutcome]]:
    match step, op:
        case FormStep(submit=submit), "submit" if submit is not None:
            return submit
        case ChooseStep(apply=apply), "apply" if apply is not None:
            return apply
        case _:
            handler = getattr(step, "handler", None)
            assert handler is not None and op == "run"
            return handler  # type: ignore[no-any-return]


def _searched(step: ChooseStep, inputs: Mapping[str, Any]) -> bool:
    """Whether an options request looked for something: always without a search box, with one
    only for a query of at least `min_query` characters (shorter, nothing was searched)."""
    if not step.search:
        return True
    query = inputs.get("query")
    return isinstance(query, str) and len(query.strip()) >= step.min_query


def _step_line(owner: str, step: str, message: Message) -> dict[str, Any]:
    """A failed line of a step, named by the step's title (a key from the wizard's data, checked
    by `test_every_wizard_step_has_texts`)."""
    return check_to_json(Check.from_message(f"{owner}.setup.{step}.title", False, message))


def _leaves(node: Any, path: tuple[str, ...], into: dict[tuple[str, ...], str]) -> None:
    """The string leaves of a raw secrets mapping by path; `_BadRequest` for anything else."""
    if len(path) > _JSON_MAX_DEPTH:
        raise _BadRequest
    for key, value in node.items():
        if isinstance(value, dict):
            _leaves(value, (*path, key), into)
        elif isinstance(value, str):
            into[(*path, key)] = value
        else:
            raise _BadRequest


def _json(value: Any, depth: int = 0) -> JSON:
    """`value` as plain JSON (tuples as lists); `TypeError` for anything JSON cannot hold."""
    if depth > _JSON_MAX_DEPTH:
        raise TypeError("too deep")
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError("not a finite number")
        return value
    if isinstance(value, list | tuple):
        return [_json(item, depth + 1) for item in value]
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise TypeError("a key that is not text")
        return {key: _json(item, depth + 1) for key, item in value.items()}
    raise TypeError(type(value).__name__)


def _unquoted(value: JSON, hidden: Sequence[str]) -> JSON:
    """A value that goes into the draft as it is: one that quotes a typed secret fails the step
    (masked, it would be saved; as it is, it would be echoed)."""
    if contains_hidden(value, hidden):
        raise ValueError("a draft value quotes a typed secret")
    return value


def _check_json(check: Any, hidden: Sequence[str]) -> dict[str, Any]:
    if not isinstance(check, Check):
        raise TypeError(type(check).__name__)
    masked: dict[str, Any] = mask_json(check_to_json(check), hidden)
    return masked


def _message_json(message: Any) -> dict[str, Any]:
    if not isinstance(message, Message):
        raise TypeError(type(message).__name__)
    return message.to_json()


def _values_json(values: Any, hidden: Sequence[str]) -> list[dict[str, Any]]:
    if not isinstance(values, tuple | list):
        raise TypeError(type(values).__name__)
    result = []
    for value in values:
        if not isinstance(value, CopyValue) or not isinstance(value.value, str):
            raise TypeError(type(value).__name__)
        result.append(
            {
                "label": mask_json(_message_json(value.label), hidden),
                # A secret value is shown on purpose (plan note 9); anything else is masked.
                "value": value.value if value.secret else mask_json(value.value, hidden),
                "secret": bool(value.secret),
            }
        )
    return result


def _info_json(answer: Any, hidden: Sequence[str]) -> dict[str, Any]:
    """An info step's values, or the outcome it answered instead (no draft changes)."""
    if isinstance(answer, StepOutcome):
        outcome = _outcome_json(answer, hidden)
        if outcome["draft"]:
            raise TypeError("draft changes from an info step")
        return {"ok": outcome["ok"], "values": outcome["values"], "lines": outcome["lines"]}
    return {"ok": True, "values": _values_json(answer, hidden), "lines": []}


def _outcome_json(outcome: Any, hidden: Sequence[str]) -> dict[str, Any]:
    if not isinstance(outcome, StepOutcome) or not isinstance(outcome.ok, bool):
        raise TypeError(type(outcome).__name__)
    if not isinstance(outcome.draft, Mapping):
        raise TypeError(type(outcome.draft).__name__)
    draft: dict[str, Any] = {}
    for path, value in outcome.draft.items():
        if not isinstance(path, str) or not all(path.split(".")):
            raise TypeError("a draft path")
        draft[path] = _unquoted(_json(value), hidden)
    return {
        "ok": outcome.ok,
        "lines": [_check_json(line, hidden) for line in outcome.lines],
        "draft": draft,
        "values": _values_json(outcome.values, hidden),
    }


def _options_json(options: Any, hidden: Sequence[str]) -> list[dict[str, Any]]:
    if not isinstance(options, tuple | list):
        raise TypeError(type(options).__name__)
    result = []
    for option in options:
        if not isinstance(option, Option):
            raise TypeError(type(option).__name__)
        label = option.label
        if not isinstance(label, str):
            label = _message_json(label)  # type: ignore[assignment]
        result.append(
            {
                "label": mask_json(label, hidden),
                "value": _unquoted(_json(option.value), hidden),
                "selected": bool(option.selected),
            }
        )
    return result


def _choices_json(
    answer: Any, hidden: Sequence[str]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """An options handler's answer (options, or `Choices`) as `(options, lines)`."""
    if isinstance(answer, Choices):
        lines = [_check_json(line, hidden) for line in answer.lines]
        return _options_json(answer.options, hidden), lines
    return _options_json(answer, hidden), []


def _wait_json(outcome: Any, hidden: Sequence[str]) -> dict[str, Any]:
    if not isinstance(outcome, WaitOutcome) or not isinstance(outcome.done, bool):
        raise TypeError(type(outcome).__name__)
    line = None if outcome.line is None else _check_json(outcome.line, hidden)
    return {"done": outcome.done, "line": line}


def _begin(begun: Any, _hidden: Sequence[str]) -> OAuthBegin:
    if not isinstance(begun, OAuthBegin) or not isinstance(begun.url, str):
        raise TypeError(type(begun).__name__)
    parts = urlsplit(begun.url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("authorization url")
    return begun
