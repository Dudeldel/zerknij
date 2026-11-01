"""ChromeOpener: URL validation and passing the command to the launcher (no processes)."""

from collections.abc import Sequence

import pytest

from zerknij.contracts.browser import UrlOpener
from zerknij.modules.browser.opener import ChromeOpener
from zerknij.platform.launcher import LaunchError
from zerknij.platform.linux.launcher import LinuxLauncher

pytestmark = pytest.mark.linux_only


class RecordingLauncher(LinuxLauncher):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[list[str]] = []

    async def launch(self, argv: Sequence[str]) -> None:
        self.calls.append(list(argv))


async def test_open_passes_command_and_url_to_launcher() -> None:
    launcher = RecordingLauncher()
    opener: UrlOpener = ChromeOpener(launcher, ["google-chrome", "--profile-directory=Work"])
    await opener.open("https://example.com/a")
    assert launcher.calls == [
        ["google-chrome", "--profile-directory=Work", "https://example.com/a"]
    ]


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost:8080/x?y=1#z",
        "HTTPS://Example.com/a",
        "https://[::1]:8443/",
        "https://user@example.com/",
    ],
)
async def test_web_urls_are_accepted(url: str) -> None:
    launcher = RecordingLauncher()
    await ChromeOpener(launcher, ["chrome"]).open(url)
    assert launcher.calls == [["chrome", url]]


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "javascript:alert(1)",
        "--renderer-cmd-prefix=x",
        "-https://example.com/",
        "https://",
        "https:///path",
        "https://:8080/",
        "https://[::1/",
        "//example.com/",
        "example.com",
        "ftp://example.com/",
        "",
        " https://example.com/",
        "https://exa\x00mple.com/",
        "https://example.com/\n--flag",
    ],
)
async def test_other_urls_are_rejected_without_launching(url: str) -> None:
    launcher = RecordingLauncher()
    with pytest.raises(LaunchError) as info:
        await ChromeOpener(launcher, ["chrome"]).open(url)
    assert launcher.calls == []
    assert not url or url not in str(info.value)
    assert "http" in str(info.value)  # the message says what is allowed
