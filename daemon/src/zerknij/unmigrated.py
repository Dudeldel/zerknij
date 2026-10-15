"""Topics and events still wired by hand in `Daemon`; plan 2 moves each into its module."""

from typing import Any

from zerknij.core.modules import EventSpec, TopicSpec
from zerknij.core.privacy import valid_count
from zerknij.macros.model import MacrosData
from zerknij.sources.bitbucket import BitbucketData
from zerknij.sources.calendar import CalendarData
from zerknij.sources.chat import ChatData
from zerknij.sources.claude_sessions_logic import ClaudeSessionsData
from zerknij.sources.claude_usage import ClaudeUsageData
from zerknij.sources.discord_logic import DiscordData
from zerknij.sources.jira import JiraData
from zerknij.sources.mail import MailData
from zerknij.sources.media import MediaData
from zerknij.sources.messengers import MessengersData
from zerknij.sources.mic import MicData
from zerknij.sources.system import SystemData
from zerknij.sources.tasks import TasksData
from zerknij.sources.weather import WeatherData


def _messengers_count(data: dict[str, Any]) -> int:
    """Sum of `unread` of both messengers; a component that is not a number ≥ 0 invalidates the
    counter.
    """
    parts = [data["messenger"]["unread"], data["whatsapp"]["unread"]]
    if not all(valid_count(part) for part in parts):
        raise ValueError("messengers: niepoprawny unread")
    return sum(parts)


# A counter computes N for `data: {count: N}` outside the `active` state (spec §6). A topic that is
# neither visible nor a counter is hidden entirely (fail-closed).
UNMIGRATED_TOPICS: tuple[TopicSpec, ...] = (
    TopicSpec("weather", WeatherData, lock="visible"),
    # Number of all tickets (sum of `counts`), not the length of the trimmed `issues` list.
    TopicSpec("jira", JiraData, lock="counter", count=lambda data: sum(data["counts"].values())),
    # Number of PRs in the topic (across all repos from the config).
    TopicSpec("bitbucket", BitbucketData, lock="counter", count=lambda data: len(data["reviews"])),
    # M3 (Google): N from `data`, i.e. after lists are trimmed to `api.max_items`.
    TopicSpec("calendar", CalendarData, lock="counter", count=lambda data: len(data["events"])),
    TopicSpec("chat", ChatData, lock="counter", count=lambda data: data["unread_total"]),
    TopicSpec("tasks", TasksData, lock="counter", count=lambda data: len(data["tasks"])),
    TopicSpec(
        "claude_sessions",
        ClaudeSessionsData,
        lock="counter",
        count=lambda data: len(data["sessions"]),
    ),
    TopicSpec("claude_usage", ClaudeUsageData),
    # M4: sum of unread counts from the tab titles of both messengers.
    TopicSpec("messengers", MessengersData, lock="counter", count=_messengers_count),
    # Discord: the last counter from LauncherEntry, without it the sum of the conversations'
    # `unread`.
    TopicSpec(
        "discord", DiscordData, lock="counter", count=lambda data: data["unread"], volatile=True
    ),
    # M5 (Thunderbird): sum of unread in the Odebrane (Inbox) folders of the accounts from the
    # config.
    TopicSpec("mail", MailData, lock="counter", count=lambda data: data["unread_total"]),
    # M7 (desktop)
    TopicSpec("media", MediaData),
    TopicSpec("mic", MicData),
    TopicSpec("macros", MacrosData),
    # Computer stats
    TopicSpec("system", SystemData, volatile=True),
)

UNMIGRATED_EVENTS: tuple[EventSpec, ...] = (
    EventSpec("meeting.soon", frozenset({"starts_in_s"})),
    EventSpec("macro.finished", frozenset({"id", "ok"})),
)
