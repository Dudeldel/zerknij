"""A fake `psutil` module for `platform.windows.stats`: plain values, never the real machine."""

from collections import namedtuple
from typing import Any

CpuTimes = namedtuple("CpuTimes", "user system idle interrupt dpc")
VirtualMemory = namedtuple("VirtualMemory", "total available percent used free")
SwapMemory = namedtuple("SwapMemory", "total used free percent sin sout")
DiskUsage = namedtuple("DiskUsage", "total used free percent")
NetCounters = namedtuple("NetCounters", "bytes_sent bytes_recv packets_sent packets_recv")


class Error(Exception):
    """`psutil.Error`."""


class FakePsutil:
    """Every field is a value, or an exception to raise from the matching call."""

    Error = Error

    def __init__(self) -> None:
        self.cpu: Any = CpuTimes(user=10.0, system=5.5, idle=80.25, interrupt=0.5, dpc=0.25)
        self.memory: Any = VirtualMemory(
            total=16_000, available=4_000, percent=75.0, used=12_000, free=4_000
        )
        self.swap: Any = SwapMemory(
            total=8_000, used=2_000, free=6_000, percent=25.0, sin=0, sout=0
        )
        self.disk: Any = DiskUsage(total=1_000, used=963, free=37, percent=96.3)
        self.net: Any = {}
        self.disk_paths: list[str] = []

    def _value(self, value: Any) -> Any:
        if isinstance(value, Exception):
            raise value
        return value

    def cpu_times(self) -> Any:
        return self._value(self.cpu)

    def virtual_memory(self) -> Any:
        return self._value(self.memory)

    def swap_memory(self) -> Any:
        return self._value(self.swap)

    def disk_usage(self, path: str) -> Any:
        self.disk_paths.append(path)
        return self._value(self.disk)

    def net_io_counters(self, pernic: bool = False) -> Any:
        assert pernic
        return self._value(self.net)
