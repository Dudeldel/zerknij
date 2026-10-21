"""Recording of Google Chat API responses and their anonymization into fixtures (spec §7.7, §17).

A developer tool, run manually by the user:

    uv run python -m zerknij.devtools.chat_recording record --out DIR [--spaces N]
    uv run python -m zerknij.devtools.chat_recording anonymize --in DIR --out DIR2

`record` saves the raw responses (mode 0600, directory 0700) only outside the project directory.
`anonymize` rewrites them according to an allowlist: keys, numbers, booleans and enumerations stay;
resource names, display names, content, e-mail addresses and timestamps are replaced consistently
across all files, and every other string becomes `"x"`. Only the output of `anonymize` may go into
the repo, and only after the user's review.
"""

import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from zerknij import paths
from zerknij.config import Config, ConfigError, load_config
from zerknij.core.errors import SourceFailure
from zerknij.core.http import make_http_client
from zerknij.core.http_errors import json_body
from zerknij.logging_setup import configure_logging, masker
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPES_CHAT
from zerknij.modules.google.config import GOOGLE_SECTION
from zerknij.modules.google.http import error_reasons, google_request
from zerknij.platform import private_files

CHAT_API = "https://chat.googleapis.com/v1"
SERVICE = "Google Chat"
DEFAULT_SPACES = 6
SPACES_FIELDS = "spaces(name,displayName,spaceType,lastActiveTime),nextPageToken"
ORDER_BY = "createTime desc"
# Second attempt after HTTP 400, when the API does not accept lowercase.
ORDER_BY_UPPER = "createTime DESC"
GUARANTEED_TYPES = ("DIRECT_MESSAGE", "GROUP_CHAT", "SPACE")
SPACE_FILES = ("readstate", "unread", "recent", "members")
RECORDING_FILE_RE = re.compile(
    r"me|spaces|summary|space-[1-9]\d*-(?:readstate|unread|recent|members)"
)

# Earliest timestamp after anonymization (to a fraction of a second).
ANON_EPOCH = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2

_UPPER_ENUM = re.compile(r"[A-Z][A-Z0-9_]*")
# Key → form of the value that stays unchanged; any other value under that key is `"x"`.
ENUM_VALUES: dict[str, re.Pattern[str]] = {
    "spaceType": _UPPER_ENUM,
    "type": _UPPER_ENUM,
    "state": _UPPER_ENUM,
    "role": _UPPER_ENUM,
    "spaceThreadingState": _UPPER_ENUM,
    "@type": re.compile(r"type\.googleapis\.com/[A-Za-z0-9_.]+"),
    "_status": re.compile(r"\d{3}"),
    "_reasons": re.compile(r"[A-Za-z][A-Za-z0-9_]*"),
    "order_by_ok": re.compile(r"createTime (?:desc|DESC)"),
}
TEXT_KEYS = frozenset({"text", "formattedText", "argumentText"})
TIME_KEYS = frozenset(
    {"createTime", "lastActiveTime", "lastReadTime", "lastUpdateTime", "deleteTime"}
)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_RFC3339 = re.compile(r"(\d{4}-\d{2}-\d{2})([Tt])(\d{2}:\d{2}:\d{2})(\.\d+)?([Zz]|[+-]\d{2}:\d{2})")
# Collections in Chat resource names; the identifier after them is replaced.
_ID_PREFIXES = {"spaces": "SPACE", "messages": "MSG", "threads": "THREAD"}
_SINGLETONS = frozenset({"spaceReadState", "threadReadState"})
_USER_ID_BASE = 1_000_000_000
_UNIX_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


# --- shared ---


def find_project_root() -> Path | None:
    """Directory with `pyproject.toml` above this module."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").is_file():
            return parent
    return None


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


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _items(body: Any, key: str) -> list[Mapping[str, Any]]:
    value = body.get(key) if isinstance(body, Mapping) else None
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _is_error(body: Any) -> bool:
    return isinstance(body, Mapping) and "_status" in body


def _recording_files(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in directory.iterdir()
        if path.suffix == ".json"
        and RECORDING_FILE_RE.fullmatch(path.stem)
        and (path.is_file() or path.is_symlink())
    )


def _space_file(index: int, kind: str) -> str:
    return f"space-{index}-{kind}.json"


# --- timestamps ---


def _offset_tz(offset: str) -> timezone:
    if offset in ("Z", "z"):
        return UTC
    sign = -1 if offset[0] == "-" else 1
    return timezone(sign * timedelta(hours=int(offset[1:3]), minutes=int(offset[4:6])))


@dataclass(frozen=True)
class Timestamp:
    """RFC 3339 timestamp decomposed so that after a shift it keeps the form of the string."""

    seconds: int  # whole seconds since the epoch (UTC)
    separator: str  # "T" or "t"
    fraction: str  # e.g. ".123456789" or ""
    offset: str  # "Z" or e.g. "+02:00"

    def sort_key(self) -> tuple[int, int]:
        digits = self.fraction[1:]
        return self.seconds, int(digits.ljust(9, "0")[:9]) if digits else 0

    def shifted(self, delta_s: int) -> str:
        """Shifted by whole seconds: the fraction and timezone stay as in the original."""
        local = datetime.fromtimestamp(self.seconds + delta_s, _offset_tz(self.offset))
        date, time = local.strftime("%Y-%m-%d"), local.strftime("%H:%M:%S")
        return f"{date}{self.separator}{time}{self.fraction}{self.offset}"


def parse_timestamp(text: str) -> Timestamp | None:
    match = _RFC3339.fullmatch(text)
    if match is None:
        return None
    date, separator, time, fraction, offset = match.groups()
    try:
        moment = datetime.fromisoformat(f"{date}T{time}").replace(tzinfo=_offset_tz(offset))
    except ValueError:
        return None
    return Timestamp(_epoch_s(moment), separator, fraction or "", offset)


def _epoch_s(moment: datetime) -> int:
    """Whole seconds since the epoch, without `float` rounding."""
    return (moment - _UNIX_EPOCH) // timedelta(seconds=1)


def _recency(space: Mapping[str, Any]) -> tuple[int, int]:
    value = space.get("lastActiveTime")
    stamp = parse_timestamp(value) if isinstance(value, str) else None
    return stamp.sort_key() if stamp is not None else (-(2**62), 0)


# --- record ---


def select_spaces(spaces: Iterable[Mapping[str, Any]], limit: int) -> list[Mapping[str, Any]]:
    """Up to `limit` spaces from the newest, with at least one of every type, if there are any."""
    ordered = sorted(
        (
            space
            for space in spaces
            if isinstance(space.get("name"), str) and re.fullmatch(r"spaces/[^/]+", space["name"])
        ),
        key=_recency,
        reverse=True,
    )
    chosen: list[Mapping[str, Any]] = []
    for kind in GUARANTEED_TYPES:
        first = next((space for space in ordered if space.get("spaceType") == kind), None)
        if first is not None:
            chosen.append(first)
    chosen = sorted(chosen, key=_recency, reverse=True)[:limit]
    for space in ordered:
        if len(chosen) >= limit:
            break
        if not any(space is other for other in chosen):
            chosen.append(space)
    return sorted(chosen, key=_recency, reverse=True)


async def _get(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    url: str,
    params: Mapping[str, str | int],
) -> Any:
    """JSON content or, on an HTTP error, just the code and reasons (without the rest of the
    content).
    """
    response = await google_request(
        http, account, "GET", url, service=SERVICE, scopes=SCOPES_CHAT, params=params
    )
    if response.is_success:
        return json_body(response, SERVICE)
    return {"_status": response.status_code, "_reasons": sorted(error_reasons(response))}


async def _get_ordered(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    url: str,
    params: Mapping[str, str | int],
    order_by: str,
    *,
    retry: bool,
) -> tuple[Any, str]:
    """Query with `orderBy`; with `retry` after HTTP 400 one attempt with `ORDER_BY_UPPER`."""
    body = await _get(http, account, url, {**params, "orderBy": order_by})
    if retry and order_by != ORDER_BY_UPPER and _is_error(body) and body["_status"] == 400:
        order_by = ORDER_BY_UPPER
        body = await _get(http, account, url, {**params, "orderBy": order_by})
    return body, order_by


def lookback_filter(now: datetime, lookback_days: int) -> str:
    """Filter for spaces without `lastReadTime`, as in the `chat` source: now − `lookback_days`."""
    since = now.astimezone(UTC) - timedelta(days=lookback_days)
    return f'createTime > "{since.strftime("%Y-%m-%dT%H:%M:%SZ")}"'


async def _fetch(
    http: httpx.AsyncClient,
    account: GoogleAccount,
    limit: int,
    *,
    lookback_days: int,
    now: datetime,
) -> tuple[dict[str, Any], str | None]:
    files: dict[str, Any] = {}
    spaces = await _get(
        http, account, f"{CHAT_API}/spaces", {"pageSize": 1000, "fields": SPACES_FIELDS}
    )
    files["spaces.json"] = spaces
    order_by_ok: str | None = None
    for index, space in enumerate(select_spaces(_items(spaces, "spaces"), limit), start=1):
        space_id = quote(str(space["name"]).removeprefix("spaces/"), safe="")
        readstate = await _get(
            http, account, f"{CHAT_API}/users/me/spaces/{space_id}/spaceReadState", {}
        )
        files[_space_file(index, "readstate")] = readstate
        last_read = readstate.get("lastReadTime") if isinstance(readstate, Mapping) else None
        if isinstance(last_read, str) and last_read:
            # String from the response unchanged: rounding the nanoseconds would lose messages.
            unread_filter = f'createTime > "{last_read}"'
        else:
            unread_filter = lookback_filter(now, lookback_days)
        messages_url = f"{CHAT_API}/spaces/{space_id}/messages"
        unread, order_by = await _get_ordered(
            http,
            account,
            messages_url,
            {"pageSize": 25, "filter": unread_filter},
            ORDER_BY,
            retry=True,
        )
        if not _is_error(unread) and order_by_ok is None:
            order_by_ok = order_by
        files[_space_file(index, "unread")] = unread
        # `recent` with the variant that passed for `unread`; without it, it tries both itself.
        files[_space_file(index, "recent")], _ = await _get_ordered(
            http,
            account,
            messages_url,
            {"pageSize": 10},
            order_by_ok or ORDER_BY,
            retry=order_by_ok is None,
        )
        files[_space_file(index, "members")] = await _get(
            http, account, f"{CHAT_API}/spaces/{space_id}/members", {"pageSize": 1000}
        )
    return files, order_by_ok


def _missing_dirs(directory: Path) -> list[Path] | str:
    """Missing directories from the top down, or a description of why `directory` cannot be used."""
    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        current = current.parent
    if not current.is_dir():
        return f"{current} nie jest katalogiem"
    writable = current if missing else directory
    if not os.access(writable, os.W_OK | os.X_OK):
        return f"brak prawa zapisu do {writable}"
    return list(reversed(missing))


def _create_dirs(directory: Path, mode: int) -> str | None:
    """Creates `directory` and the missing directories above it; the mode only for those created
    here.
    """
    planned = _missing_dirs(directory)
    if isinstance(planned, str):
        return planned
    try:
        for path in planned:
            path.mkdir(mode=mode)
            private_files.apply_mode(path, mode)
    except OSError as exc:
        return f"nie można utworzyć {directory} ({type(exc).__name__})"
    return None


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        private_files.apply_mode(handle.fileno(), 0o600)
        handle.write(text)


def _write_files(
    directory: Path, files: Mapping[str, Any], write: Callable[[Path, str], None]
) -> None:
    """The whole set anew: recording files from the previous run are removed."""
    for stale in _recording_files(directory):
        stale.unlink()
    for name, body in files.items():
        write(directory / name, _dump(body))


def _prepare_record(out: Path, project_root: Path | None) -> tuple[Path, Config] | int:
    """Checks before the first query (no changes on disk); the number is the exit code."""
    target = out.expanduser().resolve()
    if _refuse_in_project(target, project_root, "--out"):
        return EXIT_USAGE
    problem = _missing_dirs(target)
    if isinstance(problem, str):
        _err(f"--out {target}: {problem}.")
        return EXIT_USAGE
    try:
        config = load_config(paths.config_file())
    except ConfigError as exc:
        _err(str(exc))
        return EXIT_USAGE
    google = config.section(GOOGLE_SECTION)
    if google is None or google.chat is None:
        _err("Brak sekcji google.chat w configu (google.chat.account wskazuje konto Google).")
        return EXIT_USAGE
    return target, config


def _save_recording(target: Path, files: Mapping[str, Any]) -> str | None:
    try:
        _write_files(target, files, _write_private)
    except OSError as exc:
        return f"zapis do {target} nie powiódł się ({type(exc).__name__})"
    return None


async def record(
    out: Path,
    spaces: int = DEFAULT_SPACES,
    *,
    project_root: Path | None = None,
    account: GoogleAccount | None = None,
    http: httpx.AsyncClient | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    prepared = await asyncio.to_thread(_prepare_record, out, project_root)
    if isinstance(prepared, int):
        return prepared
    target, config = prepared
    google = config.section(GOOGLE_SECTION)
    assert google is not None
    chat = google.chat
    assert chat is not None
    if account is None:
        name = chat.account
        email = google.accounts[name].email  # checked by config validation
        account = GoogleAccount(
            name,
            email,
            paths.google_token_file(name),
            mask=masker.add,
            unmask=masker.remove,
        )
    try:
        await account.access_token(SCOPES_CHAT)
        me = f"users/{account.sub}"
    except SourceFailure as exc:
        _err(exc.message)
        return EXIT_FAILED
    # Directory before the first Chat query: nothing fetched is lost because of a bad `--out`.
    problem = await asyncio.to_thread(_create_dirs, target, 0o700)
    if problem is not None:
        _err(f"--out {target}: {problem}.")
        return EXIT_USAGE

    client = http if http is not None else make_http_client()
    try:
        files, order_by_ok = await _fetch(
            client, account, spaces, lookback_days=chat.lookback_days, now=now()
        )
    except SourceFailure as exc:
        _err(exc.message)
        return EXIT_FAILED
    finally:
        if http is None:
            await client.aclose()
    files["me.json"] = {"user": me}
    summary = summarize(files, order_by_ok)
    files["summary.json"] = summary
    problem = await asyncio.to_thread(_save_recording, target, files)
    if problem is not None:
        _err(f"--out {target}: {problem}.")
        return EXIT_FAILED
    print(f"Nagranie w {target}:", file=sys.stderr)
    print(_dump(summary), end="")
    if _is_error(files["spaces.json"]):
        _err(f"{SERVICE}: spaces.list zwróciło HTTP {files['spaces.json']['_status']}.")
        return EXIT_FAILED
    return EXIT_OK


# --- summary ---


def summarize(files: Mapping[str, Any], order_by_ok: str | None) -> dict[str, Any]:
    """Only counters of recording fields, without any content."""
    me_file = files.get("me.json")
    me = me_file.get("user") if isinstance(me_file, Mapping) else None
    spaces = _items(files.get("spaces.json"), "spaces")
    by_type = Counter(str(space.get("spaceType", "?")) for space in spaces)

    messages: list[Mapping[str, Any]] = []
    seen: set[str] = set()
    members: list[Mapping[str, Any]] = []
    read_states: list[Mapping[str, Any]] = []
    for name in sorted(files):
        body = files[name]
        if _is_error(body):
            continue
        if name.endswith(("-unread.json", "-recent.json")):
            for message in _items(body, "messages"):
                key = message.get("name")
                if isinstance(key, str):
                    if key in seen:
                        continue
                    seen.add(key)
                messages.append(message)
        elif name.endswith("-members.json"):
            members.extend(_items(body, "memberships"))
        elif name.endswith("-readstate.json") and isinstance(body, Mapping):
            read_states.append(body)

    def sender(message: Mapping[str, Any]) -> Mapping[str, Any]:
        value = message.get("sender")
        return value if isinstance(value, Mapping) else {}

    def member(membership: Mapping[str, Any]) -> Mapping[str, Any]:
        value = membership.get("member", membership.get("groupMember"))
        return value if isinstance(value, Mapping) else {}

    senders_filled = sum(1 for message in messages if sender(message).get("displayName"))
    members_filled = sum(1 for item in members if member(item).get("displayName"))
    return {
        "spaces_total": len(spaces),
        "spaces_by_type": dict(sorted(by_type.items())),
        "dm_without_display_name": sum(
            1
            for space in spaces
            if space.get("spaceType") == "DIRECT_MESSAGE" and not space.get("displayName")
        ),
        "messages_total": len(messages),
        "sender_display_name_filled": senders_filled,
        "sender_display_name_empty": len(messages) - senders_filled,
        "own_messages": sum(
            1 for message in messages if me is not None and sender(message).get("name") == me
        ),
        "members_total": len(members),
        "member_display_name_filled": members_filled,
        "member_display_name_empty": len(members) - members_filled,
        "read_state_without_last_read_time": sum(
            1 for state in read_states if not state.get("lastReadTime")
        ),
        "order_by_ok": order_by_ok,
        "http_errors": {
            name: files[name]["_status"] for name in sorted(files) if _is_error(files[name])
        },
    }


# --- anonymize ---

REVIEW_REMINDER = """
Przed commitem przejrzyj pliki:
  grep -rniE "<nazwa firmy>|<nazwisko>|@" {out}    # oczekiwane tylko adresy @example.com
  less {out}/*.json
Sprawdź też nazwy znanych osób, przestrzeni i fragmenty rozmów. Jeśli coś przeszło, nie commituj
i zgłoś agentowi nazwę pola (bez wartości). Gdy wszystko jest czyste, powiedz agentowi
„fixture'y przejrzane”."""


def _classify(value: str, key: str | None) -> str:
    """Kind of string replacement; everything not recognized ends up as `"x"`."""
    if not value:
        return "keep"
    if key in ENUM_VALUES:
        return "keep" if ENUM_VALUES[key].fullmatch(value) else "x"
    if key in TEXT_KEYS:
        return "text"
    if key == "displayName":
        return "display"
    if key in TIME_KEYS or _RFC3339.fullmatch(value):
        return "time"
    if key == "email" or _EMAIL.fullmatch(value):
        return "email"
    return "resource"


def _timestamps(value: Any, key: str | None = None) -> list[Timestamp]:
    if isinstance(value, Mapping):
        return [stamp for k, v in value.items() for stamp in _timestamps(v, k)]
    if isinstance(value, list):
        return [stamp for item in value for stamp in _timestamps(item, key)]
    if isinstance(value, str) and _classify(value, key) == "time":
        stamp = parse_timestamp(value)
        return [stamp] if stamp is not None else []
    return []


def _is_space(parent: Mapping[str, Any] | None) -> bool:
    if parent is None:
        return False
    name = parent.get("name")
    return "spaceType" in parent or (
        isinstance(name, str) and re.fullmatch(r"spaces/[^/]+", name) is not None
    )


class Anonymizer:
    """Replacement according to the allowlist, consistent across all files of one recording."""

    def __init__(self, delta_s: int) -> None:
        self._delta_s = delta_s
        self._tables: dict[str, dict[str, str]] = {}

    def _mapped(self, table: str, value: str, make: Callable[[int], str]) -> str:
        entries = self._tables.setdefault(table, {})
        if value not in entries:
            entries[value] = make(len(entries) + 1)
        return entries[value]

    def _user(self, ident: str) -> str:
        return self._mapped("users", ident, lambda n: str(_USER_ID_BASE + n))

    def document(
        self, value: Any, key: str | None = None, parent: Mapping[str, Any] | None = None
    ) -> Any:
        if isinstance(value, Mapping):
            return {k: self.document(v, k, value) for k, v in value.items()}
        if isinstance(value, list):
            return [self.document(item, key, parent) for item in value]
        if isinstance(value, str):
            return self._string(value, key, parent)
        if value is None or isinstance(value, bool | int | float):
            return value
        return "x"

    def _string(self, value: str, key: str | None, parent: Mapping[str, Any] | None) -> str:
        kind = _classify(value, key)
        if kind == "keep":
            return value
        if kind == "text":
            return self._mapped("text", value, lambda n: f"Wiadomość testowa {n}")
        if kind == "display":
            if _is_space(parent):
                return self._mapped("space_name", value, lambda n: f"Przestrzeń {n}")
            return self._mapped("person", value, lambda n: f"Osoba {n}")
        if kind == "time":
            stamp = parse_timestamp(value)
            if stamp is None:
                return "x"
            try:
                return stamp.shifted(self._delta_s)
            except (ValueError, OverflowError, OSError):
                return "x"
        if kind == "email":
            return self._mapped("email", value.casefold(), lambda n: f"osoba{n}@example.com")
        if kind == "resource":
            return self._resource(value) or "x"
        return "x"

    def _resource(self, value: str) -> str | None:
        """Chat resource name, segment by segment; unknown collection: `None`."""
        segments = value.split("/")
        if segments[0] not in ("spaces", "users"):
            return None
        out: list[str] = []
        index = 0
        while index < len(segments):
            collection = segments[index]
            if collection in _SINGLETONS and index == len(segments) - 1 and index > 0:
                out.append(collection)
                break
            if index + 1 >= len(segments) or not segments[index + 1]:
                return None
            ident = self._resource_id(collection, segments[index + 1])
            if ident is None:
                return None
            out += [collection, ident]
            index += 2
        return "/".join(out)

    def _resource_id(self, collection: str, ident: str) -> str | None:
        if collection == "users":
            return ident if ident == "me" else self._user(ident)
        if collection == "members":
            # A human's membership has the ID of their user: the same replacement as `users/<id>`.
            if re.fullmatch(r"[0-9]+", ident):
                return self._user(ident)
            return self._mapped("members", ident, lambda n: f"MEMBER{n:04d}")
        prefix = _ID_PREFIXES.get(collection)
        if prefix is None:
            return None
        return self._mapped(collection, ident, lambda n: f"{prefix}{n:04d}")


def _write_public(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o644)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)


def anonymize(src: Path, out: Path, *, project_root: Path | None = None) -> int:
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
    unusable = _missing_dirs(destination)
    if isinstance(unusable, str):
        _err(f"--out {destination}: {unusable}.")
        return EXIT_USAGE
    inputs = _recording_files(source)
    if "summary.json" not in {path.name for path in inputs}:
        _err(f"W {source} nie ma summary.json: to nie jest katalog z nagraniem record.")
        return EXIT_USAGE
    skipped = sorted(path.name for path in source.iterdir() if path not in inputs)
    if skipped:
        _err(f"Pominięte pliki spoza nagrania: {', '.join(skipped)}")
    data: dict[str, Any] = {}
    for path in inputs:
        try:
            data[path.name] = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _err(f"{path.name}: nieczytelny plik JSON.")
            return EXIT_FAILED
    summary_in = data.pop("summary.json")

    stamps = [stamp for body in data.values() for stamp in _timestamps(body)]
    earliest = min((stamp.seconds for stamp in stamps), default=None)
    delta_s = _epoch_s(ANON_EPOCH) - earliest if earliest is not None else 0
    anonymizer = Anonymizer(delta_s)
    result = {name: anonymizer.document(body) for name, body in data.items()}
    order_by_ok = summary_in.get("order_by_ok") if isinstance(summary_in, Mapping) else None
    summary = summarize(result, anonymizer.document(order_by_ok, "order_by_ok"))
    if summary != summary_in:
        before = summary_in if isinstance(summary_in, Mapping) else {}
        changed = sorted(
            k for k in summary.keys() | before.keys() if summary.get(k) != before.get(k)
        )
        _err(
            "summary.json przeliczone z danych wyjściowych różni się od wejściowego "
            f"(klucze: {', '.join(changed)}); nic nie zapisano."
        )
        return EXIT_FAILED
    result["summary.json"] = summary

    target = out.expanduser()
    problem = _create_dirs(target, 0o755)
    if problem is not None:
        _err(f"--out {target}: {problem}.")
        return EXIT_USAGE
    try:
        _write_files(target, result, _write_public)
    except OSError as exc:
        _err(f"--out {target}: zapis nie powiódł się ({type(exc).__name__}).")
        return EXIT_FAILED
    print(f"Zapisano {len(result)} plików w {target}: {', '.join(sorted(result))}")
    print("Liczniki (summary.json):")
    print(_dump(summary), end="")
    print(REVIEW_REMINDER.format(out=target))
    return EXIT_OK


# --- command line ---


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("wymagana liczba dodatnia")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m zerknij.devtools.chat_recording",
        description="Nagranie odpowiedzi Google Chat API i anonimizacja do fixture'ów.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    record_cmd = commands.add_parser("record", help="nagranie poza katalogiem projektu")
    record_cmd.add_argument("--out", type=Path, required=True)
    record_cmd.add_argument("--spaces", type=_positive_int, default=DEFAULT_SPACES)
    anonymize_cmd = commands.add_parser("anonymize", help="zanonimizowane fixture'y z nagrania")
    anonymize_cmd.add_argument("--in", dest="src", type=Path, required=True)
    anonymize_cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "record":
        return asyncio.run(record(args.out, args.spaces))
    return anonymize(args.src, args.out)


if __name__ == "__main__":
    # Logs only from the ERROR level (with secret masking), so that they do not mix with the output.
    configure_logging("ERROR")
    sys.exit(main())
