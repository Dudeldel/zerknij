"""The mail wizard (plan S20, note 10): turn the module on, wait for the Thunderbird add-on, choose
the accounts it reports, fill in their labels and webmail, save.

The module is off by default and its hub exists only while it runs, so the wizard saves first
(`enable`: the section as drafted, `mail: {}` when there was none, i.e. no accounts yet) and the
daemon restarts with it. `ModuleParts.setup_state` is the `MailHub`, which the wait and the
choice read. Addresses come from the add-on's `mail_state`; nothing from it but the addresses is
used, and no handler logs any.
"""

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.setup import (
    JSON,
    ChooseStep,
    FormStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    StepOutcome,
    WaitOutcome,
    WaitStep,
)
from zerknij.modules.mail.config import EMAIL_RE
from zerknij.modules.mail.hub import MailHub

__all__ = ["MAIL_SETUP", "account_options", "apply_accounts", "wait_connected"]

# Domains whose accounts open in Gmail (a link to the message); others get a URL to fill in.
GMAIL_DOMAINS = frozenset({"gmail.com", "googlemail.com"})
# The one reason a restart by hand may cure at the wait: the `enable` save dropped
# `enabled: false` from a section the file holds, and the daemon has not read it yet. No hint for
# `disabled.no_section`: the wizard cannot tell whether the file has the section by now.
RESTART_REASON = "disabled.switched_off"
RESTART_HINT = "mail.setup.connected.restart"
# As `doctor` prints since when an extension is disconnected.
SINCE = "%Y-%m-%d %H:%M"


def _hub(ctx: SetupContext) -> MailHub | None:
    return ctx.state if isinstance(ctx.state, MailHub) else None


async def wait_connected(ctx: SetupContext) -> WaitOutcome:
    """Done once the add-on is connected and has sent its accounts. The lines read as `doctor`'s
    for the extension (its name as the hub's key, the time as there); while the module does not
    run, the line says why (the loader's reason)."""
    hub = _hub(ctx)
    if hub is None:
        reason = ctx.disabled
        if reason is None:
            return WaitOutcome(done=False)
        line = Check.from_message("check_name.module", False, reason, {"id": ctx.owner})
        if reason.code == RESTART_REASON:
            line = replace(line, hint_code=RESTART_HINT)
        return WaitOutcome(done=False, line=line)
    health = hub.health()
    name = {"name": hub.name}
    if not health.connected:
        # The hub always knows since when (from its start, or its last disconnect).
        since = "?" if health.since is None else health.since.astimezone(TZ).strftime(SINCE)
        line = Check(
            "check_name.extension",
            False,
            "check.extension_disconnected",
            {"since": since},
            name_params=name,
        )
        return WaitOutcome(done=False, line=line)
    if hub.mail_state is None:
        # Connected; the add-on sends its accounts right after the handshake.
        line = Check(
            "check_name.extension",
            True,
            "mail.setup.connected.no_accounts_yet",
            {"version": str(health.version)},
            name_params=name,
        )
        return WaitOutcome(done=False, line=line)
    line = Check(
        "check_name.extension",
        True,
        "check.extension_connected",
        {"version": str(health.version)},
        name_params=name,
    )
    return WaitOutcome(done=True, line=line)


def _entries(draft: Mapping[str, Any]) -> list[Any]:
    accounts = draft.get("accounts")
    return accounts if isinstance(accounts, list) else []


def _email(entry: Any) -> str | None:
    email = entry.get("email") if isinstance(entry, dict) else None
    return email if isinstance(email, str) else None


async def account_options(ctx: SetupContext) -> tuple[Option, ...]:
    """The addresses the add-on reports, then configured ones it does not (to keep or drop);
    configured ones are preselected. Addresses compare without case."""
    configured = [email for entry in _entries(ctx.draft) if (email := _email(entry)) is not None]
    chosen = {email.casefold() for email in configured}
    hub = _hub(ctx)
    state = hub.mail_state if hub is not None else None
    reported = [account.email for account in state.accounts] if state is not None else []
    options: list[Option] = []
    seen: set[str] = set()
    for email in [*reported, *configured]:
        key = email.casefold()
        if key in seen or EMAIL_RE.fullmatch(email) is None:
            continue
        seen.add(key)
        options.append(Option(email, email, selected=key in chosen))
    return tuple(options)


def _new_entry(email: str) -> dict[str, JSON]:
    domain = email.rpartition("@")[2].casefold()
    webmail: JSON = "gmail" if domain in GMAIL_DOMAINS else {"url": ""}
    return {"email": email, "label": email, "webmail": webmail}


async def apply_accounts(ctx: SetupContext) -> StepOutcome:
    """The chosen addresses as `accounts`: configured entries kept as they are (in config order),
    new ones after them in the order chosen, with the address as the label."""
    chosen = ctx.inputs.get("chosen")
    addresses = (
        [item for item in chosen if isinstance(item, str)] if isinstance(chosen, list) else []
    )
    if not isinstance(chosen, list) or len(addresses) != len(chosen):
        raise ValueError("chosen must be a list of addresses")
    wanted: dict[str, str] = {}
    for address in addresses:
        wanted.setdefault(address.casefold(), address)
    accounts: list[JSON] = []
    for entry in _entries(ctx.draft):
        email = _email(entry)
        if email is not None and email.casefold() in wanted:
            accounts.append(entry)
            del wanted[email.casefold()]
    accounts += [_new_entry(email) for email in wanted.values()]
    return StepOutcome(ok=True, draft={"accounts": accounts})


MAIL_SETUP = SetupSpec(
    steps=(
        SaveStep("enable"),
        WaitStep("connected", wait_connected),
        ChooseStep("accounts", account_options, multiple=True, apply=apply_accounts),
        FormStep("details", fields=("accounts",)),
        SaveStep("save"),
    )
)
