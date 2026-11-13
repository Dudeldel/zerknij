"""Contract of the module registry: valid manifests, services that resolve, one catalog, and
modules that import only the core, `contracts` and neutral `platform` (spec: module contract).

The checks run over `BUILTIN_MODULES`, the module template (`TEMPLATE_MODULE`, never registered)
and sample modules (a service provider and its consumer, a counter topic, an event). The lock
policy of non-hidden built-in topics is pinned in `tests/core/test_privacy.py` only.
"""

import ast
import dataclasses
import importlib
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from tests.helpers.sample_modules import sample_module
from zerknij import config as config_module
from zerknij.catalog import full_catalog
from zerknij.core.modules import EventSpec, Module, ServiceKey, TopicSpec
from zerknij.core.views import view_topic
from zerknij.core_topics import CORE_TOPICS
from zerknij.modules import BUILTIN_MODULES, TEMPLATE_MODULE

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

MODULES = (*BUILTIN_MODULES, TEMPLATE_MODULE, *SAMPLE_MODULES)


def test_the_template_is_never_registered() -> None:
    """Never runs, never shows in `doctor`, never enters `protocol/schema.json`."""
    assert TEMPLATE_MODULE not in BUILTIN_MODULES
    assert TEMPLATE_MODULE.section not in config_module.known_sections()
    assert not {topic.name for topic in TEMPLATE_MODULE.topics} & full_catalog().topics.keys()


def test_the_template_follows_the_privacy_rules() -> None:
    """Nothing of the template passes in full while locked: its topic is only a counter, and it
    adds no events (and so no locked event fields).
    """
    builtin = full_catalog().privacy()
    policy = full_catalog((*BUILTIN_MODULES, TEMPLATE_MODULE)).privacy()
    assert policy.visible == builtin.visible
    assert set(policy.counters) - set(builtin.counters) == {"example", "view.example.list"}
    assert dict(policy.event_fields) == dict(builtin.event_fields)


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


@pytest.mark.parametrize(
    "module", (*BUILTIN_MODULES, TEMPLATE_MODULE), ids=_ids((*BUILTIN_MODULES, TEMPLATE_MODULE))
)
def test_module_package_is_its_import_name(module: Module[Any, Any]) -> None:
    assert (
        module.package
        == f"zerknij.modules.{'_template' if module is TEMPLATE_MODULE else module.id}"
    )
    assert importlib.import_module(module.package).MODULE is module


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


# Imports a module's files may make (migration checklist, item 2): the core, the API framework,
# the extension hub framework, the shared contracts, neutral platform modules, paths and their own
# package. Imports from outside `zerknij` (stdlib, third-party) are not restricted.
ALLOWED_PACKAGES = (
    "zerknij.core",
    "zerknij.api",
    "zerknij.hubs.base",
    "zerknij.hubs.protocol",
    "zerknij.contracts",
    "zerknij.platform",
    "zerknij.paths",
)
LINUX_PACKAGE = "zerknij.platform.linux"
CONFIG_MODULE = "zerknij.config"
# What `from zerknij.platform import …` may name: the types and the neutral submodules.
PLATFORM_NEUTRAL_NAMES = frozenset({"Capability", "Platform"}) | {
    path.stem for path in (MODULES_DIR.parent / "platform").glob("*.py") if path.stem != "__init__"
}


def _is_under(name: str, package: str) -> bool:
    return name == package or name.startswith(f"{package}.")


def _is_allowed(name: str) -> bool:
    return any(_is_under(name, allowed) for allowed in ALLOWED_PACKAGES)


def _imports(source: str, package: str) -> list[tuple[str, list[str]]]:
    """Every import of one file as (absolute module, imported names); relative imports are
    resolved against `package`, the file's own package. A relative import above the top-level
    package is returned as written (dots and all).
    """
    found: list[tuple[str, list[str]]] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.extend((alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            if node.level == 0:
                found.append((node.module or "", names))
                continue
            parts = package.split(".")
            if node.level - 1 >= len(parts):
                found.append(("." * node.level + (node.module or ""), []))
                continue
            base = ".".join(parts[: len(parts) - (node.level - 1)])
            if node.module is None:
                found.extend((f"{base}.{name}", []) for name in names)
            else:
                found.append((f"{base}.{node.module}", names))
    return found


def import_violations(source: str, package: str) -> set[str]:
    """Forbidden imports in one file of a module; `package` is the file's own package
    (`zerknij.modules.<id>` or a subpackage of it).
    """
    own = ".".join(package.split(".")[:3])  # zerknij.modules.<id>
    found: set[str] = set()
    for name, imported in _imports(source, package):
        if name.startswith("."):
            found.add(name)
        elif not _is_under(name, "zerknij") or _is_under(name, own):
            continue
        elif _is_under(name, LINUX_PACKAGE) or (name == "zerknij.platform" and "linux" in imported):
            found.add(LINUX_PACKAGE)
        elif name == "zerknij.platform":
            # The package also exports the Linux factories; a module gets its platform from
            # `ctx.platform`.
            found.update(
                f"{name}.{item}" for item in imported if item not in PLATFORM_NEUTRAL_NAMES
            )
        elif imported and any(allowed.startswith(f"{name}.") for allowed in ALLOWED_PACKAGES):
            # `from zerknij import paths`, `from zerknij.hubs import base`: each name on its own.
            found.update(f"{name}.{item}" for item in imported if not _is_allowed(f"{name}.{item}"))
        elif not _is_allowed(name):
            found.add(name)
    return found


def _source_file(name: str, src_root: Path) -> Path | None:
    path = src_root.joinpath(*name.split("."))
    for candidate in (path.with_suffix(".py"), path / "__init__.py"):
        if candidate.is_file():
            return candidate
    return None


def chain_to_config(start: list[str], src_root: Path) -> list[str] | None:
    """The first import chain from the modules in `start` to `zerknij.config`, if any.

    Every `zerknij.*` import is followed, in any package and also inside functions or
    `TYPE_CHECKING` blocks, with the packages each import loads on the way: an import cycle can
    go through any package. `src_root` holds the `zerknij` package.
    """
    parents: dict[str, list[str]] = {name: [name] for name in start}
    queue = list(start)
    while queue:
        name = queue.pop(0)
        if _is_under(name, CONFIG_MODULE):
            return parents[name]
        if (file := _source_file(name, src_root)) is None:
            continue
        file_package = name if file.name == "__init__.py" else name.rpartition(".")[0]
        for imported in _imported_modules(file.read_text(encoding="utf-8"), file_package):
            if imported not in parents:
                parents[imported] = [*parents[name], imported]
                queue.append(imported)
    return None


def config_chains(modules_dir: Path, src_root: Path) -> dict[str, list[str]]:
    """Import chains from a module's file to `zerknij.config`, per file of a module, so
    `config.py` can import the registry without a cycle.
    """
    chains: dict[str, list[str]] = {}
    for path in sorted(modules_dir.rglob("*.py")):
        relative = path.relative_to(modules_dir)
        if len(relative.parts) < 2:
            continue  # the registry itself (`modules/__init__.py`)
        package = ".".join(("zerknij", "modules", *relative.parts[:-1]))
        chain = chain_to_config(
            _imported_modules(path.read_text(encoding="utf-8"), package), src_root
        )
        if chain is not None:
            chains[relative.as_posix()] = chain
    return chains


def _imported_modules(source: str, package: str) -> list[str]:
    """The `zerknij.*` modules an import of this file loads: the module, its parent packages
    and, for `from x import y`, `x.y` (which is not a file when `y` is an attribute).
    """
    found: list[str] = []
    for name, imported in _imports(source, package):
        if not _is_under(name, "zerknij"):
            continue
        parts = name.split(".")
        found.extend(".".join(parts[:i]) for i in range(1, len(parts) + 1))
        found.extend(f"{name}.{item}" for item in imported)
    return list(dict.fromkeys(found))


def test_modules_import_only_core_contracts_platform_and_themselves() -> None:
    violations: dict[str, set[str]] = {}
    for path in sorted(MODULES_DIR.rglob("*.py")):
        relative = path.relative_to(MODULES_DIR)
        if len(relative.parts) < 2:
            continue  # the registry itself (`modules/__init__.py`)
        package = ".".join(("zerknij", "modules", *relative.parts[:-1]))
        found = import_violations(path.read_text(encoding="utf-8"), package)
        if found:
            violations[relative.as_posix()] = found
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
        "from zerknij.core.http import make_http_client",
        "from zerknij.api.protocol import Hello",
        "import zerknij.api",
        "from zerknij.hubs.base import ExtensionHub",
        "from zerknij.hubs.protocol import Message",
        "from zerknij.hubs import base, protocol",
        "from zerknij.paths import config_dir",
        "from zerknij import paths",
        "import zerknij.paths",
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
        ("from zerknij import config", "zerknij.config"),
        ("from zerknij import __version__", "zerknij.__version__"),
        ("from zerknij.hubs.browser import BrowserHub", "zerknij.hubs.browser"),
        ("from zerknij.hubs import mail", "zerknij.hubs.mail"),
        ("import zerknij.hubs", "zerknij.hubs"),
        ("from zerknij.integrations.jira import JiraClient", "zerknij.integrations.jira"),
        ("from zerknij.app import Daemon", "zerknij.app"),
    ],
)
def test_forbidden_imports(source: str, violation: str) -> None:
    assert import_violations(source, "zerknij.modules.jira.sources") == {violation}


SRC_ROOT = MODULES_DIR.parents[1]

# Allowed modules that reach `zerknij.config` today, left for a decision; a module importing one
# of them fails `test_modules_do_not_reach_config`.
KNOWN_CONFIG_REACHERS = {
    # Loads the config itself.
    "zerknij.core.loader": ["zerknij.core.loader", "zerknij.config"],
}


def test_modules_do_not_reach_config() -> None:
    assert config_chains(MODULES_DIR, SRC_ROOT) == {}


def _allowed_modules() -> list[str]:
    names = []
    for path in sorted((SRC_ROOT / "zerknij").rglob("*.py")):
        parts = path.relative_to(SRC_ROOT).with_suffix("").parts
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        if _is_allowed(name) and not _is_under(name, LINUX_PACKAGE):
            names.append(name)
    return names


def test_allowed_packages_do_not_reach_config() -> None:
    reaching = {}
    for name in _allowed_modules():
        chain = chain_to_config([name], SRC_ROOT)
        if chain is not None:
            reaching[name] = chain
    assert reaching == KNOWN_CONFIG_REACHERS


def _write_tree(root: Path, files: dict[str, str]) -> Path:
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    return root / "zerknij" / "modules"


def test_config_reached_through_an_allowed_package(tmp_path: Path) -> None:
    modules_dir = _write_tree(
        tmp_path,
        {
            "zerknij/__init__.py": "",
            "zerknij/config.py": "",
            "zerknij/core/__init__.py": "",
            "zerknij/core/helper.py": "from zerknij.core.inner import thing\n",
            "zerknij/core/inner.py": "from zerknij import config\n",
            "zerknij/modules/__init__.py": "",
            "zerknij/modules/sample/__init__.py": "from .client import Client\n",
            "zerknij/modules/sample/client.py": "from zerknij.core import helper\n",
        },
    )
    assert config_chains(modules_dir, tmp_path) == {
        "sample/__init__.py": [
            "zerknij.modules.sample.client",
            "zerknij.core.helper",
            "zerknij.core.inner",
            "zerknij.config",
        ],
        "sample/client.py": [
            "zerknij.core.helper",
            "zerknij.core.inner",
            "zerknij.config",
        ],
    }


def test_config_reached_through_a_package_init(tmp_path: Path) -> None:
    modules_dir = _write_tree(
        tmp_path,
        {
            "zerknij/__init__.py": "",
            "zerknij/config.py": "",
            "zerknij/api/__init__.py": "import zerknij.config\n",
            "zerknij/api/protocol.py": "",
            "zerknij/modules/__init__.py": "",
            "zerknij/modules/sample/__init__.py": "from zerknij.api.protocol import Hello\n",
        },
    )
    assert config_chains(modules_dir, tmp_path) == {
        "sample/__init__.py": ["zerknij.api", "zerknij.config"]
    }


def test_config_reached_through_any_package(tmp_path: Path) -> None:
    modules_dir = _write_tree(
        tmp_path,
        {
            "zerknij/__init__.py": "",
            "zerknij/config.py": "",
            "zerknij/core/__init__.py": "",
            "zerknij/core/helper.py": "def f() -> None:\n    from zerknij.sources import x\n",
            "zerknij/sources/__init__.py": "",
            "zerknij/sources/x.py": "from zerknij.config import Config\n",
            "zerknij/modules/__init__.py": "",
            "zerknij/modules/sample/__init__.py": "from zerknij.core.helper import f\n",
        },
    )
    assert config_chains(modules_dir, tmp_path) == {
        "sample/__init__.py": [
            "zerknij.core.helper",
            "zerknij.sources.x",
            "zerknij.config",
        ]
    }


def test_config_not_reached(tmp_path: Path) -> None:
    modules_dir = _write_tree(
        tmp_path,
        {
            "zerknij/__init__.py": "",
            "zerknij/config.py": "",
            "zerknij/core/__init__.py": "",
            "zerknij/core/helper.py": "import json\nfrom zerknij.core import inner\n",
            "zerknij/core/inner.py": "",
            "zerknij/modules/__init__.py": "",
            "zerknij/modules/sample/__init__.py": "from zerknij.core.helper import thing\n",
        },
    )
    assert config_chains(modules_dir, tmp_path) == {}


# The final registry order (migration plan, checklist item 5), also the doctor order.
FINAL_ORDER = [
    "weather",
    "atlassian",
    "google",
    "claude",
    "codex",
    "browser",
    "mail",
    "media",
    "mic",
    "system",
    "discord",
    "macros",
    "tray",
]


def test_builtin_modules_are_in_the_final_order() -> None:
    assert _ids(BUILTIN_MODULES) == FINAL_ORDER


def test_every_schema_topic_is_declared_once_by_a_module_or_the_core() -> None:
    schema = json.loads((SRC_ROOT.parent / "protocol" / "schema.json").read_text(encoding="utf-8"))
    topics = [*CORE_TOPICS, *(topic for module in BUILTIN_MODULES for topic in module.topics)]
    declared = [spec.name for spec in topics]
    # Plus the views the catalog derives from them (`view.<topic>.<shape>`).
    views = [view_topic(spec.name, shape) for spec in topics for shape in spec.views]
    assert sorted(declared + views) == sorted(schema["topics"])


def test_the_transition_is_gone() -> None:
    # By files, not by import: a checkout keeps git-ignored `__pycache__/` directories of
    # deleted packages, which Python imports as namespace packages.
    package_root = SRC_ROOT / "zerknij"
    assert not (package_root / "unmigrated.py").exists()
    assert list((package_root / "integrations").rglob("*.py")) == []
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("zerknij.unmigrated")
    assert not hasattr(config_module, "UNMIGRATED_SECTIONS")


# What `app.py` may import from the packages that held the integrations: the registry, the core
# sources and actions, and the extension hub framework.
APP_RESTRICTED = {
    "zerknij.modules": ("zerknij.modules.BUILTIN_MODULES",),
    "zerknij.integrations": (),
    "zerknij.unmigrated": (),
    "zerknij.sources": (
        "zerknij.sources.clock",
        "zerknij.sources.session",
        "zerknij.sources.session_logic",
        "zerknij.sources.health",
    ),
    "zerknij.actions": (
        "zerknij.actions.session",
        "zerknij.actions.refresh",
        "zerknij.actions.settings",
    ),
    "zerknij.hubs": ("zerknij.hubs.base", "zerknij.hubs.protocol"),
}


def app_import_violations(source: str) -> set[str]:
    """Imports of module internals or of the old integration packages in `app.py`."""
    found: set[str] = set()
    for name, imported in _imports(source, "zerknij"):
        expand = imported and (name == "zerknij" or name in APP_RESTRICTED)
        for full in [f"{name}.{item}" for item in imported] if expand else [name]:
            for package, allowed in APP_RESTRICTED.items():
                if _is_under(full, package) and not any(_is_under(full, a) for a in allowed):
                    found.add(full)
    return found


def test_app_imports_only_the_registry_core_api_and_platform() -> None:
    assert (
        app_import_violations((SRC_ROOT / "zerknij" / "app.py").read_text(encoding="utf-8"))
        == set()
    )


@pytest.mark.parametrize(
    "source",
    [
        "from zerknij.modules import BUILTIN_MODULES",
        "from zerknij.sources.clock import ClockSource",
        "from zerknij.sources.health import HealthSource",
        "from zerknij.sources import session",
        "from zerknij.actions.refresh import register_refresh",
        "from zerknij.hubs.base import ExtensionHub",
        "from zerknij import __version__, logging_setup",
        "from zerknij.core.loader import resolve",
        "from zerknij.api.server import ApiServer",
        "from zerknij.platform import current_platform",
    ],
)
def test_app_allowed_imports(source: str) -> None:
    assert app_import_violations(source) == set()


@pytest.mark.parametrize(
    ("source", "violation"),
    [
        ("from zerknij.modules.media.source import MediaData", "zerknij.modules.media.source"),
        ("from zerknij.modules import weather", "zerknij.modules.weather"),
        ("from zerknij.modules.weather import MODULE", "zerknij.modules.weather"),
        ("import zerknij.modules.mail", "zerknij.modules.mail"),
        ("from zerknij.integrations.jira import JiraClient", "zerknij.integrations.jira"),
        ("from zerknij import unmigrated", "zerknij.unmigrated"),
        ("from zerknij.sources.weather import WeatherSource", "zerknij.sources.weather"),
        ("from zerknij.actions import media", "zerknij.actions.media"),
        ("from zerknij.hubs.browser import BrowserHub", "zerknij.hubs.browser"),
        ("from zerknij import modules", "zerknij.modules"),
    ],
)
def test_app_forbidden_imports(source: str, violation: str) -> None:
    assert app_import_violations(source) == {violation}


# Code outside `modules/` names a module only by its package (`MODULE`, the section, public
# manifest names), never a file inside it; except the pre-rename hooks migration and a dev tool.
KNOWN_INTERNAL_USERS = {
    "legacy.py": {"zerknij.modules.claude.hooks"},
    "devtools/chat_recording.py": {
        "zerknij.modules.google.account",
        "zerknij.modules.google.auth",
        "zerknij.modules.google.config",
        "zerknij.modules.google.http",
    },
}


def _public_names(package: str, src_root: Path) -> frozenset[str]:
    """The `__all__` of a module package (empty without one)."""
    file = _source_file(package, src_root)
    if file is None:
        return frozenset()
    for node in ast.parse(file.read_text(encoding="utf-8")).body:
        targets = node.targets if isinstance(node, ast.Assign) else []
        if any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            return frozenset(ast.literal_eval(node.value))
    return frozenset()


def module_internals(source: str, package: str, src_root: Path) -> set[str]:
    """What one file imports from inside a module's package: files deeper than
    `zerknij.modules.<id>`, and names of the package that are not in its `__all__`.
    """
    found: set[str] = set()
    for name, imported in _imports(source, package):
        if not _is_under(name, "zerknij.modules"):
            continue
        candidates = [name, *(f"{name}.{item}" for item in imported)]
        found.update(
            full
            for full in candidates
            if len(full.split(".")) > 3 and _source_file(full, src_root) is not None
        )
        if len(name.split(".")) == 3:  # `from zerknij.modules.<id> import …`
            public = _public_names(name, src_root)
            found.update(
                f"{name}.{item}"
                for item in imported
                if item not in public and _source_file(f"{name}.{item}", src_root) is None
            )
    return found


def test_code_outside_modules_imports_no_module_internals() -> None:
    package_root = SRC_ROOT / "zerknij"
    users: dict[str, set[str]] = {}
    for path in sorted(package_root.rglob("*.py")):
        relative = path.relative_to(package_root)
        if relative.parts[0] == "modules":
            continue
        parts = relative.with_suffix("").parts
        package = ".".join(("zerknij", *parts[:-1]))
        found = module_internals(path.read_text(encoding="utf-8"), package, SRC_ROOT)
        if found:
            users[relative.as_posix()] = found
    assert users == KNOWN_INTERNAL_USERS


@pytest.mark.parametrize(
    ("source", "found"),
    [
        ("from zerknij.modules import BUILTIN_MODULES", set()),
        ("from zerknij.modules.atlassian import ATLASSIAN_SECTION", set()),
        ("from zerknij.modules.weather import MODULE", set()),
        ("from zerknij.modules.atlassian import _build", {"zerknij.modules.atlassian._build"}),
        (
            "from zerknij.modules.weather import WeatherSource",
            {"zerknij.modules.weather.WeatherSource"},
        ),
        ("from zerknij.modules.claude import hooks", {"zerknij.modules.claude.hooks"}),
        ("from zerknij.modules.claude.hooks import hook_url", {"zerknij.modules.claude.hooks"}),
        ("import zerknij.modules.claude.hooks", {"zerknij.modules.claude.hooks"}),
    ],
)
def test_module_internals(source: str, found: set[str]) -> None:
    assert module_internals(source, "zerknij", SRC_ROOT) == found
