"""`UrlOpener.open(url, match=…)`: `ChromeOpener` ignores `match`, the fake records it."""

from collections.abc import Sequence

import pytest

from tests.helpers.opener import RecordingOpener
from zerknij.contracts.browser import UrlOpener
from zerknij.modules.browser.opener import ChromeOpener
from zerknij.platform.linux.launcher import LinuxLauncher

pytestmark = pytest.mark.linux_only


class RecordingLauncher(LinuxLauncher):
    def __init__(self) -> None:
        super().__init__()
        self.calls: list[list[str]] = []

    async def launch(self, argv: Sequence[str]) -> None:
        self.calls.append(list(argv))


async def test_chrome_opener_ignores_match() -> None:
    launcher = RecordingLauncher()
    opener: UrlOpener = ChromeOpener(launcher, ["chrome", "--profile-directory=Work"])
    await opener.open("https://x.example/a")
    await opener.open("https://x.example/a", match="https://x.example/")
    assert launcher.calls[0] == launcher.calls[1]
    assert launcher.calls[0] == ["chrome", "--profile-directory=Work", "https://x.example/a"]


async def test_recording_opener_records_match_next_to_url() -> None:
    recorder = RecordingOpener()
    opener: UrlOpener = recorder
    await opener.open("https://a.example/", match="https://a.example/")
    await opener.open("https://b.example/")
    assert recorder.urls == ["https://a.example/", "https://b.example/"]
    assert recorder.matches == ["https://a.example/", None]


async def test_recording_opener_error_is_raised_before_recording_match() -> None:
    recorder = RecordingOpener(error=RuntimeError("x"))
    with pytest.raises(RuntimeError):
        await recorder.open("https://a.example/", match="https://a.example/")
    assert recorder.urls == [] and recorder.matches == []
