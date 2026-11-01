"""Codex daemon watcher against a fake daemon on a temporary Unix socket: handshake, statuses,
what is ignored, reconnects and their schedule, cancellation and the doctor probe."""

import asyncio
import contextlib
import json
import socket
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import structlog

from tests.helpers.fake_codex_daemon import FakeCodexDaemon, short_codex_home
from tests.helpers.wait import wait_until
from zerknij.modules.codex.sessions_logic import ThreadStatus
from zerknij.modules.codex.watcher import (
    CLOSE_TIMEOUT_S,
    MAX_MESSAGE_BYTES,
    OPT_OUT_METHODS,
    RETRY_FAST_ATTEMPTS,
    RETRY_FAST_S,
    RETRY_SLOW_S,
    CodexDaemonWatcher,
    DaemonProbe,
    daemon_socket,
    probe_daemon,
)

# A Unix socket server and client; Windows has no watcher (W15, LX2): test_checks.py and
# test_manifest.py.
pytestmark = pytest.mark.linux_only

RECORDINGS = Path(__file__).parent / "recordings"
THREAD = "00000000-0000-7000-8000-000000000001"
MARKER = "TAJNA-TRESC-WATEK"
VERSION = "1.2.3"
WAITING = {"type": "active", "activeFlags": ["waitingOnUserInput"]}

Sleep = Callable[[float], Awaitable[None]]


@dataclass
class Sink:
    statuses: list[tuple[str, ThreadStatus]] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)
    lost: int = 0
    fail_with: Exception | None = None

    def on_status(self, thread_id: str, status: ThreadStatus) -> None:
        if self.fail_with is not None:
            raise self.fail_with
        self.statuses.append((thread_id, status))

    def on_closed(self, thread_id: str) -> None:
        self.closed.append(thread_id)

    def on_lost(self) -> None:
        self.lost += 1


async def instant_sleep(_seconds: float) -> None:
    await asyncio.sleep(0)


@pytest.fixture
def home() -> Iterator[Path]:
    with short_codex_home() as path:
        yield path


def watcher(home: Path, sink: Sink, *, sleep: Sleep = instant_sleep, **kwargs: Any) -> Any:
    return CodexDaemonWatcher(
        daemon_socket(home),
        on_status=sink.on_status,
        on_closed=sink.on_closed,
        on_lost=sink.on_lost,
        client_version=VERSION,
        sleep=sleep,
        **kwargs,
    )


@asynccontextmanager
async def running(target: CodexDaemonWatcher) -> AsyncIterator[asyncio.Task[None]]:
    task = asyncio.create_task(target.run())
    try:
        yield task
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


def status_message(thread_id: str = THREAD, status: Any = None, **extra: Any) -> dict[str, Any]:
    params = {"threadId": thread_id, "status": WAITING if status is None else status}
    return {"method": "thread/status/changed", "params": params, **extra}


HANDSHAKE = [
    {
        "id": 1,
        "method": "initialize",
        "params": {
            "clientInfo": {"name": "zerknij", "version": VERSION},
            "capabilities": {"optOutNotificationMethods": list(OPT_OUT_METHODS)},
        },
    },
    {"method": "initialized"},
]


def test_constants_and_socket_path() -> None:
    assert daemon_socket(Path("/h/.codex")) == Path(
        "/h/.codex/app-server-control/app-server-control.sock"
    )
    assert (RETRY_FAST_S, RETRY_FAST_ATTEMPTS, RETRY_SLOW_S) == (5.0, 12, 60.0)
    assert MAX_MESSAGE_BYTES == 1024 * 1024
    # Content-bearing notifications (D0, L8) are not even sent to us.
    assert set(OPT_OUT_METHODS) >= {"thread/started", "thread/name/updated"}


async def test_handshake_is_initialize_then_initialized_only(home: Path) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
        await fake.wait_connected()
        await fake.status(THREAD, "idle")
        await fake.send({"id": 9, "method": "item/tool/requestUserInput", "params": {}})
        await fake.status(THREAD, "active", [])
        await wait_until(lambda: len(sink.statuses) == 2)
        assert fake.received == HANDSHAKE


async def test_server_request_during_the_handshake_is_not_the_response(home: Path) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home, request_before_response=True) as fake:
        async with running(watcher(home, sink)):
            await fake.wait_connected()
            await fake.status(THREAD, "idle")
            await wait_until(lambda: len(sink.statuses) == 1)
        # Neither answered nor taken as the response (`initialized` waited for the real one).
        assert fake.received_before_response == HANDSHAKE[:1]
        assert fake.received == HANDSHAKE
        assert fake.connections == 1


async def test_status_changes_reach_the_sink(home: Path) -> None:
    lines = (RECORDINGS / "status_changes.jsonl").read_text(encoding="utf-8").splitlines()
    recorded = [json.loads(line)["msg"] for line in lines]
    sink = Sink()
    async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
        await fake.wait_connected()
        for message in recorded:
            await fake.send(message)
        await wait_until(lambda: len(sink.statuses) == len(recorded))
    expected = [
        (
            message["params"]["threadId"],
            ThreadStatus(
                message["params"]["status"]["type"],
                frozenset(message["params"]["status"].get("activeFlags", [])),
            ),
        )
        for message in recorded
    ]
    assert sink.statuses == expected
    assert (THREAD, ThreadStatus("active", frozenset({"waitingOnUserInput"}))) in expected
    assert sink.lost == 0


async def test_thread_closed_reaches_the_sink(home: Path) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
        await fake.wait_connected()
        await fake.send({"method": "thread/closed", "params": {"threadId": 5}})
        await fake.send({"method": "thread/closed", "params": {"threadId": THREAD}})
        await wait_until(lambda: sink.closed == [THREAD])


IGNORED: list[Any] = [
    {"method": "thread/started", "params": {"thread": {"id": THREAD, "preview": MARKER}}},
    {"method": "thread/name/updated", "params": {"threadId": THREAD, "threadName": MARKER}},
    {"method": "account/updated", "params": {"authMode": MARKER}},
    {"id": 5, "result": MARKER},
    {"id": 6, "method": "item/tool/requestUserInput", "params": {"question": MARKER}},
    # A server request with a status method is still a request: never read.
    {"id": 7, **status_message()},
    status_message(thread_id=7),
    status_message(thread_id=""),
    status_message(status=MARKER),
    status_message(status={"activeFlags": []}),
    status_message(status={"type": 1}),
    status_message(status={"type": "active", "activeFlags": MARKER}),
    status_message(status={"type": "active", "activeFlags": [1]}),
    {"method": "thread/status/changed", "params": MARKER},
    {"method": "thread/status/changed"},
    {"method": ["thread/status/changed"], "params": status_message()["params"]},
    status_message(pad=MARKER + "x" * MAX_MESSAGE_BYTES),
    [MARKER],
    MARKER,
]


async def test_other_methods_requests_garbage_and_oversized_are_ignored(home: Path) -> None:
    sink = Sink()
    sentinel = ThreadStatus("idle", frozenset())
    with structlog.testing.capture_logs() as logs:
        async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
            await fake.wait_connected()
            for message in IGNORED:
                await fake.send(message)
            await fake.send_text(f"{{{MARKER}")
            await fake.send_text("[" * 200_000 + "]" * 200_000)  # nested too deep to parse
            await fake.send_bytes(json.dumps(status_message()).encode())
            await fake.status("sentinel", "idle")
            await wait_until(lambda: len(sink.statuses) == 1)
            assert sink.statuses == [("sentinel", sentinel)]
            assert sink.closed == [] and sink.lost == 0
            assert fake.connections == 1
            assert fake.received == HANDSHAKE
    assert MARKER not in repr(logs)


async def test_message_over_the_frame_limit_drops_the_connection(home: Path) -> None:
    sink = Sink()
    with structlog.testing.capture_logs() as logs:
        async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
            await fake.wait_connected()
            # The client gives up while the frame is still being sent.
            with contextlib.suppress(ConnectionError):
                await fake.send(
                    status_message(pad=MARKER * (16 * MAX_MESSAGE_BYTES // len(MARKER)))
                )
            await wait_until(lambda: sink.lost == 1)
            await wait_until(lambda: fake.connections == 2)
    assert sink.statuses == []
    assert MARKER not in repr(logs)


async def test_server_requests_are_never_answered(home: Path) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
        await fake.wait_connected()
        for request_id in (1, 2, "a"):
            await fake.send({"id": request_id, "method": "account/chatgptAuthTokens/refresh"})
        await fake.status(THREAD, "idle")
        await wait_until(lambda: len(sink.statuses) == 1)
        await asyncio.sleep(0.05)
        assert fake.received == HANDSHAKE


async def test_missing_socket_retries_without_raising(home: Path) -> None:
    sink = Sink()
    delays: list[float] = []
    enough = asyncio.Event()

    async def sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == 3:
            enough.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    with structlog.testing.capture_logs() as logs:
        async with running(watcher(home, sink, sleep=sleep)) as task:
            await asyncio.wait_for(enough.wait(), 5)
            assert not task.done()
    assert delays == [RETRY_FAST_S] * 3
    assert sink.lost == 3
    # One log line for the whole outage, with the exception class name only.
    assert [(e["event"], e.get("error")) for e in logs] == [
        ("codex_daemon_unavailable", "FileNotFoundError")
    ]


async def test_retry_schedule_fast_then_slow_and_reset(home: Path) -> None:
    sink = Sink()
    fake = FakeCodexDaemon(home)
    delays: list[float] = []
    done = asyncio.Event()

    async def sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == RETRY_FAST_ATTEMPTS + 2:
            await fake.start()  # the next attempt connects
        if len(delays) == RETRY_FAST_ATTEMPTS + 3:
            done.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    try:
        async with running(watcher(home, sink, sleep=sleep)):
            await fake.wait_connected()
            fake.drop()
            await asyncio.wait_for(done.wait(), 5)
    finally:
        await fake.stop()
    assert delays == [RETRY_FAST_S] * RETRY_FAST_ATTEMPTS + [RETRY_SLOW_S] * 2 + [RETRY_FAST_S]


async def test_rejected_handshake_does_not_reset_the_count(home: Path) -> None:
    sink = Sink()
    delays: list[float] = []
    done = asyncio.Event()

    async def sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == RETRY_FAST_ATTEMPTS + 1:
            done.set()
            await asyncio.Event().wait()
        await asyncio.sleep(0)

    async with FakeCodexDaemon(home, handshake="error") as fake:
        async with running(watcher(home, sink, sleep=sleep)):
            await asyncio.wait_for(done.wait(), 5)
        assert fake.connections == RETRY_FAST_ATTEMPTS + 1
    assert delays[-1] == RETRY_SLOW_S


async def test_silent_handshake_times_out_and_retries(home: Path) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home, handshake="silent") as fake:
        async with running(watcher(home, sink, handshake_timeout_s=0.05)):
            await wait_until(lambda: fake.connections >= 2)
    assert sink.statuses == []


@pytest.mark.parametrize("partial_frame", [False, True], ids=["between", "mid-message"])
async def test_lost_connection_calls_on_lost(home: Path, partial_frame: bool) -> None:
    sink = Sink()
    with structlog.testing.capture_logs() as logs:
        async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)):
            await fake.wait_connected()
            assert sink.lost == 0
            fake.drop(partial_frame=partial_frame)
            await wait_until(lambda: sink.lost == 1)
            await wait_until(lambda: fake.connections == 2)
            await fake.wait_connected()
            await fake.status(THREAD, "idle")
            await wait_until(lambda: len(sink.statuses) == 1)
    events = [e["event"] for e in logs]
    assert events == ["codex_daemon_connected", "codex_daemon_lost", "codex_daemon_connected"]
    assert all(set(e) <= {"event", "log_level", "error"} for e in logs)


async def test_daemon_stopping_calls_on_lost(home: Path) -> None:
    sink = Sink()
    fake = FakeCodexDaemon(home)
    await fake.start()
    async with running(watcher(home, sink)):
        await fake.wait_connected()
        await fake.stop()
        await wait_until(lambda: sink.lost >= 1)


async def test_callback_error_never_escapes(home: Path) -> None:
    sink = Sink(fail_with=RuntimeError(MARKER))
    with structlog.testing.capture_logs() as logs:
        async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)) as task:
            await fake.wait_connected()
            await fake.status(THREAD, "idle")
            await wait_until(lambda: fake.connections == 2)
            assert not task.done()
    assert ("codex_daemon_lost", "RuntimeError") in [(e["event"], e.get("error")) for e in logs]
    assert MARKER not in repr(logs)


async def test_leaked_cancelled_error_does_not_stop_the_watcher(home: Path) -> None:
    sink = Sink(fail_with=asyncio.CancelledError())
    async with FakeCodexDaemon(home) as fake, running(watcher(home, sink)) as task:
        await fake.wait_connected()
        await fake.status(THREAD, "idle")
        await wait_until(lambda: fake.connections == 2)
        assert not task.done()


@pytest.mark.parametrize("stalled", [False, True], ids=["answering", "stalled"])
async def test_cancel_closes_promptly(home: Path, stalled: bool) -> None:
    sink = Sink()
    async with FakeCodexDaemon(home) as fake:
        task = asyncio.create_task(watcher(home, sink).run())
        await fake.wait_connected()
        if stalled:
            fake.stall()  # the close frame is never answered
        started = time.monotonic()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        elapsed = time.monotonic() - started
        assert elapsed < CLOSE_TIMEOUT_S + 0.5
        if not stalled:
            await wait_until(lambda: fake.closed_connections == 1)
    assert CLOSE_TIMEOUT_S <= 1.0  # well within the supervisor's stop budget (3 s)


# --- doctor probe -----------------------------------------------------------------------------


async def test_probe_connected(home: Path) -> None:
    async with FakeCodexDaemon(home) as fake:
        assert await probe_daemon(daemon_socket(home), client_version=VERSION) == DaemonProbe(
            "connected"
        )
        assert fake.received == HANDSHAKE


async def test_probe_missing(home: Path) -> None:
    probe = await probe_daemon(daemon_socket(home), client_version=VERSION)
    assert probe == DaemonProbe("missing")


async def test_probe_stale_socket_fails_with_the_class_name(home: Path) -> None:
    path = daemon_socket(home)
    path.parent.mkdir(parents=True)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(path))  # bound, never listening: connections are refused
        probe = await probe_daemon(path, client_version=VERSION)
    assert probe == DaemonProbe("failed", "ConnectionRefusedError")


async def test_probe_rejected_handshake(home: Path) -> None:
    async with FakeCodexDaemon(home, handshake="error"):
        probe = await probe_daemon(daemon_socket(home), client_version=VERSION)
    assert probe == DaemonProbe("failed", "HandshakeError")


async def test_probe_silent_daemon_times_out(home: Path) -> None:
    async with FakeCodexDaemon(home, handshake="silent"):
        probe = await probe_daemon(daemon_socket(home), client_version=VERSION, timeout_s=0.1)
    assert probe == DaemonProbe("failed", "TimeoutError")
