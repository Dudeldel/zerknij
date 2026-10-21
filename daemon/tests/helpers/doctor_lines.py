"""The lines `zerknij doctor` prints, for tests that assert on rendered text.

`line` is exactly what `zerknij.doctor.print_checks` prints for one check (Polish): the mark (`✔`
or `✘`), the name, `: `, the detail and, after one space, the hint when there is one.
"""

from collections.abc import Iterable

from zerknij.core.checks import Check, render_check
from zerknij.doctor import format_line
from zerknij.i18n import load_texts


def line(check: Check) -> str:
    return format_line(render_check(check, load_texts("pl")))


def lines(checks: Iterable[Check]) -> list[str]:
    return [line(check) for check in checks]


def name(check: Check) -> str:
    """The name part of `line(check)`."""
    return render_check(check, load_texts("pl")).name


def names(checks: Iterable[Check]) -> list[str]:
    return [name(check) for check in checks]
