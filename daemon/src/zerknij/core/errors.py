"""Classified data source error (spec §5.3 `error.kind`, §11)."""

from zerknij.core.topics import ErrorKind


class SourceFailure(Exception):
    """Source error with a classification.

    `message` is seen by clients, also through the `health` topic while the screen is locked, so it
    must not contain content (email subjects, titles, response content) or secrets.
    """

    def __init__(
        self, kind: ErrorKind, message: str, *, retry_after_s: float | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.retry_after_s = retry_after_s
