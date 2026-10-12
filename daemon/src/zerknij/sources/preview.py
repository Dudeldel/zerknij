"""Podglądy tekstu w danych tematów (spec §5.4: obcięte do 140 znaków)."""

PREVIEW_CHARS = 140


def preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    """Tekst w jednej linii: ciągi białych znaków jako jedna spacja, najwyżej `limit` znaków.

    Dłuższy tekst kończy się `…` w miejscu ostatniego znaku.
    """
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"
