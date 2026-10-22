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

from tests.helpers.config import make_config, make_secrets
from zerknij.app import Daemon
from zerknij.config import ApiConfig, Config, DisplayUsbConfig
from zerknij.logging_setup import MASK, configure_logging, masker
from zerknij.modules.atlassian import ATLASSIAN_SECTION
from zerknij.modules.atlassian.config import BitbucketConfig, JiraConfig
from zerknij.modules.atlassian.secrets import AtlassianCredentials, AtlassianSecrets
from zerknij.platform import private_files
from zerknij.secrets import Secrets, SecretsError, load_secrets

TOKEN = "d" * 40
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
VALID_V2 = (
    "version: 2\n"
    "atlassian:\n"
    f"  jira:\n    email: {EMAIL}\n    api_token: {JIRA_TOKEN}\n"
    f"  bitbucket:\n    email: {EMAIL}\n    api_token: {BB_TOKEN}\n"
)


def write(tmp_path: Path, text: str, mode: int = 0o600) -> Path:
    path = tmp_path / "secrets.yaml"
    path.write_text(text, encoding="utf-8")
    private_files.apply_mode(path, mode)
    return path


def secrets_error(path: Path, config: Config) -> str:
    with pytest.raises(SecretsError) as info:
        load_secrets(path, config)
    return str(info.value)


def credentials(token: str = JIRA_TOKEN) -> AtlassianCredentials:
    return AtlassianCredentials(email=EMAIL, api_token=SecretStr(token))


def atlassian(secrets: Secrets) -> AtlassianSecrets:
    section = secrets.section(ATLASSIAN_SECTION)
    assert section is not None
    return section


@pytest.mark.parametrize("text", [VALID, VALID_V2], ids=["v1", "v2"])
def test_valid_file_with_both_sections(tmp_path: Path, text: str) -> None:
    section = atlassian(load_secrets(write(tmp_path, text), BOTH))
    assert section.jira is not None and section.bitbucket is not None
    assert section.jira.email == EMAIL
    assert section.jira.api_token.get_secret_value() == JIRA_TOKEN
    assert section.bitbucket.api_token.get_secret_value() == BB_TOKEN


def test_v1_and_v2_files_give_equal_secrets(tmp_path: Path) -> None:
    v1 = load_secrets(write(tmp_path, VALID), BOTH)
    v2 = load_secrets(write(tmp_path, VALID_V2), BOTH)
    assert v1 == v2
    assert v1.version == 2
    assert v1 == make_secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN))


def test_loading_v1_file_does_not_rewrite_it(tmp_path: Path) -> None:
    directory = tmp_path / "config"
    directory.mkdir()
    path = write(directory, VALID)
    load_secrets(path, BOTH)
    assert path.read_text(encoding="utf-8") == VALID
    assert [p.name for p in directory.iterdir()] == ["secrets.yaml"]


def test_null_v1_entries_are_absent(tmp_path: Path) -> None:
    secrets = load_secrets(write(tmp_path, "jira:\nbitbucket:\n"), NONE)
    assert secrets == Secrets()


def test_null_v2_section_is_absent(tmp_path: Path) -> None:
    assert load_secrets(write(tmp_path, "version: 2\natlassian:\n"), NONE) == Secrets()


@pytest.mark.parametrize("version", ["3", "0", "true", "'2'", "2.0", "1.0", SECRET])
def test_unsupported_version(tmp_path: Path, version: str) -> None:
    path = write(tmp_path, f"version: {version}\n")
    message = secrets_error(path, NONE)
    assert message.startswith(f"{path}: nieobsługiwana wersja")
    assert SECRET not in message


def test_section_without_secrets_model_is_none() -> None:
    from zerknij.modules.weather.config import WEATHER_SECTION

    secrets = make_secrets(jira=credentials())
    assert secrets.section(WEATHER_SECTION) is None
    assert Secrets().section(ATLASSIAN_SECTION) is None


def test_read_only_owner_mode_is_accepted(tmp_path: Path) -> None:
    assert atlassian(load_secrets(write(tmp_path, VALID, mode=0o400), BOTH)).jira is not None


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_private_files_windows.py
@pytest.mark.parametrize("config", [BOTH, NONE], ids=["z-sekcjami", "bez-sekcji"])
def test_group_readable_file_is_rejected(tmp_path: Path, config: Config) -> None:
    path = write(tmp_path, VALID, mode=0o644)
    assert secrets_error(path, config) == (
        f"{path} ma uprawnienia 644; wymagane 600 (chmod 600 {path})"
    )


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_private_files_windows.py
def test_mode_is_checked_before_content(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira: [{SECRET}\n", mode=0o640)
    assert "ma uprawnienia 640" in secrets_error(path, NONE)


@pytest.mark.parametrize(
    ("config", "name"),
    [
        (make_config(jira=JIRA), "atlassian.jira"),
        (make_config(bitbucket=BITBUCKET), "atlassian.bitbucket"),
        (BOTH, "atlassian.jira i atlassian.bitbucket"),
    ],
)
def test_missing_file_with_required_section(tmp_path: Path, config: Config, name: str) -> None:
    path = tmp_path / "secrets.yaml"
    assert secrets_error(path, config) == (
        f"Brak pliku {path} z tokenami (wymaga go sekcja {name} w config.yaml; "
        "instrukcja w docs/setup.md)"
    )


def test_missing_file_without_sections_is_fine(tmp_path: Path) -> None:
    assert load_secrets(tmp_path / "secrets.yaml", NONE) == Secrets()


def test_missing_bitbucket_section(tmp_path: Path) -> None:
    path = write(tmp_path, f"jira:\n  email: {EMAIL}\n  api_token: {JIRA_TOKEN}\n")
    config = make_config(bitbucket=BITBUCKET)
    assert secrets_error(path, config) == (
        f"{path}: brak sekcji atlassian.bitbucket (wymaga jej config.yaml)"
    )


def test_empty_file_with_jira_section(tmp_path: Path) -> None:
    path = write(tmp_path, "")
    assert secrets_error(path, make_config(jira=JIRA)) == (
        f"{path}: brak sekcji atlassian.jira (wymaga jej config.yaml)"
    )


def test_v2_file_missing_required_section(tmp_path: Path) -> None:
    path = write(
        tmp_path,
        f"version: 2\natlassian:\n  jira:\n    email: {EMAIL}\n    api_token: {JIRA_TOKEN}\n",
    )
    assert secrets_error(path, BOTH) == (
        f"{path}: brak sekcji atlassian.bitbucket (wymaga jej config.yaml)"
    )


def test_extra_section_without_config_is_loaded(tmp_path: Path) -> None:
    assert atlassian(load_secrets(write(tmp_path, VALID), NONE)).jira is not None


def test_top_level_must_be_mapping(tmp_path: Path) -> None:
    path = write(tmp_path, f"- {SECRET}\n")
    message = secrets_error(path, NONE)
    assert message == f"{path}: oczekiwano mapy na najwyższym poziomie"


@pytest.mark.linux_only  # a 0700 directory and the Linux strerror
def test_unreadable_file(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.mkdir(mode=0o700)
    assert secrets_error(path, NONE) == f"{path}: nie można odczytać pliku (Is a directory)"


def test_non_utf8_file(tmp_path: Path) -> None:
    path = tmp_path / "secrets.yaml"
    path.write_bytes(b"jira:\n  api_token: \xff" + SECRET.encode())
    private_files.restrict(path)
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
    assert message.startswith(f"{path}: błędy w pliku sekretów:\n  - atlassian.jira.api_token: ")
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
    assert "  - atlassian.jira.(nieznany klucz): " in message
    assert "tokn" not in message


@pytest.mark.parametrize(
    "text",
    [
        f"version: 2\n{SECRET}: x\n",
        f"version: 2\natlassian:\n  {SECRET}: x\n",
        f"version: 2\natlassian: {{jira: {{api_token:{SECRET}}}}}\n",
        f"version: 2\natlassian: {SECRET}\n",
    ],
)
def test_v2_validation_errors_never_contain_file_content(tmp_path: Path, text: str) -> None:
    message = secrets_error(write(tmp_path, text), NONE)
    assert message.startswith(f"{tmp_path / 'secrets.yaml'}: błędy w pliku sekretów:")
    assert SECRET not in message


def test_v2_unknown_top_level_key_is_error_without_its_name(tmp_path: Path) -> None:
    message = secrets_error(write(tmp_path, "version: 2\ntokn: x\n"), NONE)
    assert "  - (nieznany klucz): " in message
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
    secrets = make_secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN))
    section = atlassian(secrets)
    for text in (repr(secrets), str(secrets), repr(section), str(section.jira)):
        assert JIRA_TOKEN not in text
        assert BB_TOKEN not in text


def test_basic_auth_matches_mask_values() -> None:
    creds = credentials()
    request = next(creds.basic_auth().auth_flow(httpx.Request("GET", "https://demo.atlassian.net")))
    expected = base64.b64encode(f"{EMAIL}:{JIRA_TOKEN}".encode()).decode()
    assert request.headers["Authorization"] == f"Basic {expected}"
    values = make_secrets(jira=creds).mask_values()
    assert set(values) == {EMAIL, JIRA_TOKEN, expected}


def test_mask_values_covers_both_sections() -> None:
    secrets = make_secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN))
    values = secrets.mask_values()
    assert {JIRA_TOKEN, BB_TOKEN} <= set(values)
    assert base64.b64encode(f"{EMAIL}:{BB_TOKEN}".encode()).decode() in values
    assert Secrets().mask_values() == []


def test_mask_values_are_the_same_as_before(tmp_path: Path) -> None:
    """E-mail, token and Basic form of each credential, jira first (as before v2)."""
    expected = [
        "ktos@example.invalid",
        "test-token-abcdef123",
        "a3Rvc0BleGFtcGxlLmludmFsaWQ6dGVzdC10b2tlbi1hYmNkZWYxMjM=",
        "ktos@example.invalid",
        "test-token-bitbucket456",
        "a3Rvc0BleGFtcGxlLmludmFsaWQ6dGVzdC10b2tlbi1iaXRidWNrZXQ0NTY=",
    ]
    for text in (VALID, VALID_V2):
        assert load_secrets(write(tmp_path, text), BOTH).mask_values() == expected
    assert make_secrets(jira=credentials(), bitbucket=credentials(BB_TOKEN)).mask_values() == (
        expected
    )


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
    secrets = make_secrets(jira=credentials())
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


# The USB link is not under test here (and Windows gets `SerialPorts` only in W8).
NO_USB = DisplayUsbConfig(enabled=False)


def test_daemon_keeps_secrets(tmp_path: Path) -> None:
    config = Config(api=ApiConfig(listen="127.0.0.1:0"), display_usb=NO_USB)
    secrets = make_secrets(jira=credentials())
    daemon = Daemon(config, token=TOKEN, db_path=tmp_path / "state.db", secrets=secrets)
    try:
        jira = atlassian(daemon.secrets).jira
        assert jira is not None
        assert jira.email == EMAIL
    finally:
        daemon.db.close()


def test_daemon_defaults_to_empty_secrets(tmp_path: Path) -> None:
    config = Config(api=ApiConfig(listen="127.0.0.1:0"), display_usb=NO_USB)
    daemon = Daemon(config, token=TOKEN, db_path=None)
    try:
        assert daemon.secrets == Secrets()
    finally:
        daemon.db.close()
