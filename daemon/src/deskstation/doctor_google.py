"""Kontrole Google w `deskstation doctor` (spec §4.4): pliki, poświadczenia i łączność.

Wynik trafia tylko do terminala użytkownika, więc może nieść nazwy list Tasks; komunikaty
błędów i tak pochodzą z `SourceFailure` (bez treści odpowiedzi i sekretów).
"""

import os
import stat
from collections.abc import Awaitable, Callable

import httpx

from deskstation import paths
from deskstation.config import Config, GoogleAccountName
from deskstation.core.clock import SystemClock
from deskstation.core.errors import SourceFailure
from deskstation.doctor import Check
from deskstation.integrations.google_account import GoogleAccount
from deskstation.integrations.google_auth import required_scopes, topics_using
from deskstation.integrations.google_calendar import CalendarClient
from deskstation.integrations.google_chat import ChatClient
from deskstation.integrations.google_tasks import TasksClient
from deskstation.integrations.http_client import make_http_client
from deskstation.sources.calendar import LOOKAHEAD, LOOKBACK, parse_events

AccountFactory = Callable[[GoogleAccountName], GoogleAccount]
TopicCheck = Callable[[Config, httpx.AsyncClient, GoogleAccount], Awaitable[Check]]

# Temat -> nazwa pozycji w `doctor`.
CHECK_NAMES = {"calendar": "kalendarz", "chat": "chat", "tasks": "tasks"}


def _default_accounts(config: Config) -> AccountFactory:
    def factory(name: GoogleAccountName) -> GoogleAccount:
        # Config sprawdza, że konto każdego tematu ma wpis w google.accounts.
        assert config.google is not None
        email = config.google.accounts[name].email
        return GoogleAccount(name, email, paths.google_token_file(name))

    return factory


def _used_accounts(config: Config) -> list[GoogleAccountName]:
    """Konta włączonych tematów, w kolejności pierwszego użycia (`calendar`, `chat`, `tasks`)."""
    used: list[GoogleAccountName] = []
    for section in (config.calendar, config.chat, config.tasks):
        if section is not None and section.account not in used:
            used.append(section.account)
    return used


def _client_file_problem(name: GoogleAccountName) -> str | None:
    path = paths.google_client_file(name)
    try:
        mode = stat.S_IMODE(os.stat(path).st_mode)
    except FileNotFoundError:
        return f"brak pliku klienta OAuth {path} (zob. docs/setup.md)"
    except OSError as exc:
        return f"nieczytelny plik klienta OAuth {path}: {exc.strerror or type(exc).__name__}"
    if mode != 0o600:
        return f"plik klienta {path} ma uprawnienia {mode:o}: chmod 600 {path}"
    return None


async def _check_account(config: Config, name: GoogleAccountName, account: GoogleAccount) -> Check:
    check_name = f"google ({name})"
    problem = _client_file_problem(name)
    if problem is not None:
        return Check(check_name, False, problem)
    try:
        await account.access_token(required_scopes(config, name))
    except SourceFailure as exc:
        return Check(check_name, False, exc.message)
    assert config.google is not None
    return Check(check_name, True, f"{config.google.accounts[name].email}, uprawnienia: OK")


async def _check_calendar(config: Config, http: httpx.AsyncClient, account: GoogleAccount) -> Check:
    now = SystemClock().now()
    raw = await CalendarClient(http, account).events(now - LOOKBACK, now + LOOKAHEAD)
    meetings = parse_events(raw, now)
    return Check(CHECK_NAMES["calendar"], True, f"{len(meetings)} spotkań z Meet w ciągu 24 h")


async def _check_chat(config: Config, http: httpx.AsyncClient, account: GoogleAccount) -> Check:
    # 404 (brak Chat App) to SourceFailure z podpowiedzią z klienta.
    spaces = await ChatClient(http, account).list_spaces()
    return Check(CHECK_NAMES["chat"], True, f"{len(spaces)} przestrzeni")


async def _check_tasks(config: Config, http: httpx.AsyncClient, account: GoogleAccount) -> Check:
    assert config.tasks is not None
    lists = await TasksClient(http, account).task_lists()
    titles = [
        raw["title"] for raw in lists if isinstance(raw, dict) and isinstance(raw.get("title"), str)
    ]
    if config.tasks.lists != "all":
        unknown = [title for title in config.tasks.lists if title not in titles]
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
    config: Config,
    topic: str,
    account: GoogleAccount,
    http_factory: Callable[[], httpx.AsyncClient],
) -> Check:
    async with http_factory() as http:
        try:
            return await TOPIC_CHECKS[topic](config, http, account)
        except SourceFailure as exc:
            return Check(CHECK_NAMES[topic], False, exc.message)


async def google_checks(
    config: Config,
    *,
    http_factory: Callable[[], httpx.AsyncClient] = make_http_client,
    account_factory: AccountFactory | None = None,
) -> list[Check]:
    """Pozycja na każde używane konto, potem na każdy temat (`calendar`, `chat`, `tasks`).

    Temat konta, które nie przeszło kontroli, jest pomijany: jego błąd mówi już pozycja konta.
    """
    names = _used_accounts(config)
    if not names:
        return [Check("google", True, "wyłączone (brak sekcji calendar, chat i tasks)")]
    factory = account_factory or _default_accounts(config)
    checks: list[Check] = []
    working: dict[str, GoogleAccount] = {}
    for name in names:
        account = factory(name)
        check = await _check_account(config, name, account)
        checks.append(check)
        if check.ok:
            for topic in topics_using(config, name):
                working[topic] = account
    for topic, check_name in CHECK_NAMES.items():
        if getattr(config, topic) is None:
            checks.append(Check(check_name, True, f"wyłączony (brak sekcji {topic})"))
        elif topic in working:
            checks.append(await _check_topic(config, topic, working[topic], http_factory))
    return checks
