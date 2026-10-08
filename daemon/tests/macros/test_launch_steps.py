"""Kroki `launch`, `browser.tab_group` (zadanie 5) i `browser.tabs`: atrapy pgrep, Launchera, huba."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from deskstation.config import BrowserTab, BrowserTabsStep, LaunchStep, TabGroupStep, WaitStep
from deskstation.core.actions import ActionError
from deskstation.hubs.base import ExtensionTimeout, ExtensionUnavailable
from deskstation.integrations import procs
from deskstation.integrations.launcher import LaunchError
from deskstation.macros.steps import (
    StepContext,
    StepExecutor,
    StepsMacro,
    browser_tabs_executor,
    launch_executor,
    tab_group_executor,
    wait_executor,
)

CTX = StepContext(macro_id="startup", index=0, active=lambda: True)

# Atrapa `pgrep -x`: działa tylko proces o nazwie z `RUNNING` (ostatni argument); zapisuje wywołania.
PGREP_SCRIPT = """#!/bin/sh
for last; do :; done
printf '%s\\n' "$last" >> {record}
case " {running} " in
  *" $last "*) exit 0 ;;
  *) exit 1 ;;
esac
"""


@pytest.fixture
def pgrep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Instaluje atrapę `pgrep`, według której działa tylko `Discord`; zwraca plik wywołań."""
    return install_pgrep(tmp_path, monkeypatch, "Discord")


def install_pgrep(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, running: str) -> Path:
    record = tmp_path / "pgrep-calls"
    script = tmp_path / "fake-pgrep"
    script.write_text(PGREP_SCRIPT.format(record=record, running=running), encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setattr(procs, "PGREP", str(script))
    return record


def pgrep_calls(record: Path) -> list[str]:
    return record.read_text(encoding="utf-8").splitlines() if record.exists() else []


class FakeLauncher:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[list[str], Mapping[str, str] | None, bool]] = []
        self.error = error

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append((list(argv), env, login_shell))
        if self.error is not None:
            raise self.error


async def test_running_program_is_skipped(pgrep: Path) -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["discord"], skip_if_running="Discord")
    assert await launch_executor(launcher)(step, CTX) is True  # type: ignore[arg-type]
    assert launcher.calls == []
    assert pgrep_calls(pgrep) == ["Discord"]


async def test_not_running_program_is_launched_through_the_login_shell(pgrep: Path) -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["spotify", "--audio-api=pulseaudio"], skip_if_running="spotify")
    assert await launch_executor(launcher)(step, CTX) is False  # type: ignore[arg-type]
    assert launcher.calls == [(["spotify", "--audio-api=pulseaudio"], None, True)]


async def test_env_is_passed_on(pgrep: Path) -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["spotify"], env={"A": "1"})
    await launch_executor(launcher)(step, CTX)  # type: ignore[arg-type]
    assert launcher.calls == [(["spotify"], {"A": "1"}, True)]


async def test_step_without_skip_if_running_does_not_call_pgrep(pgrep: Path) -> None:
    launcher = FakeLauncher()
    assert await launch_executor(launcher)(LaunchStep(argv=["x"]), CTX) is False  # type: ignore[arg-type]
    assert pgrep_calls(pgrep) == []
    assert len(launcher.calls) == 1


async def test_launch_error_becomes_a_failed_action_error(pgrep: Path) -> None:
    launcher = FakeLauncher(LaunchError("x"))
    with pytest.raises(ActionError) as caught:
        await launch_executor(launcher)(LaunchStep(argv=["x"]), CTX)  # type: ignore[arg-type]
    assert (caught.value.code, caught.value.message) == ("failed", "x")


async def test_pgrep_failure_becomes_a_failed_action_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(procs, "PGREP", str(tmp_path / "nie-ma"))
    launcher = FakeLauncher()
    step = LaunchStep(argv=["spotify"], skip_if_running="spotify")
    with pytest.raises(ActionError) as caught:
        await launch_executor(launcher)(step, CTX)  # type: ignore[arg-type]
    assert (caught.value.code, caught.value.message) == ("failed", "pgrep: brak programu")
    assert launcher.calls == []


async def test_launcher_method_is_looked_up_on_every_call(pgrep: Path) -> None:
    """Testy podmieniają `launch` na instancji `Daemon.launcher` po zbudowaniu wykonawcy."""
    launcher = FakeLauncher()
    executor = launch_executor(launcher)  # type: ignore[arg-type]
    replacement = FakeLauncher()
    launcher.launch = replacement.launch  # type: ignore[method-assign]
    await executor(LaunchStep(argv=["x"]), CTX)
    assert replacement.calls == [(["x"], None, True)]
    assert launcher.calls == []


class FakeHub:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[tuple[str, str, list[str]]] = []
        self.open_calls: list[list[dict[str, str | None]]] = []
        self.error = error

    async def tab_group(self, title: str, color: str, urls: Sequence[str]) -> dict[str, Any]:
        self.calls.append((title, color, list(urls)))
        if self.error is not None:
            raise self.error
        return {"created": 1}

    async def open_tabs(self, tabs: Sequence[Mapping[str, str | None]]) -> dict[str, Any]:
        self.open_calls.append([dict(tab) for tab in tabs])
        if self.error is not None:
            raise self.error
        return {"created": 1}


URLS = [
    "https://mail.google.com/mail/u/?authuser=a@b.pl",
    "https://calendar.google.com/",
    "https://chat.google.com/",
    "https://app.slack.com/",
]


def tab_step() -> TabGroupStep:
    return TabGroupStep(title="komunikacja", color="blue", urls=URLS)


async def test_tab_group_calls_the_hub() -> None:
    hub = FakeHub()
    assert await tab_group_executor(hub)(tab_step(), CTX) is False  # type: ignore[arg-type]
    assert hub.calls == [("komunikacja", "blue", URLS)]


@pytest.mark.parametrize(
    ("error", "code", "message"),
    [
        (
            ExtensionUnavailable("Chrome: rozszerzenie niepołączone"),
            "unavailable",
            "Chrome: rozszerzenie niepołączone",
        ),
        (ExtensionTimeout("Chrome: brak odpowiedzi"), "timeout", "Chrome: brak odpowiedzi"),
        (LaunchError("Nie udało się wywołać systemd-run dla chrome"), "failed", None),
    ],
)
async def test_tab_group_errors_map_to_action_errors(
    error: Exception, code: str, message: str | None
) -> None:
    with pytest.raises(ActionError) as caught:
        await tab_group_executor(FakeHub(error))(tab_step(), CTX)  # type: ignore[arg-type]
    assert caught.value.code == code
    assert caught.value.message == (message or str(error))


def tabs_step() -> BrowserTabsStep:
    return BrowserTabsStep(
        tabs=[
            BrowserTab(url="https://www.facebook.com/messages/"),
            BrowserTab(url=URLS[0], title="a@b.pl"),
        ]
    )


async def test_browser_tabs_calls_the_hub_with_urls_and_titles() -> None:
    hub = FakeHub()
    assert await browser_tabs_executor(hub)(tabs_step(), CTX) is False  # type: ignore[arg-type]
    assert hub.open_calls == [
        [{"url": "https://www.facebook.com/messages/"}, {"url": URLS[0], "title": "a@b.pl"}]
    ]
    assert hub.calls == []


@pytest.mark.parametrize(
    ("error", "code", "message"),
    [
        (
            ExtensionUnavailable("Chrome: rozszerzenie niepołączone"),
            "unavailable",
            "Chrome: rozszerzenie niepołączone",
        ),
        (ExtensionTimeout("Chrome: brak odpowiedzi"), "timeout", "Chrome: brak odpowiedzi"),
        (LaunchError("Nie udało się wywołać systemd-run dla chrome"), "failed", None),
    ],
)
async def test_browser_tabs_errors_map_to_action_errors(
    error: Exception, code: str, message: str | None
) -> None:
    with pytest.raises(ActionError) as caught:
        await browser_tabs_executor(FakeHub(error))(tabs_step(), CTX)  # type: ignore[arg-type]
    assert caught.value.code == code
    assert caught.value.message == (message or str(error))


async def test_startup_like_macro_skips_the_running_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_pgrep(tmp_path, monkeypatch, "Discord")
    launcher = FakeLauncher()
    hub = FakeHub()
    steps = [
        tab_step(),
        LaunchStep(argv=["discord"], skip_if_running="Discord"),
        LaunchStep(argv=["spotify", "--audio-api=pulseaudio"], skip_if_running="spotify"),
        LaunchStep(argv=["keepass2"], skip_if_running="cli"),
        WaitStep(seconds=0.01),
    ]
    executors: dict[str, StepExecutor] = {
        "browser.tab_group": tab_group_executor(hub),  # type: ignore[arg-type]
        "launch": launch_executor(launcher),  # type: ignore[arg-type]
        "wait": wait_executor,
    }
    outcome = await StepsMacro("startup", "Startup", steps, executors, active=lambda: True).run()
    assert outcome.ok
    assert [(s["index"], s["ok"], s["skipped"]) for s in outcome.result["steps"]] == [
        (0, True, False),
        (1, True, True),
        (2, True, False),
        (3, True, False),
        (4, True, False),
    ]
    assert launcher.calls == [
        (["spotify", "--audio-api=pulseaudio"], None, True),
        (["keepass2"], None, True),
    ]


async def test_failure_messages_do_not_contain_process_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "noisy-pgrep"
    script.write_text("#!/bin/sh\necho SEKRET >&2\nexit 2\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setattr(procs, "PGREP", str(script))
    step = LaunchStep(argv=["x"], skip_if_running="x")
    with pytest.raises(ActionError) as caught:
        await launch_executor(FakeLauncher())(step, CTX)  # type: ignore[arg-type]
    assert "SEKRET" not in caught.value.message
