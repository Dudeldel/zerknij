import pytest
from pydantic import ValidationError

from deskstation.api.protocol import (
    ActionMsg,
    SubscribeMsg,
    TopicMsg,
    client_message_adapter,
    server_message_adapter,
)
from deskstation.core.topics import TopicState, TopicStatus


def test_action_message_is_parsed() -> None:
    raw = '{"v":1,"type":"action","id":"c-1","name":"jira.open","params":{"key":"WF-1"}}'
    message = client_message_adapter.validate_json(raw)
    assert isinstance(message, ActionMsg)
    assert message.params == {"key": "WF-1"}


def test_subscribe_without_version_uses_default() -> None:
    message = client_message_adapter.validate_json('{"type":"subscribe","topics":["clock"]}')
    assert isinstance(message, SubscribeMsg)
    assert message.v == 1


@pytest.mark.parametrize(
    "raw",
    [
        '{"type":"hack"}',
        '{"type":"subscribe","topics":[],"extra":1}',
        '{"v":2,"type":"subscribe","topics":[]}',
        '{"type":"action","id":"","name":"x"}',
        '{"type":"action","id":"' + "x" * 65 + '","name":"x"}',
        "nie json",
    ],
)
def test_invalid_client_messages_are_rejected(raw: str) -> None:
    with pytest.raises(ValidationError):
        client_message_adapter.validate_json(raw)


def test_server_message_roundtrip() -> None:
    message = TopicMsg(
        name="clock", state=TopicState(status=TopicStatus.OK, data={"time": "10:20"})
    )
    assert server_message_adapter.validate_json(message.model_dump_json()) == message
