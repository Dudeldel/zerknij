"""Google checks in `zerknij doctor` (spec §4.4): files, credentials and connectivity.

The result goes only to the user's terminal, so it may carry Tasks list names; error messages come
from `SourceFailure` anyway (without response content and secrets).
"""

from collections.abc import Awaitable, Callable

import httpx

from zerknij import paths
from zerknij.core.checks import Check
from zerknij.core.clock import SystemClock
from zerknij.core.errors import SourceFailure
from zerknij.core.http import make_http_client
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import required_scopes, topics_using
from zerknij.modules.google.calendar import LOOKAHEAD, LOOKBACK, CalendarClient, parse_events
from zerknij.modules.google.chat import ChatClient
from zerknij.modules.google.config import GoogleAccountName, GoogleSection
from zerknij.modules.google.tasks import TasksClient
from zerknij.platform import private_files

AccountFactory = Callable[[GoogleAccountName], GoogleAccount]
TopicCheck = Callable[[GoogleSection, httpx.AsyncClient, GoogleAccount], Awaitable[Check]]

# Topic -> entry name in `doctor`.
CHECK_NAMES = {"calendar": "kalendarz", "chat": "chat", "tasks": "tasks"}


def _used_accounts(google: GoogleSection) -> list[GoogleAccountName]:
    """Accounts of enabled topics, in order of first use (`calendar`, `chat`, `tasks`)."""
    used: list[GoogleAccountName] = []
    for section in (google.calendar, google.chat, google.tasks):
        if section is not None and section.account not in used:
            used.append(section.account)
    return used


def _client_file_problem(name: GoogleAccountName) -> str | None:
    path = paths.google_client_file(name)
    try:
        correct = private_files.has_mode(path, 0o600)
        permissions = "" if correct else private_files.describe(path)
    except FileNotFoundError:
        return f"brak pliku klienta OAuth {path} (zob. docs/setup.md)"
    except OSError as exc:
        return f"nieczytelny plik klienta OAuth {path}: {exc.strerror or type(exc).__name__}"
    if not correct:
        return f"plik klienta {path} ma uprawnienia {permissions}: {private_files.fix_hint(path)}"
    return None


async def _check_account(
    google: GoogleSection, name: GoogleAccountName, account: GoogleAccount
) -> Check:
    check_name = f"google ({name})"
    problem = _client_file_problem(name)
    if problem is not None:
        return Check(check_name, False, problem)
    try:
        await account.access_token(required_scopes(google, name))
    except SourceFailure as exc:
        return Check(check_name, False, exc.message)
    return Check(check_name, True, f"{google.accounts[name].email}, uprawnienia: OK")


async def _check_calendar(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    now = SystemClock().now()
    raw = await CalendarClient(http, account).events(now - LOOKBACK, now + LOOKAHEAD)
    meetings = parse_events(raw, now)
    return Check(CHECK_NAMES["calendar"], True, f"{len(meetings)} spotkań z Meet w ciągu 24 h")


async def _check_chat(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    # 404 (no Chat App) is a SourceFailure with a hint from the client.
    spaces = await ChatClient(http, account).list_spaces()
    return Check(CHECK_NAMES["chat"], True, f"{len(spaces)} przestrzeni")


async def _check_tasks(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    tasks = google.tasks
    assert tasks is not None
    lists = await TasksClient(http, account).task_lists()
    titles = [
        raw["title"] for raw in lists if isinstance(raw, dict) and isinstance(raw.get("title"), str)
    ]
    if tasks.lists != "all":
        unknown = [title for title in tasks.lists if title not in titles]
        if unknown:
            detail = f"nieznane listy: {', '.join(unknown)}; dostępne: {', '.join(titles)}"
            return Check(CHECK_NAMES["tasks"], False, detail)
    return Check(CHECK_NAMES["tasks"], True, f"{len(lists)} list")


TOPIC_CHECKS: dict[str, TopicCheck] = {
    "calendar": _check_calendar,
    "chat": _check_chat,
    "tasks": _check_tasks,
}


async def _check_topic(
    google: GoogleSection,
    topic: str,
    account: GoogleAccount,
    http_factory: Callable[[], httpx.AsyncClient],
) -> Check:
    async with http_factory() as http:
        try:
            return await TOPIC_CHECKS[topic](google, http, account)
        except SourceFailure as exc:
            return Check(CHECK_NAMES[topic], False, exc.message)


async def google_checks(
    google: GoogleSection,
    *,
    account_factory: AccountFactory,
    http_factory: Callable[[], httpx.AsyncClient] = make_http_client,
) -> list[Check]:
    """An entry for every used account, then for every topic (`calendar`, `chat`, `tasks`).

    The topic of an account that failed its check is skipped: its error is already reported by the
    account entry.
    """
    names = _used_accounts(google)
    if not names:
        detail = "wyłączone (brak sekcji google.calendar, google.chat i google.tasks)"
        return [Check("google", True, detail)]
    checks: list[Check] = []
    working: dict[str, GoogleAccount] = {}
    for name in names:
        account = account_factory(name)
        check = await _check_account(google, name, account)
        checks.append(check)
        if check.ok:
            for topic in topics_using(google, name):
                working[topic] = account
    for topic, check_name in CHECK_NAMES.items():
        if getattr(google, topic) is None:
            checks.append(Check(check_name, True, f"wyłączony (brak sekcji google.{topic})"))
        elif topic in working:
            checks.append(await _check_topic(google, topic, working[topic], http_factory))
    return checks
