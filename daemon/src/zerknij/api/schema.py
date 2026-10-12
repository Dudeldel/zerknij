"""JSON Schema of the protocol (spec §5.6), written to protocol/schema.json."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import core_schema

from zerknij.api.protocol import PROTOCOL_VERSION, ClientMessage, ServerMessage
from zerknij.macros.model import MacrosData
from zerknij.sources.bitbucket import BitbucketData
from zerknij.sources.calendar import CalendarData
from zerknij.sources.chat import ChatData
from zerknij.sources.claude_sessions_logic import ClaudeSessionsData
from zerknij.sources.claude_usage import ClaudeUsageData
from zerknij.sources.clock import ClockData
from zerknij.sources.discord_logic import DiscordData
from zerknij.sources.health import HealthData
from zerknij.sources.jira import JiraData
from zerknij.sources.mail import MailData
from zerknij.sources.media import MediaData
from zerknij.sources.messengers import MessengersData
from zerknij.sources.mic import MicData
from zerknij.sources.session_logic import SessionData
from zerknij.sources.system import SystemData
from zerknij.sources.tasks import TasksData
from zerknij.sources.weather import WeatherData

# Topic -> model of its `data`. Every stage adds its topics here.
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
    # Discord (session bus)
    "discord": DiscordData,
    # M5 (Thunderbird)
    "mail": MailData,
    # M7 (desktop)
    "media": MediaData,
    "mic": MicData,
    "macros": MacrosData,
    # Computer stats
    "system": SystemData,
}


class WireSchema(GenerateJsonSchema):
    """Every field is required, also those with a default value.

    The default pydantic generator leaves fields with a default out of `required`, so `v`, `type`,
    `result`, `error` or `updated_at` would come out as optional. The daemon always sends all fields
    (also `null`), and spec §5.2 requires `v` and `type` in every message.
    """

    def field_is_required(
        self,
        field: core_schema.ModelField | core_schema.DataclassField | core_schema.TypedDictField,
        total: bool,
    ) -> bool:
        return True


def build_schema() -> dict[str, Any]:
    return {
        "title": "Zerknij protocol",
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
