import pytest

from tests.helpers.opener import RecordingOpener
from zerknij.integrations.chrome import UrlOpener
from zerknij.integrations.launcher import LaunchError


async def test_open_records_urls_in_order() -> None:
    recorder = RecordingOpener()
    opener: UrlOpener = recorder  # mypy: the fake satisfies the protocol
    await opener.open("https://a/")
    await opener.open("https://b/")
    assert recorder.urls == ["https://a/", "https://b/"]


async def test_open_raises_the_configured_error_without_recording() -> None:
    recorder = RecordingOpener()
    recorder.error = LaunchError("x")
    opener: UrlOpener = recorder
    with pytest.raises(LaunchError, match="x"):
        await opener.open("https://a/")
    assert recorder.urls == []
