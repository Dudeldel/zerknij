"""Sklasyfikowany błąd źródła danych (spec §5.3 `error.kind`, §11)."""

from deskstation.core.topics import ErrorKind


class SourceFailure(Exception):
    """Błąd źródła z klasyfikacją.

    `message` widzą klienci, także przez temat `health` przy zablokowanym ekranie, więc nie może
    zawierać treści (tematów maili, tytułów, treści odpowiedzi) ani sekretów.
    """

    def __init__(
        self, kind: ErrorKind, message: str, *, retry_after_s: float | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after_s = retry_after_s
