"""Request and answer helpers shared by the settings API (`api.py`) and the wizard engine
(`wizard.py`): strict JSON reading, and masking of posted secret values in what is answered."""

import json
from collections.abc import Sequence
from typing import Any

__all__ = ["MASK", "contains_hidden", "mask_json", "mask_text", "strict_loads"]

# What a text becomes when it would quote a posted secret value.
MASK = "***"


def strict_loads(text: str) -> Any:
    """JSON without `NaN` and `Infinity` (YAML writes them, but they do not read back equal)."""
    return json.loads(text, parse_constant=_no_constant)


def _no_constant(name: str) -> Any:
    raise ValueError(name)


def mask_text(text: str, hidden: Sequence[str]) -> str:
    return MASK if any(value in text for value in hidden) else text


def mask_json(value: Any, hidden: Sequence[str]) -> Any:
    """`value` (JSON) with every text that quotes a hidden value replaced by `MASK`."""
    if not hidden:
        return value
    if isinstance(value, str):
        return mask_text(value, hidden)
    if isinstance(value, list):
        return [mask_json(item, hidden) for item in value]
    if isinstance(value, dict):
        return {key: mask_json(item, hidden) for key, item in value.items()}
    return value


def contains_hidden(value: Any, hidden: Sequence[str]) -> bool:
    """Whether any text in `value` (JSON, keys included) quotes a hidden value."""
    if isinstance(value, str):
        return any(secret in value for secret in hidden)
    if isinstance(value, list):
        return any(contains_hidden(item, hidden) for item in value)
    if isinstance(value, dict):
        return any(
            contains_hidden(key, hidden) or contains_hidden(item, hidden)
            for key, item in value.items()
        )
    return False
