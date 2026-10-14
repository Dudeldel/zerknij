"""Default microphone (spec §7.14): its name, mute state and change notifications.

`MicrophoneError` messages go to `health` (visible while locked) and to action responses, so
implementations build them only from constants and exit codes.
"""

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import Literal, Protocol


class MicrophoneError(Exception):
    """A failed microphone call; `missing` means the platform tool is not installed."""

    def __init__(self, message: str, *, missing: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.missing = missing


class Microphone(Protocol):
    async def default_source(self) -> str:
        """Name of the default audio source; raises MicrophoneError."""
        ...

    async def is_muted(self) -> bool:
        """Mute state of the default source; raises MicrophoneError."""
        ...

    async def set_muted(self, value: bool | Literal["toggle"]) -> None:
        """Mutes, unmutes or toggles the default source; raises MicrophoneError."""
        ...

    def changes(self) -> AbstractAsyncContextManager[AsyncIterator[None]]:
        """Change notifications: the iterator yields once per relevant change (a burst is one).

        Entering raises MicrophoneError when watching cannot start. The iterator ends when the
        underlying watcher exits; leaving the context then raises MicrophoneError.
        """
        ...
