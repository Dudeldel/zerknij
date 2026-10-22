"""Check and message codes in `src/` are string literals, and each has a text in both languages.

An AST scan of every file under `src/zerknij`: the `name`, `code` and `hint_code` of `Check(...)`,
the name of `Check.from_message(...)` and the code of `Message(...)` must be literals found in the
catalogs of the file's own module (files under `modules/<package>/`) or of the core. The renderers
(`core/checks.py`, `core/i18n.py`) build codes from variables by design. A bare name is allowed when
it is a module-level constant holding a string literal, defined in the file or imported from
zerknij (`DISCOVERY_NAME`); its key is looked up in the catalogs of the module that defines it.
The wizard engine names a step's line by the step's title key, from the wizard's data
(`DATA_NAMES`; `tests/test_i18n_catalogs.py::test_every_wizard_step_has_texts` checks those keys).
"""

import ast
import importlib
from collections import Counter
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import pytest

import zerknij
from zerknij.core.checks import Check
from zerknij.core.i18n import LANGUAGES
from zerknij.i18n import core_catalog, module_catalog
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

SRC = Path(zerknij.__file__).parent
# The renderers read codes from data.
EXEMPT = {SRC / "core" / "checks.py", SRC / "core" / "i18n.py"}
# Files whose check names (only those) come from data.
DATA_NAMES = {SRC / "settings" / "wizard.py"}
MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE)

Site = tuple[Path, int, str, ast.expr]


def _zerknij_names(tree: ast.Module) -> dict[str, str]:
    """Local names bound by an import from zerknij (not `dbus_fast.Message`), to what they name."""
    names: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "zerknij":
            for alias in node.names:
                names[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] == "zerknij":
                    names[alias.asname or alias.name.split(".")[0]] = alias.name
    return names


def _callee(node: ast.Call, imported: dict[str, str]) -> str | None:
    """`Check`, `Check.from_message` or `Message` of zerknij, however imported; else None."""
    func = node.func
    if isinstance(func, ast.Name):
        origin = imported.get(func.id)
        return origin if origin in ("Check", "Message") else None
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        base, attr = func.value.id, func.attr
        if base in imported and attr in ("Check", "Message"):  # `i18n.Message(...)`
            return attr
        if imported.get(base) == "Check" and attr == "from_message":
            return "Check.from_message"
    return None


def _argument(node: ast.Call, position: int, keyword: str) -> ast.expr | None:
    if len(node.args) > position and not isinstance(node.args[position], ast.Starred):
        return node.args[position]
    return next((kw.value for kw in node.keywords if kw.arg == keyword), None)


def _binding_counts(tree: ast.Module) -> Counter[str]:
    """How often each name is bound anywhere in the file: stores (assignments, `+=`, annotated
    ones, loop and `with` targets, `:=`), imports, definitions, parameters and `except ... as`.
    """
    counts: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store | ast.Del):
            counts[node.id] += 1
        elif isinstance(node, ast.alias):
            counts[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            counts[node.name] += 1
        elif isinstance(node, ast.arg):
            counts[node.arg] += 1
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            counts[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            counts[node.rest] += 1
    return counts


def _constants_in(path: Path, source: str) -> dict[str, tuple[Path, str]]:
    """String constants of a file, with the file whose module owns each.

    A name counts only when it is bound exactly once in the whole file: at module level, either by
    `NAME = "literal"` or by an import from zerknij of a `str`. Anything else (`X = "a" + "b"`, a
    second assignment, `global X` in a function, `X += ...`) is not a constant.
    """
    tree = ast.parse(source, str(path))
    counts = _binding_counts(tree)
    found: dict[str, tuple[Path, str]] = {}
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "zerknij":
            module = importlib.import_module(node.module or "")
            for alias in node.names:
                value = getattr(module, alias.name, None)
                if isinstance(value, str) and module.__file__ is not None:
                    # A package re-exports it: the module catalog of the package owns the key.
                    found[alias.asname or alias.name] = (Path(module.__file__), value)
        elif (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            found[node.targets[0].id] = (path, node.value.value)
    return {name: home for name, home in found.items() if counts[name] == 1}


@cache
def _constants(path: Path) -> dict[str, tuple[Path, str]]:
    return _constants_in(path, path.read_text(encoding="utf-8"))


def _literal(path: Path, expr: ast.expr) -> tuple[Path, str] | None:
    """The key an expression names (and the file whose module owns it), or None."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return path, expr.value
    if isinstance(expr, ast.Name) and expr.id.isupper():
        return _constants(path).get(expr.id)
    return None


def _scan(path: Path, source: str) -> Iterator[Site]:
    """Every expression that must be a catalog code: (file, line, what, expression)."""
    tree = ast.parse(source, str(path))
    imported = _zerknij_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _callee(node, imported)
        if callee is None:
            continue
        # `*args` and `**kwargs` hide the code from this scan.
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(
            kw.arg is None for kw in node.keywords
        ):
            yield path, node.lineno, f"{callee} unpacked arguments", node
        wanted: list[tuple[str, int, str]] = []
        if callee == "Check":
            wanted = [("name", 0, "name"), ("code", 2, "code"), ("hint_code", 4, "hint_code")]
        elif callee == "Check.from_message":
            wanted = [("name", 0, "name")]
        elif callee == "Message":
            wanted = [("code", 0, "code")]
        for what, position, keyword in wanted:
            if what == "name" and path in DATA_NAMES:
                continue
            expr = _argument(node, position, keyword)
            if expr is not None and not (
                what == "hint_code" and isinstance(expr, ast.Constant) and expr.value is None
            ):
                yield path, node.lineno, f"{callee} {what}", expr


def _sites() -> Iterator[Site]:
    for path in sorted(SRC.rglob("*.py")):
        if path not in EXEMPT:
            yield from _scan(path, path.read_text(encoding="utf-8"))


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
        if _literal(path, expr) is None
    ]
    assert bad == []


def test_every_literal_check_code_has_both_texts() -> None:
    missing: list[str] = []
    for path, line, what, expr in _sites():
        found = _literal(path, expr)
        if found is None:
            continue  # reported by test_codes_are_literals
        home, key = found
        catalogs = _catalogs(path) + ([] if home == path else _catalogs(home))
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


def test_scan_flags_variables_unpacking_and_aliases_but_not_dbus_messages() -> None:
    source = (
        "from dbus_fast import Message\n"
        "from zerknij.core import i18n\n"
        "from zerknij.core.checks import Check as C\n"
        "Message(var)\n"
        "i18n.Message(var)\n"
        "C('check_name.x', True, var)\n"
        "C(*args)\n"
        "i18n.Message(**kw)\n"
        "C.from_message('check_name.x', True, m)\n"
    )
    found = [(line, what) for _, line, what, _ in _scan(Path("x.py"), source)]
    assert found == [
        (5, "Message code"),
        (6, "Check name"),
        (6, "Check code"),
        (7, "Check unpacked arguments"),
        (8, "Message unpacked arguments"),
        (9, "Check.from_message name"),
    ]


def test_constant_names_resolve_to_their_keys_but_variables_do_not() -> None:
    checks = SRC / "modules" / "atlassian" / "checks.py"
    tree = ast.parse("Check(DISCOVERY_NAME, True, 'x')\nCheck(name, True, 'x')\n")
    constant, variable = (call.args[0] for call in ast.walk(tree) if isinstance(call, ast.Call))
    assert _literal(checks, constant) == (checks, "atlassian.check_name.repo_discovery")
    assert _literal(checks, variable) is None


@pytest.mark.parametrize(
    ("source", "accepted"),
    [
        ('X = "a"\n', True),
        ('X = "a" + "b"\n', False),
        ('X = "a"\nX = "b"\n', False),
        ('X = "a"\ndef f():\n    global X\n    X = "b"\n', False),
        ('X = "a"\nX += "b"\n', False),
        ('X = "a"\nX: str = "b"\n', False),
        ('X = "a"\nfor X in "b":\n    pass\n', False),
        ('X = "a"\ndef f(X):\n    return X\n', False),
        ('X = "a"\ndef X():\n    pass\n', False),
        ("X = 1\n", False),
    ],
)
def test_a_constant_is_bound_once_to_a_string_literal(source: str, accepted: bool) -> None:
    path = Path("x.py")
    assert ("X" in _constants_in(path, source)) is accepted


def test_no_plain_checks_left() -> None:
    """`Check.plain` and its transitional catalog keys are gone."""
    assert not hasattr(Check, "plain")
    for language in LANGUAGES:
        catalog = core_catalog(language)
        assert "check.plain" not in catalog
        assert "check_name.plain" not in catalog
    found = [
        f"{path.relative_to(SRC.parent.parent)}:{node.lineno}"
        for root in (SRC, Path(__file__).parent)
        for path in sorted(root.rglob("*.py"))
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute)
        and node.attr == "plain"
        and isinstance(node.value, ast.Name)
        and node.value.id == "Check"
    ]
    assert found == []
