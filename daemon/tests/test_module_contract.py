"""Contract of the module registry: valid manifests, services that resolve, one catalog, and
modules that import only the core, `contracts` and neutral `platform` (spec: module contract).

The checks run over `BUILTIN_MODULES` plus sample modules, so they have something to check
before the first integration becomes a module. The lock policy of non-hidden topics is pinned
in `tests/core/test_privacy.py` only.
"""

import ast
import dataclasses
import importlib
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from tests.helpers.sample_modules import sample_module
from zerknij.catalog import full_catalog
from zerknij.core.modules import EventSpec, Module, ServiceKey, TopicSpec
from zerknij.modules import BUILTIN_MODULES

MODULES_DIR = Path(__file__).resolve().parents[1] / "src" / "zerknij" / "modules"

OPENER: ServiceKey[object] = ServiceKey("SampleOpener")


class SampleTopicData(BaseModel):
    items: list[str]


SAMPLE_MODULES: tuple[Module[Any, Any], ...] = (
    sample_module(
        "sample_provider",
        topics=[TopicSpec("sample_provider", SampleTopicData)],
        provides=[OPENER],
    ),
    dataclasses.replace(
        sample_module(
            "sample_consumer",
            topics=[
                TopicSpec(
                    "sample_consumer",
                    SampleTopicData,
                    lock="counter",
                    count=lambda data: len(data["items"]),
                )
            ],
            requires=[OPENER],
        ),
        events=(EventSpec("sample_consumer.ping", frozenset({"id"})),),
    ),
)

MODULES = (*BUILTIN_MODULES, *SAMPLE_MODULES)


def _ids(modules: tuple[Module[Any, Any], ...]) -> list[str]:
    return [module.id for module in modules]


def _resolves_to(model: type[BaseModel]) -> bool:
    return getattr(importlib.import_module(model.__module__), model.__qualname__, None) is model


@pytest.mark.parametrize("module", MODULES, ids=_ids(MODULES))
def test_module_manifest_is_valid(module: Module[Any, Any]) -> None:
    dataclasses.replace(module)  # runs the `Module` validation again
    assert issubclass(module.section.model, BaseModel)
    assert _resolves_to(module.section.model)
    if module.section.secrets_model is not None:
        assert _resolves_to(module.section.secrets_model)
    for topic in module.topics:
        assert _resolves_to(topic.model), topic.name


def test_module_ids_are_unique() -> None:
    ids = _ids(MODULES)
    assert len(set(ids)) == len(ids)


def test_every_service_has_one_provider() -> None:
    providers: dict[ServiceKey[Any], str] = {}
    for module in MODULES:
        for key in module.provides:
            assert key not in providers, f"{key.name}: {providers[key]} and {module.id}"
            providers[key] = module.id
    for module in MODULES:
        for key in module.requires:
            assert key in providers, f"{module.id} requires {key.name} without a provider"


def test_services_have_no_cycles() -> None:
    providers = {key: module.id for module in MODULES for key in module.provides}
    deps = {
        module.id: {
            providers[key]
            for key in (*module.requires, *module.optional_requires)
            if key in providers
        }
        for module in MODULES
    }
    done: set[str] = set()
    while len(done) < len(deps):
        ready = {id for id, needs in deps.items() if id not in done and needs <= done}
        assert ready, f"service cycle among {sorted(set(deps) - done)}"
        done |= ready


def test_full_catalog_has_no_duplicates() -> None:
    assert full_catalog().topics.keys() == full_catalog(BUILTIN_MODULES).topics.keys()
    catalog = full_catalog(MODULES)  # `ValueError` on a topic or event declared twice
    for module in MODULES:
        assert {topic.name for topic in module.topics} <= catalog.topics.keys()


# Imports a module's files may make: the core, the shared contracts, neutral platform modules and
# their own package. Imports from outside `zerknij` (stdlib, third-party) are not restricted.
ALLOWED_PACKAGES = ("zerknij.core", "zerknij.contracts", "zerknij.platform")
LINUX_PACKAGE = "zerknij.platform.linux"
# What `from zerknij.platform import …` may name: the types and the neutral submodules.
PLATFORM_NEUTRAL_NAMES = frozenset({"Capability", "Platform"}) | {
    path.stem for path in (MODULES_DIR.parent / "platform").glob("*.py") if path.stem != "__init__"
}


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


def import_violations(source: str, package: str) -> set[str]:
    """Forbidden imports in one file of a module; `package` is the file's own package
    (`zerknij.modules.<id>` or a subpackage of it).
    """
    own = ".".join(package.split(".")[:3])  # zerknij.modules.<id>
    found: set[str] = set()

    def check(name: str, imported: list[str]) -> None:
        if not _is_under(name, "zerknij") or _is_under(name, own):
            return
        if _is_under(name, LINUX_PACKAGE) or (name == "zerknij.platform" and "linux" in imported):
            found.add(LINUX_PACKAGE)
        elif name == "zerknij.platform":
            # The package also exports the Linux factories; a module gets its platform from
            # `ctx.platform`.
            found.update(
                f"{name}.{item}" for item in imported if item not in PLATFORM_NEUTRAL_NAMES
            )
        elif not any(_is_under(name, allowed) for allowed in ALLOWED_PACKAGES):
            found.add(name)

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                check(alias.name, [])
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level == 0:
                check(node.module or "", names)
                continue
            parts = package.split(".")
            if node.level - 1 >= len(parts):
                found.add("." * node.level + (node.module or ""))
                continue
            base = parts[: len(parts) - (node.level - 1)]
            name = ".".join(base + ([node.module] if node.module else []))
            if node.module is None:
                for alias in node.names:
                    check(f"{name}.{alias.name}", [])
            else:
                check(name, names)
    return found


def test_modules_import_only_core_contracts_platform_and_themselves() -> None:
    violations: dict[str, set[str]] = {}
    for path in sorted(MODULES_DIR.rglob("*.py")):
        relative = path.relative_to(MODULES_DIR)
        if len(relative.parts) < 2:
            continue  # the registry itself (`modules/__init__.py`)
        package = ".".join(("zerknij", "modules", *relative.parts[:-1]))
        found = import_violations(path.read_text(), package)
        if found:
            violations[str(relative)] = found
    assert violations == {}


@pytest.mark.parametrize(
    "source",
    [
        "import zerknij.core.modules",
        "from zerknij.core.modules import Module",
        "from zerknij.contracts.urls import UrlOpener",
        "from zerknij.platform import Capability",
        "from zerknij.platform.media import MediaControl",
        "from zerknij.platform import Platform, session_lock",
        "from zerknij.modules.jira import client",
        "from zerknij.modules.jira.client import JiraClient",
        "from . import client",
        "from .client import JiraClient",
        "from .. import client",
        "import httpx",
        "from pydantic import BaseModel",
    ],
)
def test_allowed_imports(source: str) -> None:
    assert import_violations(source, "zerknij.modules.jira.sources") == set()


@pytest.mark.parametrize(
    ("source", "violation"),
    [
        ("from zerknij.config import Config", "zerknij.config"),
        ("import zerknij.config", "zerknij.config"),
        ("from zerknij.modules.mail import client", "zerknij.modules.mail"),
        ("from zerknij.modules import BUILTIN_MODULES", "zerknij.modules"),
        ("from ...mail.client import MailClient", "zerknij.modules.mail.client"),
        ("from ... import mail", "zerknij.modules.mail"),
        ("from zerknij.platform.linux import linux_platform", LINUX_PACKAGE),
        ("import zerknij.platform.linux.media", LINUX_PACKAGE),
        ("from zerknij.platform import linux", LINUX_PACKAGE),
        ("from zerknij.platform import linux_platform", "zerknij.platform.linux_platform"),
        ("from zerknij.platform import current_platform", "zerknij.platform.current_platform"),
        ("from zerknij.platform import sys", "zerknij.platform.sys"),
        ("from zerknij.sources.jira import JiraData", "zerknij.sources.jira"),
        ("import zerknij", "zerknij"),
        ("from zerknij.core_topics import CORE_TOPICS", "zerknij.core_topics"),
    ],
)
def test_forbidden_imports(source: str, violation: str) -> None:
    assert import_violations(source, "zerknij.modules.jira.sources") == {violation}
