"""`doctor` line of the mic module: the default source and its mute state."""

from zerknij.core.checks import Check
from zerknij.core.i18n import Message, Param
from zerknij.core.modules import DoctorCheck
from zerknij.platform.base import Capability
from zerknij.platform.microphone import Microphone, MicrophoneError


async def check_mic(microphone: Microphone | None) -> Check:
    # The loader guarantees the capability; the branch stays for direct callers and tests.
    if microphone is None:
        return Check(
            "mic.check_name",
            False,
            "check.no_capability",
            {"capability": str(Capability.Microphone)},
        )
    try:
        source = await microphone.default_source()
        muted = await microphone.is_muted()
    except MicrophoneError as exc:
        return Check("mic.check_name", False, "check.message", {"message": exc.message})
    answer = Message("mic.check.yes") if muted else Message("mic.check.no")
    params: dict[str, Param] = {"source": source, "muted": answer}
    return Check("mic.check_name", True, "mic.check.default_source", params)


def mic_checks(microphone: Microphone) -> list[DoctorCheck]:
    async def default_source() -> list[Check]:
        return [await check_mic(microphone)]

    return [default_source]
