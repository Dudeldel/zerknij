"""Recording of Chrome tabs and the Meet screen and their anonymization into fixtures (plan M4, K2).

A developer tool, run manually by the user:

    uv run python -m zerknij.devtools.chrome_recording record --out DIR [--port 8799]
    uv run python -m zerknij.devtools.chrome_recording anonymize --in DIR --out DIR2 \\
        [--allow SŁOWO]...

`record` impersonates the daemon for the real Chrome extension (`/ext/chrome`): after `hello` it
sends `config` with the messenger patterns and saves every `tabs` frame unchanged (mode 0600,
directory 0700) only outside the project directory. Lines typed into the terminal go into the
recording as notes. The screen before joining Meet is recorded by `meet_snippet.js` in the DevTools
console. `anonymize` rewrites the recording according to an allowlist: interface words, numbers
shorter than 6 digits, known hosts and address segments stay, the rest is replaced consistently
across all files. Only the output of `anonymize` may go into the repo, and only after the user's
review.
"""

import argparse
import asyncio
import codecs
import json
import os
import re
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import IO, Any
from urllib.parse import parse_qsl, urlsplit

from aiohttp import WSMsgType, web

from zerknij.devtools.chat_recording import find_project_root
from zerknij.logging_setup import configure_logging

RECORD_PORT = 8799
RECORD_WATCH = {
    "messenger": ["https://www.messenger.com/*", "https://www.facebook.com/messages*"],
    "whatsapp": ["https://web.whatsapp.com/*"],
}
KNOWN_HOSTS = frozenset(
    {
        "www.messenger.com",
        "messenger.com",
        "www.facebook.com",
        "facebook.com",
        "web.whatsapp.com",
        "meet.google.com",
    }
)
KEPT_SEGMENTS = frozenset({"t", "messages", "e2ee", "requests", "archived", "new"})
ALLOWED_WORDS = frozenset(
    """
    Messenger WhatsApp Facebook Meet Google Chat nowa nowe nowych wiadomość wiadomości wysłał
    wysłała a Ci Dołącz teraz Chcę dołączyć Poproś o dołączenie dołączenia Przełącz tutaj Możesz
    też mimo to Inne sposoby Włącz Wyłącz mikrofon mikrofonu kamerę kamery Join now Ask to join
    anyway Switch here Other ways Turn on off microphone camera Ustawienia Settings Więcej opcji
    More options Zamknij Close OK Rozumiem Got it Odrzuć Dismiss Nie Not Zezwól Allow Gotowy
    Gotowa Ready Twoje imię Your name Efekty Effects Sprawdź Check audio wideo video Konto Account
    """.split()
)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

TABS_FILE_RE = re.compile(r"tabs-[1-9]\d*\.jsonl")
MEET_FILE_RE = re.compile(r"meet-[A-Za-z0-9_-]+\.json")
MAPPING_FILE = "mapping.txt"
OTHER_HOST = "other.example"
MARKER_FRAGMENT = "zerknij-autojoin"
DIGITS_PLACEHOLDER = "000000"

# The order of alternatives matters: the e-mail address and meeting code before single words.
_TOKEN = re.compile(
    r"(?P<email>[\w.+-]+@[\w-]+(?:\.[\w-]+)+)"
    r"|(?P<meet>\b[a-z]{3}-[a-z]{4}-[a-z]{3}\b)"
    r"|(?P<digits>\d+(?:[ .\-]\d+)*)"
    r"|(?P<word>[^\W\d_]+)"
)
_MEET_CODE = re.compile(r"[a-z]{3}-[a-z]{4}-[a-z]{3}")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_QUERY_KEY = re.compile(r"[A-Za-z0-9_.-]{1,40}")
_VERSION = re.compile(r"\d{1,5}(?:\.\d{1,5}){0,3}")
# Values of state attributes (`data-is-muted`, `aria-pressed`, `disabled`…) in `changes`.
_STATE_VALUE = re.compile(r"(?:true|false|mixed)?")
_MIN_SECRET_DIGITS = 6

TEXT_KEYS = frozenset({"title", "text", "text_content", "child_texts", "aria_label"})
URL_KEYS = frozenset({"url", "href"})
KEPT_KEYS = frozenset(
    {"t_ms", "type", "kind", "tag", "role", "muted", "jsname", "disabled", "attrs", "attr"}
)


# --- shared ---


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _inside(path: Path, root: Path) -> bool:
    root = root.resolve()
    return path == root or root in path.parents


def _refuse_in_project(path: Path, project_root: Path | None, what: str) -> bool:
    root = project_root if project_root is not None else find_project_root()
    if root is None:
        _err("Nie znaleziono katalogu projektu (pyproject.toml), przerywam.")
        return True
    if _inside(path, root):
        _err(f"{what} leży w katalogu projektu ({root}): surowe nagranie nie może trafić do repo.")
        return True
    return False


def _make_dirs(directory: Path, mode: int) -> str | None:
    """Creates `directory` with the missing directories above it; the mode only for those created
    here.
    """
    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        return f"{current} nie jest katalogiem"
    try:
        for path in reversed(missing):
            path.mkdir(mode=mode)
            path.chmod(mode)
    except OSError as exc:
        return f"nie można utworzyć {directory} ({type(exc).__name__})"
    return None


def _open_new(path: Path, mode: int) -> IO[str]:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
    os.fchmod(fd, mode)  # type: ignore[attr-defined, unused-ignore]  # windows-pending: W3
    return os.fdopen(fd, "w", encoding="utf-8")


def _write_file(path: Path, text: str, mode: int) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), mode)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), mode)  # type: ignore[attr-defined, unused-ignore]  # windows-pending: W3
        handle.write(text)


# --- record ---


def _elapsed_ms() -> Callable[[], int]:
    start = time.monotonic()
    return lambda: int((time.monotonic() - start) * 1000)


def recorder_app(
    sink: Callable[[dict[str, Any]], None], *, clock: Callable[[], int] | None = None
) -> web.Application:
    """Fake `/ext/chrome`: `config` after `hello` and saving `tabs` frames through `sink`.

    `clock` gives milliseconds since the start of the recording (`t_ms`). The `?token=` token is
    ignored.
    """
    now = clock if clock is not None else _elapsed_ms()

    def emit(entry: dict[str, Any]) -> None:
        sink({"t_ms": now(), **entry})

    async def handle(request: web.Request) -> web.StreamResponse:
        if not request.headers.get("Origin", "").startswith("chrome-extension://"):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        connected = False
        try:
            async for message in ws:
                if message.type is not WSMsgType.TEXT:
                    continue
                try:
                    frame = json.loads(message.data)
                except ValueError:
                    continue
                if not isinstance(frame, dict):
                    continue
                kind = frame.get("type")
                if kind == "hello" and not connected and frame.get("ext") == "chrome":
                    version = frame.get("version")
                    version = version if isinstance(version, str) else None
                    await ws.send_json(
                        {
                            "v": 1,
                            "type": "config",
                            "watch": RECORD_WATCH,
                            "meet": {"microphone": False, "camera": False},
                        }
                    )
                    connected = True
                    emit({"type": "connected", "version": version})
                    print(f"Połączono z rozszerzeniem Chrome (wersja {version})", flush=True)
                elif kind == "tabs" and connected:
                    emit({"type": "tabs", "tabs": frame.get("tabs")})
        finally:
            if connected:
                emit({"type": "disconnected"})
                print("Rozłączono", flush=True)
        return ws

    app = web.Application()
    app.router.add_get("/ext/chrome", handle)
    return app


def _next_tabs_file(directory: Path) -> Path:
    n = 1
    while (directory / f"tabs-{n}.jsonl").exists():
        n += 1
    return directory / f"tabs-{n}.jsonl"


def _watch_notes(
    loop: asyncio.AbstractEventLoop, fd: int, note: Callable[[str], None]
) -> Callable[[], None] | None:
    """Every line from the terminal (`fd`) is a note; EOF only ends reading notes.

    `os.read` in the event loop, without a thread blocking on `sys.stdin` (such a thread can block
    the interpreter's shutdown after Ctrl+C). Returns a stopping function or `None` when `fd` cannot
    be observed (e.g. a regular file instead of a terminal).
    """
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""

    def stop() -> None:
        loop.remove_reader(fd)

    def on_ready() -> None:
        nonlocal pending
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            chunk = b""
        pending += decoder.decode(chunk, final=not chunk)
        *lines, pending = pending.split("\n")
        if not chunk:
            stop()
            if pending:
                lines.append(pending)
                pending = ""
        for line in lines:
            note(line)

    try:
        loop.add_reader(fd, on_ready)
    except (OSError, ValueError, NotImplementedError):
        return None
    return stop


def _prepare_record(out: Path, project_root: Path | None) -> tuple[Path, IO[str]] | int:
    """A 0700 directory and a new `tabs-<n>.jsonl` file (0600); the number is the exit code."""
    target = out.expanduser().resolve()
    if _refuse_in_project(target, project_root, "--out"):
        return EXIT_USAGE
    problem = _make_dirs(target, 0o700)
    if problem is not None:
        _err(f"--out {target}: {problem}.")
        return EXIT_USAGE
    path = _next_tabs_file(target)
    try:
        return path, _open_new(path, 0o600)
    except OSError as exc:
        _err(f"--out {target}: nie można utworzyć pliku ({type(exc).__name__}).")
        return EXIT_FAILED


async def record(
    out: Path,
    *,
    port: int = RECORD_PORT,
    project_root: Path | None = None,
    stdin_fd: int | None = None,
) -> int:
    prepared = await asyncio.to_thread(_prepare_record, out, project_root)
    if isinstance(prepared, int):
        return prepared
    path, handle = prepared
    counts = {"tabs": 0, "note": 0}
    clock = _elapsed_ms()

    def write(entry: dict[str, Any]) -> None:
        if handle.closed:
            return
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        handle.flush()
        kind = entry["type"]
        if kind in counts:
            counts[kind] += 1

    loop = asyncio.get_running_loop()

    def note(text: str) -> None:
        write({"t_ms": clock(), "type": "note", "text": text})

    runner = web.AppRunner(recorder_app(write, clock=clock), access_log=None)
    stop_notes: Callable[[], None] | None = None
    try:
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", port)
        await site.start()
        bound = runner.addresses[0][1]
        print(
            f"Nasłuch: ws://127.0.0.1:{bound}/ext/chrome "
            "(ustaw ten adres w opcjach rozszerzenia; token dowolny, niepusty)",
            flush=True,
        )
        fd = stdin_fd if stdin_fd is not None else sys.stdin.fileno()
        stop_notes = _watch_notes(loop, fd, note)
        if stop_notes is None:
            print("Notatki z terminala niedostępne (stdin to nie terminal ani potok).", flush=True)
        await asyncio.Event().wait()
    except asyncio.CancelledError:
        pass
    except OSError as exc:
        _err(f"Nie można nasłuchiwać na 127.0.0.1:{port} ({type(exc).__name__}).")
        return EXIT_FAILED
    finally:
        if stop_notes is not None:
            stop_notes()
        await runner.cleanup()
        handle.close()
    print(f"Zapisano {path}: {counts['tabs']} ramek tabs, {counts['note']} notatek", flush=True)
    return EXIT_OK


# --- anonymize ---

REVIEW_REMINDER = """
Przed commitem przejrzyj pliki:
  grep -niE "<nazwa firmy>|<nazwisko>|@" {out}/tabs-*.jsonl {out}/meet-*.json   # tylko @example.com
  grep -nE "[0-9]{{6,}}" {out}/tabs-*.jsonl {out}/meet-*.json       # oczekiwane: brak
  less {mapping}                                                    # zamienione słowa
Słowo interfejsu do zachowania: uruchom ponownie z --allow SŁOWO. Jeśli przeszło imię,
nazwisko, adres albo kod spotkania, nie commituj i zgłoś agentowi nazwę pola (bez wartości)."""


def _letters(n: int) -> str:
    """0 → "aaa", 1 → "aab"… (the first group of the substitute meeting code)."""
    out = ""
    for _ in range(3):
        n, rest = divmod(n, 26)
        out = chr(ord("a") + rest) + out
    return out


class Anonymizer:
    """Replacement of texts and addresses, consistent across all files of one recording."""

    def __init__(self, allow: Iterable[str] = ()) -> None:
        self._allowed = {word.casefold() for word in (*ALLOWED_WORDS, *allow)}
        self._tables: dict[str, dict[str, tuple[str, str]]] = {}

    def _mapped(self, table: str, key: str, original: str, make: Callable[[int], str]) -> str:
        entries = self._tables.setdefault(table, {})
        if key not in entries:
            entries[key] = (make(len(entries) + 1), original)
        return entries[key][0]

    def _email(self, value: str) -> str:
        return self._mapped("email", value.casefold(), value, lambda n: f"osoba{n}@example.com")

    def _meet(self, value: str) -> str:
        return self._mapped("meet", value, value, lambda n: f"{_letters(n - 1)}-bbbb-ccc")

    def mapping(self) -> list[tuple[str, str]]:
        return [pair for table in self._tables.values() for pair in table.values()]

    def text(self, value: str) -> str:
        return _TOKEN.sub(self._token, value)

    def _token(self, match: re.Match[str]) -> str:
        value = match.group()
        if match.lastgroup == "email":
            return self._email(value)
        if match.lastgroup == "meet":
            return self._meet(value)
        if match.lastgroup == "digits":
            digits = sum(char.isdigit() for char in value)
            return DIGITS_PLACEHOLDER if digits >= _MIN_SECRET_DIGITS else value
        if value.casefold() in self._allowed:
            return value
        return self._mapped("word", value.casefold(), value, lambda n: f"słowo{n}")

    def url(self, value: str) -> str:
        try:
            parts = urlsplit(value)
            host = parts.hostname
        except ValueError:
            return "x"
        if not parts.scheme or not host:
            return "x"
        if host not in KNOWN_HOSTS:
            self._mapped("host", host, host, lambda _: OTHER_HOST)
            host = OTHER_HOST
        result = f"{parts.scheme}://{host}{self._path(parts.path)}"
        if parts.query:
            result += "?" + self._query(parts.query)
        if parts.fragment:
            result += "#" + (MARKER_FRAGMENT if parts.fragment == MARKER_FRAGMENT else "x")
        return result

    def _path(self, path: str) -> str:
        out: list[str] = []
        for segment in path.split("/"):
            if not segment or segment in KEPT_SEGMENTS:
                out.append(segment)
            elif _MEET_CODE.fullmatch(segment):
                out.append(self._meet(segment))
            else:
                out.append(self._mapped("id", segment, segment, lambda n: f"ID{n}"))
        return "/".join(out)

    def _query(self, query: str) -> str:
        pairs: list[str] = []
        for key, value in parse_qsl(query, keep_blank_values=True):
            name = key if _QUERY_KEY.fullmatch(key) else "x"
            if name == "authuser" and _EMAIL.fullmatch(value):
                pairs.append(f"{name}={self._email(value)}")
            else:
                pairs.append(f"{name}=x")
        return "&".join(pairs)

    def document(
        self, value: Any, key: str | None = None, parent: Mapping[str, Any] | None = None
    ) -> Any:
        if isinstance(value, Mapping):
            return {k: self.document(v, k, value) for k, v in value.items()}
        if isinstance(value, list):
            return [self.document(item, key, parent) for item in value]
        if isinstance(value, str):
            return self._string(value, key, parent or {})
        if value is None or isinstance(value, bool | int | float):
            return value
        return "x"

    def _string(self, value: str, key: str | None, parent: Mapping[str, Any]) -> str:
        if key in KEPT_KEYS:
            return value
        if key == "text" and parent.get("type") == "note":
            return value  # the note is written by the user; review before the commit
        if key == "version" and parent.get("type") == "connected" and _VERSION.fullmatch(value):
            return value
        if key in TEXT_KEYS:
            return self.text(value)
        if key in URL_KEYS:
            return self.url(value)
        if key in ("old", "new"):
            if parent.get("attr") == "aria-label":
                return self.text(value)
            return value if _STATE_VALUE.fullmatch(value) else "x"
        return "x"


def _load(path: Path) -> list[Any] | Any:
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    return json.loads(text)


def _dump(path: Path, data: Any) -> str:
    if path.suffix == ".jsonl":
        return "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in data)
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def anonymize(
    src: Path,
    out: Path,
    *,
    allow: Sequence[str] = (),
    project_root: Path | None = None,
) -> int:
    source = src.expanduser().resolve()
    if _refuse_in_project(source, project_root, "--in"):
        return EXIT_USAGE
    if not source.is_dir():
        _err(f"--in {source} nie jest katalogiem.")
        return EXIT_USAGE
    destination = out.expanduser().resolve()
    if _inside(destination, source):
        _err(f"--out {destination} to katalog --in albo leży w nim: nagranie zostałoby nadpisane.")
        return EXIT_USAGE
    inputs = sorted(
        path
        for path in source.iterdir()
        if path.is_file()
        and (TABS_FILE_RE.fullmatch(path.name) or MEET_FILE_RE.fullmatch(path.name))
    )
    skipped = sorted(
        path.name for path in source.iterdir() if path not in inputs and path.name != MAPPING_FILE
    )
    if skipped:
        print(f"Pominięte pliki: {', '.join(skipped)}")
    if not inputs:
        _err(f"W {source} nie ma plików tabs-*.jsonl ani meet-*.json.")
        return EXIT_USAGE
    data: dict[Path, Any] = {}
    for path in inputs:
        try:
            data[path] = _load(path)
        except (OSError, ValueError):
            _err(f"{path.name}: nieczytelny plik JSON.")
            return EXIT_FAILED

    anonymizer = Anonymizer(allow)
    result = {path.name: anonymizer.document(body) for path, body in data.items()}

    problem = _make_dirs(destination, 0o755)
    if problem is not None:
        _err(f"--out {destination}: {problem}.")
        return EXIT_USAGE
    mapping_path = source / MAPPING_FILE
    pairs = anonymizer.mapping()
    try:
        for name, body in result.items():
            _write_file(destination / name, _dump(destination / name, body), 0o644)
        _write_file(
            mapping_path,
            "".join(f"{replacement} = {original}\n" for replacement, original in pairs),
            0o600,
        )
    except OSError as exc:
        _err(f"Zapis nie powiódł się ({type(exc).__name__}).")
        return EXIT_FAILED
    entries = sum(len(body) if isinstance(body, list) else 1 for body in result.values())
    print(f"Zapisano {len(result)} plików ({entries} wpisów) w {destination}.")
    print(f"Zamiany: {len(pairs)} (pary w {mapping_path}).")
    print(REVIEW_REMINDER.format(out=destination, mapping=mapping_path))
    return EXIT_OK


# --- command line ---


def _port(text: str) -> int:
    value = int(text)
    if not 1 <= value <= 65535:
        raise argparse.ArgumentTypeError("port spoza zakresu 1–65535")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m zerknij.devtools.chrome_recording",
        description="Nagranie kart Chrome i ekranu Meet oraz anonimizacja do fixture'ów.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    record_cmd = commands.add_parser("record", help="nagranie poza katalogiem projektu")
    record_cmd.add_argument("--out", type=Path, required=True)
    record_cmd.add_argument("--port", type=_port, default=RECORD_PORT)
    anonymize_cmd = commands.add_parser("anonymize", help="zanonimizowane fixture'y z nagrania")
    anonymize_cmd.add_argument("--in", dest="src", type=Path, required=True)
    anonymize_cmd.add_argument("--out", type=Path, required=True)
    anonymize_cmd.add_argument("--allow", action="append", default=[], metavar="SŁOWO")
    args = parser.parse_args(argv)
    if args.command == "record":
        try:
            return asyncio.run(record(args.out, port=args.port))
        except KeyboardInterrupt:
            return EXIT_OK
    return anonymize(args.src, args.out, allow=args.allow)


if __name__ == "__main__":
    # Logs only from the ERROR level (with secret masking), so that they do not mix with the output.
    configure_logging("ERROR")
    sys.exit(main())
