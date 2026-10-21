"""The lines `zerknij doctor` prints, for tests that assert on rendered text.

`line` is exactly what `zerknij.doctor.print_checks` prints for one check: the mark (`✔` or `✘`),
the name, `: ` and the detail.
"""

from collections.abc import Iterable

from zerknij.core.checks import Check


def line(check: Check) -> str:
    mark = "✔" if check.ok else "✘"
    return f"{mark} {check.name}: {check.detail}"


def lines(checks: Iterable[Check]) -> list[str]:
    return [line(check) for check in checks]


def name(check: Check) -> str:
    """The name part of `line(check)`."""
    return check.name


def names(checks: Iterable[Check]) -> list[str]:
    return [name(check) for check in checks]
