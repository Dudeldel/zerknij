"""Microphone on Windows: the default capture endpoint through Core Audio, `WindowsMicrophone`.

A dedicated COM thread (`THREAD_NAME`, multithreaded apartment) owns the endpoint and runs the
requests from its queue one after another. The endpoint comes from `endpoint_factory` (by default
`core_audio.default_capture_endpoint`, which imports pycaw and comtypes on that thread; see
`core_audio` for why only there) and is acquired on the first request that needs it. The thread
runs while anything uses the microphone (a call or a `changes()` context): calls during a watch
share its thread and endpoint, and when the last user leaves, the thread unregisters, releases the
endpoint, leaves COM and ends.

While there are watches, two registrations live on the COM thread: the default-device notifier
(from `notifier_factory`, on an enumerator of its own) for the whole watch period, whether or not
there is an endpoint, and the volume callback of the current endpoint. Core Audio calls both on its
pool threads (LMic1); they only hop. A volume or mute change wakes every watch on its event loop
(`call_soon_threadsafe`); a change of the default capture device (flow `CAPTURE_FLOW`, role
`CAPTURE_ROLE`, the one the endpoint is fetched with) also queues a re-acquisition on the COM
thread before the wake-up, so the reads that follow see the new endpoint, with the volume callback
moved to it. A device that appears after there was none is found the same way. A failed call drops
the endpoint; during a watch a re-acquisition follows at once, so mute changes are not missed.

`MicrophoneError` messages are constants and the exception's class name: they reach `health`,
which is visible while locked.
"""

import sys

assert sys.platform == "win32"

import asyncio
import ctypes
import queue
import threading
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import AbstractAsyncContextManager
from types import TracebackType
from typing import Any, Literal, Self

import structlog

from zerknij.platform.microphone import MicrophoneError

log = structlog.get_logger(__name__)

NO_DEVICE = "Mikrofon: brak urządzenia"
THREAD_NAME = "zerknij-microphone"
CAPTURE_FLOW = "eCapture"
CAPTURE_ROLE = "eMultimedia"
# Notifications within this window after the first one are one change.
BURST_S = 0.05
STOP_TIMEOUT_S = 1.0
_COINIT_MULTITHREADED = 0x0

type _Request = Callable[[], None]


def _default_endpoint() -> Any:
    """The default capture endpoint through pycaw, or None without one (COM thread only)."""
    from zerknij.platform.windows import core_audio

    return core_audio.default_capture_endpoint()


def _default_notifier() -> Any:
    """Default-device notifications through pycaw (COM thread only)."""
    from zerknij.platform.windows import core_audio

    return core_audio.default_device_notifier()


def _error(exc: Exception) -> MicrophoneError:
    """Only the exception's class: COM error texts are not ours to show."""
    if isinstance(exc, MicrophoneError):
        return exc
    return MicrophoneError(f"Mikrofon: {type(exc).__name__}")


def _quietly(unwatch: Callable[[], None]) -> None:
    try:
        unwatch()
    except Exception as exc:  # a gone device: its callbacks go with it
        log.warning("microphone_unwatch_failed", error=type(exc).__name__)


class _Watch:
    """One `changes()` context: wake-ups on its event loop."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.wake = asyncio.Event()
        self.active = True  # loop thread only

    def notify(self) -> None:
        """From any thread to the loop thread."""
        try:
            self.loop.call_soon_threadsafe(self._wake)
        except RuntimeError:
            pass  # the loop is closed: the watch is over

    def _wake(self) -> None:
        if self.active:
            self.wake.set()


class _ComThread:
    """The COM thread: owns the endpoint and the notifier and runs the queued requests in order."""

    def __init__(
        self, endpoint_factory: Callable[[], Any], notifier_factory: Callable[[], Any]
    ) -> None:
        self._endpoint_factory = endpoint_factory
        self._notifier_factory = notifier_factory
        self._requests: queue.SimpleQueue[_Request | None] = queue.SimpleQueue()
        self.finished: Future[None] = Future()
        # COM thread only.
        self._endpoint: Any = None
        self._watched = False  # whether `_endpoint` has the volume callback registered
        self._notifier: Any = None  # registered while there are watches
        # Replaced whole on the COM thread, read by the pool threads' callbacks.
        self._watches: tuple[_Watch, ...] = ()
        self._thread = threading.Thread(target=self._main, name=THREAD_NAME, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def submit[T](self, call: Callable[[Any], T]) -> Future[T]:
        """Runs `call(endpoint)` on the COM thread; an error becomes a `MicrophoneError`.

        A cancelled future that has not started yet is skipped.
        """
        future: Future[T] = Future()

        def run() -> None:
            if not future.set_running_or_notify_cancel():
                return
            try:
                result = call(self._current())
            except Exception as exc:
                if not isinstance(exc, MicrophoneError):
                    log.warning("microphone_call_failed", error=type(exc).__name__)
                if self._endpoint is not None:
                    self._drop()
                    if self._watches:  # watched again at once: no mute change is missed
                        self._requests.put(self._reacquire)
                future.set_exception(_error(exc))
            except BaseException as exc:  # e.g. a test guard's failure: passed on as it is
                future.set_exception(exc)
            else:
                future.set_result(result)

        self._requests.put(run)
        return future

    def add_watch(self, watch: _Watch) -> Future[None]:
        """Adds `watch` to the woken ones; the first one registers the notifier and the volume
        callback (both or neither)."""

        def add(endpoint: Any) -> None:
            if not self._watches:
                notifier = self._notifier_factory()
                notifier.watch(self._on_default_device)
                try:
                    if not self._watched:
                        endpoint.watch(self._on_volume)
                        self._watched = True
                except BaseException:
                    _quietly(notifier.unwatch)
                    raise
                self._notifier = notifier
            self._watches = (*self._watches, watch)

        return self.submit(add)

    def remove_watch(self, watch: _Watch) -> None:
        """Queued without a future, so a cancellation cannot skip it; the last watch out
        unregisters the volume callback and the notifier."""

        def remove() -> None:
            self._watches = tuple(other for other in self._watches if other is not watch)
            if not self._watches:
                self._unwatch_all()

        self._requests.put(remove)

    def stop(self) -> None:
        """Ends the thread after the requests queued so far."""
        self._requests.put(None)

    async def wait_stopped(self, timeout_s: float) -> None:
        try:
            async with asyncio.timeout(timeout_s):
                # Shielded: a cancelled wait must not cancel `finished` under the thread.
                await asyncio.shield(asyncio.wrap_future(self.finished))
        except TimeoutError:
            log.warning("microphone_thread_stop_timeout", timeout_s=timeout_s)
            return
        self._thread.join(timeout_s)  # it has only to return after reporting the end

    def _main(self) -> None:
        initialized = False
        try:
            # A new thread: this joins the multithreaded apartment. The default factories later
            # import comtypes, and if that is its first import, comtypes calls `CoInitializeEx`
            # here once more (same apartment, so it succeeds with S_FALSE); that extra count is
            # never balanced on this thread (comtypes uninitialises at exit, on the main thread).
            ctypes.oledll.ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
            initialized = True
        except OSError as exc:
            log.warning("microphone_com_init_failed", error=type(exc).__name__)
        try:
            while (request := self._requests.get()) is not None:
                try:
                    request()
                except BaseException as exc:  # the thread serves on; `submit` reports its own
                    log.error("microphone_request_failed", error=type(exc).__name__)
        finally:
            self._watches = ()
            self._unwatch_all()
            self._endpoint = None  # releases the COM objects before leaving COM
            if initialized:
                ctypes.windll.ole32.CoUninitialize()
            self.finished.set_result(None)

    def _current(self) -> Any:
        """The endpoint, acquired (and watched while there are watches) when there is none."""
        if self._endpoint is None:
            endpoint = self._endpoint_factory()
            if endpoint is None:
                raise MicrophoneError(NO_DEVICE)
            if self._watches:
                endpoint.watch(self._on_volume)
            self._watched = bool(self._watches)
            self._endpoint = endpoint
        return self._endpoint

    def _drop(self) -> None:
        """Releases the endpoint and its volume callback; the notifier stays."""
        endpoint, self._endpoint = self._endpoint, None
        if self._watched:
            self._watched = False
            _quietly(endpoint.unwatch)

    def _unwatch_all(self) -> None:
        if self._watched:
            self._watched = False
            _quietly(self._endpoint.unwatch)
        notifier, self._notifier = self._notifier, None
        if notifier is not None:
            _quietly(notifier.unwatch)

    def _reacquire(self) -> None:
        """After a default-device change or a failed call: the volume callback moves to the
        current default endpoint, if there is one (the notifier reports the next change)."""
        self._drop()
        if not self._watches:
            return
        try:
            self._current()
        except Exception as exc:  # the next read reports it
            log.info("microphone_reacquire_failed", error=type(exc).__name__)

    def _on_volume(self) -> None:
        """A COM pool thread: volume or mute of the endpoint changed."""
        for watch in self._watches:
            watch.notify()

    def _on_default_device(self, flow: str, role: str) -> None:
        """A COM pool thread: a default device changed (one notification per flow and role)."""
        if flow != CAPTURE_FLOW or role != CAPTURE_ROLE:
            return
        self._requests.put(self._reacquire)  # before the wake-up: later reads see the new one
        self._on_volume()


class WindowsMicrophone:
    """`Microphone` over Core Audio. `endpoint_factory` (the default capture endpoint, or None
    without one) and `notifier_factory` (default-device notifications) are test seams."""

    def __init__(
        self,
        *,
        endpoint_factory: Callable[[], Any] = _default_endpoint,
        notifier_factory: Callable[[], Any] = _default_notifier,
    ) -> None:
        self._endpoint_factory = endpoint_factory
        self._notifier_factory = notifier_factory
        self._thread: _ComThread | None = None
        self._users = 0

    async def default_source(self) -> str:
        return await self._call(lambda endpoint: str(endpoint.name()))

    async def is_muted(self) -> bool:
        return await self._call(lambda endpoint: bool(endpoint.get_mute()))

    async def set_muted(self, value: bool | Literal["toggle"]) -> None:
        def set_mute(endpoint: Any) -> None:
            endpoint.set_mute(not endpoint.get_mute() if value == "toggle" else value)

        await self._call(set_mute)

    def changes(self) -> "_Changes":
        return _Changes(self)

    async def _call[T](self, call: Callable[[Any], T]) -> T:
        thread = self._use()
        try:
            return await asyncio.wrap_future(thread.submit(call))
        finally:
            await self._release(thread)

    def _use(self) -> _ComThread:
        """The COM thread, started when nothing uses it yet."""
        if self._thread is None:
            self._thread = _ComThread(self._endpoint_factory, self._notifier_factory)
            self._thread.start()
        self._users += 1
        return self._thread

    async def _release(self, thread: _ComThread) -> None:
        """The last user out stops the thread and waits for it."""
        self._users -= 1
        if self._users > 0:
            return
        self._thread = None
        thread.stop()
        await thread.wait_stopped(STOP_TIMEOUT_S)


class _Changes(AbstractAsyncContextManager["_Changes"]):
    """Mute and default-device notifications, once per burst (`BURST_S`).

    Entering raises `MicrophoneError` without a default capture device. Waiting may be interrupted
    (e.g. by a timeout) without losing a change: the wake-up is cleared only once the burst is
    over.
    """

    def __init__(self, microphone: WindowsMicrophone) -> None:
        self._microphone = microphone
        self._watch: _Watch | None = None
        self._thread: _ComThread | None = None

    async def __aenter__(self) -> Self:
        watch = _Watch(asyncio.get_running_loop())
        thread = self._microphone._use()
        self._watch, self._thread = watch, thread
        try:
            await asyncio.wrap_future(thread.add_watch(watch))
        except BaseException:
            await self._close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._close()

    async def _close(self) -> None:
        watch, thread = self._watch, self._thread
        self._watch = self._thread = None
        if watch is None or thread is None:
            return
        watch.active = False
        thread.remove_watch(watch)
        await self._microphone._release(thread)

    def __aiter__(self) -> Self:
        return self

    async def __anext__(self) -> None:
        watch = self._watch
        assert watch is not None  # inside the context
        await watch.wake.wait()
        await asyncio.sleep(BURST_S)  # the rest of the burst
        watch.wake.clear()
