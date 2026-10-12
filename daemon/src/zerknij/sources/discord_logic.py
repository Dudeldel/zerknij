"""Pure Discord logic (no bus): notification parsing, decoding and the topic state machine.

The source (`DiscordSource`) listens on the session bus and passes messages here; the module
logs nothing, because conversation names, senders and texts are private (Discord spec, privacy).
"""

import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from dbus_fast import Message, MessageType, Variant
from pydantic import BaseModel

from zerknij.sources.preview import preview

TOPIC = "discord"
DISCORD_COMM = "Discord"
APP_URI = "application://discord_discord"
NOTIFICATIONS = "org.freedesktop.Notifications"
LAUNCHER_ENTRY = "com.canonical.Unity.LauncherEntry"

ID_CHARS = 16
MAX_PENDING = 64
MAX_TRACKED_IDS = 256

MONITOR_RULES: tuple[str, ...] = (
    "type='method_call',interface='org.freedesktop.Notifications',member='Notify'",
    "type='method_call',interface='org.freedesktop.Notifications',member='CloseNotification'",
    "type='method_return',sender='org.freedesktop.Notifications'",
    "type='signal',interface='com.canonical.Unity.LauncherEntry',member='Update'",
    "type='signal',sender='org.freedesktop.DBus',interface='org.freedesktop.DBus',"
    "member='NameOwnerChanged'",
)

_BUS_NAME = "org.freedesktop.DBus"
_BUS_PATH = "/org/freedesktop/DBus"
_NOTIFY_SIGNATURE = "susssasa{sv}i"
_INTEGER_SIGNATURES = frozenset("ynqiuxt")

Kind = Literal["dm", "group", "channel"]

# Discord wraps names in direction isolates (FSI U+2068 ... PDI U+2069).
_ISOLATED = re.compile("^\u2068(.*?)\u2069 \\(\u2068(.*)\u2069\\)$", re.DOTALL)
_SINGLE_ISOLATE = re.compile("^\u2068([^\u2068\u2069]*)\u2069$")
_ISOLATORS = str.maketrans("", "", "\u2066\u2067\u2068\u2069")
_FALLBACK_NAME = "Discord"


@dataclass(frozen=True)
class Summary:
    sender: str
    conversation: str  # full name after cleaning, untruncated
    kind: Kind


def _flat(text: str) -> str:
    return " ".join(text.translate(_ISOLATORS).split())


def _group_kind(conversation: str) -> Kind:
    return "channel" if conversation.startswith("#") else "group"


def _opening_paren(text: str) -> int | None:
    """Index of the `(` paired with the last `)` of the text, `None` without a pair."""
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        if text[index] == ")":
            depth += 1
        elif text[index] == "(":
            depth -= 1
            if depth == 0:
                return index
    return None


def _build(sender: str, conversation: str) -> Summary:
    if not sender:
        return Summary(_FALLBACK_NAME, _FALLBACK_NAME, "dm")
    if not conversation:
        return Summary(sender, sender, "dm")
    return Summary(sender, conversation, _group_kind(conversation))


def parse_summary(summary: str) -> Summary:
    """Sender, conversation and kind from a notification `summary` (formats from the "Ustaleń z
    sondy" section).
    """
    isolated = _ISOLATED.match(summary)
    if isolated is not None:
        return _build(_flat(isolated.group(1)), _flat(isolated.group(2)))
    single = _SINGLE_ISOLATE.match(summary)
    if single is not None:
        # DM: one isolate, a parenthesis at the end of the sender name is not a conversation name.
        return _build(_flat(single.group(1)), "")
    text = _flat(summary)
    if not text:
        return Summary(_FALLBACK_NAME, _FALLBACK_NAME, "dm")
    if text.endswith(")"):
        start = _opening_paren(text)
        if start is not None and start > 0 and text[start - 1] == " ":
            return _build(text[: start - 1].strip(), text[start + 1 : -1].strip())
    return Summary(text, text, "dm")


def conversation_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:ID_CHARS]


class DiscordLast(BaseModel):
    sender: str
    text: str
    at: datetime


class DiscordConversation(BaseModel):
    id: str
    name: str
    kind: Kind
    unread: int
    last: DiscordLast


class DiscordData(BaseModel):
    running: bool
    unread: int
    conversations: list[DiscordConversation]


# --- automaton inputs and decoding of bus messages ---


@dataclass(frozen=True)
class NotifyCall:
    sender: str
    serial: int
    replaces_id: int
    summary: str
    body: str


@dataclass(frozen=True)
class NotifyReply:
    destination: str
    reply_serial: int
    notification_id: int


@dataclass(frozen=True)
class CloseCall:
    sender: str
    notification_id: int


@dataclass(frozen=True)
class LauncherUpdate:
    sender: str
    app_uri: str
    count: int


@dataclass(frozen=True)
class NameAppeared:
    name: str


@dataclass(frozen=True)
class NameVanished:
    name: str


BusInput = NotifyCall | NotifyReply | CloseCall | LauncherUpdate | NameAppeared | NameVanished


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _launcher_count(properties: dict[object, object]) -> int | None:
    count = properties.get("count")
    if not isinstance(count, Variant) or count.signature not in _INTEGER_SIGNATURES:
        return None
    value: object = count.value
    if not isinstance(value, int) or isinstance(value, bool):
        return None
    visible = properties.get("count-visible")
    if isinstance(visible, Variant) and visible.signature == "b" and visible.value is False:
        return 0
    return max(0, value)


def _decode_call(msg: Message, sender: str) -> BusInput | None:
    body = msg.body
    if msg.interface != NOTIFICATIONS:
        return None
    if msg.member == "Notify" and msg.signature == _NOTIFY_SIGNATURE and len(body) == 8:
        replaces_id, summary, text = body[1], body[3], body[4]
        if _is_int(replaces_id) and isinstance(summary, str) and isinstance(text, str):
            return NotifyCall(sender, msg.serial, replaces_id, summary, text)
    elif msg.member == "CloseNotification" and msg.signature == "u" and len(body) == 1:
        if _is_int(body[0]):
            return CloseCall(sender, body[0])
    return None


def _decode_signal(msg: Message, sender: str) -> BusInput | None:
    body = msg.body
    if msg.interface == LAUNCHER_ENTRY and msg.member == "Update":
        if msg.signature != "sa{sv}" or len(body) != 2:
            return None
        uri, properties = body
        if not isinstance(uri, str) or not isinstance(properties, dict):
            return None
        count = _launcher_count(properties)
        return None if count is None else LauncherUpdate(sender, uri, count)
    if (
        msg.interface == _BUS_NAME
        and msg.member == "NameOwnerChanged"
        and sender == _BUS_NAME
        and msg.path == _BUS_PATH
        and msg.signature == "sss"
        and len(body) == 3
    ):
        name, old, new = body
        if not (isinstance(name, str) and isinstance(old, str) and isinstance(new, str)):
            return None
        if not name.startswith(":"):
            return None
        if not old and new == name:
            return NameAppeared(name)
        if old == name and not new:
            return NameVanished(name)
    return None


def decode(msg: Message) -> BusInput | None:
    """A monitor message as automaton input; everything else (also bad types) is `None`."""
    if msg.message_type is MessageType.METHOD_RETURN:
        if msg.signature == "u" and msg.destination and len(msg.body) == 1 and _is_int(msg.body[0]):
            return NotifyReply(msg.destination, msg.reply_serial, msg.body[0])
        return None
    if not msg.sender:
        return None
    if msg.message_type is MessageType.METHOD_CALL:
        return _decode_call(msg, msg.sender)
    if msg.message_type is MessageType.SIGNAL:
        return _decode_signal(msg, msg.sender)
    return None


# --- automaton ---


@dataclass(frozen=True)
class NewItem:
    id: str
    title: str


class DiscordState:
    """Discord conversations from bus notifications; no I/O, time is supplied by the caller."""

    def __init__(self, *, max_items: int) -> None:
        self._max_items = max_items
        self._connections: set[str] = set()
        # Least recently updated conversation first, most recent last.
        self._rows: OrderedDict[str, DiscordConversation] = OrderedDict()
        self._pending: OrderedDict[tuple[str, int], str] = OrderedDict()
        self._ids: OrderedDict[int, str] = OrderedDict()
        self._count: int | None = None

    @property
    def running(self) -> bool:
        return bool(self._connections)

    @property
    def connections(self) -> frozenset[str]:
        return frozenset(self._connections)

    def add_connection(self, name: str) -> None:
        self._connections.add(name)

    def data(self) -> DiscordData:
        rows = list(reversed(self._rows.values()))
        unread = self._count if self._count is not None else sum(row.unread for row in rows)
        return DiscordData(
            running=self.running,
            unread=unread,
            conversations=[row.model_copy(deep=True) for row in rows],
        )

    def apply(self, item: BusInput, at: datetime) -> NewItem | None:
        if isinstance(item, NotifyCall):
            return self._notify(item, at)
        if isinstance(item, NotifyReply):
            conversation = self._pending.pop((item.destination, item.reply_serial), None)
            if conversation is not None:
                self._track(item.notification_id, conversation)
        elif isinstance(item, CloseCall):
            self._close(item)
        elif isinstance(item, LauncherUpdate):
            if item.sender in self._connections and item.app_uri == APP_URI:
                self._count = item.count
                if item.count == 0:
                    self._rows.clear()
                    self._ids.clear()
        elif isinstance(item, NameVanished):
            self._vanished(item.name)
        return None

    def _notify(self, call: NotifyCall, at: datetime) -> NewItem | None:
        if call.sender not in self._connections:
            return None
        parsed = parse_summary(call.summary)
        conversation = conversation_id(parsed.conversation)
        name = preview(parsed.conversation)
        last = DiscordLast(sender=preview(parsed.sender), text=preview(call.body), at=at)
        row = self._rows.get(conversation)
        unread = 1 if row is None else row.unread + 1
        self._rows[conversation] = DiscordConversation(
            id=conversation, name=name, kind=parsed.kind, unread=unread, last=last
        )
        self._rows.move_to_end(conversation)
        while len(self._rows) > self._max_items:
            self._rows.popitem(last=False)
        self._pending[(call.sender, call.serial)] = conversation
        self._pending.move_to_end((call.sender, call.serial))
        while len(self._pending) > MAX_PENDING:
            self._pending.popitem(last=False)
        if call.replaces_id > 0:
            self._track(call.replaces_id, conversation)
        return NewItem(conversation, name)

    def _track(self, notification_id: int, conversation: str) -> None:
        self._ids[notification_id] = conversation
        self._ids.move_to_end(notification_id)
        while len(self._ids) > MAX_TRACKED_IDS:
            self._ids.popitem(last=False)

    def _close(self, call: CloseCall) -> None:
        if call.sender not in self._connections:
            return
        conversation = self._ids.get(call.notification_id)
        if conversation is None or conversation not in self._rows:
            return
        del self._rows[conversation]
        del self._ids[call.notification_id]

    def _vanished(self, name: str) -> None:
        if name not in self._connections:
            return
        self._connections.discard(name)
        if self._connections:
            for key in [key for key in self._pending if key[0] == name]:
                del self._pending[key]
            return
        self._rows.clear()
        self._ids.clear()
        self._pending.clear()
        self._count = None
