"""Microphone on Linux (M7, spec §7.14): `pactl` calls, errors from fixed messages, changes."""

import asyncio
import time
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from tests.helpers.fake_pactl import SECRET, FakePactl, install_fake_pactl, pid_gone
from tests.helpers.wait import wait_until
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux import microphone as linux_microphone
from zerknij.platform.linux.microphone import LinuxMicrophone
from zerknij.platform.microphone import Microphone, MicrophoneError

pytestmark = pytest.mark.linux_only


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePactl:
    return install_fake_pactl(tmp_path, monkeypatch)


@pytest.fixture
def mic(fake: FakePactl) -> LinuxMicrophone:
    return fake.microphone()


def missing_mic(tmp_path: Path) -> LinuxMicrophone:
    return LinuxMicrophone(pactl=str(tmp_path / "nie-ma"))


def test_constants() -> None:
    assert linux_microphone._PACTL_ENV == {"LC_ALL": "C"}
    assert linux_microphone._DEFAULT_SOURCE == "@DEFAULT_SOURCE@"


def test_satisfies_the_protocol() -> None:
    microphone: Microphone = LinuxMicrophone()
    assert isinstance(microphone, LinuxMicrophone)


def test_linux_platform_builds_the_microphone() -> None:
    assert isinstance(linux_platform().microphone, LinuxMicrophone)


async def test_reads_default_source_and_mute(mic: LinuxMicrophone) -> None:
    assert await mic.default_source() == "alsa_input.test"
    assert await mic.is_muted() is False


async def test_set_mute_and_toggle(mic: LinuxMicrophone) -> None:
    await mic.set_muted(True)
    assert await mic.is_muted() is True
    await mic.set_muted("toggle")
    assert await mic.is_muted() is False
    await mic.set_muted("toggle")
    assert await mic.is_muted() is True
    await mic.set_muted(False)
    assert await mic.is_muted() is False


async def test_argv_and_locale(fake: FakePactl, mic: LinuxMicrophone) -> None:
    await mic.default_source()
    await mic.is_muted()
    await mic.set_muted(True)
    await mic.set_muted(False)
    await mic.set_muted("toggle")
    calls = fake.calls()
    assert [call["argv"] for call in calls] == [
        ["get-default-source"],
        ["get-source-mute", "@DEFAULT_SOURCE@"],
        ["set-source-mute", "@DEFAULT_SOURCE@", "1"],
        ["set-source-mute", "@DEFAULT_SOURCE@", "0"],
        ["set-source-mute", "@DEFAULT_SOURCE@", "toggle"],
    ]
    assert all(call["LC_ALL"] == "C" for call in calls)


async def test_locale_overrides_environment(
    fake: FakePactl, mic: LinuxMicrophone, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LC_ALL", "pl_PL.UTF-8")
    await mic.is_muted()
    assert fake.calls()[0]["LC_ALL"] == "C"


async def test_missing_program(tmp_path: Path) -> None:
    mic = missing_mic(tmp_path)
    for call in (mic.default_source(), mic.is_muted(), mic.set_muted(True)):
        with pytest.raises(MicrophoneError) as excinfo:
            await call
        assert excinfo.value.message == "pactl: brak programu"
        assert excinfo.value.missing is True


async def test_nonzero_exit_keeps_stderr_out_of_message(
    fake: FakePactl, mic: LinuxMicrophone
) -> None:
    fake.set_state(mode="fail")
    with capture_logs() as logs, pytest.raises(MicrophoneError) as excinfo:
        await mic.is_muted()
    assert excinfo.value.message == "pactl: kod wyjścia 1"
    assert excinfo.value.missing is False
    assert SECRET not in str(excinfo.value)
    failed = [entry for entry in logs if entry["event"] == "pactl_failed"]
    assert failed and SECRET in failed[0]["stderr"]  # stderr only in the log


async def test_unexpected_mute_output(fake: FakePactl, mic: LinuxMicrophone) -> None:
    fake.set_state(mode="garbage")
    with pytest.raises(MicrophoneError) as excinfo:
        await mic.is_muted()
    assert excinfo.value.message == "pactl: nieoczekiwane wyjście"
    assert excinfo.value.missing is False


async def test_empty_default_source(fake: FakePactl, mic: LinuxMicrophone) -> None:
    fake.set_state(source="")
    with pytest.raises(MicrophoneError) as excinfo:
        await mic.default_source()
    assert excinfo.value.message == "pactl: brak domyślnego źródła dźwięku"


async def test_timeout_kills_and_reaps_process(fake: FakePactl) -> None:
    mic = fake.microphone(timeout_s=0.3)
    fake.set_state(mode="sleep")
    started = time.monotonic()
    with pytest.raises(MicrophoneError) as excinfo:
        await mic.is_muted()
    assert time.monotonic() - started < 2
    assert excinfo.value.message == "pactl: brak odpowiedzi w 0.3 s"
    assert pid_gone(fake.last_pid())


async def test_cancellation_kills_and_reaps_process(fake: FakePactl, mic: LinuxMicrophone) -> None:
    fake.set_state(mode="sleep")
    task = asyncio.create_task(mic.is_muted())
    await wait_until(lambda: (fake.state_dir / "last.pid").exists())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pid_gone(fake.last_pid())


@pytest.mark.parametrize(
    "line",
    ["Event 'change' on source #3", "Event 'change' on server #-1", "Event 'new' on source #12"],
)
def test_relevant_events(line: str) -> None:
    assert linux_microphone._is_relevant_event(line) is True


@pytest.mark.parametrize(
    "line",
    [
        "Event 'new' on source-output #7",
        "Event 'change' on sink #1",
        "Event 'remove' on client #9",
        "Event 'change' on card #0",
        "Zdarzenie 'change' on source #3",
        "",
    ],
)
def test_irrelevant_events(line: str) -> None:
    assert linux_microphone._is_relevant_event(line) is False


# --- changes ------------------------------------------------------------------------------------


async def test_changes_yield_on_relevant_events_and_end_with_exit_code(
    fake: FakePactl, mic: LinuxMicrophone
) -> None:
    with pytest.raises(MicrophoneError) as excinfo:
        async with mic.changes() as changes:
            await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
            fake.emit("Event 'new' on source-output #7")
            fake.emit("Event 'change' on source #3")
            assert await asyncio.wait_for(anext(changes), 2) is None
            fake.quit()
            with pytest.raises(StopAsyncIteration):
                await asyncio.wait_for(anext(changes), 2)
    assert excinfo.value.message == "pactl subscribe zakończył się (kod 0)"
    assert excinfo.value.missing is False
    assert pid_gone(fake.subscribe_pid())
    assert fake.calls()[0] == {"argv": ["subscribe"], "LC_ALL": "C"}


async def test_changes_coalesce_a_burst(fake: FakePactl, mic: LinuxMicrophone) -> None:
    async with mic.changes() as changes:
        fake.emit("\n".join(f"Event 'change' on source #{n}" for n in range(8)))  # one chunk
        assert await asyncio.wait_for(anext(changes), 2) is None
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(changes), 0.2)
        fake.emit("Event 'change' on server #-1")
        assert await asyncio.wait_for(anext(changes), 2) is None


async def test_irrelevant_events_do_not_yield(fake: FakePactl, mic: LinuxMicrophone) -> None:
    async with mic.changes() as changes:
        fake.emit("Event 'new' on source-output #7")
        fake.emit("Event 'change' on sink #1")
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(changes), 0.2)


async def test_changes_survive_a_timeout_while_waiting(
    fake: FakePactl, mic: LinuxMicrophone
) -> None:
    async with mic.changes() as changes:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(changes), 0.1)
        fake.emit("Event 'change' on source #3")
        assert await asyncio.wait_for(anext(changes), 2) is None


async def test_changes_decode_invalid_utf8(fake: FakePactl, mic: LinuxMicrophone) -> None:
    async with mic.changes() as changes:
        fake.emit(b"Event 'change' on source #3 \xff")
        assert await asyncio.wait_for(anext(changes), 2) is None


async def test_changes_skip_an_overlong_line(fake: FakePactl, mic: LinuxMicrophone) -> None:
    async with mic.changes() as changes:
        fake.emit(b"x" * 300_000)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(anext(changes), 0.3)
        fake.emit("Event 'change' on source #3")
        assert await asyncio.wait_for(anext(changes), 2) is None


async def test_changes_exit_terminates_process(fake: FakePactl, mic: LinuxMicrophone) -> None:
    async with mic.changes():
        await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
    assert pid_gone(fake.subscribe_pid())


async def test_changes_cancellation_terminates_process(
    fake: FakePactl, mic: LinuxMicrophone
) -> None:
    async def hold() -> None:
        async with mic.changes() as changes:
            await anext(changes)

    task = asyncio.create_task(hold())
    await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pid_gone(fake.subscribe_pid())


async def test_changes_missing_program(tmp_path: Path) -> None:
    with pytest.raises(MicrophoneError) as excinfo:
        async with missing_mic(tmp_path).changes():
            pass
    assert excinfo.value.message == "pactl: brak programu"
    assert excinfo.value.missing is True


async def test_changes_eof_without_exit_code_has_constant_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class Stub:
        returncode = None

        def __init__(self, _pactl: str) -> None:
            pass

        async def __aenter__(self) -> "Stub":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def readline(self) -> str | None:
            return None

        async def drain_ready(self) -> list[str]:
            return []

    monkeypatch.setattr(linux_microphone, "_Subscription", Stub)
    with pytest.raises(MicrophoneError) as excinfo:
        async with LinuxMicrophone().changes() as changes:
            async for _ in changes:
                pass
    assert excinfo.value.message == "pactl subscribe zakończył się (brak kodu wyjścia)"
