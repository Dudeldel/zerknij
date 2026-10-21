"""`doctor` line of the mic module."""

from pathlib import Path

import pytest

from tests.helpers.config import make_config
from tests.helpers.fake_pactl import install_fake_pactl
from tests.helpers.platform import fake_platform
from zerknij.core.checks import Check
from zerknij.doctor import module_checks
from zerknij.modules.mic import MODULE
from zerknij.modules.mic.checks import check_mic
from zerknij.platform.linux.microphone import LinuxMicrophone

pytestmark = pytest.mark.linux_only


async def test_mic_with_fake_pactl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    assert await check_mic(fake.microphone()) == Check(
        "mic", True, "alsa_input.test, wyciszony: nie"
    )
    fake.set_state(muted=True)
    assert await check_mic(fake.microphone()) == Check(
        "mic", True, "alsa_input.test, wyciszony: tak"
    )
    assert all(call["LC_ALL"] == "C" for call in fake.calls())


async def test_mic_without_program(tmp_path: Path) -> None:
    microphone = LinuxMicrophone(pactl=str(tmp_path / "brak-pactl"))
    assert await check_mic(microphone) == Check("mic", False, "pactl: brak programu")


async def test_mic_without_the_capability() -> None:
    assert await check_mic(None) == Check("mic", False, "Brak Microphone na tej platformie")


async def test_mic_failure_has_no_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    fake.set_state(mode="fail")
    assert await check_mic(fake.microphone()) == Check("mic", False, "pactl: kod wyjścia 1")


async def test_module_gives_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    checks, _ = await module_checks(
        make_config(), None, fake_platform(microphone=fake.microphone()), [MODULE]
    )
    assert checks == [Check("mic", True, "alsa_input.test, wyciszony: nie")]


async def test_module_without_the_capability_gives_the_platform_reason() -> None:
    checks, _ = await module_checks(make_config(), None, fake_platform(), [MODULE])
    assert checks == [Check("moduł mic", False, "Wymaga Microphone, niedostępne na tej platformie")]


async def test_module_switched_off_gives_the_config_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    checks, _ = await module_checks(
        make_config(mic={"enabled": False}),
        None,
        fake_platform(microphone=fake.microphone()),
        [MODULE],
    )
    assert checks == [Check("moduł mic", True, "Wyłączony w config.yaml (enabled: false)")]
