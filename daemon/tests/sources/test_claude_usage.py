"""Temat `claude_usage` (spec §7.11): `respx`, atrapa ccusage, pliki w tmp_path."""

import asyncio
import copy
import json
import stat
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
import structlog

from deskstation.config import ClaudeConfig
from deskstation.core.clock import TZ
from deskstation.core.db import Database
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import Supervisor
from deskstation.core.topics import ErrorKind, TopicStatus
from deskstation.integrations.anthropic_usage import USAGE_URL, AnthropicUsageClient
from deskstation.integrations.ccusage import CcusageClient, ClaudeStats, UsageTotals
from deskstation.integrations.claude_credentials import EXPIRED_MESSAGE
from deskstation.logging_setup import masker
from deskstation.sources.claude_usage import (
    UNRECOGNIZED_MESSAGE,
    ClaudeUsageData,
    ClaudeUsageSource,
    UsageWindow,
    parse_usage,
)
from tests.helpers.clock import FakeClock
from tests.helpers.wait import wait_until

FIXTURE = Path(__file__).parent.parent / "fixtures" / "claude_usage.json"
TOPIC = "claude_usage"
TOKEN = "sk-ant-oat01-SYNTETYCZNY-0000"
NEW_TOKEN = "sk-ant-oat01-NOWY-SYNTETYCZNY-1111"
MARKER = "ZNACZNIK-7f3a"
VALID_UNTIL = datetime(2026, 10, 1, 18, 0, tzinfo=TZ)
EXPIRED_AT = datetime(2026, 9, 28, 8, 0, tzinfo=TZ)

SESSION_5H = UsageWindow(used_pct=23.0, resets_at=datetime(2026, 9, 29, 16, 0, 0, 38698, tzinfo=TZ))
WEEKLY = UsageWindow(used_pct=42.0, resets_at=datetime(2026, 10, 6, 11, 0, 0, 38723, tzinfo=TZ))
STATS = ClaudeStats(
    today=UsageTotals(tokens=1000, cost_usd=0.5), month=UsageTotals(tokens=5000, cost_usd=2.25)
)
OTHER_STATS = ClaudeStats(
    today=UsageTotals(tokens=7, cost_usd=0.01), month=UsageTotals(tokens=9, cost_usd=0.02)
)


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


def fixture() -> dict[str, Any]:
    raw: dict[str, Any] = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return raw


def parse_failure(raw: Any) -> SourceFailure:
    with pytest.raises(SourceFailure) as info:
        parse_usage(raw)
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == UNRECOGNIZED_MESSAGE
    return info.value


# --- parse_usage ---


def test_unrecognized_message_constant() -> None:
    assert UNRECOGNIZED_MESSAGE == "Anthropic: nierozpoznany kształt odpowiedzi limitów"


def test_parse_fixture() -> None:
    data = parse_usage(fixture())
    assert data == ClaudeUsageData(session_5h=SESSION_5H, weekly=WEEKLY, stats=None)
    assert data.session_5h is not None and data.session_5h.resets_at is not None
    assert data.session_5h.resets_at.isoformat() == "2026-09-29T16:00:00.038698+02:00"
    assert data.weekly is not None and data.weekly.resets_at is not None
    assert data.weekly.resets_at.isoformat() == "2026-10-06T11:00:00.038723+02:00"


def test_parsed_fixture_serializes_with_warsaw_offset() -> None:
    dumped = parse_usage(fixture()).model_dump(mode="json")
    assert dumped == {
        "session_5h": {"used_pct": 23.0, "resets_at": "2026-09-29T16:00:00.038698+02:00"},
        "weekly": {"used_pct": 42.0, "resets_at": "2026-10-06T11:00:00.038723+02:00"},
        "stats": None,
    }


def test_resets_at_after_dst_change_gets_winter_offset() -> None:
    raw = fixture()
    raw["seven_day"]["resets_at"] = "2026-10-27T09:00:00+00:00"
    weekly = parse_usage(raw).weekly
    assert weekly is not None and weekly.resets_at is not None
    assert weekly.resets_at.isoformat() == "2026-10-27T10:00:00+01:00"


def test_integer_utilization_is_accepted() -> None:
    raw = fixture()
    raw["five_hour"]["utilization"] = 11
    window = parse_usage(raw).session_5h
    assert window is not None and window.used_pct == 11.0


@pytest.mark.parametrize(
    ("key", "expected"),
    [
        ("five_hour", ClaudeUsageData(session_5h=None, weekly=WEEKLY, stats=None)),
        ("seven_day", ClaudeUsageData(session_5h=SESSION_5H, weekly=None, stats=None)),
    ],
)
def test_missing_window_gives_null_only_for_it(key: str, expected: ClaudeUsageData) -> None:
    raw = fixture()
    del raw[key]
    assert parse_usage(raw) == expected


@pytest.mark.parametrize("key", ["five_hour", "seven_day"])
def test_null_window_gives_null(key: str) -> None:
    raw = fixture()
    raw[key] = None
    data = parse_usage(raw)
    windows = {"five_hour": data.session_5h, "seven_day": data.weekly}
    assert windows[key] is None
    other = "seven_day" if key == "five_hour" else "five_hour"
    assert windows[other] == (WEEKLY if other == "seven_day" else SESSION_5H)


@pytest.mark.parametrize("window", ["five_hour", "seven_day"])
@pytest.mark.parametrize("field", ["utilization", "resets_at"])
@pytest.mark.parametrize("mode", ["missing", "null"])
def test_missing_or_null_field_gives_null_only_for_it(window: str, field: str, mode: str) -> None:
    raw = fixture()
    if mode == "missing":
        del raw[window][field]
    else:
        raw[window][field] = None
    data = parse_usage(raw)
    expected = {"five_hour": SESSION_5H, "seven_day": WEEKLY}
    attribute = {"utilization": "used_pct", "resets_at": "resets_at"}[field]
    changed = expected[window].model_copy(update={attribute: None})
    expected[window] = changed
    assert data == ClaudeUsageData(
        session_5h=expected["five_hour"], weekly=expected["seven_day"], stats=None
    )


def test_unknown_and_unmapped_keys_are_ignored() -> None:
    raw = fixture()
    raw["nowy_klucz"] = {"x": [1, 2, 3]}
    raw["five_hour"]["nowe_pole"] = "x"
    # Decyzja 2026-10-02: `extra_usage`, `limits` i okna per model nie są mapowane, więc ich zły
    # typ nie jest błędem.
    raw["extra_usage"] = {"is_enabled": "tak", "used_credits": "dużo", "currency": 5}
    raw["seven_day_opus"] = "napis"
    raw["limits"] = "nie lista"
    assert parse_usage(raw) == ClaudeUsageData(session_5h=SESSION_5H, weekly=WEEKLY, stats=None)


def test_only_one_window_present_is_recognized() -> None:
    raw = {"five_hour": {"utilization": 5.0, "resets_at": None}}
    assert parse_usage(raw) == ClaudeUsageData(
        session_5h=UsageWindow(used_pct=5.0, resets_at=None), weekly=None, stats=None
    )


def test_both_windows_null_is_recognized() -> None:
    raw = {"five_hour": None, "seven_day": None, "extra_usage": None}
    assert parse_usage(raw) == ClaudeUsageData(session_5h=None, weekly=None, stats=None)


def with_window(window: Any) -> dict[str, Any]:
    raw = fixture()
    raw["five_hour"] = window
    return raw


def with_field(field: str, value: Any) -> dict[str, Any]:
    raw = fixture()
    raw["seven_day"][field] = value
    return raw


@pytest.mark.parametrize(
    "raw",
    [
        [],
        "x",
        {},
        {"inny": 1},
        None,
        5,
        with_window("okno"),
        with_window([1, 2]),
        with_field("utilization", True),
        with_field("utilization", "12"),
        with_field("utilization", float("nan")),
        with_field("resets_at", "2026-10-01T10:00:00"),
        with_field("resets_at", 5),
        with_field("resets_at", "jutro"),
    ],
    ids=[
        "lista",
        "napis",
        "pusty-obiekt",
        "bez-mapowanych-kluczy",
        "null",
        "liczba",
        "okno-napis",
        "okno-lista",
        "procent-bool",
        "procent-napis",
        "procent-nan",
        "reset-bez-strefy",
        "reset-liczba",
        "reset-nie-iso",
    ],
)
def test_unrecognized_shape_is_internal_failure(raw: Any) -> None:
    parse_failure(raw)


@pytest.mark.parametrize(
    "raw",
    [
        with_window(MARKER),
        with_field("utilization", MARKER),
        with_field("resets_at", MARKER),
        {"inny": MARKER, MARKER: 1},
        [MARKER],
    ],
    ids=["okno", "procent", "reset", "nieznane-klucze", "lista"],
)
def test_marker_in_bad_field_never_reaches_message_or_log(raw: Any) -> None:
    with structlog.testing.capture_logs() as logs:
        failure = parse_failure(raw)
    assert MARKER not in failure.message
    assert MARKER not in str(failure)
    assert failure.__cause__ is None or MARKER not in str(failure.__cause__)
    assert [entry["event"] for entry in logs] == ["claude_usage_parse_error"]
    assert MARKER not in repr(logs)


def test_parse_error_log_has_only_key_path_and_type_name() -> None:
    with structlog.testing.capture_logs() as logs:
        parse_failure(with_field("resets_at", MARKER))
    assert logs == [
        {
            "event": "claude_usage_parse_error",
            "log_level": "warning",
            "path": "seven_day.resets_at",
            "type": "str",
        }
    ]


# --- ClaudeUsageSource ---


class FakeCcusage(CcusageClient):
    """Atrapa `CcusageClient`: kolejne wyniki skryptu (ostatni się powtarza), licznik wywołań."""

    def __init__(self, script: list[ClaudeStats | BaseException] | None = None) -> None:
        super().__init__(["/nonexistent/ccusage-atrapa"])
        self.script = list(script or [STATS])
        self.calls: list[date] = []

    async def stats(self, today: date) -> ClaudeStats:
        self.calls.append(today)
        item = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if isinstance(item, BaseException):
            raise item
        return item


def write_credentials(
    path: Path, token: str = TOKEN, expires_at: datetime | None = VALID_UNTIL
) -> None:
    oauth: dict[str, Any] = {"accessToken": token, "refreshToken": "REFRESH-SYNTETYCZNY"}
    if expires_at is not None:
        oauth["expiresAt"] = int(expires_at.timestamp() * 1000)
    path.write_text(json.dumps({"claudeAiOauth": oauth}), encoding="utf-8")


@dataclass
class Rig:
    clock: FakeClock
    credentials: Path
    ccusage: FakeCcusage
    source: ClaudeUsageSource


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def build(tmp_path: Path, http: httpx.AsyncClient, ccusage: FakeCcusage | None = None) -> Rig:
    clock = FakeClock()
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    ccusage = ccusage or FakeCcusage()
    config = ClaudeConfig(credentials_file=credentials, ccusage_command=["atrapa"])
    source = ClaudeUsageSource(AnthropicUsageClient(http), config, clock, stats=ccusage)
    return Rig(clock, credentials, ccusage, source)


def mock_usage(respx_mock: respx.MockRouter, body: Any | None = None) -> respx.Route:
    return respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(200, json=fixture() if body is None else body)
    )


def test_topic_and_interval(tmp_path: Path) -> None:
    config = ClaudeConfig(credentials_file=tmp_path / "c.json", usage_interval_s=300)
    source = ClaudeUsageSource(
        AnthropicUsageClient(httpx.AsyncClient()), config, FakeClock(), stats=FakeCcusage()
    )
    assert source.topic == "claude_usage"
    assert source.interval() == 300


async def test_poll_returns_limits_and_stats(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = mock_usage(respx_mock)
    rig = build(tmp_path, http)
    data = await rig.source.poll()
    assert data == ClaudeUsageData(session_5h=SESSION_5H, weekly=WEEKLY, stats=STATS)
    assert rig.ccusage.calls == [date(2026, 9, 29)]
    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"


@pytest.mark.respx(assert_all_called=False)
async def test_expired_token_ends_poll_without_http(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = mock_usage(respx_mock)
    rig = build(tmp_path, http)
    write_credentials(rig.credentials, expires_at=EXPIRED_AT)
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert (info.value.kind, info.value.message) == (ErrorKind.AUTH, EXPIRED_MESSAGE)
    assert route.call_count == 0


async def test_rotated_token_is_used_and_file_never_written(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = mock_usage(respx_mock)
    rig = build(tmp_path, http)
    await rig.source.poll()
    write_credentials(rig.credentials, token=NEW_TOKEN)
    before = (
        rig.credentials.read_bytes(),
        rig.credentials.stat().st_mtime_ns,
        stat.S_IMODE(rig.credentials.stat().st_mode),
    )
    for _ in range(3):
        rig.clock.advance(120)
        await rig.source.poll()
    after = (
        rig.credentials.read_bytes(),
        rig.credentials.stat().st_mtime_ns,
        stat.S_IMODE(rig.credentials.stat().st_mode),
    )
    assert after == before
    tokens = [call.request.headers["Authorization"] for call in route.calls]
    assert tokens == [f"Bearer {TOKEN}"] + [f"Bearer {NEW_TOKEN}"] * 3
    assert all(
        (call.request.method, str(call.request.url)) == ("GET", USAGE_URL)
        for call in respx_mock.calls
    )
    assert respx_mock.calls.call_count == 4


async def test_stats_run_on_first_poll_and_then_every_stats_interval(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    mock_usage(respx_mock)
    rig = build(tmp_path, http)
    await rig.source.poll()
    assert len(rig.ccusage.calls) == 1
    rig.clock.advance(120)
    assert (await rig.source.poll()).stats == STATS
    assert len(rig.ccusage.calls) == 1
    rig.clock.advance(479)
    await rig.source.poll()
    assert len(rig.ccusage.calls) == 1
    rig.clock.advance(1)
    await rig.source.poll()
    assert len(rig.ccusage.calls) == 2


async def test_stats_failure_keeps_previous_stats_and_topic_ok(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    mock_usage(respx_mock)
    failure = SourceFailure(ErrorKind.INTERNAL, "ccusage: kod wyjścia 1")
    rig = build(tmp_path, http, FakeCcusage([STATS, failure]))
    await rig.source.poll()
    rig.clock.advance(600)
    with structlog.testing.capture_logs() as logs:
        data = await rig.source.poll()
    assert len(rig.ccusage.calls) == 2
    assert data == ClaudeUsageData(session_5h=SESSION_5H, weekly=WEEKLY, stats=STATS)
    failed = [entry for entry in logs if entry["event"] == "claude_stats_failed"]
    assert len(failed) == 1
    assert failed[0]["kind"] == "internal"
    assert failed[0]["error"] == "ccusage: kod wyjścia 1"


async def test_stats_failure_without_previous_success_gives_null(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    mock_usage(respx_mock)
    failure = SourceFailure(ErrorKind.CONFIG, "ccusage: nie można uruchomić (FileNotFoundError)")
    rig = build(tmp_path, http, FakeCcusage([failure]))
    with structlog.testing.capture_logs() as logs:
        data = await rig.source.poll()
    assert data == ClaudeUsageData(session_5h=SESSION_5H, weekly=WEEKLY, stats=None)
    assert [entry["event"] for entry in logs] == ["claude_stats_failed"]


async def test_unexpected_stats_exception_logs_class_name_only(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    mock_usage(respx_mock)
    rig = build(tmp_path, http, FakeCcusage([RuntimeError(MARKER)]))
    with structlog.testing.capture_logs() as logs:
        data = await rig.source.poll()
    assert data.stats is None
    failed = [entry for entry in logs if entry["event"] == "claude_stats_failed"]
    assert len(failed) == 1
    assert failed[0]["error"] == "RuntimeError"
    assert MARKER not in repr(logs)


async def test_limits_failure_still_keeps_stats_for_next_poll(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(503))
    rig = build(tmp_path, http, FakeCcusage([STATS, OTHER_STATS]))
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.message == "Anthropic: HTTP 503"
    route.mock(return_value=httpx.Response(200, json=fixture()))
    rig.clock.advance(120)
    data = await rig.source.poll()
    assert data.stats == STATS
    assert len(rig.ccusage.calls) == 1


async def test_limits_and_stats_run_concurrently(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    """Każda strona czeka na drugą: sekwencyjny `poll` (w dowolnej kolejności) by się zakleszczył."""
    stats_started = asyncio.Event()
    http_started = asyncio.Event()

    async def answer(_request: httpx.Request) -> httpx.Response:
        http_started.set()
        await stats_started.wait()
        return httpx.Response(200, json=fixture())

    class WaitingCcusage(FakeCcusage):
        async def stats(self, today: date) -> ClaudeStats:
            stats_started.set()
            await http_started.wait()
            return await super().stats(today)

    respx_mock.get(USAGE_URL).mock(side_effect=answer)
    rig = build(tmp_path, http, WaitingCcusage())
    data = await asyncio.wait_for(rig.source.poll(), timeout=2)
    assert data.stats == STATS


@pytest.mark.respx(assert_all_called=False)
async def test_cancelling_poll_cancels_ccusage(
    tmp_path: Path, http: httpx.AsyncClient, respx_mock: respx.MockRouter
) -> None:
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def never(_request: httpx.Request) -> httpx.Response:
        await asyncio.Event().wait()
        raise AssertionError("nieosiągalne")

    class HangingCcusage(FakeCcusage):
        async def stats(self, today: date) -> ClaudeStats:
            started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            raise AssertionError("nieosiągalne")

    respx_mock.get(USAGE_URL).mock(side_effect=never)
    rig = build(tmp_path, http, HangingCcusage())
    task = asyncio.create_task(rig.source.poll())
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert cancelled.is_set()


# --- Supervisor + StateStore ---


@dataclass
class Running:
    rig: Rig
    store: StateStore
    supervisor: Supervisor

    def refresh(self) -> None:
        self.rig.clock.advance(6)  # refresh() działa najwyżej raz na 5 s
        assert self.supervisor.refresh(TOPIC)


@pytest.fixture
async def running(tmp_path: Path, http: httpx.AsyncClient) -> AsyncIterator[Running]:
    rig = build(tmp_path, http)
    store = StateStore(Database(None), rig.clock)
    supervisor = Supervisor(store, EventBus(rig.clock), rig.clock, rand=lambda: 1.0)
    supervisor.add(rig.source)
    yield Running(rig, store, supervisor)
    await supervisor.stop()


def topic_status(running: Running) -> TopicStatus | None:
    state = running.store.get(TOPIC)
    return None if state is None else state.status


async def test_supervisor_keeps_last_good_state_on_unrecognized_shape(
    running: Running, respx_mock: respx.MockRouter
) -> None:
    route = mock_usage(respx_mock)
    running.supervisor.start()
    await wait_until(lambda: topic_status(running) == TopicStatus.OK)
    good = running.store.get(TOPIC)
    assert good is not None and good.data is not None
    assert good.data["session_5h"]["used_pct"] == 23.0
    assert good.data["stats"] == STATS.model_dump(mode="json")

    route.mock(return_value=httpx.Response(200, json={"inny": 1}))
    running.refresh()
    await wait_until(lambda: topic_status(running) == TopicStatus.STALE)
    stale = running.store.get(TOPIC)
    assert stale is not None and stale.error is not None
    assert stale.data == good.data
    assert stale.error.kind == ErrorKind.INTERNAL
    assert stale.error.message == UNRECOGNIZED_MESSAGE


async def test_supervisor_marks_expired_token_stale(
    running: Running, respx_mock: respx.MockRouter
) -> None:
    route = mock_usage(respx_mock)
    running.supervisor.start()
    await wait_until(lambda: topic_status(running) == TopicStatus.OK)
    good = running.store.get(TOPIC)
    calls = route.call_count

    write_credentials(running.rig.credentials, expires_at=EXPIRED_AT)
    running.refresh()
    await wait_until(lambda: topic_status(running) == TopicStatus.STALE)
    stale = running.store.get(TOPIC)
    assert stale is not None and stale.error is not None and good is not None
    assert stale.data == good.data
    assert (stale.error.kind, stale.error.message) == (ErrorKind.AUTH, EXPIRED_MESSAGE)
    assert route.call_count == calls


def test_parse_does_not_mutate_input() -> None:
    raw = fixture()
    original = copy.deepcopy(raw)
    parse_usage(raw)
    assert raw == original


def test_valid_until_is_after_fake_clock_start() -> None:
    # Pilnuje założeń testów: token z `build` jest ważny, a EXPIRED_AT już minął.
    start = FakeClock().now()
    assert EXPIRED_AT < start < VALID_UNTIL - timedelta(days=1)
