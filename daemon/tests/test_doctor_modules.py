"""`doctor` runs the checks of enabled modules and names the modules that do not run."""

import sqlite3
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from tests.helpers.checks import stub_check
from tests.helpers.doctor_lines import line, lines, name, names
from tests.helpers.platform import fake_platform
from tests.helpers.sample_modules import SampleConfig, sample_config, sample_module
from zerknij import doctor
from zerknij.config import config_from_raw
from zerknij.core.checks import Check
from zerknij.core.db import Database
from zerknij.core.modules import (
    Module,
    ModuleConfigError,
    ModuleContext,
    ModuleParts,
    ServiceKey,
    TopicSpec,
)
from zerknij.core.sections import SecretsModel, SectionSpec
from zerknij.core.supervisor import PollingSource
from zerknij.doctor import run_checks
from zerknij.modules import BUILTIN_MODULES
from zerknij.platform import Capability
from zerknij.secrets import Secrets

SERVICE = stub_check("usługa systemd", True, "fake")
# Module lines start right after lock detection (one line on the fake platform).
FIRST_MODULE_LINE = 4


class FixedService:
    async def diagnose(self) -> list[Check]:
        return [SERVICE]


def use_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, modules: Sequence[Module[Any, Any]], *ids: str
) -> None:
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    config = sample_config(modules, sections=ids)
    # Without the USB display its ModemManager line stays out: module lines end before the service.
    config = config.model_copy(
        update={"display_usb": config.display_usb.model_copy(update={"enabled": False})}
    )
    monkeypatch.setattr(
        doctor, "check_config", lambda: (stub_check("config", True, "test"), config)
    )


def module_lines(checks: list[Check], count: int) -> list[Check]:
    return checks[FIRST_MODULE_LINE : FIRST_MODULE_LINE + count]


def checks_build(*checks: Check) -> Any:
    def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        async def run() -> list[Check]:
            return list(checks)

        return ModuleParts(checks=[run])

    return build


async def test_module_checks_come_after_lock_detection_and_before_the_service_check(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    first = stub_check("sample: a", True, "a")
    second = stub_check("sample: b", False, "b")
    module = sample_module("sample", build=checks_build(first, second))
    use_config(monkeypatch, tmp_path, [module], "sample")
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    # The place of the weather line: the first module's lines follow lock detection, then the
    # other modules' (none here), then the service check.
    assert names(checks)[:7] == [
        "config",
        "token API",
        "sekrety",
        "blokada",
        "sample: a",
        "sample: b",
        "usługa systemd",
    ]
    assert lines(module_lines(checks, 2)) == ["✔ sample: a: a", "✘ sample: b: b"]


async def test_without_modules_the_output_is_unchanged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = sample_module("sample", build=checks_build(stub_check("sample: a", True, "a")))
    use_config(monkeypatch, tmp_path, [module], "sample")
    platform = fake_platform(service=FixedService())
    with_module = await run_checks(platform=platform, modules=[module])
    without = await run_checks(platform=platform, modules=())
    assert lines(c for c in with_module if name(c) != "sample: a") == lines(without)


async def test_disabled_modules_give_one_line_each(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unused = sample_module("unused", build=checks_build(stub_check("unused: x", True, "x")))
    blocked = sample_module(
        "blocked",
        build=checks_build(stub_check("blocked: x", True, "x")),
        requires_platform=[Capability.Terminal],
    )
    use_config(monkeypatch, tmp_path, [unused, blocked], "blocked")
    checks = await run_checks(
        platform=fake_platform(service=FixedService()), modules=[unused, blocked]
    )
    assert lines(module_lines(checks, 2)) == [
        "✔ moduł unused: Brak sekcji unused w config.yaml",
        "✘ moduł blocked: Wymaga Terminal, niedostępne na tej platformie",
    ]


async def test_raising_check_becomes_an_error_line_and_the_rest_still_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    after = stub_check("sample: after", True, "ok")

    def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        async def broken() -> list[Check]:
            raise KeyError("x")

        async def fine() -> list[Check]:
            return [after]

        return ModuleParts(checks=[broken, fine])

    module = sample_module("sample", build=build)
    use_config(monkeypatch, tmp_path, [module], "sample")
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    assert lines(module_lines(checks, 2)) == [
        "✘ moduł sample: błąd kontroli: KeyError",
        "✔ sample: after: ok",
    ]


async def test_checks_run_in_registry_order_after_building_in_service_order(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    key: ServiceKey[str] = ServiceKey("Word")
    built: list[str] = []

    def consumer(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        built.append("consumer")
        return checks_build(stub_check("consumer", True, ctx.service(key)))(ctx)

    def provider(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        built.append("provider")
        parts = checks_build(stub_check("provider", True, "p"))(ctx)
        return ModuleParts(services={key: "w"}, checks=parts.checks)

    modules = [
        sample_module("consumer", build=consumer, requires=[key]),
        sample_module("provider", build=provider, provides=[key]),
    ]
    use_config(monkeypatch, tmp_path, modules, "consumer", "provider")
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=modules)
    assert built == ["provider", "consumer"]
    assert lines(module_lines(checks, 2)) == ["✔ consumer: w", "✔ provider: p"]


class SampleData(BaseModel):
    items: list[str]


class RecordingSource(PollingSource):
    topic = "sample"

    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    async def poll(self) -> BaseModel:
        self.calls.append("poll")
        return SampleData(items=[])

    def interval(self) -> float:
        return 0.0


async def test_module_resources_are_closed_and_sources_never_start(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []
    opened: list[tuple[Path | None, Database]] = []
    clients: list[httpx.AsyncClient] = []

    class TrackedDatabase(Database):
        def __init__(self, path: Path | None) -> None:
            super().__init__(path)
            opened.append((path, self))

    monkeypatch.setattr(doctor, "Database", TrackedDatabase)

    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        clients.append(ctx.http())

        async def check() -> list[Check]:
            calls.append("check")
            return []

        async def async_closer() -> None:
            calls.append("close.b")

        return ModuleParts(
            sources=[RecordingSource(calls)],
            checks=[check],
            on_start=[lambda: calls.append("on_start")],
            closers=[lambda: calls.append("close.a"), async_closer],
        )

    module = sample_module("sample", build=build, topics=[TopicSpec("sample", SampleData)])
    use_config(monkeypatch, tmp_path, [module], "sample")
    await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    assert calls == ["check", "close.b", "close.a"]
    ((path, db),) = opened
    assert path is None
    with pytest.raises(sqlite3.ProgrammingError):
        db.load_topics()
    assert all(client.is_closed for client in clients) and clients
    assert not (tmp_path / "state").exists()


async def test_module_config_error_is_a_line_for_that_module(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def broken(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zły adres w sekcji sample")

    module = sample_module("sample", build=broken)
    use_config(monkeypatch, tmp_path, [module], "sample")
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    assert lines(module_lines(checks, 1)) == ["✘ moduł sample: Zły adres w sekcji sample"]


async def test_build_failure_checks_and_closes_the_modules_built_before_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    def built(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        async def check() -> list[Check]:
            return [stub_check("built", True, "ok")]

        async def async_closer() -> None:
            calls.append("close.b")

        return ModuleParts(checks=[check], closers=[lambda: calls.append("close.a"), async_closer])

    def broken(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        raise ModuleConfigError("Zły adres w sekcji broken")

    modules = [
        sample_module("built", build=built),
        sample_module("broken", build=broken),
        sample_module("later", build=checks_build(stub_check("later", True, "ok"))),
    ]
    use_config(monkeypatch, tmp_path, modules, "built", "broken", "later")
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=modules)
    assert lines(module_lines(checks, 3)) == [
        "✔ built: ok",
        "✘ moduł broken: Zły adres w sekcji broken",
        "✘ moduł later: pominięto: błąd modułu broken",
    ]
    assert calls == ["close.b", "close.a"]


async def test_switched_off_module_gives_its_reason_with_ok(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = sample_module("sample", build=checks_build(stub_check("sample: a", True, "a")))
    use_config(monkeypatch, tmp_path, [module])
    switched = config_from_raw(
        {"version": 2, "display_usb": {"enabled": False}, "sample": {"enabled": False}},
        source="test",
        sections=[module.section],
    )
    monkeypatch.setattr(
        doctor, "check_config", lambda: (stub_check("config", True, "test"), switched)
    )
    checks = await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    assert lines(module_lines(checks, 1)) == [
        "✔ moduł sample: Wyłączony w config.yaml (enabled: false)"
    ]


async def test_builtin_module_lines_follow_the_registry_order() -> None:
    # Every built-in module switched off: one line each, in registry order (the order itself is
    # pinned in `tests/test_module_contract.py`).
    switched = config_from_raw(
        {"version": 2, **{module.id: {"enabled": False} for module in BUILTIN_MODULES}},
        source="test",
    )
    regular, optional = await doctor.module_checks(
        switched, Secrets(), fake_platform(), BUILTIN_MODULES
    )
    assert names(regular) == [f"moduł {m.id}" for m in BUILTIN_MODULES]
    assert optional == []


def optional_build(regular: Check, *optional: Check) -> Any:
    def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        async def run() -> list[Check]:
            return [regular]

        async def discover() -> list[Check]:
            return list(optional)

        async def other() -> list[Check]:
            return [stub_check("other option", True, "never")]

        return ModuleParts(
            checks=[run], optional_checks={"discover-repos": discover, "other": other}
        )

    return build


async def test_optional_checks_run_only_with_discover_repos_after_the_regular_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def broken() -> list[Check]:
        raise KeyError("x")

    first = sample_module(
        "first",
        build=optional_build(stub_check("first", True, "r"), stub_check("first: d", True, "d")),
    )
    second = sample_module(
        "second",
        build=lambda _ctx: ModuleParts(optional_checks={"discover-repos": broken}),
    )
    modules = [first, second]
    use_config(monkeypatch, tmp_path, modules, "first", "second")
    platform = fake_platform(service=FixedService())
    plain = await run_checks(platform=platform, modules=modules)
    assert [c for c in names(plain) if c in {"first: d", "other option"}] == []
    discovering = await run_checks(discover_repos=True, platform=platform, modules=modules)
    assert lines(discovering[: len(plain)]) == lines(plain)
    assert names(discovering[len(plain) :]) == [
        "first: d",
        "moduł second",
    ]
    assert line(discovering[-1]) == "✘ moduł second: błąd kontroli: KeyError"


class SampleSecrets(SecretsModel):
    token: str | None = None


NEEDS = ServiceKey[object]("Needs")


def secret_module(id: str, *, required: tuple[str, ...], built: list[str]) -> Any:
    """A sample module whose section has secrets; `required` is what its config requires."""

    def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
        built.append(id)
        return ModuleParts(services={NEEDS: object()})

    module = sample_module(id, build=build, provides=[NEEDS])
    section = SectionSpec(
        id, SampleConfig, secrets_model=SampleSecrets, required_secrets=lambda _c: required
    )
    return replace(module, section=section)


async def test_without_secrets_modules_needing_them_are_skipped() -> None:
    built: list[str] = []

    def record(id: str) -> Any:
        def build(_ctx: ModuleContext[Any, Any]) -> ModuleParts:
            built.append(id)
            return ModuleParts()

        return build

    secret = secret_module("secret", required=("token",), built=built)
    needy = sample_module("needy", build=record("needy"), requires=[NEEDS])
    plain = sample_module("plain", build=checks_build(stub_check("plain: a", True, "a")))
    modules = [secret, needy, plain]
    config = sample_config(modules, sections=["secret", "needy", "plain"])
    checks, _ = await doctor.module_checks(config, None, fake_platform(), modules)
    assert lines(checks) == [
        "✘ moduł secret: pominięto: błąd secrets.yaml",
        "✘ moduł needy: pominięto: błąd modułu secret",
        "✔ plain: a: a",
    ]
    assert built == []
    # Secrets that loaded (even without this section) build the module as the daemon would.
    checks, _ = await doctor.module_checks(config, Secrets(), fake_platform(), modules)
    assert built == ["secret", "needy"]


async def test_without_secrets_a_module_requiring_none_is_built() -> None:
    built: list[str] = []
    module = secret_module("secret", required=(), built=built)
    config = sample_config([module], sections=["secret"])
    checks, _ = await doctor.module_checks(config, None, fake_platform(), [module])
    assert checks == []
    assert built == ["secret"]


async def test_module_context_gets_the_client_url_of_the_config_api(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: list[str] = []

    def build(ctx: ModuleContext[Any, Any]) -> ModuleParts:
        seen.append(ctx.client_url)
        return ModuleParts()

    module = sample_module("sample", build=build)
    use_config(monkeypatch, tmp_path, [module], "sample")
    config = doctor.check_config()[1]
    assert config is not None
    api = config.api.model_copy(update={"listen": "127.0.0.1:9123"})
    configured = config.model_copy(update={"api": api})
    monkeypatch.setattr(
        doctor, "check_config", lambda: (stub_check("config", True, "t"), configured)
    )
    await run_checks(platform=fake_platform(service=FixedService()), modules=[module])
    assert seen == ["http://127.0.0.1:9123"]
