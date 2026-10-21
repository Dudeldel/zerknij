"""The `codex` config section: the program to run, Codex's data directory and the poll interval."""

from pathlib import Path
from typing import Any

from pydantic import Field, field_validator

from zerknij import paths
from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SecretsModel, SectionSpec

COMMAND_MESSAGE = "codex_command musi być niepustym napisem albo listą niepustych napisów"
COMMAND_CODE = "codex.error.codex_command"


class CodexConfig(Strict):
    # An argv prefix: the npm `codex` is a `#!/usr/bin/env node` script, and the service's `PATH`
    # may lack the right `node`, so the list form names both (`[node, codex]`).
    codex_command: list[str] = Field(default_factory=lambda: ["codex"])
    codex_home: Path | None = None  # None: `$CODEX_HOME`, else `~/.codex`
    usage_interval_s: float = Field(default=300, ge=60)

    @field_validator("codex_command", mode="before")
    @classmethod
    def _command_as_list(cls, value: Any) -> Any:
        return [value] if isinstance(value, str) else value

    @field_validator("codex_command")
    @classmethod
    def _check_command(cls, value: list[str]) -> list[str]:
        if not value or "" in value:
            raise custom_error(COMMAND_CODE, COMMAND_MESSAGE)
        return value

    @field_validator("codex_home")
    @classmethod
    def _expand_home(cls, value: Path | None) -> Path | None:
        return value.expanduser() if value is not None else None

    def home(self) -> Path:
        """Codex's data directory: the configured one, else `$CODEX_HOME` or `~/.codex`."""
        return self.codex_home if self.codex_home is not None else paths.codex_home()


CODEX_SECTION: SectionSpec[CodexConfig, SecretsModel] = SectionSpec(id="codex", model=CodexConfig)
