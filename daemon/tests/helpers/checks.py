"""A check with an arbitrary name and detail, for tests that do not care about catalog texts.

A name that is not a catalog key renders as itself, and `check.message` renders its `message`.
"""

from zerknij.core.checks import Check


def stub_check(name: str, ok: bool, detail: str) -> Check:
    return Check(name, ok, "check.message", {"message": detail})
