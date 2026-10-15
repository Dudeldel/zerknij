"""`make_config` and `make_secrets`: from v1-style keyword arguments, through the real loaders."""

from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel

from zerknij.config import Config, config_from_raw
from zerknij.config_migration import migrate_config_1_to_2, migrate_secrets_1_to_2
from zerknij.core.sections import SectionSpec
from zerknij.secrets import Secrets, secrets_from_raw


def _plain(value: Any) -> Any:
    # One level only: a model becomes a mapping of its fields, nested models stay instances
    # (the section models accept them as they are). A full `model_dump` would lose the step
    # kind of macro steps, which in YAML is the key of the step map.
    if isinstance(value, BaseModel):
        return dict(value)
    return value


def make_config(
    *, sections: Sequence[SectionSpec[Any, Any]] | None = None, **kwargs: Any
) -> Config:
    """v1 keywords (`jira=`, `macros=`, `macro_board=`, …) with model instances or plain values."""
    raw = {key: _plain(value) for key, value in kwargs.items()}
    return config_from_raw(migrate_config_1_to_2(raw), source="test", sections=sections)


def make_secrets(**kwargs: Any) -> Secrets:
    """v1 keywords (`jira=`, `bitbucket=`) with `AtlassianCredentials` or plain mappings."""
    return secrets_from_raw(migrate_secrets_1_to_2(kwargs), source="test")
