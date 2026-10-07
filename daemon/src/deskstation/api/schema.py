"""JSON Schema protokołu (spec §5.6), zapisywany w protocol/schema.json."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import core_schema

from deskstation.api.protocol import PROTOCOL_VERSION, ClientMessage, ServerMessage
from deskstation.macros.model import MacrosData
from deskstation.sources.bitbucket import BitbucketData
from deskstation.sources.calendar import CalendarData
from deskstation.sources.chat import ChatData
from deskstation.sources.claude_sessions_logic import ClaudeSessionsData
from deskstation.sources.claude_usage import ClaudeUsageData
from deskstation.sources.clock import ClockData
from deskstation.sources.discord_logic import DiscordData
from deskstation.sources.health import HealthData
from deskstation.sources.jira import JiraData
from deskstation.sources.mail import MailData
from deskstation.sources.media import MediaData
from deskstation.sources.messengers import MessengersData
from deskstation.sources.mic import MicData
from deskstation.sources.session_logic import SessionData
from deskstation.sources.system import SystemData
from deskstation.sources.tasks import TasksData
from deskstation.sources.weather import WeatherData

# Temat -> model jego `data`. Każdy etap dopisuje tu swoje tematy.
TOPIC_MODELS: dict[str, type[BaseModel]] = {
    "claude_sessions": ClaudeSessionsData,
    "claude_usage": ClaudeUsageData,
    "clock": ClockData,
    "health": HealthData,
    "jira": JiraData,
    "bitbucket": BitbucketData,
    "session": SessionData,
    "weather": WeatherData,
    # M3 (Google)
    "calendar": CalendarData,
    "chat": ChatData,
    "tasks": TasksData,
    # M4 (Chrome)
    "messengers": MessengersData,
    # Discord (szyna sesji)
    "discord": DiscordData,
    # M5 (Thunderbird)
    "mail": MailData,
    # M7 (pulpit)
    "media": MediaData,
    "mic": MicData,
    "macros": MacrosData,
    # Statystyki komputera
    "system": SystemData,
}


class WireSchema(GenerateJsonSchema):
    """Każde pole jest wymagane, także to z wartością domyślną.

    Domyślny generator pydantic pomija w `required` pola z wartością domyślną, więc `v`,
    `type`, `result`, `error` czy `updated_at` wyszłyby jako opcjonalne. Daemon wysyła
    zawsze wszystkie pola (także `null`), a spec §5.2 wymaga `v` i `type` w każdej wiadomości.
    """

    def field_is_required(
        self,
        field: core_schema.ModelField | core_schema.DataclassField | core_schema.TypedDictField,
        total: bool,
    ) -> bool:
        return True


def build_schema() -> dict[str, Any]:
    return {
        "title": "Deskstation protocol",
        "protocol": PROTOCOL_VERSION,
        "server_messages": TypeAdapter(ServerMessage).json_schema(schema_generator=WireSchema),
        "client_messages": TypeAdapter(ClientMessage).json_schema(schema_generator=WireSchema),
        "topics": {
            name: model.model_json_schema(schema_generator=WireSchema)
            for name, model in TOPIC_MODELS.items()
        },
    }


def schema_json() -> str:
    return json.dumps(build_schema(), indent=2, ensure_ascii=False, sort_keys=True) + "\n"
