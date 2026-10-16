"""Manifest of the mail module, asserted field by field."""

from zerknij.contracts.browser import URL_OPENER
from zerknij.core.modules import TopicSpec
from zerknij.modules import BUILTIN_MODULES, atlassian, browser, claude, google, weather
from zerknij.modules.mail import MODULE
from zerknij.modules.mail.config import MAIL_SECTION, MailConfig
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


def test_counter() -> None:
    assert _mail_count({"unread_total": 7, "accounts": [], "messages": []}) == 7


def test_registered_after_browser() -> None:
    assert BUILTIN_MODULES[:6] == (
        weather.MODULE,
        atlassian.MODULE,
        google.MODULE,
        claude.MODULE,
        browser.MODULE,
        MODULE,
    )
