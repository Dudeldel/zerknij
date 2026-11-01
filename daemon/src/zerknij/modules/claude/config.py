"""The `claude` config section (spec §13): plan limits, ccusage statistics (enabled by default)."""

from pathlib import Path

from pydantic import Field, field_validator

from zerknij import paths
from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.platform import paths as platform_paths


def _default_ccusage_command() -> list[str]:
    """Default `claude.ccusage_command`: node and ccusage where this system's setup puts them
    (§13; on Linux nvm in the home directory, on Windows npm's global packages).

    Another installation sets its own paths in the `claude` section.
    """
    return platform_paths.ccusage_command()


def _default_credentials_file() -> Path:
    """Default Claude Code file; `CLAUDE_CONFIG_DIR` is read when the config is created."""
    return paths.claude_dir() / ".credentials.json"


class ClaudeConfig(Strict):
    credentials_file: Path = Field(default_factory=_default_credentials_file)
    # Undocumented limits endpoint: no more often than once a minute.
    usage_interval_s: float = Field(default=120, ge=60)
    ccusage_command: list[str] = Field(default_factory=_default_ccusage_command)
    stats_interval_s: float = Field(default=600, ge=60)

    @field_validator("credentials_file")
    @classmethod
    def _expand_credentials_file(cls, value: Path) -> Path:
        return value.expanduser()

    @field_validator("ccusage_command")
    @classmethod
    def _check_ccusage_command(cls, value: list[str]) -> list[str]:
        if not value or "" in value:
            raise custom_error(
                "claude.error.ccusage_command",
                "ccusage_command musi być niepustą listą niepustych napisów",
            )
        return value


CLAUDE_SECTION: SectionSpec[ClaudeConfig, SecretsModel] = SectionSpec(
    id="claude", model=ClaudeConfig, default_enabled=True
)
