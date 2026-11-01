import json

import pytest
from pydantic import ValidationError

from zerknij.hubs.protocol import (
    BAD_HELLO_CODE,
    EXT_PROTOCOL_VERSION,
    HELLO_TIMEOUT_S,
    MAX_MESSAGE_BYTES,
    REPLACED_CODE,
    BadFrame,
    ExtCmdResult,
    ExtEvent,
    ExtHello,
    parse_frame,
)


def test_constants() -> None:
    assert EXT_PROTOCOL_VERSION == 1
    assert HELLO_TIMEOUT_S == 5.0
    assert MAX_MESSAGE_BYTES == 1024 * 1024
    assert BAD_HELLO_CODE == 4400
    assert REPLACED_CODE == 4002


def test_parse_frame_returns_whole_object() -> None:
    assert parse_frame('{"v":1,"type":"tabs","tabs":[]}') == {"v": 1, "type": "tabs", "tabs": []}


@pytest.mark.parametrize(
    ("data", "reason"),
    [
        ("[1]", "not_object"),
        ('"napis"', "not_object"),
        ('{"v":2,"type":"x"}', "version"),
        ('{"type":"x"}', "version"),
        ('{"v":true,"type":"x"}', "version"),
        ('{"v":"1","type":"x"}', "version"),
        ('{"v":1.5,"type":"x"}', "version"),
        ('{"v":1,"type":"Zły"}', "type"),
        ('{"v":1,"type":1}', "type"),
        ('{"v":1}', "type"),
        ('{"v":1,"type":"tabs\\n"}', "type"),
        ("{zly", "json"),
        ("", "json"),
        pytest.param("[" * 100_000 + "]" * 100_000, "json", id="deeply-nested"),
    ],
)
def test_parse_frame_rejects(data: str, reason: str) -> None:
    with pytest.raises(BadFrame) as caught:
        parse_frame(data)
    assert caught.value.reason == reason


def test_bad_frame_does_not_chain_decoder_error() -> None:
    # JSONDecodeError holds the whole document (`doc`), so it must not hang in the exception chain.
    with pytest.raises(BadFrame) as caught:
        parse_frame('{"SEKRET"')
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_parse_frame_replaces_lone_surrogates() -> None:
    frame = parse_frame('{"v":1,"type":"tabs","t":"a\\ud83db","\\udc00k":["\\ud83d\\ude00"]}')
    assert frame["t"] == "a�b"
    assert frame["�k"] == ["😀"]
    json.dumps(frame, ensure_ascii=False).encode()


def test_parse_frame_replaces_surrogates_deep_inside() -> None:
    frame = parse_frame('{"v":1,"type":"tabs","a":[{"b":[{"\\udfff":"\\ud800"}]}]}')
    assert frame["a"] == [{"b": [{"�": "�"}]}]


def test_cmd_result_is_strict() -> None:
    with pytest.raises(ValidationError):
        ExtCmdResult.model_validate({"type": "cmd_result", "id": "d1", "ok": "true"})
    with pytest.raises(ValidationError):
        ExtCmdResult.model_validate({"type": "cmd_result", "id": 1, "ok": True})


def test_cmd_result_defaults_and_error() -> None:
    result = ExtCmdResult.model_validate(
        {"v": 1, "type": "cmd_result", "id": "d1", "ok": False, "error": {"code": "no_tab"}}
    )
    assert result.result is None
    assert result.error is not None
    assert result.error.code == "no_tab"
    assert result.error.message is None


@pytest.mark.parametrize("message", [None, 7, {"x": 1}, ["a"]])
def test_cmd_error_message_accepts_any_value(message: object) -> None:
    result = ExtCmdResult.model_validate(
        {"type": "cmd_result", "id": "d1", "ok": False, "error": {"code": "x", "message": message}}
    )
    assert result.error is not None
    assert result.error.code == "x"


def test_hello_ignores_extra_fields() -> None:
    hello = ExtHello.model_validate(
        {"v": 1, "type": "hello", "ext": "chrome", "version": "0.1.0", "extra": True}
    )
    assert (hello.ext, hello.version) == ("chrome", "0.1.0")


def test_event_data_defaults_to_empty() -> None:
    assert ExtEvent.model_validate({"type": "event", "kind": "meet_joined"}).data == {}
