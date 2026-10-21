"""Polish text of a message, for tests that compare it with an expected sentence."""

from zerknij.core.i18n import Message
from zerknij.i18n import load_texts


def pl(message: Message) -> str:
    return load_texts("pl").render(message)
