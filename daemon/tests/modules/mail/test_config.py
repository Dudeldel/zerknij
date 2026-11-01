"""The `mail` section in the config (spec §13, M5)."""

from pathlib import Path

import pytest

from zerknij.config import ConfigError, load_config
from zerknij.modules.mail.config import MAIL_SECTION, WebmailUrlConfig

REPO = Path(__file__).parents[3]

VALID = (
    "mail:\n"
    "  accounts:\n"
    "    - {email: praca@example.invalid, label: Firma, webmail: gmail}\n"
    '    - {email: poczta@example.invalid, label: Poczta, webmail: {url: "https://poczta.example.org/"}}\n'
)


def write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def config_error(tmp_path: Path, text: str) -> str:
    with pytest.raises(ConfigError) as info:
        load_config(write(tmp_path, text))
    return str(info.value)


def test_valid_mail_section(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID))
    mail = config.section(MAIL_SECTION)
    assert mail is not None
    first, second = mail.accounts
    assert first.email == "praca@example.invalid"
    assert first.label == "Firma"
    assert first.webmail == "gmail"
    assert second.webmail == WebmailUrlConfig(url="https://poczta.example.org/")
    assert isinstance(second.webmail, WebmailUrlConfig)
    assert second.webmail.url == "https://poczta.example.org/"  # trailing / stays


def test_no_mail_section(tmp_path: Path) -> None:
    assert load_config(write(tmp_path, "")).section(MAIL_SECTION) is None


@pytest.mark.parametrize("text", ["mail:\n  accounts: []\n", "mail: {}\n"])
def test_no_accounts(tmp_path: Path, text: str) -> None:
    """The module may run before its accounts are chosen (plan note 10, Q1): the mail wizard
    saves the section to start it, then waits for the add-on."""
    mail = load_config(write(tmp_path, text)).section(MAIL_SECTION)
    assert mail is not None
    assert mail.accounts == []


def test_bad_email(tmp_path: Path) -> None:
    text = "mail:\n  accounts:\n    - {email: bez-malpy, label: X, webmail: gmail}\n"
    message = config_error(tmp_path, text)
    assert "mail.accounts.0.email" in message
    assert "niepoprawny adres e-mail" in message


def test_blank_label(tmp_path: Path) -> None:
    text = 'mail:\n  accounts:\n    - {email: a@example.invalid, label: "  ", webmail: gmail}\n'
    assert "label nie może być pusty" in config_error(tmp_path, text)


def test_unknown_webmail(tmp_path: Path) -> None:
    text = "mail:\n  accounts:\n    - {email: a@example.invalid, label: X, webmail: outlook}\n"
    assert "mail.accounts.0.webmail" in config_error(tmp_path, text)


@pytest.mark.parametrize("url", ["http://x/", "https://", "https://a b/"])
def test_bad_webmail_url(tmp_path: Path, url: str) -> None:
    text = (
        "mail:\n  accounts:\n"
        f'    - {{email: a@example.invalid, label: X, webmail: {{url: "{url}"}}}}\n'
    )
    assert "adres webmaila musi zaczynać się od https://" in config_error(tmp_path, text)


def test_duplicate_email_casefold(tmp_path: Path) -> None:
    text = (
        "mail:\n  accounts:\n"
        "    - {email: A@example.invalid, label: Jeden, webmail: gmail}\n"
        "    - {email: a@EXAMPLE.invalid, label: Dwa, webmail: gmail}\n"
    )
    assert "adres e-mail powtarza się na liście: 'a@EXAMPLE.invalid'" in config_error(
        tmp_path, text
    )


def test_unknown_key_in_account(tmp_path: Path) -> None:
    text = (
        "mail:\n  accounts:\n    - {email: a@example.invalid, label: X, webmail: gmail, inne: 1}\n"
    )
    assert config_error(tmp_path, text)  # an unknown key is an error


def test_account_for(tmp_path: Path) -> None:
    config = load_config(write(tmp_path, VALID))
    mail = config.section(MAIL_SECTION)
    assert mail is not None
    account = mail.account_for("PRACA@example.invalid")
    assert account is not None and account.email == "praca@example.invalid"
    assert mail.account_for("nieznany@example.invalid") is None


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_mail() -> None:
    config = load_config(REPO / "config.example.yaml")
    mail = config.section(MAIL_SECTION)
    assert mail is not None
    assert [account.label for account in mail.accounts] == [
        "Firma",
        "Prywatny",
        "Poczta",
        "Outlook",
    ]
