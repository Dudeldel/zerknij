"""JSON Schemas of config sections for the settings panel's forms (spec: forms from module schemas).

`SettingsJsonSchema` is pydantic's generator (validation mode) with three additions the panel needs:

- every field with a default has `default`, a `default_factory` included: the factory is called
  and its value made JSON-able (plan, note 20), so a machine-specific default shows in the form;
- a tagged union (pydantic's `Discriminator`, also a callable one, whose `oneOf` has no mapping)
  gets `x-zerknij-tags` (the tags in order) and each variant `x-zerknij-tag` (plan, note 2);
- a `SecretStr` field gets `x-zerknij-secret: true` (write-only in the panel, plan, note 14).

`secret_paths` lists the dotted paths of a model's secret fields, as the config read reports them
(`secret_fields`).
"""

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel
from pydantic.json_schema import GenerateJsonSchema, JsonSchemaMode, JsonSchemaValue
from pydantic_core import CoreSchema, core_schema

__all__ = [
    "SECRET_KEY",
    "TAGS_KEY",
    "TAG_KEY",
    "SettingsJsonSchema",
    "is_secret",
    "object_schema",
    "resolve_ref",
    "secret_paths",
    "section_schema",
]

TAGS_KEY = "x-zerknij-tags"
TAG_KEY = "x-zerknij-tag"
SECRET_KEY = "x-zerknij-secret"
_REF_PREFIX = "#/$defs/"


class SettingsJsonSchema(GenerateJsonSchema):
    def get_default_value(self, schema: core_schema.WithDefaultSchema) -> Any:
        factory = schema.get("default_factory")
        if factory is not None and not schema.get("default_factory_takes_data"):
            return factory()  # type: ignore[call-arg]
        return super().get_default_value(schema)

    def tagged_union_schema(self, schema: core_schema.TaggedUnionSchema) -> JsonSchemaValue:
        variants: list[JsonSchemaValue] = []
        for tag, choice in schema["choices"].items():
            name = str(getattr(tag, "value", tag))
            variants.append({**self.generate_inner(choice), TAG_KEY: name})
        return {"oneOf": variants, TAGS_KEY: [variant[TAG_KEY] for variant in variants]}

    def generate(self, schema: CoreSchema, mode: JsonSchemaMode = "validation") -> JsonSchemaValue:
        generated = super().generate(schema, mode)
        for node in _nodes(generated):
            # How pydantic describes a `SecretStr` (and only that, in our models).
            if node.get("format") == "password" and node.get("writeOnly") is True:
                node[SECRET_KEY] = True
        return generated


def _nodes(value: Any) -> Iterator[dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for item in value.values():
            yield from _nodes(item)
    elif isinstance(value, list):
        for item in value:
            yield from _nodes(item)


def section_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The JSON Schema of `model` (a section, a secrets or an action parameter model)."""
    return model.model_json_schema(schema_generator=SettingsJsonSchema, mode="validation")


def resolve_ref(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    """`node` with a local `$ref` (`#/$defs/<name>`) replaced by its definition (siblings kept)."""
    ref = node.get("$ref")
    if not isinstance(ref, str):
        return node
    if not ref.startswith(_REF_PREFIX):
        raise ValueError(f"unsupported $ref {ref!r}")
    target = root.get("$defs", {})[ref.removeprefix(_REF_PREFIX)]
    return {**resolve_ref(target, root), **{k: v for k, v in node.items() if k != "$ref"}}


def object_schema(node: dict[str, Any], root: dict[str, Any]) -> dict[str, Any] | None:
    """The object schema behind `node`, also through `X | None`; None for anything else."""
    node = resolve_ref(node, root)
    if node.get("type") == "object" and "properties" in node:
        return node
    options = node.get("anyOf")
    if isinstance(options, list) and len(options) == 2:
        rest = [option for option in options if option != {"type": "null"}]
        if len(rest) == 1:
            return object_schema(rest[0], root)
    return None


def is_secret(node: dict[str, Any], root: dict[str, Any]) -> bool:
    """Whether the field `node` is a `SecretStr`, also as `SecretStr | None`."""
    resolved = resolve_ref(node, root)
    options = [resolved, *resolved.get("anyOf", [])]
    return any(isinstance(option, dict) and option.get(SECRET_KEY) is True for option in options)


def _secret_paths(node: dict[str, Any], root: dict[str, Any], prefix: str) -> list[str]:
    found: list[str] = []
    for name, field in node["properties"].items():
        path = f"{prefix}{name}"
        nested = object_schema(field, root)
        if is_secret(field, root):
            found.append(path)
        elif nested is not None:
            found += _secret_paths(nested, root, f"{path}.")
    return found


def secret_paths(model: type[BaseModel]) -> list[str]:
    """Dotted paths of the `SecretStr` fields of `model`, through nested and optional models."""
    schema = section_schema(model)
    return _secret_paths(schema, schema, "")
