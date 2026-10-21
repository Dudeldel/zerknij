"""Check and message codes in `src/` are string literals, and each has a text in both languages.

An AST scan of every file under `src/zerknij`: the `name`, `code` and `hint_code` of `Check(...)`,
the name of `Check.from_message(...)` and the code of `Message(...)` must be literals found in the
catalogs of the file's own module (files under `modules/<package>/`) or of the core. `Check.plain`
and the renderers (`core/checks.py`, `core/i18n.py`) build codes from variables by design.
"""

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import zerknij
from zerknij.core.i18n import LANGUAGES
from zerknij.i18n import core_catalog, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

SRC = Path(zerknij.__file__).parent
# The renderers read codes from data.
EXEMPT = {SRC / "core" / "checks.py", SRC / "core" / "i18n.py"}
MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE)

Site = tuple[Path, int, str, ast.expr]


def _callee(node: ast.Call) -> str | None:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        return f"{func.value.id}.{func.attr}"
    return None


def _argument(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
    if len(node.args) > position and not isinstance(node.args[position], ast.Starred):
        return node.args[position]
    return next((kw.value for kw in node.keywords if kw.arg == keyword), None)


def _sites() -> Iterator[Site]:
    """Every expression that must be a catalog code: (file, line, what, expression)."""
    for path in sorted(SRC.rglob("*.py")):
        if path in EXEMPT:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), str(path))):
            if not isinstance(node, ast.Call):
                continue
            callee = _callee(node)
            wanted: list[tuple[str, int, str]] = []
            if callee == "Check":
                wanted = [("name", 0, "name"), ("code", 2, "code"), ("hint_code", 4, "hint_code")]
            elif callee == "Check.from_message":
                wanted = [("name", 0, "name")]
            elif callee == "Message":
                wanted = [("code", 0, "code")]
            for what, position, keyword in wanted:
                expr = _argument(node, position, keyword)
                if expr is not None and not (
                    what == "hint_code" and isinstance(expr, ast.Constant) and expr.value is None
                ):
                    yield path, node.lineno, f"{callee} {what}", expr


def _catalogs(path: Path) -> list[dict[str, dict[str, str]]]:
    """Catalogs (by language) a file may use: the core's, and its module's when it has one."""
    found = [{language: core_catalog(language) for language in LANGUAGES}]
    for module in MODULES:
        if path.is_relative_to(SRC / "modules" / module.package.rsplit(".", 1)[-1]):
            found.append({language: module_catalog(module, language) for language in LANGUAGES})
    return found


def test_scan_finds_the_call_sites() -> None:
    kinds = {what for _, _, what, _ in _sites()}
    assert {"Check name", "Check code"} <= kinds


def test_codes_are_literals() -> None:
    bad = [
        f"{path.relative_to(SRC)}:{line} {what}: {ast.unparse(expr)}"
        for path, line, what, expr in _sites()
        if not (isinstance(expr, ast.Constant) and isinstance(expr.value, str))
    ]
    assert bad == []


def test_every_literal_check_code_has_both_texts() -> None:
    missing: list[str] = []
    for path, line, what, expr in _sites():
        if not (isinstance(expr, ast.Constant) and isinstance(expr.value, str)):
            continue  # reported by test_codes_are_literals
        key: Any = expr.value
        catalogs = _catalogs(path)
        for language in LANGUAGES:
            if not any(key in catalog[language] for catalog in catalogs):
                missing.append(f"{path.relative_to(SRC)}:{line} {what}: {key!r} lacks {language}")
    assert missing == []


@pytest.mark.parametrize("language", LANGUAGES)
def test_check_texts_are_written_in_the_language(language: str) -> None:
    """Every core `check*`/`disabled.` text exists and is not blank."""
    catalog = core_catalog(language)  # type: ignore[arg-type]
    for key, text in catalog.items():
        if key.startswith(("check.", "check_name.", "disabled.")):
            assert text.strip(), key
