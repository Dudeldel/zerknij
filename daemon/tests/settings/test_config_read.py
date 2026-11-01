"""`GET /api/v1/settings/config`: the files as they are, secrets only as set/unset (plan S10)."""

from pathlib import Path

import pytest
import yaml

from tests.settings.conftest import OpenApi
from zerknij.settings.api import CONFIG_PATH, SCHEMA_PATH, VALIDATE_PATH
from zerknij.settings.files import read_raw_files, revision

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


CONFIG = """\
version: 2
# a comment the panel never sees
api:
  max_items: 30
weather:
  latitude: 52.23
  longitude: 21.01
discord:
  enabled: false
  command: [discord, --start-minimized]
bogus_key: [1, 2]
"""

SECRETS = """\
version: 2
atlassian:
  jira:
    email: jira@example.com
    api_token: SEKRET-jira
    api_tokne: SEKRET-typo
  bitbucket:
    api_token: SEKRET-bitbucket
  stray: SEKRET-stray
other_section:
  token: SEKRET-other
"""


async def test_raw_values_as_in_the_file(open_api: OpenApi, config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    api = await open_api()
    body = await api.json(CONFIG_PATH)
    assert body["config"] == yaml.safe_load(CONFIG)
    assert list(body["config"]) == ["version", "api", "weather", "discord", "bogus_key"]
    assert body["secrets"] == {
        "atlassian": {
            "values": {},
            "secret_fields": {"jira.api_token": "unset", "bitbucket.api_token": "unset"},
        }
    }
    assert body["revision"] == revision(CONFIG.encode(), None)


async def test_secret_values_never_returned(open_api: OpenApi, config_dir: Path) -> None:
    (config_dir / "config.yaml").write_text(CONFIG, encoding="utf-8")
    (config_dir / "secrets.yaml").write_text(SECRETS, encoding="utf-8")
    (config_dir / "secrets.yaml").chmod(0o600)
    api = await open_api()
    replies = [
        await api.get(CONFIG_PATH),
        await api.get(SCHEMA_PATH),
        await api.post(VALIDATE_PATH, {"config": yaml.safe_load(CONFIG), "secret_changes": []}),
    ]
    for reply in replies:
        assert reply.status == 200, reply.text
        assert "SEKRET" not in reply.text
        assert all("SEKRET" not in value for _, value in reply.raw_headers)
    assert "SEKRET" not in repr(api.logs)
    assert "SEKRET" not in repr(
        read_raw_files(config_dir / "config.yaml", config_dir / "secrets.yaml")
    )


async def test_non_secret_secrets_fields_returned(open_api: OpenApi, config_dir: Path) -> None:
    (config_dir / "secrets.yaml").write_text(SECRETS, encoding="utf-8")
    body = await (await open_api()).json(CONFIG_PATH)
    assert body["secrets"]["atlassian"] == {
        "values": {"jira": {"email": "jira@example.com"}, "bitbucket": {}},
        "secret_fields": {"jira.api_token": "set", "bitbucket.api_token": "set"},
    }
    # A v1 file (no `version`) is read in the v2 layout, as the daemon reads it.
    (config_dir / "secrets.yaml").write_text(
        "jira:\n  email: old@example.com\n  api_token: SEKRET\n", encoding="utf-8"
    )
    body = await (await open_api()).json(CONFIG_PATH)
    assert body["secrets"]["atlassian"] == {
        "values": {"jira": {"email": "old@example.com"}},
        "secret_fields": {"jira.api_token": "set", "bitbucket.api_token": "unset"},
    }


async def test_revision_changes_with_either_file(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    seen = [(await api.json(CONFIG_PATH))["revision"]]

    async def changed() -> None:
        current = (await api.json(CONFIG_PATH))["revision"]
        assert current not in seen
        assert (await api.json(CONFIG_PATH))["revision"] == current  # stable while unchanged
        seen.append(current)

    config, secrets = config_dir / "config.yaml", config_dir / "secrets.yaml"
    config.write_text(CONFIG, encoding="utf-8")
    await changed()
    secrets.write_text("", encoding="utf-8")  # an empty file is not a missing one
    await changed()
    secrets.write_text(SECRETS, encoding="utf-8")
    await changed()
    config.write_text(CONFIG + "\n", encoding="utf-8")  # a byte the YAML does not see
    await changed()
    secrets.unlink()
    await changed()
    # Length-prefixed: moving bytes from one file to the other changes the revision.
    assert revision(b"ab", b"c") != revision(b"a", b"bc")
    assert revision(b"", None) != revision(None, b"") != revision(None, None)


async def test_broken_yaml_reported_with_code(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    config, secrets = config_dir / "config.yaml", config_dir / "secrets.yaml"
    config.write_text("weather: [\n", encoding="utf-8")
    reply = await api.get(CONFIG_PATH)
    assert reply.status == 409
    assert reply.json() == {
        "error": {"code": "core.error.config_unreadable", "params": {"path": str(config)}}
    }
    config.write_text("- a list\n", encoding="utf-8")
    assert (await api.get(CONFIG_PATH)).json()["error"]["code"] == "core.error.config_unreadable"
    config.write_text(CONFIG, encoding="utf-8")
    for broken in ("jira: {api_token: SEKRET-1\n", "token: SEKRET-2 : x: y\n", "SEKRET-3\n"):
        secrets.write_text(broken, encoding="utf-8")
        for reply in (
            await api.get(CONFIG_PATH),
            await api.post(VALIDATE_PATH, {"config": {}, "secret_changes": []}),
        ):
            assert reply.status == 409, broken
            assert reply.json() == {
                "error": {"code": "core.error.secrets_unreadable", "params": {"path": str(secrets)}}
            }
            assert "SEKRET" not in reply.text
    secrets.write_bytes(b"\xff\xfe")
    assert (await api.get(CONFIG_PATH)).json()["error"]["code"] == "core.error.secrets_unreadable"
