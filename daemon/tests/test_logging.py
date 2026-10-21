import json
import logging
import types
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
import structlog
from aiohttp.http_exceptions import BadHttpMessage, BadHttpMethod
from pydantic import BaseModel

from zerknij.logging_setup import (
    AIOHTTP_SERVER_LOGGERS,
    HANDLER_NAME,
    LOG_BACKUPS,
    LOG_MAX_BYTES,
    MASK,
    SecretMasker,
    configure_logging,
    http_parser_error_filter,
)
from zerknij.logging_setup import masker as global_masker

SECRET = "supersekretnytoken123"
PINNED_LOGGERS = ("httpx", "httpcore", "aiohttp.access")


class _Payload(BaseModel):
    value: str


class _Leaky:
    def __repr__(self) -> str:
        return f"<Leaky {SECRET}>"


@pytest.fixture
def configure(capsys: pytest.CaptureFixture[str]) -> Iterator[Callable[[str], None]]:
    """Calls configure_logging with the current stdout (capsys) and cleans up after the test."""
    root = logging.getLogger()
    root_level = root.level
    pinned_levels = {name: logging.getLogger(name).level for name in PINNED_LOGGERS}
    added: list[logging.Handler] = []

    def _configure(level: str = "INFO") -> None:
        before = list(root.handlers)
        configure_logging(level)
        added.extend(handler for handler in root.handlers if handler not in before)
        global_masker.add(SECRET)

    yield _configure

    structlog.reset_defaults()
    for handler in added:
        root.removeHandler(handler)
    root.setLevel(root_level)
    for name, level in pinned_levels.items():
        logging.getLogger(name).setLevel(level)
    global_masker.clear()


def parse(out: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.splitlines()]


def test_masks_known_secret_values_and_sensitive_keys() -> None:
    masker = SecretMasker()
    masker.add("supersekretnytoken123")
    event = {
        "event": "wywołanie z supersekretnytoken123 w adresie",
        "authorization": "Bearer abc",
        "nested": {"token": "t", "ok": 1, "list": ["supersekretnytoken123"]},
    }
    assert masker(None, "info", event) == {
        "event": f"wywołanie z {MASK} w adresie",
        "authorization": MASK,
        "nested": {"token": MASK, "ok": 1, "list": [MASK]},
    }


def test_short_values_are_not_registered_as_secrets() -> None:
    masker = SecretMasker()
    masker.add("abc")
    assert masker(None, "info", {"event": "abc"}) == {"event": "abc"}


def test_secret_length_boundary_is_eight_characters() -> None:
    masker = SecretMasker()
    masker.add("1234567", "12345678")
    assert masker(None, "info", {"event": "1234567 12345678"}) == {"event": f"1234567 {MASK}"}


@pytest.mark.parametrize(
    "key",
    [
        "token",
        "password",
        "authorization",
        "Authorization",
        "Proxy-Authorization",
        "x-api-key",
        "X-API-Key",
        "apikey",
        "client_secret",
        "id_token",
        "access_token",
        "set-cookie",
        "cookie",
        "api_token",
    ],
)
def test_sensitive_keys_are_masked(key: str) -> None:
    result = SecretMasker()(None, "info", {"event": "e", key: "v", "nested": {key: "v"}})
    assert result == {"event": "e", key: MASK, "nested": {key: MASK}}


@pytest.mark.parametrize("key", ["tokens", "tokens_used", "max_tokens", "author", "keys"])
def test_token_counts_and_similar_keys_are_not_masked(key: str) -> None:
    result = SecretMasker()(None, "info", {"event": "e", key: 42, "nested": {key: 42}})
    assert result == {"event": "e", key: 42, "nested": {key: 42}}


@pytest.mark.parametrize(
    "order", [("abcdefgh", "abcdefgh12345678"), ("abcdefgh12345678", "abcdefgh")]
)
def test_longer_secrets_are_replaced_first(order: tuple[str, str]) -> None:
    masker = SecretMasker()
    masker.add(*order)
    assert masker(None, "info", {"event": "a abcdefgh12345678 b abcdefgh"}) == {
        "event": f"a {MASK} b {MASK}"
    }


def test_url_encoded_secret_is_masked_too() -> None:
    secret = "p@ss/w0rd+long=1&x"
    masker = SecretMasker()
    masker.add(secret)
    event = {"event": f"raw {secret} encoded {quote(secret, safe='')}"}
    assert masker(None, "info", event) == {"event": f"raw {MASK} encoded {MASK}"}


def test_clear_forgets_registered_secrets() -> None:
    masker = SecretMasker()
    masker.add(SECRET)
    masker.clear()
    assert masker(None, "info", {"event": SECRET}) == {"event": SECRET}


@pytest.fixture
def clean_global_masker() -> Iterator[None]:
    global_masker.clear()
    yield
    global_masker.clear()


@pytest.mark.usefixtures("clean_global_masker")
def test_remove_forgets_value_and_its_quoted_form() -> None:
    global_masker.add("abcdefgh12", "p@ss/w0rd+long=1&x")
    global_masker.remove("abcdefgh12", "p@ss/w0rd+long=1&x")
    assert global_masker.mask_text("abcdefgh12") == "abcdefgh12"
    quoted = quote("p@ss/w0rd+long=1&x", safe="")
    assert global_masker.mask_text(quoted) == quoted


@pytest.mark.usefixtures("clean_global_masker")
def test_remove_keeps_other_secrets_and_ignores_unknown_values() -> None:
    global_masker.add("abcdefgh12", SECRET)
    global_masker.remove("abcdefgh12", "nieznana-wartosc", "abc")
    assert global_masker.mask_text(f"abcdefgh12 {SECRET}") == f"abcdefgh12 {MASK}"


def test_masks_tuples_sets_and_generic_mappings() -> None:
    masker = SecretMasker()
    masker.add(SECRET)
    event = {
        "event": "e",
        "tuple": ("a", SECRET),
        "set": {SECRET},
        "frozenset": frozenset({SECRET}),
        "mapping": types.MappingProxyType({"token": "t", "note": SECRET}),
        "deep": [({"x": {SECRET}},)],
    }
    assert masker(None, "info", event) == {
        "event": "e",
        "tuple": ("a", MASK),
        "set": [MASK],
        "frozenset": [MASK],
        "mapping": {"token": MASK, "note": MASK},
        "deep": [({"x": [MASK]},)],
    }


def test_non_string_keys_are_coerced_and_secret_keys_are_masked() -> None:
    masker = SecretMasker()
    masker.add(SECRET)
    event = {"event": "e", "data": {1: "a", ("x", "y"): "b", None: "c", f"k_{SECRET}": "d"}}
    assert masker(None, "info", event)["data"] == {
        "1": "a",
        "('x', 'y')": "b",
        "None": "c",
        f"k_{MASK}": "d",
    }


def test_cyclic_structures_do_not_raise() -> None:
    cyclic_dict: dict[str, Any] = {}
    cyclic_dict["self"] = cyclic_dict
    cyclic_list: list[Any] = []
    cyclic_list.append(cyclic_list)
    result = SecretMasker()(None, "info", {"event": "e", "d": cyclic_dict, "l": cyclic_list})
    rendered = json.dumps(result, ensure_ascii=False)
    assert "…" in rendered


def test_branching_cycles_are_masked_in_linear_time() -> None:
    cyclic: dict[str, Any] = {}
    cyclic["a"] = cyclic
    cyclic["b"] = cyclic
    cyclic["c"] = [cyclic, cyclic]
    result = SecretMasker()(None, "info", {"event": "e", "data": cyclic})
    assert result["data"] == {"a": "…", "b": "…", "c": ["…", "…"]}


def test_very_deep_structures_are_truncated() -> None:
    deep: Any = "leaf"
    for _ in range(50):
        deep = [deep]
    rendered = json.dumps(
        SecretMasker()(None, "info", {"event": "e", "data": deep}), ensure_ascii=False
    )
    assert "leaf" not in rendered
    assert "…" in rendered


def test_shared_sibling_references_are_rendered_fully() -> None:
    masker = SecretMasker()
    masker.add(SECRET)
    shared_list = [1, SECRET]
    shared_dict = {"k": SECRET}
    event = {
        "event": "e",
        "x": shared_list,
        "y": shared_list,
        "data": {
            "a": shared_list,
            "b": shared_list,
            "c": (shared_dict, shared_dict),
            "d": [shared_dict, {"nested": shared_dict}],
        },
    }
    assert masker(None, "info", event) == {
        "event": "e",
        "x": [1, MASK],
        "y": [1, MASK],
        "data": {
            "a": [1, MASK],
            "b": [1, MASK],
            "c": ({"k": MASK}, {"k": MASK}),
            "d": [{"k": MASK}, {"nested": {"k": MASK}}],
        },
    }


def test_structlog_kwarg_secret_is_masked_in_json_line(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    structlog.get_logger("zerknij.test").info("wywołanie", url=f"http://x/?k={SECRET}")
    out = capsys.readouterr().out
    assert SECRET not in out
    (record,) = parse(out)
    assert record["event"] == "wywołanie"
    assert record["url"] == f"http://x/?k={MASK}"
    assert record["logger"] == "zerknij.test"
    assert record["level"] == "info"
    assert "timestamp" in record


def test_exception_traceback_is_masked(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    log = structlog.get_logger("zerknij.test")
    try:
        raise RuntimeError(f"bad {SECRET}")
    except RuntimeError:
        log.exception("nie udało się")
    out = capsys.readouterr().out
    assert SECRET not in out
    (record,) = parse(out)
    assert record["level"] == "error"
    assert record["logger"] == "zerknij.test"
    assert f"RuntimeError: bad {MASK}" in record["exception"]


@pytest.mark.parametrize(
    "value",
    [
        RuntimeError(f"bad {SECRET}"),
        f"x {SECRET}".encode(),
        {SECRET},
        httpx.URL(f"https://host/path?k={SECRET}"),
        _Payload(value=SECRET),
        _Leaky(),
    ],
    ids=["exception", "bytes", "set", "httpx-url", "pydantic", "custom-repr"],
)
def test_non_primitive_values_are_masked(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str], value: object
) -> None:
    configure("INFO")
    structlog.get_logger("zerknij.test").error("fail", error=value)
    out = capsys.readouterr().out
    assert SECRET not in out
    (record,) = parse(out)
    assert MASK in json.dumps(record["error"])
    assert record["logger"] == "zerknij.test"


def test_stdlib_logger_goes_to_stdout_as_masked_json(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    logging.getLogger("aiohttp.server").error("x ?token=%s", SECRET)
    captured = capsys.readouterr()
    assert captured.err == ""
    assert SECRET not in captured.out
    (record,) = parse(captured.out)
    assert record["event"] == f"x ?token={MASK}"
    assert record["logger"] == "aiohttp.server"
    assert record["level"] == "error"
    assert "timestamp" in record


def test_stdlib_exception_is_masked_json(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    try:
        raise RuntimeError(f"bad {SECRET}")
    except RuntimeError:
        logging.getLogger("asyncio").exception("Task exception was never retrieved")
    captured = capsys.readouterr()
    assert captured.err == ""
    assert SECRET not in captured.out
    (record,) = parse(captured.out)
    assert record["logger"] == "asyncio"
    assert f"RuntimeError: bad {MASK}" in record["exception"]


def test_chatty_libraries_are_pinned_to_warning(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("DEBUG")
    logging.getLogger("httpx").info("HTTP Request: GET https://x/?k=v")
    logging.getLogger("httpcore.connection").debug("connect_tcp.started")
    logging.getLogger("aiohttp.access").info("GET /v1/state")
    assert capsys.readouterr().out == ""
    logging.getLogger("httpx").warning("uwaga")
    (record,) = parse(capsys.readouterr().out)
    assert record["logger"] == "httpx"
    assert record["event"] == "uwaga"


def test_pinned_libraries_follow_a_stricter_level(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("ERROR")
    logging.getLogger("httpx").warning("uwaga")
    structlog.get_logger("zerknij.test").warning("uwaga")
    logging.getLogger("httpx").error("błąd")
    assert [r["event"] for r in parse(capsys.readouterr().out)] == ["błąd"]


def test_info_level_hides_debug_for_structlog_and_stdlib(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    log = structlog.get_logger("zerknij.test")
    log.debug("ukryte")
    logging.getLogger("zerknij.std").debug("ukryte std")
    log.info("widoczne")
    logging.getLogger("zerknij.std").info("widoczne std")
    assert [r["event"] for r in parse(capsys.readouterr().out)] == ["widoczne", "widoczne std"]


def test_debug_level_shows_debug(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("DEBUG")
    structlog.get_logger("zerknij.test").debug("szczegóły", n=1)
    logging.getLogger("zerknij.std").debug("szczegóły std")
    records = parse(capsys.readouterr().out)
    assert [(r["level"], r["event"]) for r in records] == [
        ("debug", "szczegóły"),
        ("debug", "szczegóły std"),
    ]


def test_configuring_twice_does_not_duplicate_handlers_or_lines(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    configure("INFO")
    formatter_type = structlog.stdlib.ProcessorFormatter
    ours = [h for h in logging.getLogger().handlers if isinstance(h.formatter, formatter_type)]
    assert len(ours) == 1
    structlog.get_logger("zerknij.test").info("raz")
    logging.getLogger("zerknij.std").info("raz std")
    assert [r["event"] for r in parse(capsys.readouterr().out)] == ["raz", "raz std"]


def test_logging_never_raises_on_lone_surrogates_or_cycles(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic
    log = structlog.get_logger("zerknij.test")
    log.info("surogat", value="\ud800")
    log.info("cykl", data=cyclic, keys={1: "a", ("x",): "b"})
    captured = capsys.readouterr()
    assert captured.err == ""
    first, second = parse(captured.out)
    assert first["value"] == "\ud800"
    assert second["keys"] == {"1": "a", "('x',)": "b"}


def test_stdlib_format_error_does_not_leak_raw_args(
    configure: Callable[[str], None],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configure("INFO")
    # pytest's handlers raise the formatting error themselves; only ours remains.
    root = logging.getLogger()
    ours = [h for h in root.handlers if h.get_name() == HANDLER_NAME]
    monkeypatch.setattr(root, "handlers", ours)
    logging.getLogger("lib").warning("retry %s after %d s", f"https://h/?k={SECRET}", "x")
    captured = capsys.readouterr()
    assert SECRET not in captured.out
    assert SECRET not in captured.err
    assert captured.err == ""
    (line,) = parse(captured.out)
    assert line["event"] == "logging_error"
    assert line["logger"] == "lib"
    assert "TypeError" in line["error"]


def test_processor_error_does_not_leak_event_dict(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    class _BrokenKey:
        def __str__(self) -> str:
            raise RuntimeError("zły klucz")

    configure("INFO")
    structlog.get_logger("zerknij.test").info(
        "x", token_url=f"https://h/?k={SECRET}", bad={_BrokenKey(): 1}
    )
    captured = capsys.readouterr()
    assert SECRET not in captured.out
    assert SECRET not in captured.err
    assert captured.err == ""
    (line,) = parse(captured.out)
    assert line["event"] == "logging_error"
    assert "RuntimeError" in line["error"]


# --- aiohttp HTTP parser error filter ----------------------------------------------------------


def _record(exc: BaseException, name: str = "aiohttp.server") -> logging.LogRecord:
    try:
        raise exc
    except BaseException as raised:
        exc_info = (type(raised), raised, raised.__traceback__)
    return logging.LogRecord(
        name, logging.ERROR, __file__, 1, "Error handling request from %s", ("1.2.3.4",), exc_info
    )


def test_parser_error_record_keeps_only_class_name_and_status() -> None:
    record = _record(BadHttpMessage(f"Bad chunk {SECRET}"))
    assert http_parser_error_filter.filter(record) is True
    assert record.exc_info is None
    assert record.exc_text is None
    assert record.args == ()
    assert record.getMessage() == "Error handling request from 1.2.3.4 (BadHttpMessage, 400)"


def test_parser_error_in_exception_chain_is_also_sanitized() -> None:
    wrapper = RuntimeError("wrapper")
    wrapper.__context__ = BadHttpMessage(f"Bad chunk {SECRET}")
    record = _record(wrapper)
    http_parser_error_filter.filter(record)
    assert record.exc_info is None
    assert SECRET not in record.getMessage()
    assert record.getMessage().endswith("(RuntimeError <- BadHttpMessage, 400)")


def test_other_exceptions_keep_their_traceback() -> None:
    record = _record(ValueError("zwykły błąd"))
    http_parser_error_filter.filter(record)
    assert record.exc_info is not None
    assert record.args == ("1.2.3.4",)


def test_configure_installs_the_filter_once_on_aiohttp_server_loggers(
    configure: Callable[[str], None], capsys: pytest.CaptureFixture[str]
) -> None:
    configure("INFO")
    configure("INFO")
    try:
        for name in AIOHTTP_SERVER_LOGGERS:
            assert logging.getLogger(name).filters.count(http_parser_error_filter) == 1
        logging.getLogger("aiohttp.server").error(
            "Error handling request from %s",
            "1.2.3.4",
            exc_info=BadHttpMethod(f"{SECRET}-tresc-hooka"),
        )
        out = capsys.readouterr().out
        assert "tresc-hooka" not in out
        assert parse(out)[-1]["event"] == (
            "Error handling request from 1.2.3.4 (BadHttpMethod, 400)"
        )
    finally:
        for name in AIOHTTP_SERVER_LOGGERS:
            logging.getLogger(name).removeFilter(http_parser_error_filter)


@pytest.fixture
def file_logging() -> Iterator[Callable[..., None]]:
    """Calls `configure_logging` with a log file and restores the logging state afterwards."""
    root = logging.getLogger()
    root_level = root.level
    pinned_levels = {name: logging.getLogger(name).level for name in PINNED_LOGGERS}
    before = list(root.handlers)

    def _configure(path: Path | None, level: str = "INFO") -> None:
        configure_logging(level, log_file=path)
        global_masker.add(SECRET)

    yield _configure

    structlog.reset_defaults()
    for handler in [h for h in root.handlers if h not in before]:
        root.removeHandler(handler)
        handler.close()
    root.setLevel(root_level)
    for name, level in pinned_levels.items():
        logging.getLogger(name).setLevel(level)
    global_masker.clear()


def read_log(path: Path) -> list[dict[str, Any]]:
    for handler in logging.getLogger().handlers:
        handler.flush()
    return parse(path.read_text(encoding="utf-8"))


def test_log_file_gets_masked_json_lines(
    file_logging: Callable[..., None], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "logs" / "zerknij.log"
    file_logging(path)
    structlog.get_logger("zerknij.test").info("wywołanie żółć", url=f"http://x/?k={SECRET}")
    logging.getLogger("aiohttp.server").error("x ?token=%s", SECRET)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    assert SECRET not in path.read_text(encoding="utf-8")
    first, second = read_log(path)
    assert first["event"] == "wywołanie żółć"
    assert first["url"] == f"http://x/?k={MASK}"
    assert first["logger"] == "zerknij.test"
    assert second["event"] == f"x ?token={MASK}"
    assert second["logger"] == "aiohttp.server"


def test_log_file_rotates_by_size(
    file_logging: Callable[..., None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert LOG_MAX_BYTES == 5 * 1024 * 1024
    assert LOG_BACKUPS == 3
    monkeypatch.setattr("zerknij.logging_setup.LOG_MAX_BYTES", 2000)
    path = tmp_path / "zerknij.log"
    file_logging(path)
    log = structlog.get_logger("zerknij.test")
    for index in range(60):
        log.info("wiersz", index=index, padding="x" * 100)
    names = sorted(entry.name for entry in tmp_path.glob("zerknij.log*"))
    assert names == ["zerknij.log", "zerknij.log.1", "zerknij.log.2", "zerknij.log.3"]


def test_stdout_unchanged_without_log_file(
    file_logging: Callable[..., None], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    file_logging(None)
    structlog.get_logger("zerknij.test").info("na stdout")
    (record,) = parse(capsys.readouterr().out)
    assert record["event"] == "na stdout"
    assert list(tmp_path.rglob("*.log")) == []


def test_reconfigure_replaces_the_file_handler(
    file_logging: Callable[..., None], tmp_path: Path
) -> None:
    first, second = tmp_path / "first.log", tmp_path / "second.log"
    file_logging(first)
    file_logging(second)
    handlers = [h for h in logging.getLogger().handlers if h.get_name() == HANDLER_NAME]
    assert len(handlers) == 1
    structlog.get_logger("zerknij.test").info("po zmianie")
    assert [record["event"] for record in read_log(second)] == ["po zmianie"]
    assert not first.exists() or first.read_text(encoding="utf-8") == ""
