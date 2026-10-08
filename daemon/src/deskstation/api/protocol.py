"""Wiadomości protokołu klientów (spec §5.2)."""

from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from deskstation.core.topics import TopicState

PROTOCOL_VERSION = 1


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid")

    v: Literal[1] = 1


class HelloMsg(_Message):
    type: Literal["hello"] = "hello"
    protocol: int = PROTOCOL_VERSION
    daemon: str
    topics: list[str]


class SnapshotMsg(_Message):
    type: Literal["snapshot"] = "snapshot"
    topics: dict[str, TopicState]


class TopicMsg(_Message):
    type: Literal["topic"] = "topic"
    name: str
    state: TopicState


class EventMsg(_Message):
    type: Literal["event"] = "event"
    kind: str
    at: datetime
    data: dict[str, Any]


class ActionErrorBody(BaseModel):
    code: str
    message: str


class ActionResultMsg(_Message):
    type: Literal["action_result"] = "action_result"
    id: str
    ok: bool
    result: dict[str, Any] | None = None
    error: ActionErrorBody | None = None


class ErrorMsg(_Message):
    type: Literal["error"] = "error"
    code: str
    message: str


class ActionMsg(_Message):
    type: Literal["action"] = "action"
    id: str = Field(min_length=1, max_length=64)
    name: str
    params: dict[str, Any] = Field(default_factory=dict)


class SubscribeMsg(_Message):
    type: Literal["subscribe"] = "subscribe"
    topics: list[str]


ServerMessage = Annotated[
    HelloMsg | SnapshotMsg | TopicMsg | EventMsg | ActionResultMsg | ErrorMsg,
    Field(discriminator="type"),
]
ClientMessage = Annotated[ActionMsg | SubscribeMsg, Field(discriminator="type")]

server_message_adapter: TypeAdapter[ServerMessage] = TypeAdapter(ServerMessage)
client_message_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)
