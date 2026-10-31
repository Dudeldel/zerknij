"""The `claude` section through the config loader."""

import os
import sys
from pathlib import Path

import pytest

from tests.test_config import REPO, write
from zerknij.config import ConfigError, load_config
from zerknij.modules.claude.config import CLAUDE_SECTION

EXAMPLE_CCUSAGE = [
    "/home/user/.nvm/versions/node/v20.20.2/bin/node",
    "/home/user/.nvm/versions/node/v20.20.2/bin/ccusage",
]


def test_claude_defaults(tmp_path: Path) -> None:
    claude = load_config(write(tmp_path, "")).section(CLAUDE_SECTION)
    # `CLAUDE_CONFIG_DIR` is set by the autouse `isolated_home` in conftest.py.
    assert claude.credentials_file == tmp_path / "claude" / ".credentials.json"
    assert claude.usage_interval_s == 120
    if sys.platform == "win32":  # npm's global packages under `%APPDATA%` (W14, LC3)
        cli = Path(os.environ["APPDATA"]) / "npm" / "node_modules" / "ccusage" / "src" / "cli.js"
        assert claude.ccusage_command == ["node", str(cli)]
    else:
        nvm_bin = Path.home() / ".nvm" / "versions" / "node" / "v20.20.2" / "bin"
        assert claude.ccusage_command == [str(nvm_bin / "node"), str(nvm_bin / "ccusage")]
    assert claude.stats_interval_s == 600


def test_claude_section(tmp_path: Path) -> None:
    text = (
        "claude:\n"
        "  credentials_file: /srv/c.json\n"
        "  usage_interval_s: 60\n"
        "  ccusage_command: [/usr/bin/node, /usr/bin/ccusage]\n"
        "  stats_interval_s: 900\n"
    )
    claude = load_config(write(tmp_path, text)).section(CLAUDE_SECTION)
    assert claude.credentials_file == Path("/srv/c.json")
    assert claude.usage_interval_s == 60
    assert claude.ccusage_command == ["/usr/bin/node", "/usr/bin/ccusage"]
    assert claude.stats_interval_s == 900


def test_claude_credentials_file_expands_home(tmp_path: Path) -> None:
    claude = load_config(write(tmp_path, "claude:\n  credentials_file: ~/x\n")).section(
        CLAUDE_SECTION
    )
    assert claude.credentials_file == tmp_path / "home" / "x"


@pytest.mark.parametrize(
    ("text", "field"),
    [
        ("  usage_interval_s: 30\n", r"claude\.usage_interval_s"),
        ("  stats_interval_s: 30\n", r"claude\.stats_interval_s"),
        ("  ccusage_command: []\n", r"claude\.ccusage_command"),
        ("  ccusage_command: ['']\n", r"claude\.ccusage_command"),
        ("  ccusage_command: [node, '']\n", r"claude\.ccusage_command"),
        ("  ccusage_command: null\n", r"claude\.ccusage_command"),
        ("  foo: 1\n", r"claude\.foo"),
    ],
)
def test_invalid_claude_section_is_rejected(tmp_path: Path, text: str, field: str) -> None:
    with pytest.raises(ConfigError, match=field):
        load_config(write(tmp_path, "claude:\n" + text))


def test_empty_ccusage_command_message_is_readable(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="niepustą listą niepustych napisów") as excinfo:
        load_config(write(tmp_path, "claude:\n  ccusage_command: []\n"))
    assert "Value error" not in str(excinfo.value)


@pytest.mark.linux_only  # config.example.yaml has POSIX paths; its Windows examples come in W16
def test_example_config_has_claude_section() -> None:
    claude = load_config(REPO / "config.example.yaml").section(CLAUDE_SECTION)
    assert claude.credentials_file == Path.home() / ".claude" / ".credentials.json"
    assert claude.usage_interval_s == 120
    assert claude.ccusage_command == EXAMPLE_CCUSAGE
    assert claude.stats_interval_s == 600
