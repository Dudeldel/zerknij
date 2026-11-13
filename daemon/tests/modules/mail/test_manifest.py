"""Manifest of the mail module, asserted field by field."""

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import DefaultPlacement, TopicSpec
from zerknij.modules import BUILTIN_MODULES
from zerknij.modules.mail import MODULE
from zerknij.modules.mail.config import MAIL_SECTION, MailConfig
from zerknij.modules.mail.setup import MAIL_SETUP
from zerknij.modules.mail.source import MailData, _mail_count


def test_manifest() -> None:
    assert MODULE.id == "mail"
    assert MODULE.name == "Poczta"
    assert MODULE.section is MAIL_SECTION
    assert MAIL_SECTION.id == "mail"
    assert MAIL_SECTION.model is MailConfig
    assert MAIL_SECTION.default_enabled is False
    assert MAIL_SECTION.secrets_model is None
    assert MODULE.topics == (TopicSpec("mail", MailData, lock="counter", count=_mail_count),)
    assert MODULE.events == ()
    assert MODULE.requires_platform == frozenset()
    assert MODULE.optional_platform == frozenset()
    assert MODULE.provides == ()
    assert MODULE.requires == (URL_OPENER,)
    assert MODULE.optional_requires == ()
    assert MODULE.commands == ()
    assert MODULE.setup is MAIL_SETUP


def test_counter() -> None:
    assert _mail_count({"unread_total": 7, "accounts": [], "messages": []}) == 7


def test_registered() -> None:
    # The registry order is pinned once, in `tests/test_module_contract.py` (`FINAL_ORDER`).
    assert MODULE in BUILTIN_MODULES


def test_manifest_widgets() -> None:
    assert [
        (w.type, w.topics({}), w.min_size, w.max_size, w.options, w.defaults)
        for w in MODULE.widgets
    ] == [
        ("mail", ("mail",), (3, 2), (6, 4), None, (DefaultPlacement("comm", 0),)),
    ]
