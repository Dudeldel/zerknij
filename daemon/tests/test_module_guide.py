"""The module guide `docs/modules.md`: every path, command and name it mentions exists.

Inline code spans are checked as paths (`src/…`, `tests/…`, `protocol/…`, `docs/…` and
`config.example.yaml` against `daemon/`; `daemon/…` and `display/…` against the repo root), as
dotted `zerknij.…` names, as `ctx.<attr>` of `ModuleContext` and as `<Class>.<field>` of the core
module classes. Shell blocks are checked command by command, Python blocks by importing what they
import. A span with a `<placeholder>` is skipped; a span with `*` must match at least one file.
"""

import ast
import dataclasses
import importlib
import re
import shlex
from collections.abc import Iterator
from pathlib import Path

import pytest

from zerknij.cli import build_parser
from zerknij.core.modules import (
    CommandSpec,
    EventSpec,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
)
from zerknij.core.sections import SectionSpec
from zerknij.core.supervisor import SourceContext

DAEMON = Path(__file__).resolve().parents[1]
REPO = DAEMON.parent
GUIDE = DAEMON / "docs" / "modules.md"

DAEMON_PREFIXES = ("src/", "tests/", "protocol/", "docs/")
DAEMON_FILES = frozenset({"config.example.yaml", "pyproject.toml"})
REPO_PREFIXES = ("daemon/", "display/")

# Classes whose `<Class>.<field>` spans are checked.
CLASSES: dict[str, type] = {
    cls.__name__: cls
    for cls in (
        Module,
        ModuleContext,
        ModuleParts,
        TopicSpec,
        EventSpec,
        CommandSpec,
        SectionSpec,
        SourceContext,
    )
}
# Programs the guide's shell blocks may run (from `daemon/`).
PROGRAMS = frozenset({"uv", "cp", "git", "perl", "grep"})
UV_TOOLS = frozenset({"pytest", "mypy", "ruff", "zerknij"})

# Names the guide must show with the module they are imported from.
REQUIRED_NAMES = frozenset(
    {
        "BUILTIN_MODULES",
        "TEMPLATE_MODULE",
        "SectionSpec",
        "SecretsModel",
        "TopicSpec",
        "ServiceKey",
        "CommandSpec",
        "ModuleContext",
        "ModuleParts",
    }
)

FENCE = re.compile(r"^```(\w*)\n(.*?)^```", re.MULTILINE | re.DOTALL)
SPAN = re.compile(r"`([^`\n]+)`")


def fenced_blocks(text: str) -> Iterator[tuple[str, str]]:
    for match in FENCE.finditer(text):
        yield match.group(1), match.group(2)


def inline_spans(text: str) -> list[str]:
    return SPAN.findall(FENCE.sub("", text))


def is_path(span: str) -> bool:
    return not any(c.isspace() for c in span) and (
        span.startswith(DAEMON_PREFIXES + REPO_PREFIXES) or span in DAEMON_FILES
    )


def path_problem(span: str) -> str | None:
    """Why the path span does not exist, or None (also for a skipped placeholder)."""
    path, _, function = span.partition("::")
    if "<" in path:
        return None
    root = REPO if path.startswith(REPO_PREFIXES) else DAEMON
    if "*" in path:
        if not list(root.glob(path.rstrip("/"))):
            return f"{span}: matches nothing"
        return None
    target = root / path
    if not target.exists():
        return f"{span}: does not exist"
    if path.endswith("/") and not target.is_dir():
        return f"{span}: not a directory"
    if function and not re.search(
        rf"^(async )?def {re.escape(function)}\b", target.read_text(encoding="utf-8"), re.MULTILINE
    ):
        return f"{span}: no function {function}"
    return None


def dotted_problem(span: str) -> str | None:
    """Why a `zerknij.…` span is neither a module nor a module attribute, or None."""
    name = span.removesuffix("()")
    try:
        importlib.import_module(name)
        return None
    except ModuleNotFoundError:
        pass
    parent, _, attr = name.rpartition(".")
    try:
        module = importlib.import_module(parent)
    except ModuleNotFoundError:
        return f"{span}: no module {parent}"
    return None if hasattr(module, attr) else f"{span}: {parent} has no {attr}"


def has_field(cls: type, name: str) -> bool:
    if dataclasses.is_dataclass(cls) and name in {f.name for f in dataclasses.fields(cls)}:
        return True
    return hasattr(cls, name)


def attribute_problem(span: str) -> str | None:
    """Why a `ctx.<attr>` or `<Class>.<field>` span names nothing, or None (also for others)."""
    match = re.fullmatch(r"(\w+)\.(\w+)(\(.*\))?", span)
    if match is None:
        return None
    owner, name = match.group(1), match.group(2)
    cls = ModuleContext if owner == "ctx" else CLASSES.get(owner)
    if cls is None or has_field(cls, name):
        return None
    return f"{span}: {cls.__name__} has no {name}"


def subcommands() -> set[str]:
    parser = build_parser()
    action = next(a for a in parser._actions if a.dest == "command")
    assert isinstance(action.choices, dict)
    return set(action.choices)


def command_problems(line: str, known: set[str]) -> list[str]:
    words = shlex.split(line, comments=True)
    if not words:
        return []
    problems: list[str] = []
    if words[0] not in PROGRAMS:
        problems.append(f"{line}: unknown program {words[0]}")
    if words[:2] == ["uv", "run"]:
        tool = words[2] if len(words) > 2 else ""
        if tool not in UV_TOOLS:
            problems.append(f"{line}: unknown tool {tool}")
        if tool == "zerknij" and (len(words) < 4 or words[3] not in known):
            problems.append(f"{line}: unknown zerknij command")
    for word in words[1:]:
        if word in {">", "|"}:
            break
        if is_path(word):
            problem = path_problem(word)
            if problem is not None:
                problems.append(problem)
    return problems


def import_problems(source: str) -> tuple[set[str], list[str]]:
    """Names a Python block imports and the imports that fail."""
    names: set[str] = set()
    problems: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            try:
                module = importlib.import_module(node.module)
            except ModuleNotFoundError:
                problems.append(f"no module {node.module}")
                continue
            for alias in node.names:
                if hasattr(module, alias.name):
                    names.add(alias.name)
                else:
                    problems.append(f"{node.module} has no {alias.name}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                try:
                    importlib.import_module(alias.name)
                except ModuleNotFoundError:
                    problems.append(f"no module {alias.name}")
    return names, problems


def guide_problems(text: str) -> tuple[list[str], int]:
    """Every problem in the guide's text, and how many paths it checked."""
    problems: list[str] = []
    paths = 0
    for span in inline_spans(text):
        if is_path(span):
            paths += 1
            problem = path_problem(span)
        elif span.startswith("zerknij."):
            problem = dotted_problem(span)
        else:
            problem = attribute_problem(span)
        if problem is not None:
            problems.append(problem)
    known = subcommands()
    for language, body in fenced_blocks(text):
        if language in {"sh", "bash"}:
            for line in body.splitlines():
                problems += command_problems(line, known)
        elif language == "python":
            problems += import_problems(body)[1]
    return problems, paths


@pytest.fixture(scope="module")
def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def test_every_path_command_and_name_exists(guide: str) -> None:
    problems, paths = guide_problems(guide)
    assert problems == []
    assert paths >= 30  # the guide points at the code; a parser that finds nothing would pass


def test_core_names_are_imported_from_where_the_guide_says(guide: str) -> None:
    names: set[str] = set()
    for language, body in fenced_blocks(guide):
        if language == "python":
            names |= import_problems(body)[0]
    assert REQUIRED_NAMES <= names


def test_sections_are_numbered_in_order(guide: str) -> None:
    numbers = [int(n) for n in re.findall(r"^## (\d+)\. ", guide, re.MULTILINE)]
    assert numbers == list(range(1, 14))


@pytest.mark.parametrize(
    ("claude_md", "link"),
    [
        (REPO / "CLAUDE.md", "daemon/docs/modules.md"),
        (DAEMON / "CLAUDE.md", "docs/modules.md"),
        (REPO / "display" / "CLAUDE.md", "../daemon/docs/modules.md"),
    ],
    ids=["root", "daemon", "display"],
)
def test_claude_md_links_the_guide(claude_md: Path, link: str) -> None:
    assert f"`{link}`" in claude_md.read_text(encoding="utf-8")


# --- the checker itself ---


def test_checker_reports_what_does_not_exist() -> None:
    text = "\n".join(
        [
            "`src/zerknij/core/modules.py` `src/zerknij/nope.py` `src/zerknij/modules/<id>/`",
            "`display/src/ui/scr_*.c` `display/src/ui/nope_*.c` `display/src/model/ds_topics.*`",
            "`tests/test_protocol_samples.py::test_samples_exist` `tests/test_app.py::nope`",
            "`zerknij.core.modules.ServiceKey` `zerknij.core.nope` `zerknij.modules.NOPE`",
            "`ctx.mask` `ctx.nope` `TopicSpec.lock` `TopicSpec.nope` `config.yaml`",
            "```sh",
            "uv run zerknij schema > protocol/schema.json",
            "uv run zerknij nope",
            "uv run pytest tests/modules/<id> tests/nope.py -q",
            "make all",
            "```",
            "```python",
            "from zerknij.modules import BUILTIN_MODULES, NOPE",
            "```",
        ]
    )
    problems, paths = guide_problems(text)
    assert paths == 8
    assert problems == [
        "src/zerknij/nope.py: does not exist",
        "display/src/ui/nope_*.c: matches nothing",
        "tests/test_app.py::nope: no function nope",
        "zerknij.core.nope: zerknij.core has no nope",
        "zerknij.modules.NOPE: zerknij.modules has no NOPE",
        "ctx.nope: ModuleContext has no nope",
        "TopicSpec.nope: TopicSpec has no nope",
        "uv run zerknij nope: unknown zerknij command",
        "tests/nope.py: does not exist",
        "make all: unknown program make",
        "zerknij.modules has no NOPE",
    ]
