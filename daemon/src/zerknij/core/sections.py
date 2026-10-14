"""Specification of a config section owned by a module."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Generic, TypeVar

from pydantic import BaseModel, SecretStr

from zerknij.core.model import Strict

_ID_RE = re.compile(r"[a-z][a-z0-9_]*")


def _collect_secrets(value: object) -> list[str]:
    if isinstance(value, SecretStr):
        return [value.get_secret_value()]
    if isinstance(value, BaseModel):
        return [
            s for name in type(value).model_fields for s in _collect_secrets(getattr(value, name))
        ]
    if isinstance(value, dict):
        return [s for item in value.values() for s in _collect_secrets(item)]
    if isinstance(value, list | tuple | set | frozenset):
        return [s for item in value for s in _collect_secrets(item)]
    return []


class SecretsModel(Strict):
    """Secrets of one section (a part of secrets.yaml)."""

    def mask_values(self) -> list[str]:
        """Every secret value inside the model, recursively (to mask them in logs)."""
        return _collect_secrets(self)


C = TypeVar("C", bound=BaseModel)
S = TypeVar("S", bound=SecretsModel)


def _no_required_secrets(_config: BaseModel) -> tuple[str, ...]:
    return ()


@dataclass(frozen=True)
class SectionSpec(Generic[C, S]):  # noqa: UP046 - keeps the C/S TypeVars shared with the module
    id: str
    model: type[C]
    default_enabled: bool = False
    secrets_model: type[S] | None = None
    # Names of fields of the secrets model that must be present for this config section.
    required_secrets: Callable[[C], tuple[str, ...]] = _no_required_secrets

    def __post_init__(self) -> None:
        if _ID_RE.fullmatch(self.id) is None:
            raise ValueError(f"niepoprawny id sekcji {self.id!r} (oczekiwano [a-z][a-z0-9_]*)")
