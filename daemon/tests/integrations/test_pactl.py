"""`pactl` (M7, spec §7.14): wywołania, błędy ze stałych komunikatów, subskrypcja."""

import asyncio
import time
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from deskstation.integrations import pactl
from deskstation.integrations.pactl import (
    PactlError,
    PactlSubscription,
    get_default_source,
    get_source_mute,
    is_relevant_event,
    set_source_mute,
)
from tests.helpers.fake_pactl import SECRET, FakePactl, install_fake_pactl, pid_gone
from tests.helpers.wait import wait_until


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePactl:
    return install_fake_pactl(tmp_path, monkeypatch)


def test_constants() -> None:
    assert pactl.PACTL_TIMEOUT_S == 5.0
    assert pactl.PACTL_ENV == {"LC_ALL": "C"}
    assert pactl.DEFAULT_SOURCE == "@DEFAULT_SOURCE@"


async def test_reads_default_source_and_mute(fake: FakePactl) -> None:
    assert await get_default_source() == "alsa_input.test"
    assert await get_source_mute() is False


async def test_set_mute_and_toggle(fake: FakePactl) -> None:
    await set_source_mute(True)
    assert await get_source_mute() is True
    await set_source_mute("toggle")
    assert await get_source_mute() is False
    await set_source_mute("toggle")
    assert await get_source_mute() is True
    await set_source_mute(False)
    assert await get_source_mute() is False


async def test_argv_and_locale(fake: FakePactl) -> None:
    await get_default_source()
    await get_source_mute()
    await set_source_mute(True)
    await set_source_mute(False)
    await set_source_mute("toggle")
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
    fake: FakePactl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LC_ALL", "pl_PL.UTF-8")
    await get_source_mute()
    assert fake.calls()[0]["LC_ALL"] == "C"


async def test_missing_program(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(pactl, "PACTL", str(tmp_path / "nie-ma"))
    for call in (get_default_source(), get_source_mute(), set_source_mute(True)):
        with pytest.raises(PactlError) as excinfo:
            await call
        assert excinfo.value.message == "pactl: brak programu"
        assert excinfo.value.missing is True


async def test_nonzero_exit_keeps_stderr_out_of_message(fake: FakePactl) -> None:
    fake.set_state(mode="fail")
    with capture_logs() as logs, pytest.raises(PactlError) as excinfo:
        await get_source_mute()
    assert excinfo.value.message == "pactl: kod wyjścia 1"
    assert excinfo.value.missing is False
    assert SECRET not in str(excinfo.value)
    failed = [entry for entry in logs if entry["event"] == "pactl_failed"]
    assert failed and SECRET in failed[0]["stderr"]  # stderr tylko w logu


async def test_unexpected_mute_output(fake: FakePactl) -> None:
    fake.set_state(mode="garbage")
    with pytest.raises(PactlError) as excinfo:
        await get_source_mute()
    assert excinfo.value.message == "pactl: nieoczekiwane wyjście"
    assert excinfo.value.missing is False


async def test_empty_default_source(fake: FakePactl) -> None:
    fake.set_state(source="")
    with pytest.raises(PactlError) as excinfo:
        await get_default_source()
    assert excinfo.value.message == "pactl: brak domyślnego źródła dźwięku"


async def test_timeout_kills_and_reaps_process(
    fake: FakePactl, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pactl, "PACTL_TIMEOUT_S", 0.3)
    fake.set_state(mode="sleep")
    started = time.monotonic()
    with pytest.raises(PactlError) as excinfo:
        await get_source_mute()
    assert time.monotonic() - started < 2
    assert excinfo.value.message == "pactl: brak odpowiedzi w 0.3 s"
    assert pid_gone(fake.last_pid())


async def test_cancellation_kills_and_reaps_process(fake: FakePactl) -> None:
    fake.set_state(mode="sleep")
    task = asyncio.create_task(get_source_mute())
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
    assert is_relevant_event(line) is True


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
    assert is_relevant_event(line) is False


async def test_subscription_reads_lines_and_reports_exit_code(fake: FakePactl) -> None:
    async with PactlSubscription() as subscription:
        await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
        assert subscription.pid == fake.subscribe_pid()
        assert subscription.returncode is None
        fake.emit("Event 'change' on source #3")
        assert await asyncio.wait_for(subscription.readline(), 2) == "Event 'change' on source #3"
        fake.quit()
        assert await asyncio.wait_for(subscription.readline(), 2) is None
        assert subscription.returncode == 0
    assert pid_gone(fake.subscribe_pid())
    assert fake.calls()[0] == {"argv": ["subscribe"], "LC_ALL": "C"}


async def test_subscription_decodes_invalid_utf8(fake: FakePactl) -> None:
    async with PactlSubscription() as subscription:
        fake.emit(b"Event 'change' on source #3 \xff")
        line = await asyncio.wait_for(subscription.readline(), 2)
        assert line is not None
        assert line == "Event 'change' on source #3 \ufffd"


async def test_subscription_skips_overlong_line(fake: FakePactl) -> None:
    async with PactlSubscription() as subscription:
        fake.emit(b"x" * 300_000)
        fake.emit("Event 'change' on source #3")
        lines: list[str] = []
        while True:
            line = await asyncio.wait_for(subscription.readline(), 2)
            assert line is not None
            if line.startswith("Event"):
                break
            lines.append(line)
        assert all(not is_relevant_event(line) for line in lines)


async def test_drain_ready_returns_only_buffered_lines(fake: FakePactl) -> None:
    async with PactlSubscription() as subscription:
        fake.emit("\n".join(f"Event 'change' on source #{n}" for n in range(5)))
        assert await asyncio.wait_for(subscription.readline(), 2) == "Event 'change' on source #0"
        await asyncio.sleep(0.1)
        rest = await subscription.drain_ready()
        assert rest == [f"Event 'change' on source #{n}" for n in range(1, 5)]
        assert await subscription.drain_ready() == []  # nic więcej, bez czekania
        fake.emit("Event 'change' on source #9")
        assert await asyncio.wait_for(subscription.readline(), 2) == "Event 'change' on source #9"


async def test_subscription_exit_terminates_process(fake: FakePactl) -> None:
    async with PactlSubscription():
        await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
    assert pid_gone(fake.subscribe_pid())


async def test_subscription_cancellation_terminates_process(fake: FakePactl) -> None:
    async def hold() -> None:
        async with PactlSubscription() as subscription:
            await subscription.readline()

    task = asyncio.create_task(hold())
    await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists())
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert pid_gone(fake.subscribe_pid())


async def test_subscription_missing_program(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pactl, "PACTL", str(tmp_path / "nie-ma"))
    with pytest.raises(PactlError) as excinfo:
        async with PactlSubscription():
            pass
    assert excinfo.value.message == "pactl: brak programu"
    assert excinfo.value.missing is True
