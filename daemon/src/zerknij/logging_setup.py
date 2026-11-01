"""structlog configuration: JSON on stdout (journald) with secret masking (spec §11)."""

import json
import logging
import logging.handlers
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import quote

import structlog
from aiohttp.http_exceptions import HttpProcessingError
from structlog.typing import EventDict, Processor, WrappedLogger

MASK = "***"
ELLIPSIS = "…"
MAX_DEPTH = 20
MIN_SECRET_LENGTH = 8
SENSITIVE_SUFFIXES = ("token", "secret", "password", "authorization", "cookie", "api_key", "apikey")
QUIET_LOGGERS = ("httpx", "httpcore", "aiohttp.access")
HANDLER_NAME = "zerknij-json"
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3
# aiohttp server loggers that record exceptions from request handling (web_protocol).
AIOHTTP_SERVER_LOGGERS = ("aiohttp.server", "aiohttp.web", "aiohttp.access", "aiohttp.internal")


def is_sensitive_key(key: object) -> bool:
    """Sensitive key: normalized name equal to or ending with one of the suffixes."""
    return str(key).lower().replace("-", "_").endswith(SENSITIVE_SUFFIXES)


class SecretMasker:
    """structlog processor: masks known secret values and fields with sensitive names."""

    def __init__(self) -> None:
        self._secrets: set[str] = set()
        self._longest_first: tuple[str, ...] = ()

    def add(self, *values: str) -> None:
        for value in values:
            if len(value) >= MIN_SECRET_LENGTH:
                self._secrets.add(value)
                self._secrets.add(quote(value, safe=""))
        self._longest_first = tuple(sorted(self._secrets, key=len, reverse=True))

    def remove(self, *values: str) -> None:
        """Removes the values (and their `quote()` forms); an unknown value is not an error."""
        for value in values:
            self._secrets.discard(value)
            self._secrets.discard(quote(value, safe=""))
        self._longest_first = tuple(sorted(self._secrets, key=len, reverse=True))

    def clear(self) -> None:
        self._secrets.clear()
        self._longest_first = ()

    def mask_text(self, text: str) -> str:
        for secret in self._longest_first:
            text = text.replace(secret, MASK)
        return text

    def _mask(self, value: Any, depth: int = 0, ancestors: frozenset[int] = frozenset()) -> Any:
        if depth > MAX_DEPTH:
            return ELLIPSIS
        if isinstance(value, str):
            return self.mask_text(value)
        if not isinstance(value, Mapping | list | tuple | set | frozenset):
            return value
        if id(value) in ancestors:
            return ELLIPSIS
        ancestors = ancestors | {id(value)}
        if isinstance(value, Mapping):
            return {
                self.mask_text(str(key)): MASK
                if is_sensitive_key(key)
                else self._mask(item, depth + 1, ancestors)
                for key, item in value.items()
            }
        if isinstance(value, tuple):
            return tuple(self._mask(item, depth + 1, ancestors) for item in value)
        return [self._mask(item, depth + 1, ancestors) for item in value]

    def __call__(self, logger: WrappedLogger, method_name: str, event_dict: EventDict) -> EventDict:
        for key in list(event_dict):
            if is_sensitive_key(key):
                event_dict[key] = MASK
            else:
                event_dict[key] = self._mask(event_dict[key])
        return event_dict


masker = SecretMasker()


def _json_default(obj: object) -> str:
    """Fallback serialization of non-primitives: a masked repr."""
    try:
        text = repr(obj)
    except Exception:
        text = f"<{type(obj).__name__}>"
    return masker.mask_text(text)


class MaskingStreamHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """StreamHandler that does not print the raw record on a formatting error."""

    def handleError(self, record: logging.LogRecord) -> None:
        # The default handleError prints msg and args to stderr from before masking.
        error = masker.mask_text(repr(sys.exc_info()[1]))
        line = {"event": "logging_error", "level": "error", "logger": record.name, "error": error}
        try:
            self.stream.write(json.dumps(line, ensure_ascii=False) + self.terminator)
            self.flush()
        except Exception:
            pass


class MaskingFileHandler(logging.handlers.RotatingFileHandler):
    """Size-rotated file handler with the same error handling as `MaskingStreamHandler`."""

    def handleError(self, record: logging.LogRecord) -> None:
        error = masker.mask_text(repr(sys.exc_info()[1]))
        line = {"event": "logging_error", "level": "error", "logger": record.name, "error": error}
        try:
            if self.stream is not None:
                self.stream.write(json.dumps(line, ensure_ascii=False) + self.terminator)
                self.flush()
        except Exception:
            pass


def _exception_chain(exc: BaseException | None) -> list[BaseException]:
    chain: list[BaseException] = []
    while exc is not None and exc not in chain:
        chain.append(exc)
        exc = exc.__cause__ or exc.__context__
    return chain


class HttpParserErrorFilter(logging.Filter):
    """Removes the exception text of the HTTP parser from aiohttp records.

    On a framing error (wrong chunk length, `Content-Length` shorter than the body) the aiohttp
    parser quotes in the text of `BadHttpMessage`/`BadHttpMethod` the bytes around the error, i.e. a
    fragment of the body, e.g. of a Claude hook with a prompt. `web_protocol` logs such an exception
    with `exc_info` before the token middleware kicks in. The filter works on the logger, so it
    changes the record before any handler sees it (also pytest `caplog`). What remains is the
    aiohttp message (fixed text and client address), the class names of the exception chain and the
    HTTP code.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        exc = record.exc_info[1] if record.exc_info else None
        chain = _exception_chain(exc)
        parser_errors = [e for e in chain if isinstance(e, HttpProcessingError)]
        if parser_errors:
            names = " <- ".join(type(e).__name__ for e in chain)
            record.msg = f"{record.getMessage()} ({names}, {parser_errors[0].code})"
            record.args = ()
            record.exc_info = None
            record.exc_text = None
        return True


http_parser_error_filter = HttpParserErrorFilter()


def configure_logging(level: str, *, log_file: Path | None = None) -> None:
    """JSON lines with masking on stdout, or, with `log_file`, in a size-rotated UTF-8 file
    (nothing then goes to stdout: `pythonw.exe` has none)."""
    level_no = logging.getLevelNamesMapping()[level]
    if log_file is None:
        reconfigure = getattr(sys.stdout, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(errors="backslashreplace")

    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.format_exc_info,
    ]
    structlog.configure(
        processors=[
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level_no),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    handler: logging.Handler
    if log_file is None:
        handler = MaskingStreamHandler(sys.stdout)
    else:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = MaskingFileHandler(
            log_file, maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS, encoding="utf-8"
        )
    handler.set_name(HANDLER_NAME)
    handler.setFormatter(
        structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=shared,
            processors=[
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                masker,
                structlog.processors.JSONRenderer(ensure_ascii=False, default=_json_default),
            ],
        )
    )
    root = logging.getLogger()
    for old in [h for h in root.handlers if h.get_name() == HANDLER_NAME]:
        root.removeHandler(old)
        old.close()
    root.addHandler(handler)
    root.setLevel(level_no)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, level_no))
    for name in AIOHTTP_SERVER_LOGGERS:
        logger = logging.getLogger(name)
        if http_parser_error_filter not in logger.filters:
            logger.addFilter(http_parser_error_filter)
