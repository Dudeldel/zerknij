"""Boot-relative monotonic clock: `time.monotonic()`, which counts sleep time on Windows."""

import time


def boot_monotonic() -> float:
    return time.monotonic()
