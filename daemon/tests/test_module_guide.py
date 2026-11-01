"""The module guide `docs/modules.md`: every path, command and name it mentions exists.

Inline code spans are checked as paths (`src/…`, `tests/…`, `protocol/…`, `docs/…` and
`config.example.yaml` against `daemon/`; `daemon/…` and `display/…` against the repo root), as
dotted `zerknij.…` names, as `ctx.<attr>` of `ModuleContext` and as `<Class>.<field>` of the core
module classes, as `zerknij …` commands of the CLI parser, and a bare identifier must occur in the
daemon's sources or tests or in `display/`. Shell blocks are checked command by command (from
`daemon/`, or from `display/` when the block starts with `# in display/`), Python blocks by
importing what they import. A span with a `<placeholder>` is skipped; a span with `*` must match
at least one file.
"""

import argparse
import ast
import dataclasses
import importlib
import re
import shlex
from collections.abc import Iterator
from pathlib import Path

import pytest

from zerknij.cli import build_parser
from zerknij.core import setup as setup_format
from zerknij.core.modules import (
    CommandSpec,
    EventSpec,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
)
from zerknij.core.sections import SectionSpec
from zerknij.core.setup import SetupContext, SetupSpec, StepOutcome, WaitStep
from zerknij.core.supervisor import SourceContext
from zerknij.i18n import core_catalog
from zerknij.settings.shapes import Shape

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
        SetupContext,
        SetupSpec,
        StepOutcome,
    )
}
# Programs the guide's shell blocks may run, by working directory.
PROGRAMS = {
    "daemon": frozenset({"uv", "cp", "rm", "git", "perl", "grep"}),
    "display": frozenset({"cmake", "ctest"}),
}
DISPLAY_BLOCK = "# in display/"
# Where a bare identifier span must occur, and what is not searched there.
IDENTIFIER_ROOTS = (DAEMON / "src", DAEMON / "tests", REPO / "display")
IDENTIFIER_SUFFIXES = frozenset({".py", ".c", ".h", ".json", ".txt", ".cmake"})
SKIPPED_DIRS = frozenset({"__pycache__", "_deps", "assets", "assets-src", "managed_components"})
IDENTIFIER = re.compile(r"[A-Za-z_]\w*")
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
        "custom_error",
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


def zerknij_problem(words: list[str]) -> str | None:
    """Why `zerknij <words>` is not a command of the CLI parser (walking its groups), or None."""
    command = " ".join(["zerknij", *words])
    parser = build_parser()
    for word in words:
        if word.startswith("<"):
            return None
        if word.startswith("-"):
            if word.split("=")[0] not in parser._option_string_actions:
                return f"{command}: unknown option {word}"
            continue
        sub = next((a for a in parser._actions if isinstance(a, argparse._SubParsersAction)), None)
        if sub is None:
            return None  # the command's own arguments
        if word not in sub.choices:
            return f"{command}: unknown command {word}"
        parser = sub.choices[word]
    if words == [] or any(
        isinstance(a, argparse._SubParsersAction) and a.required for a in parser._actions
    ):
        return f"{command}: incomplete command"
    return None


def identifiers() -> frozenset[str]:
    """Every identifier in the daemon's sources and tests and in `display/` (this file aside)."""
    found: set[str] = set()
    for root in IDENTIFIER_ROOTS:
        for path in root.rglob("*"):
            relative = path.relative_to(root).parts
            if (
                path.suffix not in IDENTIFIER_SUFFIXES
                or path == Path(__file__).resolve()
                or any(part in SKIPPED_DIRS or part.startswith("build") for part in relative)
                or not path.is_file()
            ):
                continue
            found.update(IDENTIFIER.findall(path.read_text(encoding="utf-8", errors="replace")))
    return frozenset(found)


def command_problems(line: str, cwd: str = "daemon") -> list[str]:
    words = shlex.split(line, comments=True)
    if not words:
        return []
    problems: list[str] = []
    if words[0] not in PROGRAMS[cwd]:
        problems.append(f"{line}: unknown program {words[0]} in {cwd}/")
    if words[:2] == ["uv", "run"]:
        tool = words[2] if len(words) > 2 else ""
        if tool not in UV_TOOLS:
            problems.append(f"{line}: unknown tool {tool}")
        if tool == "zerknij":
            args = words[3:]
            if ">" in args:
                args = args[: args.index(">")]
            problem = zerknij_problem(args)
            if problem is not None:
                problems.append(problem)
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
    known: frozenset[str] | None = None
    for span in inline_spans(text):
        if is_path(span):
            paths += 1
            problem = path_problem(span)
        elif span.startswith("zerknij."):
            problem = dotted_problem(span)
        elif span.startswith("zerknij "):
            problem = zerknij_problem(span.split()[1:])
        elif IDENTIFIER.fullmatch(span):
            known = identifiers() if known is None else known
            problem = None if span in known else f"{span}: not in the code"
        else:
            problem = attribute_problem(span)
        if problem is not None:
            problems.append(problem)
    for language, body in fenced_blocks(text):
        if language in {"sh", "bash"}:
            lines = body.splitlines()
            cwd = "display" if lines and lines[0] == DISPLAY_BLOCK else "daemon"
            for line in lines:
                problems += command_problems(line, cwd)
        elif language == "python":
            problems += import_problems(body)[1]
    return problems, paths


@pytest.fixture(scope="module")
def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


@pytest.mark.linux_only  # imports every module the guide names, among them `zerknij.platform.linux`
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
    assert numbers == list(range(1, 15))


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


def test_config_section_and_template_list_the_settings_shapes(guide: str) -> None:
    section = guide.split("## 3. ", 1)[1].split("\n## 4. ", 1)[0]
    template = (DAEMON / "src/zerknij/modules/_template/config.py").read_text(encoding="utf-8")
    template_doc = ast.get_docstring(ast.parse(template)) or ""
    for text in (section, template_doc):
        listed = set(inline_spans(text))
        assert [shape.value for shape in Shape if shape.value not in listed] == []


# --- the checker itself ---


def test_setup_section_names_every_step_kind(guide: str) -> None:
    section = guide.split("## 10. ", 1)[1].split("\n## 11. ", 1)[0]
    assert "must stay `None`" not in section
    kinds = {
        cls.__name__
        for cls in vars(setup_format).values()
        if isinstance(cls, type) and cls.__name__.endswith("Step") and hasattr(cls, "kind")
    }
    assert WaitStep.__name__ in kinds and len(kinds) == 8
    assert [name for name in sorted(kinds) if f"`{name}(" not in section] == []
    for field in dataclasses.fields(SetupContext):
        assert f"`SetupContext.{field.name}`" in section or field.name == "owner", field.name


def test_doctor_section_shows_the_coded_form_with_existing_keys(guide: str) -> None:
    section = guide.split("## 9. ", 1)[1].split("\n## 10. ", 1)[0]
    assert "Check.plain" not in section
    core = core_catalog("pl")
    keys = [span for span in inline_spans(section) if re.fullmatch(r"check\.[a-z_]+", span)]
    assert keys
    assert [key for key in keys if key not in core] == []


def test_checker_reports_what_does_not_exist() -> None:
    text = "\n".join(
        [
            "`src/zerknij/core/modules.py` `src/zerknij/nope.py` `src/zerknij/modules/<id>/`",
            "`display/src/ui/scr_*.c` `display/src/ui/nope_*.c` `display/src/model/ds_topics.*`",
            "`tests/test_protocol_samples.py::test_samples_exist` `tests/test_app.py::nope`",
            "`zerknij.core.modules.ServiceKey` `zerknij.core.nope` `zerknij.modules.NOPE`",
            "`ctx.mask` `ctx.nope` `TopicSpec.lock` `TopicSpec.nope` `config.yaml`",
            "`announce_new_items` `DS_T_DISCORD` `nope_identifier_xyz`",
            "`zerknij doctor --discover-repos` `zerknij auth google` `zerknij auth`",
            "`zerknij auth nope` `zerknij doctor --nope` `zerknij state <topic>`",
            "```sh",
            "uv run zerknij schema > protocol/schema.json",
            "uv run zerknij nope",
            "uv run pytest tests/modules/<id> tests/nope.py -q",
            "make all",
            "rm -rf src/zerknij/modules/<id>/__pycache__",
            "```",
            "```sh",
            "# in display/",
            "ctest --test-dir build-host --output-on-failure",
            "uv run pytest -q",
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
        "nope_identifier_xyz: not in the code",
        "zerknij auth: incomplete command",
        "zerknij auth nope: unknown command nope",
        "zerknij doctor --nope: unknown option --nope",
        "zerknij nope: unknown command nope",
        "tests/nope.py: does not exist",
        "make all: unknown program make in daemon/",
        "uv run pytest -q: unknown program uv in display/",
        "zerknij.modules has no NOPE",
    ]
