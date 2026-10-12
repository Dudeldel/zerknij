"""Stan tematu wysyłany klientom (spec §5.3)."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict


class TopicStatus(StrEnum):
    OK = "ok"
    STALE = "stale"
    ERROR = "error"
    DISABLED = "disabled"
    REDACTED = "redacted"


class ErrorKind(StrEnum):
    AUTH = "auth"
    NETWORK = "network"
    RATE_LIMIT = "rate_limit"
    CONFIG = "config"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class TopicError(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ErrorKind
    message: str
    since: datetime


class TopicState(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: TopicStatus
    updated_at: datetime | None = None
    error: TopicError | None = None
    data: dict[str, Any] | None = None
