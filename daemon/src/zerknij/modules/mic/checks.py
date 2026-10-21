"""`doctor` line of the mic module: the default source and its mute state."""

from zerknij.core.checks import Check
from zerknij.core.modules import DoctorCheck
from zerknij.platform.base import Capability
from zerknij.platform.microphone import Microphone, MicrophoneError


async def check_mic(microphone: Microphone | None) -> Check:
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if microphone is None:
        return Check.plain("mic", False, f"Brak {Capability.Microphone} na tej platformie")
    try:
        source = await microphone.default_source()
        muted = await microphone.is_muted()
    except MicrophoneError as exc:
        return Check.plain("mic", False, exc.message)
    return Check.plain("mic", True, f"{source}, wyciszony: {'tak' if muted else 'nie'}")


def mic_checks(microphone: Microphone) -> list[DoctorCheck]:
    async def default_source() -> list[Check]:
        return [await check_mic(microphone)]

    return [default_source]
