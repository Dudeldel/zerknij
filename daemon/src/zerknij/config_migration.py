"""Migration of the raw (plain dict) config and secrets from layout v1 to v2."""

import copy
from collections.abc import Mapping
from typing import Any

from zerknij.config import ConfigError

CONFIG_VERSION = 2

# v1 top-level key -> (v2 section, key inside it); v1 `google` is merged into `google` as is.
_MOVES: dict[str, tuple[str, str]] = {
    "jira": ("atlassian", "jira"),
    "bitbucket": ("atlassian", "bitbucket"),
    "dev_repo": ("atlassian", "dev_repo"),
    "branch": ("atlassian", "branch"),
    "calendar": ("google", "calendar"),
    "chat": ("google", "chat"),
    "tasks": ("google", "tasks"),
    "macros": ("macros", "items"),
    "macro_board": ("macros", "board"),
    "standup": ("macros", "standup"),
}
_CORE_KEYS = ("api", "privacy", "logging", "ui", "display_usb")


def config_version(raw: Mapping[str, Any]) -> int:
    """Layout version of a raw config or secrets mapping (1 when `version` is missing)."""
    if "version" not in raw:
        return 1
    version = raw["version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ConfigError(f"version musi być liczbą całkowitą, jest {version!r}")
    return version


def migrate_config_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Move v1 keys to their v2 sections; unknown keys stay for validation to report."""
    raw = copy.deepcopy(dict(raw))  # the result never shares nested values with the input
    result: dict[str, Any] = {"version": 2}
    for key in _CORE_KEYS:
        if key in raw:
            result[key] = raw[key]
    for key, value in raw.items():
        if key == "version" or key in _CORE_KEYS:
            continue
        if value is None and (key == "google" or key in _MOVES):
            continue  # a null v1 section (e.g. its lines commented out) is an absent one
        if key == "google":
            # v1 `google` holds `accounts`; a non-mapping is left for validation to report.
            content = dict(value) if isinstance(value, Mapping) else {"accounts": value}
            result.setdefault("google", {}).update(content)
        elif key in _MOVES:
            section, name = _MOVES[key]
            result.setdefault(section, {})[name] = value
        elif isinstance(result.get(key), dict) and isinstance(value, Mapping):
            # An unknown key colliding with a v2 section: merge, so nothing is lost silently.
            result[key] = {**value, **result[key]}
        else:
            result[key] = value
    return result


def migrate_secrets_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Move v1 secrets (`jira`, `bitbucket`) under `atlassian`."""
    raw = copy.deepcopy(dict(raw))
    result: dict[str, Any] = {"version": 2}
    atlassian: dict[str, Any] = {}
    for key, value in raw.items():
        if key == "version":
            continue
        if key in ("jira", "bitbucket"):
            if value is not None:  # a null v1 entry is an absent one
                atlassian[key] = value
        else:
            result[key] = value
    if atlassian:
        existing = result.get("atlassian")
        if isinstance(existing, Mapping):
            # An `atlassian` key next to v1 keys: merge, so no credential is lost silently.
            result["atlassian"] = {**existing, **atlassian}
        elif existing is None:
            result["atlassian"] = atlassian
        # Otherwise the existing non-mapping stays for validation to report.
    return result
