"""Stand-in for a guarded program on Windows: a note on stderr and exit code 97.

`tests/helpers/guards_windows.py` runs `python guard_program.py <name>` instead of the program,
the same contract as the fake scripts of the Linux guard.
"""

import sys

if __name__ == "__main__":
    print(f"zerknij-test-guard: {sys.argv[1]}", file=sys.stderr)
    sys.exit(97)
