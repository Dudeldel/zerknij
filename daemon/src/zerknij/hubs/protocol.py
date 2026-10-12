"""Wspólny protokół rozszerzeń (spec §8): `{"v": 1, "type": …}` przez WS `/ext/{nazwa}`.

Ramki od rozszerzeń niosą treść (tytuły kart, nadawców i tematy maili). Ani ramka, ani
`ValidationError` pydantic (zawiera `input_value`) nie może trafić do logu, dlatego
`BadFrame` niesie tylko stały powód.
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

# Samotne surogaty: `json.loads` przepuszcza je z `"\ud83d"`, a poprawne pary łączy w jeden znak.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


class BadFrame(Exception):
    """Ramka odrzucona przed walidacją modelu; `reason` to stała nadająca się do logu."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _clean_text(text: str) -> str:
    return _LONE_SURROGATE.sub("�", text)


def _clean(value: Any) -> Any:
    """Zamienia samotne surogaty na U+FFFD w każdym napisie (kluczach i wartościach)."""
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        return [_clean(item) for item in value]
    if isinstance(value, dict):
        return {_clean_text(key): _clean(item) for key, item in value.items()}
    return value


def parse_frame(data: str) -> dict[str, Any]:
    """Ramka tekstowa jako obiekt z `v == 1` i poprawnym `type`; inaczej `BadFrame`.

    Napisy bez samotnych surogatów: inaczej `model_dump_json`, zapis tematu do SQLite
    i `quote` rzuciłyby wyjątek na tytule karty albo temacie maila.
    """
    try:
        frame = _clean(json.loads(data))
    except (ValueError, RecursionError):
        # Bez łańcucha: JSONDecodeError trzyma cały dokument w `doc`.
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
    # Nieznane pola ignorowane (rozszerzenie z repo bywa nowsze albo starsze od daemona),
    # wymagane pola bez rzutowania typów.
    model_config = ConfigDict(extra="ignore", strict=True)


class ExtHello(_ExtMessage):
    type: Literal["hello"]
    ext: str
    version: str


class ExtCmdError(_ExtMessage):
    code: str
    # Dowolna wartość: hub jej nie używa (tekst nie wychodzi poza hub), a zły typ nie może
    # zamienić odmowy rozszerzenia w brak odpowiedzi po limicie czasu.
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
