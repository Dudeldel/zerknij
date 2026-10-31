"""Pure logic of the Windows serial ports (`serial_logic`): board discovery from pyserial-shaped
port records and the Windows error codes, tested on both systems.
"""

from pathlib import Path

import pytest

from zerknij.platform.serial import PortCandidate
from zerknij.platform.windows import serial_logic
from zerknij.platform.windows.serial_logic import PortInfo


def board(
    device: str, serial_number: str | None = "AA:BB", location: str | None = "1-2"
) -> PortInfo:
    return PortInfo(device, 0x303A, 0x1001, serial_number, location)


def test_candidates_filter_vid_pid_and_sort_by_com_number() -> None:
    assert serial_logic.USB_VID == 0x303A
    assert serial_logic.USB_PID == 0x1001
    ports = [
        board("COM10"),
        PortInfo("COM1", None, None, None, None),  # built-in port without USB ids
        board("COM3"),
        PortInfo("COM4", 0x303A, 0x0002, "x", "1-3"),  # same vendor, other product
        PortInfo("COM5", 0x10C4, 0x1001, "x", "1-4"),  # other vendor, same product
        board("COM9"),
    ]
    candidates = serial_logic.board_candidates(ports)
    # By number, not by text ("COM10" sorts before "COM3" as text).
    assert [c.path for c in candidates] == [Path("COM3"), Path("COM9"), Path("COM10")]
    assert serial_logic.board_candidates([]) == []


def test_device_key_from_device_serial_location() -> None:
    assert serial_logic.board_candidates([board("COM7", "F4:12:FA", "1-4:1.0")]) == [
        PortCandidate(Path("COM7"), "COM7|F4:12:FA|1-4:1.0")
    ]
    # Missing fields leave their part empty, the separators stay.
    assert serial_logic.board_candidates([board("COM7", None, None)]) == [
        PortCandidate(Path("COM7"), "COM7||")
    ]
    # Another USB socket gives another key for the same COM number.
    first = serial_logic.board_candidates([board("COM7", "F4", "1-4")])[0]
    second = serial_logic.board_candidates([board("COM7", "F4", "1-5")])[0]
    assert first.device_key != second.device_key


def test_port_info_is_frozen() -> None:
    info = board("COM3")
    with pytest.raises(AttributeError):
        info.device = "COM4"  # type: ignore[misc]


def test_looks_like_port() -> None:
    for path in ("COM1", "COM3", "COM10", "COM255", "com7", "Com12"):
        assert serial_logic.looks_like_port(path), path
    for path in (
        "COM",
        "COM1234",
        "COMx",
        " COM3",
        "COM3 ",
        "COM3\n",
        "LPT1",
        "/dev/ttyACM0",
        "\\\\.\\COM3",
        "C:\\COM3",
        "",
    ):
        assert not serial_logic.looks_like_port(path), path


def test_open_error_mapping() -> None:
    cases = {
        5: ("busy", "ERROR_ACCESS_DENIED"),
        2: ("gone", "ERROR_FILE_NOT_FOUND"),
        1167: ("gone", "ERROR_DEVICE_NOT_CONNECTED"),
        31: ("io", "ERROR_GEN_FAILURE"),
        87: ("io", "winerror 87"),
    }
    for code, (kind, detail) in cases.items():
        error = serial_logic.open_error(code)
        assert (error.kind, error.detail) == (kind, detail), code
    unknown = serial_logic.open_error(None)
    assert (unknown.kind, unknown.detail) == ("io", None)
    # A held port is `busy`, never `permission` (no udev rule to suggest on Windows).
    assert str(serial_logic.open_error(5)) == "busy (ERROR_ACCESS_DENIED)"


def test_io_error_mapping() -> None:
    cases = {
        2: ("gone", "ERROR_FILE_NOT_FOUND"),
        22: ("gone", "ERROR_BAD_COMMAND"),
        31: ("gone", "ERROR_GEN_FAILURE"),
        995: ("gone", "ERROR_OPERATION_ABORTED"),
        1167: ("gone", "ERROR_DEVICE_NOT_CONNECTED"),
        5: ("io", "ERROR_ACCESS_DENIED"),
        121: ("io", "winerror 121"),
    }
    for code, (kind, detail) in cases.items():
        error = serial_logic.io_error(code)
        assert (error.kind, error.detail) == (kind, detail), code
    unknown = serial_logic.io_error(None)
    assert (unknown.kind, unknown.detail) == ("io", None)
    assert str(serial_logic.io_error(1167)) == "gone (ERROR_DEVICE_NOT_CONNECTED)"


def test_winerror_from_pyserial_messages() -> None:
    """pyserial keeps the Windows code only in its message, the `repr` of `ctypes.WinError()` with
    a localized text (W8 LP3: these are the messages seen on the Latitude)."""
    cases = {
        "could not open port 'COM5': PermissionError(13, 'Odmowa dostępu.', None, 5)": 5,
        "could not open port 'COM42': FileNotFoundError(2, 'Nie można odnaleźć określonego"
        " pliku.', None, 2)": 2,
        "ClearCommError failed (PermissionError(13, 'Urządzenie nie rozpoznaje polecenia.',"
        " None, 22))": 22,
        "WriteFile failed (OSError(22, 'Urządzenie (1, 2) nie działa.', None, 1167))": 1167,
    }
    for message, code in cases.items():
        assert serial_logic.winerror_in(message) == code, message


def test_winerror_absent() -> None:
    for message in ("Write timeout", "Port must be configured before it can be used.", ""):
        assert serial_logic.winerror_in(message) is None, message
