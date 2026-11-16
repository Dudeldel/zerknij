"""Google: accounts, Calendar with `meeting.soon` reminders, Chat, Tasks, `meet.join`,
`zerknij auth google` and the settings panel's wizard (`setup.py`).

An account is created once per name and shared by its topics, each topic with its own HTTP
client. A missing token file does not stop startup: the account's topics get an `auth` error
with a hint, and a token saved later by `zerknij auth google` works without a restart.
"""

from collections.abc import Callable
from functools import partial
from typing import Any

from zerknij import paths
from zerknij.contracts.browser import MEET_JOIN, URL_OPENER
from zerknij.core.modules import (
    DefaultPlacement,
    EventSpec,
    Module,
    ModuleContext,
    ModuleParts,
    TopicSpec,
    WidgetSpec,
    fixed_topics,
)
from zerknij.core.sections import SecretsModel
from zerknij.core.supervisor import PollingSource
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.calendar import CalendarClient, CalendarData, CalendarSource
from zerknij.modules.google.chat import ChatClient, ChatData, ChatSource, register_chat_actions
from zerknij.modules.google.checks import google_checks
from zerknij.modules.google.config import GOOGLE_SECTION, GoogleAccountName, GoogleSection
from zerknij.modules.google.login import AUTH_GOOGLE_COMMAND
from zerknij.modules.google.meet import register_meet_actions
from zerknij.modules.google.setup import GOOGLE_SETUP
from zerknij.modules.google.tasks import (
    TasksClient,
    TasksData,
    TasksSource,
    register_tasks_actions,
)

__all__ = ["GOOGLE_SECTION", "MODULE"]


# N from `data`, i.e. after lists are trimmed to `api.max_items`.
def _calendar_count(data: dict[str, Any]) -> int:
    return len(data["events"])


def _chat_count(data: dict[str, Any]) -> int:
    count: int = data["unread_total"]
    return count


def _tasks_count(data: dict[str, Any]) -> int:
    return len(data["tasks"])


def _missing(subsection: str) -> str:
    return f"Brak sekcji google.{subsection} w config.yaml"


def _build(ctx: ModuleContext[GoogleSection, SecretsModel]) -> ModuleParts:
    google = ctx.config
    opener = ctx.service(URL_OPENER)
    accounts: dict[GoogleAccountName, GoogleAccount] = {}

    def account(name: GoogleAccountName) -> GoogleAccount:
        if name not in accounts:
            # The config checks that the account of every topic has an entry in google.accounts.
            email = google.accounts[name].email
            token_file = paths.google_token_file(name)
            accounts[name] = GoogleAccount(
                name, email, token_file, mask=ctx.mask, unmask=ctx.unmask
            )
        return accounts[name]

    sources: list[PollingSource] = []
    disabled: dict[str, str] = {}
    closers: list[Callable[[], None]] = []
    if google.calendar is not None:
        calendar = CalendarSource(
            CalendarClient(ctx.http(), account(google.calendar.account)),
            google.calendar,
            ctx.clock,
            events=ctx.events,
            max_items=ctx.max_items,
        )
        sources.append(calendar)
        closers.append(calendar.close)
    else:
        disabled["calendar"] = _missing("calendar")
    if google.chat is not None:
        sources.append(
            ChatSource(
                ChatClient(ctx.http(), account(google.chat.account)),
                google.chat,
                ctx.clock,
                seen=ctx.seen,
                events=ctx.events,
                max_items=ctx.max_items,
            )
        )
        register_chat_actions(ctx.registry, ctx.store, opener)
    else:
        disabled["chat"] = _missing("chat")
    if google.tasks is not None:

        def last_tasks() -> dict[str, Any] | None:
            state = ctx.store.get("tasks")
            return None if state is None else state.data

        tasks = TasksSource(
            TasksClient(ctx.http(), account(google.tasks.account)),
            google.tasks,
            ctx.clock,
            publish=partial(ctx.store.publish, "tasks"),
            max_items=ctx.max_items,
            initial=last_tasks,
        )
        sources.append(tasks)
        register_tasks_actions(ctx.registry, tasks, ctx.supervisor)
    else:
        disabled["tasks"] = _missing("tasks")
    # M4: meet.join needs the calendar topic, the `work` account (address for authuser, §9) and
    # the browser's `MeetJoin`.
    meet = ctx.optional_service(MEET_JOIN)
    if google.calendar is not None and "work" in google.accounts and meet is not None:
        register_meet_actions(
            ctx.registry,
            store=ctx.store,
            hub=meet,
            opener=opener,
            email=google.accounts["work"].email,
        )
    return ModuleParts(
        sources=sources,
        checks=[partial(google_checks, google, account_factory=account, http_factory=ctx.http)],
        disabled_topics=disabled,
        closers=closers,
    )


MODULE: Module[GoogleSection, SecretsModel] = Module(
    id="google",
    name="Google",
    package=__name__,
    section=GOOGLE_SECTION,
    build=_build,
    topics=(
        TopicSpec("calendar", CalendarData, lock="counter", count=_calendar_count),
        TopicSpec("chat", ChatData, lock="counter", count=_chat_count),
        TopicSpec("tasks", TasksData, lock="counter", count=_tasks_count),
    ),
    events=(EventSpec("meeting.soon", frozenset({"starts_in_s"})),),
    widgets=(
        WidgetSpec(
            "meeting_next",
            fixed_topics("calendar"),
            (3, 2),
            (6, 2),
            defaults=(DefaultPlacement("start", 0),),
            icon="event",
        ),
        WidgetSpec(
            "meetings_today",
            fixed_topics("calendar"),
            (3, 2),
            (6, 4),
            defaults=(DefaultPlacement("start", 1),),
            icon="calendar_month",
        ),
        WidgetSpec(
            "tasks",
            fixed_topics("tasks"),
            (2, 3),
            (6, 4),
            defaults=(DefaultPlacement("work", 2),),
            icon="task_alt",
        ),
    ),
    requires=(URL_OPENER,),
    optional_requires=(MEET_JOIN,),
    commands=(AUTH_GOOGLE_COMMAND,),
    setup=GOOGLE_SETUP,
)
