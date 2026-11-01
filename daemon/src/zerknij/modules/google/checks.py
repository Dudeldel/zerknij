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
from zerknij.core.i18n import Message
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import required_scopes, topics_using
from zerknij.modules.google.calendar import LOOKAHEAD, LOOKBACK, CalendarClient, parse_events
from zerknij.modules.google.chat import ChatClient
from zerknij.modules.google.config import GoogleAccountName, GoogleSection
from zerknij.modules.google.tasks import TasksClient
from zerknij.platform import private_files

AccountFactory = Callable[[GoogleAccountName], GoogleAccount]
TopicCheck = Callable[[GoogleSection, httpx.AsyncClient, GoogleAccount], Awaitable[Check]]

# Topics in the order of their entries in `doctor`.
TOPICS = ("calendar", "chat", "tasks")
# The entry of a topic without a section: the name is a literal here, as a check code must be.
DISABLED_TOPICS = {
    "calendar": Check(
        "google.check_name.calendar", True, "google.check.topic_disabled", {"topic": "calendar"}
    ),
    "chat": Check("google.check_name.chat", True, "google.check.topic_disabled", {"topic": "chat"}),
    "tasks": Check(
        "google.check_name.tasks", True, "google.check.topic_disabled", {"topic": "tasks"}
    ),
}


def _used_accounts(google: GoogleSection) -> list[GoogleAccountName]:
    """Accounts of enabled topics, in order of first use (`calendar`, `chat`, `tasks`)."""
    used: list[GoogleAccountName] = []
    for section in (google.calendar, google.chat, google.tasks):
        if section is not None and section.account not in used:
            used.append(section.account)
    return used


def _client_file_problem(name: GoogleAccountName) -> Message | None:
    path = paths.google_client_file(name)
    try:
        correct = private_files.has_mode(path, 0o600)
        permissions = "" if correct else private_files.describe(path)
    except FileNotFoundError:
        return Message("google.check.client_missing", {"path": str(path)})
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        return Message("google.check.client_unreadable", {"path": str(path), "reason": reason})
    if not correct:
        params = {"path": str(path), "mode": permissions, "fix": private_files.fix_hint(path)}
        return Message("google.check.client_mode", params)
    return None


async def _check_account(
    google: GoogleSection, name: GoogleAccountName, account: GoogleAccount
) -> Check:
    name_params = {"account": name}
    problem = _client_file_problem(name)
    if problem is not None:
        return Check.from_message("google.check_name.account", False, problem, name_params)
    try:
        await account.access_token(required_scopes(google, name))
    except SourceFailure as exc:
        return Check(
            "google.check_name.account",
            False,
            "check.message",
            {"message": exc.message},
            name_params=name_params,
        )
    return Check(
        "google.check_name.account",
        True,
        "google.check.account_ok",
        {"email": google.accounts[name].email},
        name_params=name_params,
    )


async def _check_calendar(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    now = SystemClock().now()
    try:
        raw = await CalendarClient(http, account).events(now - LOOKBACK, now + LOOKAHEAD)
        meetings = parse_events(raw, now)
    except SourceFailure as exc:
        return Check("google.check_name.calendar", False, "check.message", {"message": exc.message})
    return Check(
        "google.check_name.calendar", True, "google.check.calendar_ok", {"count": len(meetings)}
    )


async def _check_chat(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    # 404 (no Chat App) is a SourceFailure with a hint from the client.
    try:
        spaces = await ChatClient(http, account).list_spaces()
    except SourceFailure as exc:
        return Check("google.check_name.chat", False, "check.message", {"message": exc.message})
    return Check("google.check_name.chat", True, "google.check.chat_ok", {"count": len(spaces)})


async def _check_tasks(
    google: GoogleSection, http: httpx.AsyncClient, account: GoogleAccount
) -> Check:
    tasks = google.tasks
    assert tasks is not None
    try:
        lists = await TasksClient(http, account).task_lists()
    except SourceFailure as exc:
        return Check("google.check_name.tasks", False, "check.message", {"message": exc.message})
    titles = [
        raw["title"] for raw in lists if isinstance(raw, dict) and isinstance(raw.get("title"), str)
    ]
    if tasks.lists != "all":
        unknown = [title for title in tasks.lists if title not in titles]
        if unknown:
            params = {"unknown": unknown, "available": titles}
            return Check("google.check_name.tasks", False, "google.check.unknown_lists", params)
    return Check("google.check_name.tasks", True, "google.check.tasks_ok", {"count": len(lists)})


TOPIC_CHECKS: dict[str, TopicCheck] = {
    "calendar": _check_calendar,
    "chat": _check_chat,
    "tasks": _check_tasks,
}
# The three tables above must list the same topics.
assert set(TOPIC_CHECKS) == set(DISABLED_TOPICS) == set(TOPICS)


async def _check_topic(
    google: GoogleSection,
    topic: str,
    account: GoogleAccount,
    http_factory: Callable[[], httpx.AsyncClient],
) -> Check:
    async with http_factory() as http:
        return await TOPIC_CHECKS[topic](google, http, account)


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
        return [Check("google.check_name.google", True, "google.check.disabled")]
    checks: list[Check] = []
    working: dict[str, GoogleAccount] = {}
    for name in names:
        account = account_factory(name)
        check = await _check_account(google, name, account)
        checks.append(check)
        if check.ok:
            for topic in topics_using(google, name):
                working[topic] = account
    for topic in TOPICS:
        if getattr(google, topic) is None:
            checks.append(DISABLED_TOPICS[topic])
        elif topic in working:
            checks.append(await _check_topic(google, topic, working[topic], http_factory))
    return checks
