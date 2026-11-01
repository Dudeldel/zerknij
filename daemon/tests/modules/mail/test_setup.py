"""The mail wizard (plans S20, S21): install, token, enable, wait for the add-on, accounts, save."""

import zipfile
from pathlib import Path
from typing import Any, cast

import aiohttp
import pytest
import yaml

from tests.helpers.clock import FakeClock
from tests.helpers.extension import connect_extension
from tests.helpers.mail import (
    OTHER_EMAIL,
    POCZTA_EMAIL,
    POCZTA_URL,
    WORK_EMAIL,
    mail_state,
    tb_account,
)
from tests.helpers.wait import wait_until
from tests.settings import conftest as settings_fixtures
from tests.settings.conftest import Api, OpenApi
from tests.settings.test_access import Reply
from tests.test_app import TOKEN, make_daemon
from zerknij import paths
from zerknij.api.setup_steps import TOKEN_BUTTON, missing_extension_dir, show_api_token
from zerknij.core.checks import Check, check_to_json
from zerknij.core.clock import TZ
from zerknij.core.i18n import Message
from zerknij.core.setup import (
    ActionStep,
    ChooseStep,
    CopyValue,
    FormStep,
    InfoStep,
    Option,
    SaveStep,
    SetupContext,
    SetupSpec,
    WaitOutcome,
    WaitStep,
)
from zerknij.core.topics import TopicStatus
from zerknij.modules.mail import MODULE
from zerknij.modules.mail.config import MailConfig
from zerknij.modules.mail.hub import MailHub
from zerknij.modules.mail.setup import (
    MAIL_SETUP,
    account_options,
    apply_accounts,
    install_values,
    wait_connected,
)
from zerknij.modules.mail.xpi import XPI_NAME
from zerknij.settings.api import SCHEMA_PATH

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


SETUP = "/api/v1/settings/setup/mail"
GMAIL = "ktos@gmail.com"
GOOGLEMAIL = "Ktos.Inny@GoogleMail.com"

# The settings API fixtures: a daemon with a logged-in panel session.
config_dir = settings_fixtures.config_dir
open_api = settings_fixtures.open_api


class FakeHub(MailHub):
    """A Thunderbird hub whose connection is set by the test (no socket)."""

    def __init__(self, *, connected: bool = True, version: str = "0.1.0") -> None:
        super().__init__(FakeClock())
        self.is_connected = connected
        self._version = version

    @property
    def connected(self) -> bool:
        return self.is_connected

    def report(self, *emails: str) -> None:
        """The add-on's `mail_state` with these accounts."""
        accounts = [tb_account(f"account{i}", email) for i, email in enumerate(emails, 1)]
        counts = {account["id"]: 0 for account in accounts}
        self.on_message("mail_state", mail_state(accounts=accounts, unread_counts=counts))


def context(
    *,
    state: object | None = None,
    draft: dict[str, Any] | None = None,
    inputs: dict[str, Any] | None = None,
    disabled: Message | None = None,
) -> SetupContext:
    unused = cast(Any, None)
    return SetupContext(
        owner="mail",
        draft={} if draft is None else draft,
        draft_secrets={},
        inputs={} if inputs is None else inputs,
        secrets=None,
        config=None,
        state=state,
        http=unused,
        platform=unused,
        services={},
        store=unused,
        clock=FakeClock(),
        client_url="http://127.0.0.1:8765",
        language="pl",
        disabled=disabled,
    )


def account(email: str, label: str, webmail: Any = "gmail") -> dict[str, Any]:
    return {"email": email, "label": label, "webmail": webmail}


# --- the manifest --------------------------------------------------------------------------------


def test_wizard_steps() -> None:
    assert MODULE.setup is MAIL_SETUP
    assert isinstance(MAIL_SETUP, SetupSpec)
    assert MAIL_SETUP.steps == (
        # The add-on first (plan S21): installed from the packed file, its options given the token.
        InfoStep("install", values=install_values),
        ActionStep("token", show_api_token, button=TOKEN_BUTTON),
        SaveStep("enable"),
        WaitStep("connected", wait_connected),
        ChooseStep("accounts", account_options, multiple=True, apply=apply_accounts),
        FormStep("details", fields=("accounts",)),
        SaveStep("save"),
    )


# --- install -------------------------------------------------------------------------------------


async def test_install_packs_the_add_on_into_the_state_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    target = paths.state_dir() / XPI_NAME
    assert await install_values(context()) == (
        CopyValue(Message("mail.setup.install.path"), str(target)),
    )
    with zipfile.ZipFile(target) as xpi:
        assert "manifest.json" in xpi.namelist()
    # Again (an update of the add-on): packed afresh over the old file.
    target.write_bytes(b"old")
    await install_values(context())
    assert zipfile.is_zipfile(target)


async def test_install_without_the_directory_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    missing = tmp_path / "site-packages" / "extensions"
    monkeypatch.setattr(paths, "extensions_dir", lambda: missing)
    outcome = await install_values(context())
    assert outcome == missing_extension_dir(missing / "thunderbird")
    assert not (paths.state_dir() / XPI_NAME).exists()


# --- connected -----------------------------------------------------------------------------------


def disconnected(hub: MailHub) -> Check:
    """`doctor`'s line for a disconnected extension (`doctor._extension_checks`)."""
    since = hub.health().since
    assert since is not None
    return Check(
        "check_name.extension",
        False,
        "check.extension_disconnected",
        {"since": since.astimezone(TZ).strftime("%Y-%m-%d %H:%M")},
        name_params={"name": "thunderbird"},
    )


async def test_wait_until_the_add_on_reports_its_accounts() -> None:
    hub = FakeHub(connected=False)
    assert await wait_connected(context(state=hub)) == WaitOutcome(
        done=False, line=disconnected(hub)
    )
    hub.is_connected = True
    # Connected, but no `mail_state` yet: the accounts are what the next step needs.
    assert await wait_connected(context(state=hub)) == WaitOutcome(
        done=False,
        line=Check(
            "check_name.extension",
            True,
            "mail.setup.connected.no_accounts_yet",
            {"version": "0.1.0"},
            name_params={"name": "thunderbird"},
        ),
    )
    hub.report(WORK_EMAIL)
    outcome = await wait_connected(context(state=hub))
    assert outcome.done is True
    # Named as in `doctor` (the hub's key), so both read the same.
    assert outcome.line == Check(
        "check_name.extension",
        True,
        "check.extension_connected",
        {"version": "0.1.0"},
        name_params={"name": "thunderbird"},
    )


async def test_a_disabled_module_gives_its_reason() -> None:
    reason = Message("disabled.service_off", {"service": "url_opener", "provider": "browser"})
    outcome = await wait_connected(context(disabled=reason))
    assert outcome.done is False
    assert outcome.line == Check(
        "check_name.module",
        False,
        "disabled.service_off",
        {"service": "url_opener", "provider": "browser"},
        name_params={"id": "mail"},
    )


async def test_a_switched_off_section_needs_a_restart() -> None:
    """After the `enable` save (which dropped `enabled: false`) on a daemon that is no service:
    the file holds a section to read."""
    outcome = await wait_connected(context(disabled=Message("disabled.switched_off")))
    assert outcome.line is not None
    assert (outcome.line.code, outcome.line.hint_code) == (
        "disabled.switched_off",
        "mail.setup.connected.restart",
    )


async def test_no_restart_hint_without_a_section() -> None:
    """The wizard cannot tell whether the file has the section by now: no hint."""
    reason = Message("disabled.no_section", {"section": "mail"})
    outcome = await wait_connected(context(disabled=reason))
    assert outcome.line == Check.from_message("check_name.module", False, reason, {"id": "mail"})
    assert outcome.line.hint_code is None


async def test_no_hub_and_no_reason_keeps_waiting() -> None:
    assert await wait_connected(context()) == WaitOutcome(done=False)


# --- accounts ------------------------------------------------------------------------------------


async def test_options_are_the_reported_addresses() -> None:
    hub = FakeHub()
    hub.report(WORK_EMAIL, GMAIL, WORK_EMAIL.upper())
    draft = {"accounts": [account(GMAIL.upper(), "Gmail"), account(OTHER_EMAIL, "Inne")]}
    options = await account_options(context(state=hub, draft=draft))
    assert options == (
        Option(WORK_EMAIL, WORK_EMAIL, selected=False),
        # Configured ones are preselected (addresses compare without case).
        Option(GMAIL, GMAIL, selected=True),
        # A configured account the add-on does not report stays on the list, to be kept or
        # dropped.
        Option(OTHER_EMAIL, OTHER_EMAIL, selected=True),
    )


async def test_options_skip_what_is_no_address() -> None:
    hub = FakeHub()
    hub.report("Lokalne foldery", WORK_EMAIL)
    options = await account_options(context(state=hub, draft={"accounts": "nonsense"}))
    assert options == (Option(WORK_EMAIL, WORK_EMAIL),)


async def test_no_options_without_the_hub_or_its_state() -> None:
    assert await account_options(context()) == ()
    assert await account_options(context(state=FakeHub())) == ()


async def test_apply_keeps_configured_entries_and_adds_new_ones() -> None:
    poczta = account(POCZTA_EMAIL, "Poczta", {"url": POCZTA_URL})
    work = account(WORK_EMAIL, "Firma")
    draft = {"accounts": [poczta, work, account(OTHER_EMAIL, "Inne")]}
    chosen = [GOOGLEMAIL, WORK_EMAIL.upper(), "nowy@example.invalid", POCZTA_EMAIL, GMAIL]
    outcome = await apply_accounts(context(draft=draft, inputs={"chosen": chosen}))
    assert outcome.ok is True
    assert outcome.lines == ()
    assert outcome.draft == {
        "accounts": [
            # Kept as configured, in config order; the unchosen one goes.
            poczta,
            work,
            # New ones in the order chosen: Gmail addresses get the Gmail webmail, others a URL
            # to fill in at `details`.
            account(GOOGLEMAIL, GOOGLEMAIL, "gmail"),
            account("nowy@example.invalid", "nowy@example.invalid", {"url": ""}),
            account(GMAIL, GMAIL, "gmail"),
        ]
    }


async def test_apply_with_nothing_chosen_empties_the_list() -> None:
    draft = {"accounts": [account(WORK_EMAIL, "Firma")]}
    outcome = await apply_accounts(context(draft=draft, inputs={"chosen": []}))
    assert outcome.draft == {"accounts": []}


@pytest.mark.parametrize("chosen", [None, "praca@example.invalid", [1], [None]])
async def test_apply_refuses_a_malformed_choice(chosen: Any) -> None:
    with pytest.raises(ValueError):
        await apply_accounts(context(inputs={"chosen": chosen}))


# --- through the daemon --------------------------------------------------------------------------


@pytest.fixture
def config_yaml(config_dir: Path) -> Path:
    path = config_dir / "config.yaml"
    path.write_text("version: 2\n", encoding="utf-8")
    return path


async def post(api: Api, step: str, body: dict[str, Any]) -> Reply:
    return await api.post(f"{SETUP}/{step}", {"draft": {}, **body})


@pytest.mark.usefixtures("config_yaml")
async def test_the_wizard_without_a_section(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    schema = await api.json(SCHEMA_PATH)
    (section,) = [s for s in schema["sections"] if s["id"] == "mail"]
    assert section["setup"] == MAIL_SETUP.to_json()

    reply = await post(api, "connected", {"op": "poll"})
    assert reply.status == 200, reply.text
    expected = check_to_json(
        Check(
            "check_name.module",
            False,
            "disabled.no_section",
            {"section": "mail"},
            name_params={"id": "mail"},
        )
    )
    assert reply.json() == {"done": False, "line": expected}

    # `enable` writes the section as the panel drafts it with none in the files: `mail: {}`,
    # which is a module with no accounts.
    reply = await post(api, "enable", {"op": "save", "base": None})
    assert reply.status == 200, reply.text
    assert reply.json() == {"ok": True, "restart": "manual"}
    config = yaml.safe_load((config_dir / "config.yaml").read_text(encoding="utf-8"))
    assert config == {"version": 2, "mail": {}}


@pytest.mark.usefixtures("config_yaml")
async def test_the_running_module_waits_for_the_add_on(open_api: OpenApi) -> None:
    api = await open_api(mail=MailConfig())
    hub = api.daemon.extensions["thunderbird"]
    assert api.daemon.module("mail").setup_state is hub

    assert isinstance(hub, MailHub)
    reply = await post(api, "connected", {"op": "poll"})
    assert reply.json() == {"done": False, "line": check_to_json(disconnected(hub))}

    base = f"http://127.0.0.1:{api.daemon.server.bound_port}"
    async with aiohttp.ClientSession() as http:
        ws, _ = await connect_extension(http, base, "thunderbird", token=TOKEN)
        accounts = [tb_account("account1", WORK_EMAIL), tb_account("account2", GMAIL)]
        state = mail_state(accounts=accounts, unread_counts={"account1": 2, "account2": 0})
        await ws.send_json({"v": 1, "type": "mail_state", **state})
        await wait_until(lambda: isinstance(hub, MailHub) and hub.mail_state is not None)

        reply = await post(api, "connected", {"op": "poll"})
        connected = check_to_json(
            Check(
                "check_name.extension",
                True,
                "check.extension_connected",
                {"version": "0.1.0"},
                name_params={"name": "thunderbird"},
            )
        )
        assert reply.json() == {"done": True, "line": connected}

        reply = await post(api, "accounts", {"op": "options"})
        assert reply.json() == {
            "ok": True,
            "options": [
                {"label": WORK_EMAIL, "value": WORK_EMAIL, "selected": False},
                {"label": GMAIL, "value": GMAIL, "selected": False},
            ],
            "lines": [],
        }
        reply = await post(api, "accounts", {"op": "apply", "inputs": {"chosen": [GMAIL]}})
        assert reply.json() == {
            "ok": True,
            "lines": [],
            "draft": {"accounts": [account(GMAIL, GMAIL, "gmail")]},
            "values": [],
        }
        await ws.close()


async def test_an_empty_webmail_url_fails_the_save_at_details(
    open_api: OpenApi, config_dir: Path
) -> None:
    (config_dir / "config.yaml").write_text("version: 2\nmail: {}\n", encoding="utf-8")
    api = await open_api(mail=MailConfig())
    before = (config_dir / "config.yaml").read_bytes()
    draft = {"accounts": [account(WORK_EMAIL, WORK_EMAIL, {"url": ""})]}
    reply = await post(api, "save", {"op": "save", "base": {}, "draft": draft})
    assert reply.status == 400, reply.text
    # The union of `webmail` reports both of its arms. `tests/settings_ui/wizard_machine.test.js`
    # ("mail save errors point at details") feeds these paths to the panel's `stepForField`.
    assert [(error["path"], error["code"]) for error in reply.json()["errors"]] == [
        (["mail", "accounts", 0, "webmail", "literal['gmail']"], "literal_error"),
        (["mail", "accounts", 0, "webmail", "WebmailUrlConfig", "url"], "mail.error.webmail_url"),
    ]
    assert (config_dir / "config.yaml").read_bytes() == before


async def test_the_module_runs_with_no_accounts(private_bus: str, tmp_path: Path) -> None:
    """What the `enable` save starts: the hub and the topic, ok with nothing counted."""
    daemon = make_daemon(private_bus, tmp_path / "state.db", mail=MailConfig())
    await daemon.start()
    try:
        assert "mail.open" in daemon.registry.names()
        base = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession() as http:
            ws, _ = await connect_extension(http, base, "thunderbird", token=TOKEN)
            accounts = [tb_account("account1", WORK_EMAIL)]
            state = mail_state(accounts=accounts, unread_counts={"account1": 4})
            await ws.send_json({"v": 1, "type": "mail_state", **state})
            await wait_until(
                lambda: (s := daemon.store.get("mail")) is not None and s.status == TopicStatus.OK
            )
            topic = daemon.store.get("mail")
            assert topic is not None and topic.data is not None
            assert topic.data == {"unread_total": 0, "accounts": [], "messages": []}
            count = MODULE.topics[0].count
            assert count is not None and count(topic.data) == 0
            await ws.close()
    finally:
        await daemon.stop()
