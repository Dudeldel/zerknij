"""JSON Schema of the protocol (spec §5.6), written to protocol/schema.json."""

import json
from typing import Any

from pydantic import BaseModel, TypeAdapter
from pydantic.json_schema import GenerateJsonSchema
from pydantic_core import core_schema

from zerknij.api.protocol import PROTOCOL_VERSION, ClientMessage, ServerMessage
from zerknij.catalog import full_catalog

# Topic -> model of its `data`, from the topic catalog.
TOPIC_MODELS: dict[str, type[BaseModel]] = full_catalog().models()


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
