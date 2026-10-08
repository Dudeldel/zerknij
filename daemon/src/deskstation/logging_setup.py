"""Konfiguracja structlog: JSON na stdout (journald) z maskowaniem sekretów (spec §11)."""

import json
import logging
import sys
from collections.abc import Mapping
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
HANDLER_NAME = "deskstation-json"
# Loggery serwera aiohttp, które zapisują wyjątki z obsługi żądań (web_protocol).
AIOHTTP_SERVER_LOGGERS = ("aiohttp.server", "aiohttp.web", "aiohttp.access", "aiohttp.internal")


def is_sensitive_key(key: object) -> bool:
    """Klucz wrażliwy: znormalizowana nazwa równa lub kończąca się jednym z sufiksów."""
    return str(key).lower().replace("-", "_").endswith(SENSITIVE_SUFFIXES)


class SecretMasker:
    """Procesor structlog: maskuje znane wartości sekretów i pola o wrażliwych nazwach."""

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
        """Zdejmuje wartości (i ich wersje z `quote()`); nieznana wartość to nie błąd."""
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
    """Zapasowa serializacja nieprymitywów: zamaskowany repr."""
    try:
        text = repr(obj)
    except Exception:
        text = f"<{type(obj).__name__}>"
    return masker.mask_text(text)


class MaskingStreamHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """StreamHandler, który przy błędzie formatowania nie wypisuje surowego rekordu."""

    def handleError(self, record: logging.LogRecord) -> None:
        # Domyślny handleError drukuje na stderr msg i args sprzed maskowania.
        error = masker.mask_text(repr(sys.exc_info()[1]))
        line = {"event": "logging_error", "level": "error", "logger": record.name, "error": error}
        try:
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
    """Usuwa z rekordów aiohttp treść wyjątków parsera HTTP.

    Przy błędzie ramkowania (zła długość kawałka, `Content-Length` krótszy niż ciało) parser
    aiohttp cytuje w treści `BadHttpMessage`/`BadHttpMethod` bajty wokół błędu, czyli fragment
    ciała, np. hooka Claude z promptem. `web_protocol` loguje taki wyjątek z `exc_info`, zanim
    zadziała middleware tokenu. Filtr działa na loggerze, więc zmienia rekord, zanim zobaczy go
    jakikolwiek handler (także pytest `caplog`). Zostaje komunikat aiohttp (stały tekst i adres
    klienta), nazwy klas łańcucha wyjątków i kod HTTP.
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


def configure_logging(level: str) -> None:
    level_no = logging.getLevelNamesMapping()[level]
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

    handler = MaskingStreamHandler(sys.stdout)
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
    root.addHandler(handler)
    root.setLevel(level_no)
    for name in QUIET_LOGGERS:
        logging.getLogger(name).setLevel(max(logging.WARNING, level_no))
    for name in AIOHTTP_SERVER_LOGGERS:
        logger = logging.getLogger(name)
        if http_parser_error_filter not in logger.filters:
            logger.addFilter(http_parser_error_filter)
