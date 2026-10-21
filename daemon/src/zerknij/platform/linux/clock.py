"""Boot-relative monotonic clock: `CLOCK_BOOTTIME`."""

import sys

assert sys.platform == "linux"

import time


def boot_monotonic() -> float:
    # CLOCK_BOOTTIME also counts sleep time: the "once per 5 s" limit (spec §11) is wall-clock
    # time, so a refresh after wake-up is not lost.
    return time.clock_gettime(time.CLOCK_BOOTTIME)
