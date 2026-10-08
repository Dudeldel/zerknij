from pathlib import Path

from deskstation.api.schema import TOPIC_MODELS, build_schema, schema_json

SCHEMA_FILE = Path(__file__).parents[1] / "protocol" / "schema.json"


def test_schema_covers_messages_and_topics() -> None:
    schema = build_schema()
    assert schema["protocol"] == 1
    assert set(schema["topics"]) == set(TOPIC_MODELS)
    assert "hello" in schema["server_messages"]["discriminator"]["mapping"]
    assert "action" in schema["client_messages"]["discriminator"]["mapping"]


def test_schema_file_is_current() -> None:
    assert SCHEMA_FILE.read_text(encoding="utf-8") == schema_json(), (
        "Nieaktualny protocol/schema.json. Uruchom: uv run deskstation schema > protocol/schema.json"
    )


def test_every_message_requires_v_and_type() -> None:
    # Spec §5.2: `v` i `type` są w każdej wiadomości, mimo wartości domyślnych w modelach.
    schema = build_schema()
    for side in ("server_messages", "client_messages"):
        for name, definition in schema[side]["$defs"].items():
            if name.endswith("Msg"):
                assert {"v", "type"} <= set(definition["required"]), name
