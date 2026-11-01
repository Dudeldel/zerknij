"""USB link frames (ESP display plan, task D1) and byte samples `protocol/samples/usb/frames.json`.

The samples are the source of truth for the C implementation (display repo, task E1), so the
tests check them both ways: the code produces the sample bytes, and the sample bytes agree with
a simple reference version (byte-by-byte COBS and `zlib.crc32`), independent of the shortcuts
in `frames.py`.
"""

import json
import os
import random
import struct
import sys
import time
import zlib
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from zerknij.usblink.frames import (
    DAEMON_MAX_PAYLOAD,
    DEVICE_MAX_PAYLOAD,
    LINK_VERSION,
    MAGIC,
    MAX_ART_BYTES,
    MAX_TEXT_BYTES,
    ArtReply,
    ArtRequest,
    End,
    Frame,
    FrameDecoder,
    FrameError,
    FrameType,
    HelloDevice,
    HelloReply,
    HelloStatus,
    Ping,
    Pong,
    encode_frame,
    max_segment_len,
)

SAMPLES_FILE = Path(__file__).resolve().parents[2] / "protocol" / "samples" / "usb" / "frames.json"

STRUCTS: dict[str, Any] = {
    "hello_device": HelloDevice,
    "hello_reply": HelloReply,
    "art_request": ArtRequest,
    "art_reply": ArtReply,
    "ping": Ping,
    "pong": Pong,
    "end": End,
}

Result = Frame | FrameError


def load_samples() -> dict[str, Any]:
    data = json.loads(SAMPLES_FILE.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


SAMPLES = load_samples() if SAMPLES_FILE.exists() else {"encode": [], "decode": [], "payloads": []}


def by_name(cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {"argvalues": cases, "ids": [case["name"] for case in cases]}


def expected(case: dict[str, Any]) -> list[Result]:
    out: list[Result] = []
    for item in case["expect"]:
        if "error" in item:
            out.append(FrameError(item["error"]))
        else:
            out.append(Frame(item["type"], bytes.fromhex(item["payload_hex"])))
    return out


def feed_chunks(decoder: FrameDecoder, stream: bytes, sizes: list[int]) -> list[Result]:
    out: list[Result] = []
    pos = 0
    for size in sizes:
        out += decoder.feed(stream[pos : pos + size])
        pos += size
    out += decoder.feed(stream[pos:])
    return out


def random_sizes(rng: random.Random, total: int) -> list[int]:
    sizes: list[int] = []
    while sum(sizes) < total:
        sizes.append(rng.randint(0, 40))
    return sizes


# --- Reference version (byte by byte, tests only) ---


def ref_cobs_encode(raw: bytes) -> bytes:
    """COBS per Cheshire–Baker with a minimal ending: after a full 254 B block at the very end
    of the data there is no `01` block (like examples 9 and 11 in the Wikipedia COBS article)."""
    out = bytearray()
    block = bytearray()
    ended_full = False
    for byte in raw:
        if byte == 0:
            out += bytes([len(block) + 1]) + block
            block.clear()
            ended_full = False
        else:
            block.append(byte)
            ended_full = False
            if len(block) == 254:
                # The `FF` block has no implicit zero after it.
                out += b"\xff" + block
                block.clear()
                ended_full = True
    if not ended_full:
        out += bytes([len(block) + 1]) + block
    return bytes(out)


def ref_raw(frame_type: int, payload: bytes) -> bytes:
    body = bytes([frame_type]) + payload
    return body + struct.pack("<I", zlib.crc32(body))


def test_reference_cobs_matches_known_vectors() -> None:
    # Examples from the COBS description (Wikipedia, "Encoding examples"), checked by hand.
    run = bytes(range(1, 255))  # 01..FE, 254 B
    assert ref_cobs_encode(b"") == b"\x01"
    assert ref_cobs_encode(b"\x00") == b"\x01\x01"
    assert ref_cobs_encode(b"\x00\x00") == b"\x01\x01\x01"
    assert ref_cobs_encode(b"\x00\x11\x00") == b"\x01\x02\x11\x01"
    assert ref_cobs_encode(b"\x11\x22\x00\x33") == b"\x03\x11\x22\x02\x33"
    assert ref_cobs_encode(b"\x11\x22\x33\x44") == b"\x05\x11\x22\x33\x44"
    assert ref_cobs_encode(b"\x11\x00\x00\x00") == b"\x02\x11\x01\x01\x01"
    assert ref_cobs_encode(run) == b"\xff" + run
    assert ref_cobs_encode(b"\x00" + run) == b"\x01\xff" + run
    assert ref_cobs_encode(run + b"\xff") == b"\xff" + run + b"\x02\xff"
    assert ref_cobs_encode(run[1:] + b"\xff\x00") == b"\xff" + run[1:] + b"\xff\x01\x01"
    assert ref_cobs_encode(run[2:] + b"\xff\x00\x01") == b"\xfe" + run[2:] + b"\xff\x02\x01"


def test_encode_matches_reference() -> None:
    rng = random.Random(7)
    for _ in range(500):
        n = rng.choice([0, 1, 248, 249, 250, 253, 254, 255, 503, 508, rng.randint(0, 1200)])
        payload = bytes(rng.choice([0, 0, 1, 255, rng.randint(1, 255)]) for _ in range(n))
        frame_type = rng.randint(0, 255)
        assert encode_frame(frame_type, payload) == (
            ref_cobs_encode(ref_raw(frame_type, payload)) + b"\x00"
        )


# --- Samples ---


def test_samples_file_covers_plan() -> None:
    samples = load_samples()
    assert set(samples) >= {"encode", "decode", "payloads", "invalid_payloads"}
    encode = samples["encode"]
    assert {case["type"] for case in encode} >= {int(t) for t in FrameType}
    lengths = {len(bytes.fromhex(case["payload_hex"])) for case in encode}
    assert lengths >= {0, 253, 254, 255, 508}
    assert any(b"\x00" in bytes.fromhex(case["payload_hex"]) for case in encode), (
        "dane z bajtami 0x00"
    )
    assert any(
        case["type"] == FrameType.TEXT and len(bytes.fromhex(case["payload_hex"])) == 300
        for case in encode
    )
    # The frame before encoding ends with 0x00 (most significant CRC byte): `01` block at the end.
    assert any(bytes.fromhex(case["frame_hex"]).endswith(b"\x01\x00") for case in encode)
    decode = samples["decode"]
    errors = {item["error"] for case in decode for item in case["expect"] if "error" in item}
    assert errors == {"too_long", "cobs", "short", "crc"}
    assert any(
        len(case["expect"]) >= 2 and all("type" in e for e in case["expect"]) for case in decode
    )
    assert any(bytes.fromhex(case["stream_hex"]).startswith(b"\x00\x00") for case in decode)
    assert any(
        bytes.fromhex(case["stream_hex"]).startswith(b"ESP-ROM:esp32s3\r\n") for case in decode
    )
    assert any(
        case["max_payload"] < 64 and {"error": "too_long"} in case["expect"] for case in decode
    )
    unterminated = [
        case for case in decode if not bytes.fromhex(case["stream_hex"]).endswith(b"\x00")
    ]
    assert any(case["expect"] == [{"error": "too_long"}] for case in unterminated)
    assert any(case["expect"] == [] for case in unterminated)
    invalid = samples["invalid_payloads"]
    assert {case["type"] for case in invalid} >= {"art_reply", "hello_device", "end"}
    payloads = samples["payloads"]
    assert {case["type"] for case in payloads} == set(STRUCTS)
    names = {case["name"] for case in payloads}
    hello = [case for case in payloads if case["type"] == "hello_device"]
    assert any(
        case["fields"] == {"link_version": 1, "attempt": 305419896, "firmware": "0.1.0"}
        for case in hello
    )
    art = [case["fields"] for case in payloads if case["type"] == "art_reply"]
    assert any(f["status"] == 200 and f["content_type"] and len(f["data_hex"]) == 6 for f in art)
    assert any(f["status"] == 423 and f["content_type"] == "" and f["data_hex"] == "" for f in art)
    assert any(case["type"] == "end" and case["fields"] == {"code": 4001} for case in payloads), (
        names
    )
    for section in ("encode", "decode", "payloads", "invalid_payloads"):
        section_names = [case["name"] for case in samples[section]]
        assert len(section_names) == len(set(section_names)), section


@pytest.mark.parametrize("case", **by_name(SAMPLES["encode"]))
def test_encode_sample(case: dict[str, Any]) -> None:
    payload = bytes.fromhex(case["payload_hex"])
    frame = bytes.fromhex(case["frame_hex"])
    assert encode_frame(case["type"], payload) == frame
    # Independent of `frames.py`: CRC from `zlib.crc32` and byte-by-byte COBS.
    assert frame == ref_cobs_encode(ref_raw(case["type"], payload)) + b"\x00"
    assert b"\x00" not in frame[:-1]
    decoder = FrameDecoder(max(len(payload), 1))
    assert decoder.feed(frame) == [Frame(case["type"], payload)]


@pytest.mark.parametrize("case", **by_name(SAMPLES["decode"]))
def test_decode_sample(case: dict[str, Any]) -> None:
    stream = bytes.fromhex(case["stream_hex"])
    want = expected(case)
    assert FrameDecoder(case["max_payload"]).feed(stream) == want
    # The same stream in chunks: one byte at a time and random (fixed seed).
    assert feed_chunks(FrameDecoder(case["max_payload"]), stream, [1] * len(stream)) == want
    rng = random.Random(case["name"])
    for _ in range(5):
        sizes = random_sizes(rng, len(stream))
        assert feed_chunks(FrameDecoder(case["max_payload"]), stream, sizes) == want


def fields_of(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in asdict(obj).items():
        if isinstance(value, bytes):
            out[f"{key}_hex"] = value.hex()
        else:
            out[key] = value
    return out


def from_fields(cls: Any, fields: dict[str, Any]) -> Any:
    kwargs = {
        (key[:-4] if key.endswith("_hex") else key): (
            bytes.fromhex(value) if key.endswith("_hex") else value
        )
        for key, value in fields.items()
    }
    return cls(**kwargs)


@pytest.mark.parametrize("case", **by_name(SAMPLES.get("invalid_payloads", [])))
def test_invalid_payload_sample(case: dict[str, Any]) -> None:
    assert case["expect"] is None
    assert STRUCTS[case["type"]].unpack(bytes.fromhex(case["payload_hex"])) is None


@pytest.mark.parametrize("case", **by_name(SAMPLES["payloads"]))
def test_payload_sample(case: dict[str, Any]) -> None:
    cls = STRUCTS[case["type"]]
    payload = bytes.fromhex(case["payload_hex"])
    assert from_fields(cls, case["fields"]).pack() == payload
    unpacked = cls.unpack(payload)
    assert unpacked is not None
    assert fields_of(unpacked) == case["fields"]


# --- Encoding, decoding, chunks ---


def test_constants() -> None:
    assert MAGIC == b"DSKS"
    assert LINK_VERSION == 1
    assert MAX_TEXT_BYTES == 262_144
    assert MAX_ART_BYTES == 2_097_152
    assert DAEMON_MAX_PAYLOAD == 262_144
    assert DEVICE_MAX_PAYLOAD == 2_097_152 + 1024
    assert [(t.name, int(t)) for t in FrameType] == [
        ("HELLO_DEVICE", 0x01),
        ("HELLO_REPLY", 0x02),
        ("TEXT", 0x10),
        ("ART_REQUEST", 0x20),
        ("ART_REPLY", 0x21),
        ("PING", 0x30),
        ("PONG", 0x31),
        ("END", 0x40),
    ]
    assert [(s.name, int(s)) for s in HelloStatus] == [("OK", 0), ("BUSY", 1), ("VERSION", 2)]


def test_encode_rejects_type_outside_byte() -> None:
    with pytest.raises(ValueError):
        encode_frame(256, b"")
    with pytest.raises(ValueError):
        encode_frame(-1, b"")


def test_round_trip_random_frames_with_many_zeros() -> None:
    rng = random.Random(2026)
    frames: list[Frame] = []
    for _ in range(2000):
        n = rng.choice([0, 1, 4, 253, 254, 255, 508, 509, rng.randint(0, 2000)])
        zero_share = rng.random()
        payload = bytes(0 if rng.random() < zero_share else rng.randint(1, 255) for _ in range(n))
        frames.append(Frame(rng.randint(0, 255), payload))
    stream = b"".join(encode_frame(f.type, f.payload) for f in frames)
    decoder = FrameDecoder(2000)
    assert decoder.feed(stream) == frames
    assert decoder.buffered == 0


def test_robustness_random_streams() -> None:
    rng = random.Random(10_000)
    tail = Frame(FrameType.PONG, Pong(7).pack())
    tail_bytes = encode_frame(tail.type, tail.payload)
    alphabet = [0, 0, 1, 2, 3, 4, 5, 6, 0x10, 0xFE, 0xFF]
    for _ in range(10_000):
        n = rng.randint(0, 120)
        if rng.random() < 0.5:
            stream = rng.randbytes(n)
        else:
            stream = bytes(
                rng.choice(alphabet) if rng.random() < 0.7 else rng.randint(0, 255)
                for _ in range(n)
            )
        limit = rng.choice([4, 8, 32, 64])
        whole = FrameDecoder(limit).feed(stream)
        assert all(isinstance(item, Frame | FrameError) for item in whole)
        # One byte at a time: the same result, the buffer never exceeds the longest run.
        decoder = FrameDecoder(limit)
        single: list[Result] = []
        for pos in range(len(stream)):
            single += decoder.feed(stream[pos : pos + 1])
            assert decoder.buffered <= max_segment_len(limit)
        assert single == whole
        # In random chunks: the same result.
        decoder = FrameDecoder(limit)
        assert feed_chunks(decoder, stream, random_sizes(rng, len(stream))) == whole
        assert decoder.buffered <= max_segment_len(limit)
        out = decoder.feed(b"\x00" + tail_bytes)
        assert out[-1:] == [tail]


def test_too_long_is_reported_once_and_not_buffered() -> None:
    limit = 1024
    decoder = FrameDecoder(limit)
    segment_max = limit + 5 + -(-(limit + 5) // 254) + 1
    out: list[Result] = []
    for _ in range(100):
        out += decoder.feed(b"\x07" * 1000)
        assert decoder.buffered <= segment_max
    assert out == [FrameError("too_long")]
    assert decoder.buffered == 0
    frame = encode_frame(FrameType.PING, Ping(1).pack())
    assert decoder.feed(b"\x00" + frame) == [Frame(FrameType.PING, Ping(1).pack())]


def test_segment_at_encoded_limit_is_decoded() -> None:
    # A run of exactly the limit length passes to COBS, one byte longer is `too_long`.
    limit = 300
    segment_max = limit + 5 + -(-(limit + 5) // 254) + 1
    assert segment_max == 308 == max_segment_len(limit)
    rest = segment_max - 256
    at_limit = b"\xff" + b"\x07" * 254 + bytes([rest + 1]) + b"\x07" * rest  # valid COBS
    assert len(at_limit) == segment_max
    assert FrameDecoder(limit).feed(at_limit + b"\x00") == [FrameError("crc")]
    assert FrameDecoder(limit).feed(b"\x07" + at_limit + b"\x00") == [FrameError("too_long")]


def test_payload_at_limit_passes_and_one_more_is_too_long() -> None:
    limit = 600
    ok = bytes(range(256)) * 2 + bytes(88)
    assert len(ok) == limit
    assert FrameDecoder(limit).feed(encode_frame(0x10, ok)) == [Frame(0x10, ok)]
    assert FrameDecoder(limit).feed(encode_frame(0x10, ok + b"\x01")) == [FrameError("too_long")]


def test_feed_accepts_bytearray() -> None:
    frame = encode_frame(FrameType.PING, Ping(3).pack())
    decoder = FrameDecoder(16)
    assert decoder.feed(bytearray(frame[:4])) == []
    out = decoder.feed(bytearray(frame[4:]))
    assert out == [Frame(FrameType.PING, Ping(3).pack())]
    assert isinstance(out[0], Frame) and type(out[0].payload) is bytes


def test_unknown_type_is_delivered_to_session() -> None:
    # The decoder does not judge the type: an unknown type is skipped only by the session
    # (link contract).
    assert FrameDecoder(16).feed(encode_frame(0x7F, b"x")) == [Frame(0x7F, b"x")]


@pytest.mark.parametrize(
    ("kind", "limit_s"),
    [("random", 0.2), ("zeros", 1.0)],
)
def test_two_megabyte_frame_is_fast(kind: str, limit_s: float) -> None:
    # All zeros is the worst case (loop over COBS blocks); the 1.0 s limit is justified
    # in the `frames.py` docstring.
    rng = random.Random(3)
    payload = rng.randbytes(MAX_ART_BYTES) if kind == "random" else bytes(MAX_ART_BYTES)
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        frame = encode_frame(FrameType.ART_REPLY, payload)
        out = FrameDecoder(DEVICE_MAX_PAYLOAD).feed(frame)
        best = min(best, time.perf_counter() - start)
        assert out == [Frame(FrameType.ART_REPLY, payload)]
    # GitHub's shared runners are slower than the development machines, and Windows (its runners
    # take about 1.5 times as long) too.
    slow = os.environ.get("GITHUB_ACTIONS") == "true" or sys.platform == "win32"
    limit_s *= 2 if slow else 1
    assert best < limit_s, best


# --- Data layout ---


def test_hello_device_firmware_rules() -> None:
    assert HelloDevice(1, 1, "a").pack() == b"DSKS\x01\x01\x00\x00\x00a"
    assert HelloDevice(1, 1, "~" * 32).pack().endswith(b"~" * 32)
    for firmware in ("", "x" * 33, "wersja ł", "0.1\n", "0.1\x7f", "\x1f"):
        with pytest.raises(ValueError):
            HelloDevice(1, 1, firmware).pack()
    base = b"DSKS\x01\x01\x00\x00\x00"
    assert HelloDevice.unpack(base + b"0.1.0") == HelloDevice(1, 1, "0.1.0")
    assert HelloDevice.unpack(base + b" " * 32) == HelloDevice(1, 1, " " * 32)
    for bad in (
        base,
        base + b"x" * 33,
        base + b"0.1\x00",
        base + b"0.1\x7f",
        base + b"\xc5\x82",
        b"DSKX\x01\x01\x00\x00\x000.1",
        b"dsks\x01\x01\x00\x00\x000.1",
        b"DSKS\x01\x01\x00\x00",
        b"",
    ):
        assert HelloDevice.unpack(bad) is None, bad


def test_hello_device_other_version_still_unpacks() -> None:
    # The session judges the version (`version` response), the layout is the same.
    assert HelloDevice.unpack(HelloDevice(2, 9, "x").pack()) == HelloDevice(2, 9, "x")


def test_fixed_size_structs_reject_other_lengths() -> None:
    for cls, good in (
        (HelloReply, HelloReply(HelloStatus.BUSY, 5)),
        (ArtRequest, ArtRequest(5)),
        (Ping, Ping(5)),
        (Pong, Pong(5)),
        (End, End(1002)),
    ):
        packed = good.pack()
        assert cls.unpack(packed) == good
        assert cls.unpack(packed[:-1]) is None
        assert cls.unpack(packed + b"\x00") is None
        assert cls.unpack(b"") is None


def test_integers_out_of_range_raise_value_error() -> None:
    for obj in (
        Ping(2**32),
        Pong(-1),
        ArtRequest(2**32),
        End(65536),
        HelloReply(256, 1),
        HelloDevice(256, 1, "x"),
        HelloDevice(1, 2**32, "x"),
        ArtReply(1, 65536, "", b""),
    ):
        with pytest.raises(ValueError):
            obj.pack()


def test_art_reply_rules() -> None:
    ok = ArtReply(3, 200, "image/png", b"\x89PNG")
    assert ArtReply.unpack(ok.pack()) == ok
    assert ArtReply(3, 404, "", b"").pack() == b"\x03\x00\x00\x00\x94\x01\x00"
    assert ArtReply.unpack(b"\x03\x00\x00\x00\x94\x01\x00") == ArtReply(3, 404, "", b"")
    # 200 without data is a valid layout (the display judges the empty image).
    assert ArtReply.unpack(ArtReply(3, 200, "image/png", b"").pack()) is not None
    for bad in (
        ArtReply(3, 404, "image/png", b""),
        ArtReply(3, 502, "", b"x"),
        ArtReply(3, 200, "obraz/ż", b"x"),
        ArtReply(3, 200, "x" * 256, b"x"),
        ArtReply(3, 200, "image/png", bytes(MAX_ART_BYTES + 1)),
    ):
        with pytest.raises(ValueError):
            bad.pack()
    for raw in (
        b"",
        b"\x03\x00\x00\x00\x94\x01",  # no type length
        b"\x03\x00\x00\x00\xc8\x00\x0aimage/png",  # type shorter than its length
        b"\x03\x00\x00\x00\x94\x01\x01x",  # type with 404
        b"\x03\x00\x00\x00\x94\x01\x00x",  # data with 404
        b"\x03\x00\x00\x00\xc8\x00\x02\xc5\x82x",  # non-ASCII type
        b"\x03\x00\x00\x00\xc8\x00\x00" + bytes(MAX_ART_BYTES + 1),
    ):
        assert ArtReply.unpack(raw) is None, raw[:12]
