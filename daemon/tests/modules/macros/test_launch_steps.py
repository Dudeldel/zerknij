"""Steps `launch`, `browser.tab_group` (task 5), `browser.tabs`: launcher and hub stand-ins."""

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from zerknij.core.actions import ActionError
from zerknij.hubs.base import ExtensionTimeout, ExtensionUnavailable
from zerknij.modules.macros.config import (
    BrowserTab,
    BrowserTabsStep,
    LaunchStep,
    TabGroupStep,
    WaitStep,
)
from zerknij.modules.macros.steps import (
    StepContext,
    StepExecutor,
    StepsMacro,
    browser_tabs_executor,
    launch_executor,
    tab_group_executor,
    wait_executor,
)
from zerknij.platform.launcher import LaunchError, ProcessCheckError
from zerknij.platform.linux.launcher import LinuxLauncher

pytestmark = pytest.mark.linux_only

CTX = StepContext(macro_id="startup", index=0, active=lambda: True)


class FakeLauncher:
    """Records launches and process checks; only the processes in `running` run."""

    def __init__(
        self,
        error: Exception | None = None,
        *,
        running: frozenset[str] = frozenset({"Discord"}),
        check_error: ProcessCheckError | None = None,
    ) -> None:
        self.calls: list[tuple[list[str], Mapping[str, str] | None, bool]] = []
        self.checks: list[str] = []
        self.error = error
        self.running = running
        self.check_error = check_error

    async def is_running(self, name: str) -> bool:
        self.checks.append(name)
        if self.check_error is not None:
            raise self.check_error
        return name in self.running

    def process_names(self) -> set[str]:
        return set(self.running)

    async def service_path(self) -> str | None:
        return None

    async def program_problem(self, program: str, path: str) -> str | None:
        return None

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


async def test_running_program_is_skipped() -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["discord"], skip_if_running="Discord")
    assert await launch_executor(launcher)(step, CTX) is True
    assert launcher.calls == []
    assert launcher.checks == ["Discord"]


async def test_not_running_program_is_launched_through_the_login_shell() -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["spotify", "--audio-api=pulseaudio"], skip_if_running="spotify")
    assert await launch_executor(launcher)(step, CTX) is False
    assert launcher.calls == [(["spotify", "--audio-api=pulseaudio"], None, True)]


async def test_env_is_passed_on() -> None:
    launcher = FakeLauncher()
    step = LaunchStep(argv=["spotify"], env={"A": "1"})
    await launch_executor(launcher)(step, CTX)
    assert launcher.calls == [(["spotify"], {"A": "1"}, True)]


async def test_step_without_skip_if_running_does_not_check_processes() -> None:
    launcher = FakeLauncher()
    assert await launch_executor(launcher)(LaunchStep(argv=["x"]), CTX) is False
    assert launcher.checks == []
    assert len(launcher.calls) == 1


async def test_launch_error_becomes_a_failed_action_error() -> None:
    launcher = FakeLauncher(LaunchError("x"))
    with pytest.raises(ActionError) as caught:
        await launch_executor(launcher)(LaunchStep(argv=["x"]), CTX)
    assert (caught.value.code, caught.value.message) == ("failed", "x")


async def test_process_check_failure_becomes_a_failed_action_error() -> None:
    launcher = FakeLauncher(check_error=ProcessCheckError("pgrep: brak programu"))
    step = LaunchStep(argv=["spotify"], skip_if_running="spotify")
    with pytest.raises(ActionError) as caught:
        await launch_executor(launcher)(step, CTX)
    assert (caught.value.code, caught.value.message) == ("failed", "pgrep: brak programu")
    assert launcher.calls == []


async def test_launcher_method_is_looked_up_on_every_call() -> None:
    """Tests replace `launch` on the `Daemon.launcher` instance after the executor is built."""
    launcher = FakeLauncher()
    executor = launch_executor(launcher)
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


async def test_startup_like_macro_skips_the_running_program() -> None:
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
        "launch": launch_executor(launcher),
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


async def test_failure_messages_do_not_contain_process_output(tmp_path: Path) -> None:
    script = tmp_path / "noisy-pgrep"
    script.write_text("#!/bin/sh\necho SEKRET >&2\nexit 2\n", encoding="utf-8")
    script.chmod(0o755)
    step = LaunchStep(argv=["x"], skip_if_running="x")
    with pytest.raises(ActionError) as caught:
        await launch_executor(LinuxLauncher(pgrep=str(script)))(step, CTX)
    assert "SEKRET" not in caught.value.message
