"""Stand-in for `python -m esptool` (run as a script by `sys.executable`).

Usage: `fake_esptool.py <output file> <exit code> [hang]`. Writes the file's bytes to stdout as they
are (a fixture of esptool's output), then exits with the code; with `hang` it writes the first 20
lines and sleeps instead (a flash that never ends).
"""

import sys
import time
from pathlib import Path


def main() -> None:
    data = Path(sys.argv[1]).read_bytes()
    code = int(sys.argv[2])
    if sys.argv[3:] == ["hang"]:
        sys.stdout.buffer.write(b"".join(data.splitlines(keepends=True)[:20]))
        sys.stdout.buffer.flush()
        time.sleep(120)
    sys.stdout.buffer.write(data)
    sys.stdout.buffer.flush()
    sys.exit(code)


if __name__ == "__main__":
    main()
