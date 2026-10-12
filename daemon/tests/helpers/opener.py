"""Address opener stand-in for action tests (launches nothing)."""

from dataclasses import dataclass, field


@dataclass
class RecordingOpener:
    """Records opened addresses and their `match`; a set `error` is raised instead of opening."""

    urls: list[str] = field(default_factory=list)
    matches: list[str | None] = field(default_factory=list)
    error: Exception | None = None

    async def open(self, url: str, *, match: str | None = None) -> None:
        if self.error is not None:
            raise self.error
        self.urls.append(url)
        self.matches.append(match)
