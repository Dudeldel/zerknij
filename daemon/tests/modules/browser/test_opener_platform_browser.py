"""`ChromeOpener` without `browser.chrome_command`: the browser comes from the platform launcher.

Not marked `linux_only` (the fake launcher is neutral), so these tests run on both systems;
`test_opener.py` keeps the Linux-launcher variants.
"""

from collections.abc import Mapping, Sequence

import pytest

from zerknij.modules.browser import NO_BROWSER_MESSAGE
from zerknij.modules.browser.opener import ChromeOpener
from zerknij.platform.launcher import LaunchError

URL = "https://example.com/a"


class FakeLauncher:
    """The part of `AppLauncher` the opener uses."""

    def __init__(self, browser: list[str] | None) -> None:
        self._browser = browser
        self.calls: list[list[str]] = []

    def browser_command(self) -> list[str] | None:
        return self._browser

    async def launch(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        login_shell: bool = False,
    ) -> None:
        self.calls.append(list(argv))


async def test_missing_command_uses_platform_browser() -> None:
    launcher = FakeLauncher(["C:\\Chrome\\chrome.exe", "--profile-directory=Work"])
    await ChromeOpener(launcher, None).open(URL)  # type: ignore[arg-type]
    assert launcher.calls == [["C:\\Chrome\\chrome.exe", "--profile-directory=Work", URL]]


async def test_no_browser_found_gives_constant_error() -> None:
    launcher = FakeLauncher(None)
    with pytest.raises(LaunchError) as info:
        await ChromeOpener(launcher, None).open(URL)  # type: ignore[arg-type]
    assert str(info.value) == (
        "Nie znaleziono Chrome ani Edge (browser.chrome_command w config.yaml)"
    )
    assert str(info.value) == NO_BROWSER_MESSAGE
    assert URL not in str(info.value)
    assert launcher.calls == []


async def test_explicit_command_wins() -> None:
    launcher = FakeLauncher(["platform-browser"])
    await ChromeOpener(launcher, ["my-chrome", "--incognito"]).open(URL)  # type: ignore[arg-type]
    assert launcher.calls == [["my-chrome", "--incognito", URL]]


async def test_invalid_url_is_rejected_before_looking_for_a_browser() -> None:
    launcher = FakeLauncher(None)
    with pytest.raises(LaunchError) as info:
        await ChromeOpener(launcher, None).open("file:///etc/passwd")  # type: ignore[arg-type]
    assert str(info.value) != NO_BROWSER_MESSAGE
    assert launcher.calls == []
