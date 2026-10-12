"""Text previews in topic data (spec §5.4: truncated to 140 characters)."""

PREVIEW_CHARS = 140


def preview(text: str, limit: int = PREVIEW_CHARS) -> str:
    """Single-line text: runs of whitespace as one space, at most `limit` characters.

    Longer text ends with `…` in place of the last character.
    """
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    return flat[: limit - 1].rstrip() + "…"
