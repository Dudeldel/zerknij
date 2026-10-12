"""MPRIS (spec §7.13): reading the player state and its commands through DBus.

Track titles, artists and albums are content (§6): the module does not log them and does not
build error messages from them.
"""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from zerknij.integrations.dbus_util import (
    CALL_TIMEOUT_S,
    PROPERTIES_IFACE,
    call,
    get_property,
)
from zerknij.sources.preview import preview

MPRIS_PREFIX = "org.mpris.MediaPlayer2."
MPRIS_PATH = "/org/mpris/MediaPlayer2"
PLAYER_IFACE = "org.mpris.MediaPlayer2.Player"
ART_URL_MAX = 2048

MediaStatus = Literal["playing", "paused", "stopped"]

_STATUSES: dict[str, MediaStatus] = {"Playing": "playing", "Paused": "paused"}


@dataclass(frozen=True)
class Track:
    title: str | None
    artist: str | None
    album: str | None
    art_url: str | None


def parse_status(value: object) -> MediaStatus:
    """`Playing` and `Paused`; anything else (also a non-string) is `stopped`."""
    if isinstance(value, str):
        return _STATUSES.get(value, "stopped")
    return "stopped"


def _unpack(value: object) -> object:
    return value.value if isinstance(value, Variant) else value


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return preview(value) or None


def _artist(value: object) -> str | None:
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list | tuple):
        names = [item for item in value if isinstance(item, str) and item.strip()]
        return _text(", ".join(names)) if names else None
    return None


def _art_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > ART_URL_MAX:
        return None
    try:
        parts = urlsplit(value)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not host:
        return None
    return value


def parse_metadata(value: object) -> Track:
    """`Metadata` from MPRIS (`a{sv}`); `Variant` values are unpacked."""
    if not isinstance(value, dict):
        return Track(title=None, artist=None, album=None, art_url=None)
    fields = {key: _unpack(item) for key, item in value.items()}
    return Track(
        title=_text(fields.get("xesam:title")),
        artist=_artist(fields.get("xesam:artist")),
        album=_text(fields.get("xesam:album")),
        art_url=_art_url(fields.get("mpris:artUrl")),
    )


def properties_changed_rule(bus_name: str) -> str:
    """Rule for `PropertiesChanged` of one name's player interface."""
    return (
        f"type='signal',sender='{bus_name}',path='{MPRIS_PATH}',interface='{PROPERTIES_IFACE}',"
        f"member='PropertiesChanged',arg0='{PLAYER_IFACE}'"
    )


def is_player_change(msg: Message, owner: str | None) -> bool:
    """Whether this is a player `PropertiesChanged` from the current owner of the name.

    Match rules do not filter signals sent directly to us, so we check the sender ourselves.
    """
    return (
        owner is not None
        and msg.message_type == MessageType.SIGNAL
        and msg.sender == owner
        and msg.path == MPRIS_PATH
        and msg.interface == PROPERTIES_IFACE
        and msg.member == "PropertiesChanged"
        and msg.signature == "sa{sv}as"
        and msg.body[0] == PLAYER_IFACE
    )


async def read_player(
    bus: MessageBus, destination: str, *, timeout_s: float = CALL_TIMEOUT_S
) -> tuple[MediaStatus, Track]:
    """Player state and track; a DBus error is `DBusCallError`."""
    status = await get_property(
        bus, destination, MPRIS_PATH, PLAYER_IFACE, "PlaybackStatus", timeout_s=timeout_s
    )
    metadata = await get_property(
        bus, destination, MPRIS_PATH, PLAYER_IFACE, "Metadata", timeout_s=timeout_s
    )
    return parse_status(status), parse_metadata(metadata)


async def call_player(
    bus: MessageBus, destination: str, member: str, *, timeout_s: float = CALL_TIMEOUT_S
) -> None:
    """Calls a player interface method (`PlayPause`, `Next`, `Previous`)."""
    await call(
        bus,
        destination=destination,
        path=MPRIS_PATH,
        interface=PLAYER_IFACE,
        member=member,
        timeout_s=timeout_s,
    )
