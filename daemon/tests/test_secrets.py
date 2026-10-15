"""`secrets.yaml` (spec §4.3, §13): mode 0600, required sections, messages without secrets."""

import base64
import json
import logging
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
import structlog
from pydantic import SecretStr

from tests.helpers.config import make_config
from tests.test_app import TOKEN
from zerknij.app import Daemon
from zerknij.config import ApiConfig, BitbucketConfig, Config, JiraConfig
from zerknij.logging_setup import MASK, configure_logging, masker
from zerknij.secrets import AtlassianCredentials, Secrets, SecretsError, load_secrets

EMAIL = "ktos@example.invalid"
JIRA_TOKEN = "test-token-abcdef123"
BB_TOKEN = "test-token-bitbucket456"
SECRET = "test-token-SEKRET"
JIRA = JiraConfig(site="https://demo.atlassian.net", statuses=["Draft"])
BITBUCKET = BitbucketConfig(workspace="demo-ws", repos=["alpha"])
BOTH = make_config(jira=JIRA, bitbucket=BITBUCKET)
NONE = Config()
VALID = (
    f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n"
    f"bitbucket:\n  email: {EMAIL}\n  api_token: {BB_TOKEN}\n"
)


def write(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    path = tmp_path / "secrets.yaml"
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path


def secrets_error(path: Path, config: Config) -> str:
    with pytest.raises(SecretsError) as info:
        load_secrets(path, config)
    return str(info.value)


def credentials(token: str = JIRA_TOKEN) -> AtlassianCredentials:
    return AtlassianCredentials(email=EMAIL, api_token=SecretStr(token))


def test_valid_file_with_both_sections(tmp_path: Path) -> None:
    secrets = load_secrets(write(tmp_path, VALID), BOTH)
    assert secrets.jira is not None and secrets.bitbucket is not None
    assert secrets.jira.email == EMAIL
    assert secrets.jira.api_token.get_secret_value() == JIRA_TOKEN
    assert secrets.bitbucket.api_token.get_secret_value() == BB_TOKEN


def test_read_only_owner_mode_is_accepted(tmp_path: Path) -> None:
    assert load_secrets(write(tmp_path, VALID, mode=0o400), BOTH).jira is not None


@pytest.mark.parametrize("config", [BOTH, NONE], ids=["z-sekcjami", "bez-sekcji"])
def test_group_readable_file_is_rejected(tmp_path: Path, config: Config) -> None:
    path = write(tmp_path, VALID, mode=0o644)
    assert secrets_error(path, config) == (
        f"{path} ma uprawnienia 644; wymagane 600 (chmod 600 {path})"
    )


def test_mode_is_checked_before_content(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira: [{SECRET}\n", mode=0o640)
    assert "ma uprawnienia 640" in secrets_error(path, NONE)


@pytest.mark.parametrize(
    ("config", "name"),
    [
        (make_config(jira=JIRA), "jira"),
        (make_config(bitbucket=BITBUCKET), "bitbucket"),
        (BOTH, "jira i bitbucket"),
    ],
)
def test_missing_file_with_required_section(tmp_path: Path, config: Config, name: str) -> None:
    path = tmp_path / "secrets.yaml"
    assert secrets_error(path, config) == (
        f"Brak pliku {path} z tokenami Atlassian (wymaga go sekcja {name} w config.yaml; "
        "instrukcja w docs/setup.md)"
    )


def test_missing_file_without_sections_is_fine(tmp_path: Path) -> None:
    assert load_secrets(tmp_path / "secrets.yaml", NONE) == Secrets()


def test_missing_bitbucket_section(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n")
    config = make_config(bitbucket=BITBUCKET)
    assert secrets_error(path, config) == (
        f"{path}: brak sekcji bitbucket (wymaga jej config.yaml)"
    )


def test_empty_file_with_jira_section(tmp_path: Path) -> None:
    path = write(tmp_path, "")
    assert secrets_error(path, make_config(jira=JIRA)) == (
        f"{path}: brak sekcji jira (wymaga jej config.yaml)"
    )


def test_extra_section_without_config_is_loaded(tmp_path: Path) -> None:
    secrets = load_secrets(write(tmp_path, VALID), NONE)
    assert secrets.jira is not None


def test_top_level_must_be_mapping(tmp_path: Path) -> None:
    path = write(tmp_path, f"- {SECRET}\n")
    message = secrets_error(path, NONE)
    assert message == f"{path}: oczekiwano mapy na najwyższym poziomie"


def test_unreadable_file(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.mkdir(mode=0o700)
    assert secrets_error(path, NONE) == f"{path}: nie można odczytać pliku (Is a directory)"


def test_non_utf8_file(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.write_bytes(b"jira:\n  api_token: \xff" + SECRET.encode())
    path.chmod(0o600)
    message = secrets_error(path, NONE)
    assert message.startswith(f"{path}: nie można odczytać pliku (")
    assert SECRET not in message


# Review Focus 1: PyYAML pastes the file line into str(exc), pydantic appends input_value.


def test_yaml_error_has_line_number_and_no_secret(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: {SECRET}: [\n")
    message = secrets_error(path, make_config(jira=JIRA))
    assert message == f"{path}: niepoprawny YAML (linia 3)"
    assert SECRET not in message


@pytest.mark.parametrize("value", ["2026-13-45", "2026-02-30 25:61:00"])
def test_invalid_date_value_is_yaml_error_without_value(tmp_path: Path, value: str) -> None:
    """PyYAML raises a plain ValueError for a value that looks like a bad date."""
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: {value}\n")
    with pytest.raises(SecretsError) as info:
        load_secrets(path, make_config(jira=JIRA))
    message = str(info.value)
    assert message == f"{path}: niepoprawny YAML"
    for fragment in ("2026", "13", "45", "month", "day"):
        assert fragment not in message.removeprefix(str(path))
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_yaml_error_does_not_chain_original(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  api_token: {SECRET}: [\n")
    with pytest.raises(SecretsError) as info:
        load_secrets(path, NONE)
    assert info.value.__cause__ is None
    assert info.value.__suppress_context__


def test_validation_error_has_location_and_no_secret(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: [{SECRET}]\n")
    with pytest.raises(SecretsError) as info:
        load_secrets(path, make_config(jira=JIRA))
    message = str(info.value)
    assert message.startswith(f"{path}: błędy w pliku sekretów:\n  - jira.api_token: ")
    assert SECRET not in message
    assert "input" not in message
    assert info.value.__cause__ is None


@pytest.mark.parametrize(
    "text",
    [
        f"jira: {{api_token:{SECRET}}}\n",  # no space after the colon: token in the key name
        f"{SECRET}: x\n",
        f"jira: {SECRET}\n",
        f"jira:\n  email: {EMAIL}\n  api_token: {SECRET} z_spacją\n",
        f"jira:\n  email: {SECRET} {EMAIL}\n  api_token: {JIRA_TOKEN}\n",
    ],
)
def test_validation_errors_never_contain_file_content(tmp_path: Path, text: str) -> None:
    message = secrets_error(write(tmp_path, text), NONE)
    assert message.startswith(f"{tmp_path / 'secrets.yaml'}: błędy w pliku sekretów:")
    assert SECRET not in message


def test_unknown_key_is_error_without_its_name(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n  tokn: x\n")
    message = secrets_error(path, NONE)
    assert "  - jira.(nieznany klucz): " in message
    assert "tokn" not in message


@pytest.mark.parametrize(
    "fields",
    [
        f"email: ''\n  api_token: {JIRA_TOKEN}",
        f"email: 'ktos @example.invalid'\n  api_token: {JIRA_TOKEN}",
        f"email: {EMAIL}\n  api_token: ''",
        f"email: {EMAIL}\n  api_token: 'test-token- x'",
        f"email: {EMAIL}",
    ],
)
def test_email_and_token_must_be_nonempty_without_whitespace(tmp_path: Path, fields: str) -> None:
    message = secrets_error(write(tmp_path, f"jira:\n  {fields}\n"), NONE)
    assert "błędy w pliku sekretów" in message


def test_credentials_are_frozen_and_strict() -> None:
    with pytest.raises(ValueError, match="extra"):
        AtlassianCredentials.model_validate({"email": EMAIL, "api_token": "x", "inne": 1})
    with pytest.raises(ValueError, match="frozen"):
        credentials().email = "inny@example.invalid"  # type: ignore[misc]


def test_repr_and_str_do_not_contain_token() -> None:
    secrets = Secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN))
    for text in (repr(secrets), str(secrets), repr(secrets.jira), str(secrets.jira)):
        assert JIRA_TOKEN not in text
        assert BB_TOKEN not in text


def test_basic_auth_matches_mask_values() -> None:
    creds = credentials()
    request = next(creds.basic_auth().auth_flow(httpx.Request("GET", "https://demo.atlassian.net")))
    expected = base64.b64encode(f"{EMAIL}:{JIRA_TOKEN}".encode()).decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    values = Secrets(jira=creds).mask_values()
    assert set(values) == {EMAIL, JIRA_TOKEN, expected}


def test_mask_values_covers_both_sections() -> None:
    secrets = Secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN))
    values = secrets.mask_values()
    assert {JIRA_TOKEN, BB_TOKEN} <= set(values)
    assert base64.b64encode(f"{EMAIL}:{BB_TOKEN}".encode()).decode() in values
    assert Secrets().mask_values() == []


@pytest.fixture
def logging_to_stdout() -> Iterator[None]:
    root = logging.getLogger()
    level, before = root.level, list(root.handlers)
    yield
    structlog.reset_defaults()
    for handler in [h for h in root.handlers if h not in before]:
        root.removeHandler(handler)
    root.setLevel(level)
    masker.clear()


@pytest.mark.usefixtures("logging_to_stdout")
def test_logs_mask_tokens_url_encoded_and_basic_header(capsys: pytest.CaptureFixture[str]) -> None:
    secrets = Secrets(jira=credentials())
    configure_logging("INFO")
    masker.add(*secrets.mask_values())
    basic = base64.b64encode(f"{EMAIL}:{JIRA_TOKEN}".encode()).decode()
    log = structlog.get_logger("test")
    log.info(f"token {JIRA_TOKEN}")
    log.info("url", url=f"https://x.invalid/?t={quote(JIRA_TOKEN, safe='')}")
    log.info("nagłówek", header=f"Authorization: Basic {basic}")
    out = capsys.readouterr().out
    lines = [json.loads(line) for line in out.splitlines()]
    assert [line["event"] for line in lines] == [f"token {MASK}", "url", "nagłówek"]
    assert lines[1]["url"] == f"https://x.invalid/?t={MASK}"
    assert lines[2]["header"] == f"Authorization: Basic {MASK}"
    assert JIRA_TOKEN not in out
    assert basic not in out


def test_daemon_keeps_secrets(tmp_path: Path) -> None:
    config = Config(api=ApiConfig(listen="127.0.0.1:0"))
    secrets = Secrets(jira=credentials())
    daemon = Daemon(config, token=TOKEN, db_path=tmp_path / "state.db", secrets=secrets)
    try:
        assert daemon.secrets.jira is not None
        assert daemon.secrets.jira.email == EMAIL
    finally:
        daemon.db.close()


def test_daemon_defaults_to_empty_secrets(tmp_path: Path) -> None:
    daemon = Daemon(Config(api=ApiConfig(listen="127.0.0.1:0")), token=TOKEN, db_path=None)
    try:
        assert daemon.secrets == Secrets()
    finally:
        daemon.db.close()
