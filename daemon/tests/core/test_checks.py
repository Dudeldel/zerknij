"""`Check` as a catalog code with parameters, and its rendering."""

import pytest

from zerknij.core.checks import Check, CheckLine, render_check
from zerknij.core.i18n import Message, Texts
from zerknij.doctor import print_checks
from zerknij.i18n import load_texts

TEXTS = Texts(
    "pl",
    {
        "check_name.thing": "rzecz {id}",
        "check_name.fixed": "stała",
        "check.found": "znaleziono {count} w {where|/}",
        "check.broken": "zepsute",
        "check.fix": "napraw: {step}",
        "check.yes": "tak",
    },
)


def test_render_detail_and_name_params() -> None:
    check = Check(
        "check_name.thing",
        True,
        "check.found",
        {"count": 3, "where": ["a", Message("check.yes")]},
        name_params={"id": "x1"},
    )
    assert render_check(check, TEXTS) == CheckLine("rzecz x1", True, "znaleziono 3 w a/tak", None)


def test_hint_joins_with_one_space(capsys: pytest.CaptureFixture[str]) -> None:
    broken = Check(
        "check_name.fixed",
        False,
        "check.broken",
        hint_code="check.fix",
        hint_params={"step": "uruchom"},
    )
    fine = Check("check_name.fixed", True, "check.broken")
    assert render_check(broken, TEXTS).hint == "napraw: uruchom"
    assert render_check(fine, TEXTS).hint is None
    assert print_checks([broken, fine], TEXTS) == 1
    assert capsys.readouterr().out == "✘ stała: zepsute napraw: uruchom\n✔ stała: zepsute\n"


def test_plain_renders_its_text() -> None:
    check = Check.plain("pogoda: {x}", False, "Open-Meteo: HTTP 503 {braces}")
    assert render_check(check, load_texts("pl")) == CheckLine(
        "pogoda: {x}", False, "Open-Meteo: HTTP 503 {braces}", None
    )
    assert render_check(check, load_texts("en")).detail == "Open-Meteo: HTTP 503 {braces}"


def test_from_message_keeps_the_message_code_and_parameters() -> None:
    message = Message("check.found", {"count": 2, "where": "tu"})
    check = Check.from_message("check_name.thing", True, message, name_params={"id": "7"})
    assert (check.code, dict(check.params)) == ("check.found", {"count": 2, "where": "tu"})
    assert render_check(check, TEXTS).detail == "znaleziono 2 w tu"


def test_check_copies_its_parameters_and_is_not_hashable() -> None:
    where = ["a", "b"]
    params = {"count": 1, "where": where}
    check = Check("check_name.fixed", True, "check.found", params)
    where.append("c")
    params["count"] = 2
    assert render_check(check, TEXTS).detail == "znaleziono 1 w a/b"
    assert isinstance(check.params, dict) and check.params["where"] == ("a", "b")
    with pytest.raises(TypeError):
        hash(check)
