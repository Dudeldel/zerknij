"""Wygląd makr: ikony, kolory i ulubione (kontrakt z ekranem, spec macro boardu).

Listy są zamkniętym słownikiem. Ekran zna te same nazwy z `protocol/macro_icons.json`, a nazwę
spoza listy traktuje jak brak (`null`).
"""

from deskstation.hubs.watch import TAB_GROUP_COLORS

# Kolejność ma znaczenie tylko dla `protocol/macro_icons.json` i listy w dokumentacji
# (ekran mapuje po nazwie).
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
)

MACRO_COLORS: tuple[str, ...] = TAB_GROUP_COLORS

# Ile makr ekran pokazuje jako ulubione (wiersze stanu na ekranie Makra).
FAVORITES_MAX = 3

# Wygląd makr wbudowanych: id -> (ikona, kolor).
BUILTIN_LOOKS: dict[str, tuple[str, str]] = {
    "standup": ("record_voice_over", "purple"),
    "branch.open_ticket": ("confirmation_number", "blue"),
}
