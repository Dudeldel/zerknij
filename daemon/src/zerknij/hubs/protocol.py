"""Shared extension protocol (spec §8): `{"v": 1, "type": …}` over WS `/ext/{name}`.

Frames from extensions carry content (tab titles, senders and subjects of mails). Neither the frame
nor the pydantic `ValidationError` (it contains `input_value`) may reach the log, so `BadFrame`
carries only a constant reason.
"""

import json
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

EXT_PROTOCOL_VERSION = 1
HELLO_TIMEOUT_S = 5.0
MAX_MESSAGE_BYTES = 1024 * 1024
BAD_HELLO_CODE = 4400
REPLACED_CODE = 4002
TYPE_PATTERN = r"^[a-z][a-z_]{0,31}$"
VERSION_PATTERN = r"^[0-9A-Za-z][0-9A-Za-z.+-]{0,31}$"
CODE_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"
KIND_PATTERN = r"^[a-z][a-z_]{0,63}$"

TYPE_RE = re.compile(TYPE_PATTERN)
VERSION_RE = re.compile(VERSION_PATTERN)
CODE_RE = re.compile(CODE_PATTERN)
KIND_RE = re.compile(KIND_PATTERN)

# Lone surrogates: `json.loads` lets them through from `"\ud83d"`, and joins valid pairs into one
# character.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


class BadFrame(Exception):
    """Frame rejected before model validation; `reason` is a constant fit for the log."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _clean_text(text: str) -> str:
    return _LONE_SURROGATE.sub("�", text)


def _clean(value: Any) -> Any:
    """Replaces lone surrogates with U+FFFD in every string (keys and values)."""
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {_clean_text(key): _clean(item) for key, item in value.items()}
    return value


def parse_frame(data: str) -> dict[str, Any]:
    """Text frame as an object with `v == 1` and a valid `type`; otherwise `BadFrame`.

    Strings without lone surrogates: otherwise `model_dump_json`, saving the topic to SQLite and
    `quote` would raise an exception on a tab title or a mail subject.
    """
    try:
        frame = _clean(json.loads(data))
    except (ValueError, RecursionError):
        # Without the chain: JSONDecodeError holds the whole document in `doc`.
        raise BadFrame("json") from None
    if not isinstance(frame, dict):
        raise BadFrame("not_object")
    version = frame.get("v")
    if type(version) is not int or version != EXT_PROTOCOL_VERSION:
        raise BadFrame("version")
    kind = frame.get("type")
    if not isinstance(kind, str) or TYPE_RE.fullmatch(kind) is None:
        raise BadFrame("type")
    return frame


class _ExtMessage(BaseModel):
    # Unknown fields ignored (the extension from the repo may be newer or older than the daemon),
    # required fields without type coercion.
    model_config = ConfigDict(extra="ignore", strict=True)


class ExtHello(_ExtMessage):
    type: Literal["hello"]
    ext: str
    version: str


class ExtCmdError(_ExtMessage):
    code: str
    # Any value: the hub does not use it (the text does not leave the hub), and a wrong type must
    # not turn the extension's refusal into no answer after a timeout.
    message: Any = None


class ExtCmdResult(_ExtMessage):
    type: Literal["cmd_result"]
    id: str
    ok: bool
    result: dict[str, Any] | None = None
    error: ExtCmdError | None = None


class ExtEvent(_ExtMessage):
    type: Literal["event"]
    kind: str
    data: dict[str, Any] = {}
