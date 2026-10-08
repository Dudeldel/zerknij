"""Atrapa openera adresów do testów akcji (nic nie uruchamia)."""

from dataclasses import dataclass, field


@dataclass
class RecordingOpener:
    """Zapamiętuje otwarte adresy i ich `match`; ustawiony `error` jest rzucany zamiast otwarcia."""

    urls: list[str] = field(default_factory=list)
    matches: list[str | None] = field(default_factory=list)
    error: Exception | None = None

    async def open(self, url: str, *, match: str | None = None) -> None:
        if self.error is not None:
            raise self.error
        self.urls.append(url)
        self.matches.append(match)
