"""USB link frames with the ESP32-S3 display (ESP display plan, "USB link contract (version 1)").

A frame before encoding is `type (1 B) | data | CRC-32 (4 B, LE)`, with CRC-32/ISO-HDLC
(`zlib.crc32`) computed over `type | data`. The whole thing goes through COBS (blocks up to 254 B),
followed by a `0x00` byte. The same contract is implemented by the C code in the display repo, and
`protocol/samples/usb/frames.json` makes sure both sides produce the same bytes.

COBS variant: after a full `FF` block at the very end of the data there is no `01` block (shortest
encoding). The decoder accepts both encodings, because it never appends a zero after the last block.

Encoding and decoding without a per-byte loop: splitting on `0x00` and slices, a loop at most over
COBS blocks. Hence the time grows with the number of zeros: a 2 MiB frame of random data takes
milliseconds, while 2 MiB of nothing but zeros takes about 0.5 to 0.8 s on development machines
(encoding and decoding together; the test limit is 1.0 s). That is enough, because cover art is
compressed JPEG and PNG with sparse zeros, JSON text has no `0x00` bytes, and the daemon's decoder
has a 256 KiB limit (worst case about 30 ms).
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
# Type, data and CRC: the smallest frame after decoding is 5 B.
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


# Block code for a group shorter than 254 B: length n gives byte n + 1 (ready-made `bytes` objects).
_CODE_FOR_LEN = [bytes((n + 1,)) for n in range(_BLOCK)]


def _short_blocks(groups: list[bytes]) -> list[bytes]:
    """Groups shorter than 254 B as `code | group` blocks, without a Python loop."""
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
        # Full `FF` blocks (254 B without the implicit zero after them).
        for pos in range(0, full, _BLOCK):
            parts.append(b"\xff")
            parts.append(group[pos : pos + _BLOCK])
        rest = group[full:]
        # Block with the rest of the group and the implicit zero. Omitted only when the data ends
        # exactly on a full block.
        if rest or index != last:
            parts.append(bytes((len(rest) + 1,)))
            parts.append(rest)
        start = index + 1
    parts += _short_blocks(groups[start:])
    return b"".join(parts)


def _cobs_decode(segment: bytes) -> bytes | None:
    """Segment without `0x00` as data, or None when a block reaches beyond the end of the
    segment.
    """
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
    """Frame encoded with COBS, with the trailing `0x00`."""
    if not 0 <= frame_type <= 0xFF:
        raise ValueError("typ ramki spoza bajtu")
    body = bytes((frame_type,)) + payload
    raw = body + struct.pack("<I", zlib.crc32(body))
    return _cobs_encode(raw) + b"\x00"


def max_segment_len(max_payload: int) -> int:
    """Longest segment (without `0x00`) that a decoder with data limit `max_payload` decodes."""
    raw = max_payload + _OVERHEAD
    return raw + -(-raw // _BLOCK) + 1


class FrameDecoder:
    """Stream decoder: splits on `0x00`, checks in the order from the link contract.

    `feed` raises no exceptions. The result does not depend on how the stream is split into chunks.
    Bytes of a segment longer than `max_segment_len` are not stored: `too_long` is reported at once,
    and the rest of the segment up to the next `0x00` is discarded.
    """

    def __init__(self, max_payload: int) -> None:
        self._max_payload = max_payload
        self._max_segment = max_segment_len(max_payload)
        self._buf = bytearray()
        self._discarding = False

    @property
    def buffered(self) -> int:
        """Number of stored bytes of the unfinished segment (at most `max_segment_len`)."""
        return len(self._buf)

    def feed(self, data: bytes | bytearray) -> list[Frame | FrameError]:
        """Next chunk of the stream (`bytes` or `bytearray`) into frames and errors from it.

        The result contains segments terminated in this chunk, and `too_long` for a segment that has
        just exceeded the limit (also without a trailing `0x00`). An unfinished segment within the
        limit waits for more bytes.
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


# --- Frame data layout ---


def _pack(fmt: str, *values: int) -> bytes:
    try:
        return struct.pack(fmt, *values)
    except struct.error as exc:
        raise ValueError("liczba poza zakresem pola") from exc


def _printable_ascii(raw: bytes) -> bool:
    return all(0x20 <= byte <= 0x7E for byte in raw)


@dataclass(frozen=True)
class HelloDevice:
    """`"DSKS"`, link version u8, attempt number u32, firmware version (ASCII 0x20-0x7E, 1-32 B)."""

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
    """Status u8 (`HelloStatus`), attempt number u32 from `hello_device`."""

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
    """Request number u32."""


@dataclass(frozen=True)
class Ping(_U32):
    """Number u32."""


@dataclass(frozen=True)
class Pong(_U32):
    """Number u32 from the ping."""


@dataclass(frozen=True)
class End:
    """Code u16 (4001, 1011, 1006, 1002, 1009)."""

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
    """Request number u32, status u16, type length u8, type (ASCII), image bytes.

    Type and bytes only with 200 (at most `MAX_ART_BYTES` bytes), empty for other statuses.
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
