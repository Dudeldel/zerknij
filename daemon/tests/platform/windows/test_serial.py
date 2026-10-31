"""COM ports of the display board (`zerknij.platform.windows.serial`), with fakes for `comports()`
and the port; `PyserialPort.write`'s own `WriteFile` runs against a real overlapped named pipe.
"""

import asyncio
import threading
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import serial
import win32file
import win32pipe
from serial import win32 as pyserial_win32

from tests.helpers.fake_blocking_port import FakeBlockingPort, FakeWinError
from tests.helpers.wait import wait_until
from zerknij.platform.serial import PortCandidate, PortError, SerialPorts
from zerknij.platform.windows import serial as windows_serial
from zerknij.platform.windows.serial import PyserialPort, WindowsSerialPorts, open_pyserial
from zerknij.platform.windows.serial_bridge import ThreadedSerialPort

pytestmark = pytest.mark.windows_only


def comport(
    device: str, vid: int | None, pid: int | None, serial_number: str | None, location: str | None
) -> SimpleNamespace:
    return SimpleNamespace(
        device=device, vid=vid, pid=pid, serial_number=serial_number, location=location
    )


# The Latitude's ports (W8 LP1): the WWAN modem on COM3 and COM4, the board on COM5.
LATITUDE_PORTS = [
    comport("COM3", 0x8087, 0x0ACA, "05022016", None),
    comport("COM4", 0x8087, 0x0ACA, "05022016", "1-2:x.2"),
    comport("COM5", 0x303A, 0x1001, "DC:B4:D9:36:96:F4", "1-2:x.0"),
]


def test_is_serial_ports() -> None:
    ports: SerialPorts = WindowsSerialPorts(list_ports=list)
    assert isinstance(ports, WindowsSerialPorts)


def test_candidates_from_comports() -> None:
    ports = WindowsSerialPorts(list_ports=lambda: LATITUDE_PORTS)
    assert ports.candidates() == [
        PortCandidate(Path("COM5"), "COM5|DC:B4:D9:36:96:F4|1-2:x.0"),
    ]


def test_guard_blocks_real_comports_by_default() -> None:
    """The test guard's `list_ports` default sees no ports, so a default `WindowsSerialPorts`
    (also `windows_platform()`'s) never lists the machine's real ones."""
    defaults = WindowsSerialPorts.__init__.__kwdefaults__ or {}
    assert defaults["list_ports"] is not serial.tools.list_ports.comports
    assert WindowsSerialPorts().candidates() == []


async def test_open_wraps_in_bridge() -> None:
    fake = FakeBlockingPort()
    opened: list[tuple[str, int]] = []

    def open_port(name: str) -> FakeBlockingPort:
        opened.append((name, threading.get_ident()))
        return fake

    ports = WindowsSerialPorts(open_port=open_port)
    handle = await ports.open(Path("COM5"))
    try:
        assert isinstance(handle, ThreadedSerialPort)
        assert [name for name, _ in opened] == ["COM5"]
        assert opened[0][1] != threading.get_ident()  # opened in a worker thread
        handle.write(b"frame")
        await handle.wait_written(handle.end_mark)
        assert fake.received == b"frame"
        fake.feed(b"reply")
        assert await handle.read() == b"reply"
    finally:
        handle.close()
    assert fake.closed


@pytest.mark.parametrize(
    ("error", "kind", "detail"),
    [
        (FakeWinError(5), "busy", "ERROR_ACCESS_DENIED"),
        (FakeWinError(2), "gone", "ERROR_FILE_NOT_FOUND"),
        (FakeWinError(1167), "gone", "ERROR_DEVICE_NOT_CONNECTED"),
        (OSError("open"), "io", None),
    ],
)
async def test_open_errors(error: OSError, kind: str, detail: str | None) -> None:
    def open_port(name: str) -> FakeBlockingPort:
        raise error

    with pytest.raises(PortError) as excinfo:
        await WindowsSerialPorts(open_port=open_port).open(Path("COM5"))
    assert (excinfo.value.kind, excinfo.value.detail) == (kind, detail)


async def test_open_access_denied_is_busy() -> None:
    def open_port(name: str) -> FakeBlockingPort:
        raise windows_serial.port_os_error(5, "open")

    with pytest.raises(PortError) as excinfo:
        await WindowsSerialPorts(open_port=open_port).open(Path("COM5"))
    assert str(excinfo.value) == "busy (ERROR_ACCESS_DENIED)"


async def test_open_missing_is_gone() -> None:
    def open_port(name: str) -> FakeBlockingPort:
        raise windows_serial.port_os_error(2, "open")

    with pytest.raises(PortError) as excinfo:
        await WindowsSerialPorts(open_port=open_port).open(Path("COM9"))
    assert excinfo.value.kind == "gone"


async def test_cancelled_open_closes_the_port() -> None:
    """An open that finishes after the caller gave up does not leave the port held."""
    fake = FakeBlockingPort()
    entered = threading.Event()
    release = threading.Event()

    def slow_open(name: str) -> FakeBlockingPort:
        entered.set()
        release.wait(5)
        return fake

    task = asyncio.create_task(WindowsSerialPorts(open_port=slow_open).open(Path("COM5")))
    await wait_until(entered.is_set)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not fake.closed
    release.set()
    await wait_until(lambda: fake.closed)


async def test_diagnose_is_empty() -> None:
    assert await WindowsSerialPorts().diagnose() == []


def test_looks_like_port() -> None:
    ports = WindowsSerialPorts()
    assert ports.looks_like_port("COM5")
    assert not ports.looks_like_port("/dev/ttyACM0")


# --- PyserialPort and open_pyserial ---


class FailingRead:
    def __init__(self, message: str) -> None:
        self.message = message

    def read(self, size: int) -> bytes:
        raise serial.SerialException(self.message)


def test_read_error_carries_the_code_without_the_text() -> None:
    port = PyserialPort(
        FailingRead("ClearCommError failed (PermissionError(13, 'Tajny tekst.', None, 22))")
    )
    with pytest.raises(OSError) as excinfo:
        port.read(4096)
    assert excinfo.value.winerror == 22
    assert "Tajny" not in str(excinfo.value)


def test_read_error_without_a_code() -> None:
    with pytest.raises(OSError) as excinfo:
        PyserialPort(FailingRead("Port is closed")).read(1)
    assert excinfo.value.winerror is None


class Recorded:
    """What `serial.Serial.open` saw, with a stand-in handle."""

    def __init__(self) -> None:
        self.opens: list[dict[str, Any]] = []
        self.closed = 0


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> Recorded:
    record = Recorded()

    def fake_open(self: serial.Serial) -> None:
        record.opens.append(
            {
                "port": self.port,
                "dtr": self.dtr,
                "rts": self.rts,
                "timeout": self.timeout,
                "write_timeout": self.write_timeout,
            }
        )
        self._port_handle = 1234
        self.is_open = True

    def fake_close(self: serial.Serial) -> None:
        if self.is_open:  # pyserial's `__del__` closes again
            record.closed += 1
        self.is_open = False

    monkeypatch.setattr(serial.Serial, "open", fake_open)
    monkeypatch.setattr(serial.Serial, "close", fake_close)
    return record


def test_open_pyserial_clears_dtr_and_rts_before_open(
    recorded: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LP2: with DTR and RTS asserted, every close reset the board."""
    handles: list[int] = []
    monkeypatch.setattr(windows_serial, "set_timeouts", handles.append)
    port = open_pyserial("COM5")
    assert isinstance(port, PyserialPort)
    assert recorded.opens == [
        {"port": "COM5", "dtr": False, "rts": False, "timeout": 0.1, "write_timeout": None}
    ]
    assert handles == [1234]


def test_open_pyserial_failure_carries_the_code(monkeypatch: pytest.MonkeyPatch) -> None:
    def failing_open(self: serial.Serial) -> None:
        raise serial.SerialException(
            "could not open port 'COM5': PermissionError(13, 'Odmowa dostępu.', None, 5)"
        )

    monkeypatch.setattr(serial.Serial, "open", failing_open)
    with pytest.raises(OSError) as excinfo:
        open_pyserial("COM5")
    assert excinfo.value.winerror == 5


def test_open_pyserial_closes_when_timeouts_fail(
    recorded: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing_timeouts(handle: int) -> None:
        raise windows_serial.port_os_error(87, "timeouts")

    monkeypatch.setattr(windows_serial, "set_timeouts", failing_timeouts)
    with pytest.raises(OSError):
        open_pyserial("COM5")
    assert recorded.closed == 1


async def test_failed_bridge_closes_the_port(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeBlockingPort()

    def failing_bridge(port: object, loop: object) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(windows_serial, "ThreadedSerialPort", failing_bridge)
    with pytest.raises(RuntimeError):
        await WindowsSerialPorts(open_port=lambda name: fake).open(Path("COM5"))
    assert fake.closed


# --- PyserialPort.write on a real pyserial `Serial` around an overlapped named pipe ---


def pipe_serial(client: Any) -> serial.Serial:
    """A pyserial `Serial` whose handle is the client end of a pipe, with pyserial's own events
    (the write event is auto-reset, as `serialwin32.open` makes it) and its own `cancel_write`.
    """
    port = serial.Serial()
    port._port_handle = int(client)  # type: ignore[attr-defined]
    port._overlapped_read = pyserial_win32.OVERLAPPED()  # type: ignore[attr-defined]
    port._overlapped_read.hEvent = pyserial_win32.CreateEvent(None, 1, 0, None)  # type: ignore[attr-defined]
    port._overlapped_write = pyserial_win32.OVERLAPPED()  # type: ignore[attr-defined]
    port._overlapped_write.hEvent = pyserial_win32.CreateEvent(None, 0, 0, None)  # type: ignore[attr-defined]
    port.is_open = True
    return port


def release_pipe_serial(port: serial.Serial) -> None:
    """Closes the events; the pipe handle is closed by its pywin32 owner."""
    for name in ("_overlapped_read", "_overlapped_write"):
        overlapped = getattr(port, name)
        pyserial_win32.CloseHandle(overlapped.hEvent)
        setattr(port, name, None)
    port._port_handle = None  # type: ignore[attr-defined]
    port.is_open = False


@pytest.fixture
def pipe() -> Iterator[tuple[Any, Any, serial.Serial]]:
    """(server, client, the client's `Serial`): a pipe whose 4 KiB buffer blocks a larger write
    that the server does not read, like a COM port whose board does not read."""
    name = rf"\\.\pipe\zerknij-test-{uuid.uuid4().hex}"
    server = win32pipe.CreateNamedPipe(
        name,
        win32pipe.PIPE_ACCESS_DUPLEX,
        win32pipe.PIPE_TYPE_BYTE | win32pipe.PIPE_WAIT,
        1,
        4096,
        4096,
        0,
        None,
    )
    client = win32file.CreateFile(
        name,
        win32file.GENERIC_READ | win32file.GENERIC_WRITE,
        0,
        None,
        win32file.OPEN_EXISTING,
        win32file.FILE_FLAG_OVERLAPPED,
        None,
    )
    port = pipe_serial(client)
    try:
        yield server, client, port
    finally:
        release_pipe_serial(port)
        client.Close()
        server.Close()


def blocked_write(port: PyserialPort, size: int) -> tuple[threading.Thread, list[object]]:
    result: list[object] = []

    def write() -> None:
        try:
            result.append(port.write(bytes(size)))
        except OSError as exc:
            result.append(exc)

    thread = threading.Thread(target=write)
    thread.start()
    time.sleep(0.2)
    assert thread.is_alive()  # blocked: nobody reads the pipe
    return thread, result


def test_write_returns_the_count_taken(pipe: tuple[Any, Any, serial.Serial]) -> None:
    server, _, client = pipe
    assert PyserialPort(client).write(b"hello") == 5
    _, data = win32file.ReadFile(server, 5)
    assert data == b"hello"


def test_cancel_ends_a_blocked_write_without_an_error(
    pipe: tuple[Any, Any, serial.Serial],
) -> None:
    """The bridge cancels a blocked write only when the port closes; the write must end there
    with a count (nothing relies on its value), not with an exception."""
    _, _, client = pipe
    port = PyserialPort(client)
    thread, result = blocked_write(port, 256 * 1024)
    port.cancel_write()  # pyserial's own cancel
    thread.join(2)
    assert not thread.is_alive()
    assert len(result) == 1
    assert isinstance(result[0], int)


def test_error_during_a_pending_write_carries_the_code(
    pipe: tuple[Any, Any, serial.Serial],
) -> None:
    """The other end goes away while the write waits (`GetOverlappedResult` fails)."""
    server, _, client = pipe
    thread, result = blocked_write(PyserialPort(client), 256 * 1024)
    server.Close()
    thread.join(2)
    assert not thread.is_alive()
    [error] = result
    assert isinstance(error, OSError)
    # ERROR_BROKEN_PIPE, or ERROR_NO_DATA (the pipe is being closed).
    assert error.winerror in (109, 232)
    assert str(error) == f"[WinError {error.winerror}] write"


def test_write_error_carries_the_code(pipe: tuple[Any, Any, serial.Serial]) -> None:
    server, _, client = pipe
    server.Close()
    with pytest.raises(OSError) as excinfo:
        PyserialPort(client).write(b"x")
    assert excinfo.value.winerror in (109, 232)
    assert str(excinfo.value) == f"[WinError {excinfo.value.winerror}] write"


def test_set_timeouts_failure_carries_the_code(pipe: tuple[Any, Any, serial.Serial]) -> None:
    """A pipe is no COM port: `SetCommTimeouts` fails (ERROR_INVALID_FUNCTION)."""
    _, client, _ = pipe
    with pytest.raises(OSError) as excinfo:
        windows_serial.set_timeouts(int(client))
    assert excinfo.value.winerror == 1
    assert str(excinfo.value) == "[WinError 1] timeouts"
