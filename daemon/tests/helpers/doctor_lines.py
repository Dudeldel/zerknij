"""The lines `zerknij doctor` prints, for tests that assert on rendered text.

`line` is exactly what `zerknij.doctor.print_checks` prints for one check (Polish): the mark (`✔`
or `✘`), the name, `: `, the detail and, after one space, the hint when there is one.
"""

from collections.abc import Iterable

from zerknij.core.checks import Check, render_check
from zerknij.core.i18n import Message
from zerknij.doctor import format_line
from zerknij.i18n import load_texts
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

# The template module is not built in, but its checks are tested here too.
MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE)


def line(check: Check) -> str:
    return format_line(render_check(check, load_texts("pl", MODULES)))


def lines(checks: Iterable[Check]) -> list[str]:
    return [line(check) for check in checks]


def name(check: Check) -> str:
    """The name part of `line(check)`."""
    return render_check(check, load_texts("pl", MODULES)).name


def names(checks: Iterable[Check]) -> list[str]:
    return [name(check) for check in checks]


def text(message: Message) -> str:
    """A message as `line` renders its detail (Polish)."""
    return load_texts("pl").render(message)
