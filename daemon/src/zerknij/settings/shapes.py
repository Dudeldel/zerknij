"""The shapes the settings panel renders a form from, and the contract check over a JSON Schema.

A section's schema (`schema_export.section_schema`) renders in the panel when every field has one
of these shapes (spec: forms from module schemas; plan, note 1):

- `string`: `str`, also URL and regex fields (validated on the server);
- `path`: `Path` (`format: path`);
- `integer`, `number`: `int`, `float`, with their bounds;
- `boolean`: `bool`;
- `enum`: `Literal[...]` or an enum of strings or numbers (also a single constant);
- `string_list`: a list of `string`, `path` or string `enum` items;
- `number_list`: a list of `integer` or `number` items;
- `object_list`: a list of nested models (add, remove, up and down);
- `object`: a nested model (no extra keys);
- `secret`: `SecretStr` (write-only, `x-zerknij-secret`);
- `optional`: `X | None` of any other shape;
- `fixed_key_map`: `dict[Literal[...], Model]` (keys from a fixed set, e.g. `google.accounts`);
- `constant_or`: `Literal[...] | X`, a constant or another shape (e.g. `google.tasks.lists`);
- `tagged_union_list`: a list of a tagged union written in YAML as `{kind: {fields}}`
  (`x-zerknij-tags`, the macro steps).

`unsupported_paths` names every field of a schema that has none of them, as dotted paths (`[]`
after a list, the tag after a union variant, e.g. `items[].steps[].launch.env`).
"""

from enum import StrEnum
from typing import Any

from zerknij.settings.schema_export import SECRET_KEY, TAG_KEY, TAGS_KEY, resolve_ref

__all__ = ["Shape", "shape_of", "unsupported_paths"]


class Shape(StrEnum):
    STRING = "string"
    PATH = "path"
    INTEGER = "integer"
    NUMBER = "number"
    BOOLEAN = "boolean"
    ENUM = "enum"
    STRING_LIST = "string_list"
    NUMBER_LIST = "number_list"
    OBJECT_LIST = "object_list"
    OBJECT = "object"
    SECRET = "secret"
    OPTIONAL = "optional"
    FIXED_KEY_MAP = "fixed_key_map"
    CONSTANT_OR = "constant_or"
    TAGGED_UNION_LIST = "tagged_union_list"


_NULL = {"type": "null"}
_SCALARS = str | int | float


def _is_constant(node: dict[str, Any]) -> bool:
    values = node["enum"] if "enum" in node else [node["const"]] if "const" in node else None
    return (
        isinstance(values, list)
        and bool(values)
        and all(isinstance(v, _SCALARS) and not isinstance(v, bool) for v in values)
    )


def _is_object(node: dict[str, Any]) -> bool:
    return (
        node.get("type") == "object"
        and isinstance(node.get("properties"), dict)
        and node.get("additionalProperties", False) is False
        and "patternProperties" not in node
    )


def shape_of(node: dict[str, Any], root: dict[str, Any]) -> Shape | None:
    """The shape of one field's schema `node` (inside the schema `root`), or None.

    Only the node itself is classified; its children (object fields, list items of objects, map
    values, variants) are checked by `unsupported_paths`.
    """
    node = resolve_ref(node, root)
    options = node.get("anyOf")
    if isinstance(options, list):
        if len(options) != 2:
            return None
        rest = [resolve_ref(option, root) for option in options if option != _NULL]
        if len(rest) == 1:
            inner = shape_of(rest[0], root)
            ok = inner is not None and inner not in (Shape.OPTIONAL, Shape.CONSTANT_OR)
            return Shape.OPTIONAL if ok else None
        constants = [option for option in rest if _is_constant(option)]
        if len(constants) == 1:
            other = rest[1] if rest[0] is constants[0] else rest[0]
            inner = shape_of(other, root)
            ok = inner is not None and inner not in (Shape.OPTIONAL, Shape.CONSTANT_OR)
            return Shape.CONSTANT_OR if ok else None
        return None
    if node.get(SECRET_KEY) is True:
        return Shape.SECRET if node.get("type") == "string" else None
    if _is_constant(node):
        return Shape.ENUM
    kind = node.get("type")
    if kind == "string":
        fmt = node.get("format")
        if fmt is None:
            return Shape.STRING
        return Shape.PATH if fmt == "path" else None
    if kind == "integer":
        return Shape.INTEGER
    if kind == "number":
        return Shape.NUMBER
    if kind == "boolean":
        return Shape.BOOLEAN
    if kind == "array":
        items = node.get("items")
        if not isinstance(items, dict):
            return None
        items = resolve_ref(items, root)
        if TAGS_KEY in items:
            return Shape.TAGGED_UNION_LIST
        item = shape_of(items, root)
        if item in (Shape.STRING, Shape.PATH) or (
            item is Shape.ENUM and all(isinstance(v, str) for v in items.get("enum", []))
        ):
            return Shape.STRING_LIST
        if item in (Shape.INTEGER, Shape.NUMBER):
            return Shape.NUMBER_LIST
        if item is Shape.OBJECT:
            return Shape.OBJECT_LIST
        return None
    if kind == "object":
        if _is_object(node):
            return Shape.OBJECT
        values = node.get("additionalProperties")
        keys = node.get("propertyNames")
        if (
            isinstance(values, dict)
            and isinstance(keys, dict)
            and _is_constant(keys)
            and not node.get("properties")
            and shape_of(values, root) is Shape.OBJECT
        ):
            return Shape.FIXED_KEY_MAP
    return None


def _children(
    node: dict[str, Any], root: dict[str, Any], shape: Shape, path: str
) -> list[tuple[str, dict[str, Any]]]:
    """The schemas under a field of `shape` that need their own check, with their paths."""
    node = resolve_ref(node, root)
    if shape is Shape.OBJECT:
        return [(f"{path}.{name}" if path else name, f) for name, f in node["properties"].items()]
    if shape is Shape.OBJECT_LIST:
        return _children(node["items"], root, Shape.OBJECT, f"{path}[]")
    if shape is Shape.FIXED_KEY_MAP:
        return _children(node["additionalProperties"], root, Shape.OBJECT, path)
    if shape in (Shape.OPTIONAL, Shape.CONSTANT_OR):
        # An optional keeps its one non-null option (even a constant); a constant-or drops the
        # constant and keeps the other.
        rest = [
            option
            for option in node["anyOf"]
            if option != _NULL
            and (shape is Shape.OPTIONAL or not _is_constant(resolve_ref(option, root)))
        ]
        inner = shape_of(rest[0], root)
        assert inner is not None
        return _children(rest[0], root, inner, path)
    if shape is Shape.TAGGED_UNION_LIST:
        found: list[tuple[str, dict[str, Any]]] = []
        for variant in resolve_ref(node["items"], root)["oneOf"]:
            tagged = f"{path}[].{variant[TAG_KEY]}"
            if shape_of(variant, root) is not Shape.OBJECT:
                found.append((tagged, {}))  # reported as unsupported
            else:
                found += _children(variant, root, Shape.OBJECT, tagged)
        return found
    return []


def _unsupported(node: dict[str, Any], root: dict[str, Any], path: str) -> list[str]:
    shape = shape_of(node, root)
    if shape is None:
        return [path or "(root)"]
    return [
        bad
        for child_path, child in _children(node, root, shape, path)
        for bad in _unsupported(child, root, child_path)
    ]


def unsupported_paths(schema: dict[str, Any]) -> list[str]:
    """The fields of a section's schema with no supported shape; `[]` when it renders entirely.

    The section itself must be an `object`.
    """
    if shape_of(schema, schema) is not Shape.OBJECT:
        return ["(root)"]
    return _unsupported(schema, schema, "")
