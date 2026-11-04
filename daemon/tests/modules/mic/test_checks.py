"""`doctor` line of the mic module."""

from pathlib import Path

import pytest

from tests.helpers.config import make_config
from tests.helpers.doctor_lines import line, lines
from tests.helpers.fake_pactl import install_fake_pactl
from tests.helpers.platform import fake_platform
from zerknij.doctor import module_checks
from zerknij.modules.mic import MODULE
from zerknij.modules.mic.checks import check_mic
from zerknij.platform.linux.microphone import LinuxMicrophone

pytestmark = pytest.mark.linux_only


async def test_mic_with_fake_pactl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    assert line(await check_mic(fake.microphone())) == "✔ mic: alsa_input.test, wyciszony: nie"
    fake.set_state(muted=True)
    assert line(await check_mic(fake.microphone())) == "✔ mic: alsa_input.test, wyciszony: tak"
    assert all(call["LC_ALL"] == "C" for call in fake.calls())


async def test_mic_without_program(tmp_path: Path) -> None:
    microphone = LinuxMicrophone(pactl=str(tmp_path / "brak-pactl"))
    assert line(await check_mic(microphone)) == "✘ mic: pactl: brak programu"


async def test_mic_without_the_capability() -> None:
    assert line(await check_mic(None)) == "✘ mic: Brak Microphone na tej platformie"


async def test_mic_failure_has_no_stderr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    fake.set_state(mode="fail")
    assert line(await check_mic(fake.microphone())) == "✘ mic: pactl: kod wyjścia 1"


async def test_module_gives_one_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = install_fake_pactl(tmp_path, monkeypatch)
    checks, _ = await module_checks(
        make_config(), None, fake_platform(microphone=fake.microphone()), [MODULE]
    )
    assert lines(checks) == ["✔ mic: alsa_input.test, wyciszony: nie"]


async def test_module_without_the_capability_gives_the_platform_reason() -> None:
    # Written in config.yaml: a module the user asked for that cannot run here is a ✘.
    checks, _ = await module_checks(make_config(mic={}), None, fake_platform(), [MODULE])
    assert lines(checks) == ["✘ moduł mic: Wymaga Microphone, niedostępne na tej platformie"]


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
    assert lines(checks) == ["✔ moduł mic: Wyłączony w config.yaml (enabled: false)"]
