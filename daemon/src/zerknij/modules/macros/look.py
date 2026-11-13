"""Macro look: icons, colors and favorites (contract with the display, macro board spec).

The lists are a closed vocabulary. The display knows the same names from
`protocol/macro_icons.json`, and treats a name outside the list as absent (`null`).
"""

from dataclasses import dataclass

from zerknij.contracts.browser import TAB_GROUP_COLORS

# The order matters only for `protocol/macro_icons.json` and the list in the documentation (the
# display maps by name).
MACRO_ICONS: tuple[str, ...] = (
    "mail",
    "chat",
    "forum",
    "sms",
    "event",
    "schedule",
    "videocam",
    "music_note",
    "mic",
    "lock",
    "task_alt",
    "refresh",
    "open_in_new",
    "bolt",
    "rocket_launch",
    "record_voice_over",
    "confirmation_number",
    "merge",
    "smart_toy",
    "sync",
    "history",
    "apps",
    "language",
    "link",
    "home",
    "work",
    "code",
    "terminal",
    "folder",
    "description",
    "bug_report",
    "build",
    "settings",
    "search",
    "cloud",
    "database",
    "dns",
    "shopping_cart",
    "payments",
    "receipt_long",
    "account_balance",
    "school",
    "star",
    "favorite",
    "bookmark",
    "calendar_month",
    "call",
    "groups",
    "person",
    "photo_camera",
    "monitoring",
    "dashboard",
    "map",
    "memory",
)

MACRO_COLORS: tuple[str, ...] = TAB_GROUP_COLORS

# How many macros the display shows as favorites (state rows on the Macros screen).
FAVORITES_MAX = 3

# Look of the built-in macros: id -> (icon, color).
BUILTIN_LOOKS: dict[str, tuple[str, str]] = {
    "standup": ("record_voice_over", "purple"),
    "branch.open_ticket": ("confirmation_number", "blue"),
    "settings.open": ("settings", "grey"),
}


@dataclass(frozen=True)
class MacroLook:
    """What the panel's macro editor needs to offer and check (`MACRO_LOOK` in the package)."""

    icons: tuple[str, ...]
    colors: tuple[str, ...]
    favorites_max: int
    id_pattern: str  # a JS-compatible regular expression
    builtin_ids: tuple[str, ...]
    step_kinds: tuple[str, ...]
