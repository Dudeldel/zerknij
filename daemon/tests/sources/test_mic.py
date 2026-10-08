"""Źródło `mic` (M7, spec §7.14): subskrypcja `pactl`, kontrola okresowa, `set_mute`."""

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from structlog.testing import capture_logs

from deskstation.core.db import Database
from deskstation.core.errors import SourceFailure
from deskstation.core.events import EventBus
from deskstation.core.store import StateStore
from deskstation.core.supervisor import SourceContext, Supervisor
from deskstation.core.topics import ErrorKind, TopicState, TopicStatus
from deskstation.integrations import pactl
from deskstation.integrations.pactl import PactlError, PactlSubscription
from deskstation.sources import mic
from deskstation.sources.mic import CHECK_INTERVAL_S, MicSource
from tests.helpers.clock import FakeClock
from tests.helpers.fake_pactl import SECRET, FakePactl, install_fake_pactl, pid_gone
from tests.helpers.wait import wait_until

Env = tuple[StateStore, MicSource, FakePactl]


@pytest.fixture
def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakePactl:
    return install_fake_pactl(tmp_path, monkeypatch)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
async def env(fake: FakePactl, clock: FakeClock) -> AsyncIterator[Env]:
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = MicSource(check_interval_s=0.2)
    supervisor.add(source)
    supervisor.start()
    yield store, source, fake
    await supervisor.stop()


def state(store: StateStore) -> TopicState:
    current = store.get("mic")
    assert current is not None
    return current


def is_muted(store: StateStore, muted: bool) -> bool:
    data = state(store).data
    return state(store).status == TopicStatus.OK and data is not None and data["muted"] is muted


def test_defaults() -> None:
    assert CHECK_INTERVAL_S == 30.0
    assert MicSource.topic == "mic"


async def test_publishes_initial_state(env: Env) -> None:
    store, _source, _fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    assert state(store).data == {"muted": False, "source": "alsa_input.test"}


async def test_subscribes_before_first_read(
    fake: FakePactl, monkeypatch: pytest.MonkeyPatch
) -> None:
    order: list[str] = []
    enter = PactlSubscription.__aenter__
    read_source = mic.get_default_source

    async def spy_enter(self: PactlSubscription) -> PactlSubscription:
        result = await enter(self)
        order.append("subscribe")
        return result

    async def spy_read() -> str:
        order.append("read")
        return await read_source()

    monkeypatch.setattr(PactlSubscription, "__aenter__", spy_enter)
    monkeypatch.setattr(mic, "get_default_source", spy_read)
    source = MicSource(check_interval_s=60)
    supervisor = Supervisor(
        StateStore(Database(None), FakeClock()), EventBus(FakeClock()), FakeClock()
    )
    supervisor.add(source)
    task = asyncio.create_task(source.run(SourceContext(supervisor, "mic")))
    try:
        await wait_until(lambda: "read" in order, timeout=2)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert order[:2] == ["subscribe", "read"]


async def test_source_event_triggers_read(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.set_state(muted=True)
    fake.emit("Event 'change' on source #3")
    await wait_until(lambda: is_muted(store, True), timeout=1)


async def test_unrelated_event_does_not_trigger_read(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    before = fake.count("get-source-mute")
    fake.emit("Event 'new' on source-output #7")
    await asyncio.sleep(0.15)  # krócej niż kontrola okresowa (0,2 s)
    assert fake.count("get-source-mute") == before


async def test_periodic_check_without_events(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.set_state(muted=True)
    await wait_until(lambda: is_muted(store, True), timeout=1)
    fake.set_state(muted=False)
    await wait_until(lambda: is_muted(store, False), timeout=1)


async def test_publishes_only_on_change(env: Env, clock: FakeClock) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    published = state(store).updated_at
    clock.advance(60)  # publikacja przestawiłaby `updated_at` na nowy czas
    reads = fake.count("get-source-mute")
    await wait_until(lambda: fake.count("get-source-mute") >= reads + 2, timeout=2)
    assert state(store).updated_at == published  # odczyty bez zmiany nie publikują
    fake.set_state(muted=True)
    await wait_until(lambda: is_muted(store, True), timeout=1)
    assert state(store).updated_at != published


async def test_burst_of_events_is_one_read(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    before = fake.count("get-source-mute")
    fake.set_state(muted=True)
    fake.emit("\n".join(["Event 'change' on source #3"] * 8))  # jedna porcja w potoku
    await wait_until(lambda: is_muted(store, True), timeout=1)
    await asyncio.sleep(0.1)  # krócej niż kontrola okresowa (0,2 s)
    assert fake.count("get-source-mute") == before + 1


async def test_subscribe_exit_is_a_failure(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.quit()
    await wait_until(lambda: state(store).status == TopicStatus.STALE, timeout=2)
    error = state(store).error
    assert error is not None
    assert error.kind == ErrorKind.UNAVAILABLE
    assert error.message == "pactl subscribe zakończył się (kod 0)"


async def test_read_failure_marks_stale_and_recovers(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.set_state(mode="fail")
    fake.emit("Event 'change' on source #3")
    await wait_until(lambda: state(store).status == TopicStatus.STALE, timeout=1)
    error = state(store).error
    assert error is not None
    assert error.message == "pactl: kod wyjścia 1"
    assert SECRET not in error.message
    fake.set_state(mode="ok", muted=True)
    fake.emit("Event 'change' on source #3")
    await wait_until(lambda: is_muted(store, True), timeout=1)
    assert state(store).error is None


async def test_failure_republishes_even_when_data_unchanged(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.set_state(mode="fail")
    await wait_until(lambda: state(store).status == TopicStatus.STALE, timeout=1)
    fake.set_state(mode="ok")  # te same dane co przed awarią
    await wait_until(lambda: is_muted(store, False), timeout=1)


async def test_cancel_run_kills_subscribe_process(fake: FakePactl) -> None:
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = MicSource(check_interval_s=0.2)
    supervisor.add(source)
    ctx = SourceContext(supervisor, "mic")
    task = asyncio.create_task(source.run(ctx))
    await wait_until(lambda: (fake.state_dir / "subscribe.pid").exists(), timeout=2)
    pid = fake.subscribe_pid()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await wait_until(lambda: pid_gone(pid), timeout=1)


async def test_eof_without_exit_code_has_constant_message(
    monkeypatch: pytest.MonkeyPatch, fake: FakePactl
) -> None:
    class Stub:
        returncode = None

        async def __aenter__(self) -> "Stub":
            return self

        async def __aexit__(self, *_exc: object) -> None:
            return None

        async def readline(self) -> str | None:
            return None

        async def drain_ready(self) -> list[str]:
            return []

    monkeypatch.setattr(mic, "PactlSubscription", Stub)
    clock = FakeClock()
    supervisor = Supervisor(StateStore(Database(None), clock), EventBus(clock), clock)
    source = MicSource()
    supervisor.add(source)
    with pytest.raises(SourceFailure) as excinfo:
        await source.run(SourceContext(supervisor, "mic"))
    assert excinfo.value.message == "pactl subscribe zakończył się (brak kodu wyjścia)"


async def test_overlong_line_does_not_break_source(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    fake.set_state(muted=True)
    fake.emit(b"x" * 300_000)
    fake.emit("Event 'change' on source #3")
    await wait_until(lambda: is_muted(store, True), timeout=1)


async def test_missing_program_is_source_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(pactl, "PACTL", str(tmp_path / "nie-ma"))
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock)
    source = MicSource()
    supervisor.add(source)
    with pytest.raises(SourceFailure) as excinfo:
        await source.run(SourceContext(supervisor, "mic"))
    assert excinfo.value.kind == ErrorKind.UNAVAILABLE
    assert excinfo.value.message == "pactl: brak programu"


async def test_logs_have_no_secret(env: Env) -> None:
    store, _source, fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    with capture_logs() as logs:
        fake.set_state(mode="fail")
        fake.emit("Event 'change' on source #3")
        await wait_until(lambda: state(store).status == TopicStatus.STALE, timeout=1)
    assert any(entry["event"] == "pactl_failed" for entry in logs)
    for entry in logs:
        leaked = {key for key, value in entry.items() if SECRET in str(value)}
        assert leaked <= ({"stderr"} if entry["event"] == "pactl_failed" else set())


# --- set_mute -----------------------------------------------------------------------------------


async def test_set_mute_publishes_immediately(env: Env) -> None:
    store, source, _fake = env
    await wait_until(lambda: state(store).status == TopicStatus.OK, timeout=1)
    assert await source.set_mute("toggle") is True
    assert is_muted(store, True)  # bez czekania na zdarzenie ani kontrolę
    assert await source.set_mute(False) is False
    assert is_muted(store, False)
    assert await source.set_mute(True) is True


async def test_set_mute_without_run_returns_state(fake: FakePactl) -> None:
    source = MicSource()
    assert await source.set_mute(True) is True
    assert await source.set_mute("toggle") is False


async def test_set_mute_propagates_pactl_error(fake: FakePactl) -> None:
    source = MicSource()
    fake.set_state(mode="fail")
    with pytest.raises(PactlError) as excinfo:
        await source.set_mute(True)
    assert excinfo.value.message == "pactl: kod wyjścia 1"
