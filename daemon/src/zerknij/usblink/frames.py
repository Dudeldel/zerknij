"""Ramki łącza USB z ekranem ESP32-S3 (plan ekranu ESP, „Kontrakt łącza USB (wersja 1)”).

Ramka przed kodowaniem to `typ (1 B) | dane | CRC-32 (4 B, LE)`, z CRC-32/ISO-HDLC
(`zlib.crc32`) liczonym z `typ | dane`. Całość idzie w COBS (bloki do 254 B), a po niej bajt
`0x00`. Ten sam kontrakt implementuje C w repo display, a `protocol/samples/usb/frames.json`
pilnuje, żeby obie strony dawały te same bajty.

Wariant COBS: po pełnym bloku `FF` na samym końcu danych nie ma bloku `01` (najkrótszy zapis).
Dekoder przyjmuje oba zapisy, bo po ostatnim bloku nigdy nie dopisuje zera.

Kodowanie i dekodowanie bez pętli po bajtach: podział po `0x00` i wycinki, pętla najwyżej po
blokach COBS. Dlatego czas rośnie z liczbą zer: ramka 2 MiB z losowymi danymi zajmuje
milisekundy, a 2 MiB samych zer ok. 0,5 do 0,8 s na maszynach deweloperskich (kodowanie
i dekodowanie razem; limit w teście 1,0 s). To wystarcza, bo
okładki to skompresowane JPEG i PNG z rzadkimi zerami, tekst JSON nie ma bajtów `0x00`,
a dekoder daemona ma limit 256 KiB (najgorszy przypadek ok. 30 ms).
"""

import struct
import zlib
from dataclasses import dataclass
from enum import IntEnum
from itertools import compress
from typing import Literal, Self

MAGIC = b"DSKS"
LINK_VERSION = 1
MAX_TEXT_BYTES = 262_144
MAX_ART_BYTES = 2_097_152
DAEMON_MAX_PAYLOAD = 262_144
DEVICE_MAX_PAYLOAD = 2_097_152 + 1024

FIRMWARE_MAX_BYTES = 32
# Typ, dane i CRC: najmniejsza ramka po dekodowaniu ma 5 B.
_OVERHEAD = 5
_BLOCK = 254


class FrameType(IntEnum):
    HELLO_DEVICE = 0x01
    HELLO_REPLY = 0x02
    TEXT = 0x10
    ART_REQUEST = 0x20
    ART_REPLY = 0x21
    PING = 0x30
    PONG = 0x31
    END = 0x40


class HelloStatus(IntEnum):
    OK = 0
    BUSY = 1
    VERSION = 2


@dataclass(frozen=True)
class Frame:
    type: int
    payload: bytes


@dataclass(frozen=True)
class FrameError:
    kind: Literal["too_long", "cobs", "short", "crc"]


# Kod bloku dla grupy krótszej niż 254 B: długość n daje bajt n + 1 (gotowe obiekty `bytes`).
_CODE_FOR_LEN = [bytes((n + 1,)) for n in range(_BLOCK)]


def _short_blocks(groups: list[bytes]) -> list[bytes]:
    """Grupy krótsze niż 254 B jako bloki `kod | grupa`, bez pętli w Pythonie."""
    parts: list[bytes] = [b""] * (2 * len(groups))
    parts[0::2] = map(_CODE_FOR_LEN.__getitem__, map(len, groups))
    parts[1::2] = groups
    return parts


def _cobs_encode(raw: bytes) -> bytes:
    groups = raw.split(b"\x00")
    last = len(groups) - 1
    long_groups = list(compress(range(len(groups)), map(_BLOCK.__le__, map(len, groups))))
    parts: list[bytes] = []
    start = 0
    for index in long_groups:
        parts += _short_blocks(groups[start:index])
        group = groups[index]
        full = len(group) - len(group) % _BLOCK
        # Pełne bloki `FF` (254 B bez domyślnego zera po sobie).
        for pos in range(0, full, _BLOCK):
            parts.append(b"\xff")
            parts.append(group[pos : pos + _BLOCK])
        rest = group[full:]
        # Blok z resztą grupy i domyślnym zerem. Pominięty tylko wtedy, gdy dane kończą się
        # dokładnie pełnym blokiem.
        if rest or index != last:
            parts.append(bytes((len(rest) + 1,)))
            parts.append(rest)
        start = index + 1
    parts += _short_blocks(groups[start:])
    return b"".join(parts)


def _cobs_decode(segment: bytes) -> bytes | None:
    """Odcinek bez `0x00` na dane albo None, gdy blok sięga poza koniec odcinka."""
    parts: list[bytes] = []
    end = len(segment)
    pos = 0
    while pos < end:
        code = segment[pos]
        stop = pos + code
        if stop > end:
            return None
        parts.append(segment[pos + 1 : stop])
        if code != 0xFF and stop < end:
            parts.append(b"\x00")
        pos = stop
    return b"".join(parts)


def encode_frame(frame_type: int, payload: bytes) -> bytes:
    """Ramka zakodowana COBS z końcowym `0x00`."""
    if not 0 <= frame_type <= 0xFF:
        raise ValueError("typ ramki spoza bajtu")
    body = bytes((frame_type,)) + payload
    raw = body + struct.pack("<I", zlib.crc32(body))
    return _cobs_encode(raw) + b"\x00"


def max_segment_len(max_payload: int) -> int:
    """Najdłuższy odcinek (bez `0x00`), który dekoder z limitem danych `max_payload` dekoduje."""
    raw = max_payload + _OVERHEAD
    return raw + -(-raw // _BLOCK) + 1


class FrameDecoder:
    """Dekoder strumienia: dzieli po `0x00`, kontrole w kolejności z kontraktu łącza.

    `feed` nie rzuca wyjątków. Wynik nie zależy od podziału strumienia na kawałki. Bajty odcinka
    dłuższego niż `max_segment_len` nie są przechowywane: `too_long` pada od razu, a reszta
    odcinka do najbliższego `0x00` jest odrzucana.
    """

    def __init__(self, max_payload: int) -> None:
        self._max_payload = max_payload
        self._max_segment = max_segment_len(max_payload)
        self._buf = bytearray()
        self._discarding = False

    @property
    def buffered(self) -> int:
        """Liczba przechowywanych bajtów niedokończonego odcinka (najwyżej `max_segment_len`)."""
        return len(self._buf)

    def feed(self, data: bytes | bytearray) -> list[Frame | FrameError]:
        """Kolejny kawałek strumienia (`bytes` albo `bytearray`) na ramki i błędy z niego.

        Wynik zawiera odcinki zakończone w tym kawałku oraz `too_long` dla odcinka, który
        właśnie przekroczył limit (także bez `0x00` na końcu). Niedokończony odcinek w limicie
        czeka na dalsze bajty.
        """
        out: list[Frame | FrameError] = []
        pieces = bytes(data).split(b"\x00")
        tail = pieces.pop()
        for piece in pieces:
            if self._discarding:
                self._discarding = False
                continue
            if len(self._buf) + len(piece) > self._max_segment:
                self._buf.clear()
                out.append(FrameError("too_long"))
                continue
            if self._buf:
                self._buf += piece
                segment = bytes(self._buf)
                self._buf.clear()
            else:
                segment = piece
            if segment:
                out.append(self._decode(segment))
        if tail and not self._discarding:
            if len(self._buf) + len(tail) > self._max_segment:
                self._buf.clear()
                self._discarding = True
                out.append(FrameError("too_long"))
            else:
                self._buf += tail
        return out

    def _decode(self, segment: bytes) -> Frame | FrameError:
        raw = _cobs_decode(segment)
        if raw is None:
            return FrameError("cobs")
        if len(raw) < _OVERHEAD:
            return FrameError("short")
        if zlib.crc32(raw[:-4]) != int.from_bytes(raw[-4:], "little"):
            return FrameError("crc")
        if len(raw) - _OVERHEAD > self._max_payload:
            return FrameError("too_long")
        return Frame(raw[0], raw[1:-4])


# --- Układ danych ramek ---


def _pack(fmt: str, *values: int) -> bytes:
    try:
        return struct.pack(fmt, *values)
    except struct.error as exc:
        raise ValueError("liczba poza zakresem pola") from exc


def _printable_ascii(raw: bytes) -> bool:
    return all(0x20 <= byte <= 0x7E for byte in raw)


@dataclass(frozen=True)
class HelloDevice:
    """`"DSKS"`, wersja łącza u8, numer próby u32, wersja firmware (ASCII 0x20–0x7E, 1–32 B)."""

    link_version: int
    attempt: int
    firmware: str

    def pack(self) -> bytes:
        try:
            firmware = self.firmware.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError("wersja firmware spoza ASCII") from exc
        if not 1 <= len(firmware) <= FIRMWARE_MAX_BYTES or not _printable_ascii(firmware):
            raise ValueError("zła wersja firmware")
        return MAGIC + _pack("<BI", self.link_version, self.attempt) + firmware

    @classmethod
    def unpack(cls, payload: bytes) -> Self | None:
        firmware = payload[9:]
        if (
            payload[:4] != MAGIC
            or not 1 <= len(firmware) <= FIRMWARE_MAX_BYTES
            or not _printable_ascii(firmware)
        ):
            return None
        link_version, attempt = struct.unpack_from("<BI", payload, 4)
        return cls(link_version, attempt, firmware.decode("ascii"))


@dataclass(frozen=True)
class HelloReply:
    """Status u8 (`HelloStatus`), numer próby u32 z `hello_device`."""

    status: int
    attempt: int

    def pack(self) -> bytes:
        return _pack("<BI", self.status, self.attempt)

    @classmethod
    def unpack(cls, payload: bytes) -> Self | None:
        if len(payload) != 5:
            return None
        status, attempt = struct.unpack("<BI", payload)
        return cls(status, attempt)


@dataclass(frozen=True)
class _U32:
    seq: int

    def pack(self) -> bytes:
        return _pack("<I", self.seq)

    @classmethod
    def unpack(cls, payload: bytes) -> Self | None:
        if len(payload) != 4:
            return None
        return cls(int.from_bytes(payload, "little"))


@dataclass(frozen=True)
class ArtRequest(_U32):
    """Numer prośby u32."""


@dataclass(frozen=True)
class Ping(_U32):
    """Numer u32."""


@dataclass(frozen=True)
class Pong(_U32):
    """Numer u32 z pingu."""


@dataclass(frozen=True)
class End:
    """Kod u16 (4001, 1011, 1006, 1002, 1009)."""

    code: int

    def pack(self) -> bytes:
        return _pack("<H", self.code)

    @classmethod
    def unpack(cls, payload: bytes) -> Self | None:
        if len(payload) != 2:
            return None
        return cls(int.from_bytes(payload, "little"))


@dataclass(frozen=True)
class ArtReply:
    """Numer prośby u32, status u16, długość typu u8, typ (ASCII), bajty obrazu.

    Typ i bajty tylko przy 200 (bajtów najwyżej `MAX_ART_BYTES`), przy innych statusach puste.
    """

    seq: int
    status: int
    content_type: str
    data: bytes

    def pack(self) -> bytes:
        try:
            content_type = self.content_type.encode("ascii")
        except UnicodeEncodeError as exc:
            raise ValueError("typ okładki spoza ASCII") from exc
        if not self._valid(self.status, content_type, len(self.data)):
            raise ValueError("zły układ odpowiedzi z okładką")
        return _pack("<IHB", self.seq, self.status, len(content_type)) + content_type + self.data

    @classmethod
    def unpack(cls, payload: bytes) -> Self | None:
        if len(payload) < 7:
            return None
        seq, status, type_len = struct.unpack_from("<IHB", payload)
        content_type = payload[7 : 7 + type_len]
        data = payload[7 + type_len :]
        if len(content_type) != type_len or not cls._valid(status, content_type, len(data)):
            return None
        return cls(seq, status, content_type.decode("ascii"), data)

    @staticmethod
    def _valid(status: int, content_type: bytes, data_len: int) -> bool:
        if len(content_type) > 0xFF or not _printable_ascii(content_type):
            return False
        if status == 200:
            return data_len <= MAX_ART_BYTES
        return not content_type and data_len == 0
