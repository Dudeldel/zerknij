"""Parsowanie MPRIS i odczyt odtwarzacza (M7, zadanie 2)."""

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from deskstation.integrations import mpris
from deskstation.integrations.dbus_util import DBusCallError
from deskstation.integrations.mpris import (
    ART_URL_MAX,
    MPRIS_PATH,
    PLAYER_IFACE,
    Track,
    is_player_change,
    parse_metadata,
    parse_status,
    properties_changed_rule,
    read_player,
)
from tests.helpers.fake_mpris import PLAYER_NAME, ExportPlayer, track_metadata

NONE_TRACK = Track(title=None, artist=None, album=None, art_url=None)


def test_constants() -> None:
    assert mpris.MPRIS_PREFIX == "org.mpris.MediaPlayer2."
    assert MPRIS_PATH == "/org/mpris/MediaPlayer2"
    assert PLAYER_IFACE == "org.mpris.MediaPlayer2.Player"
    assert ART_URL_MAX == 2048


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Playing", "playing"),
        ("Paused", "paused"),
        ("Stopped", "stopped"),
        ("Bogus", "stopped"),
        ("playing", "stopped"),
        (None, "stopped"),
        (5, "stopped"),
    ],
)
def test_parse_status(value: object, expected: str) -> None:
    assert parse_status(value) == expected


def test_parse_metadata_full_track_unpacks_variants() -> None:
    track = parse_metadata(track_metadata())
    assert track == Track(
        title="Tytuł", artist="A, B", album="Album", art_url="https://i.example.invalid/a.jpg"
    )


def test_parse_metadata_long_title_is_cut_to_140_chars() -> None:
    track = parse_metadata({"xesam:title": Variant("s", "x" * 200)})
    assert track.title is not None
    assert len(track.title) == 140
    assert track.title.endswith("…")


@pytest.mark.parametrize(
    ("artist", "expected"),
    [
        (Variant("s", "Solo"), "Solo"),
        (Variant("as", []), None),
        (Variant("as", ["", "B", ""]), "B"),
        (Variant("as", ["A", "B"]), "A, B"),
        (Variant("i", 5), None),
    ],
)
def test_parse_metadata_artist(artist: Variant, expected: str | None) -> None:
    assert parse_metadata({"xesam:artist": artist}).artist == expected


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://i.example.invalid/a.jpg", "https://i.example.invalid/a.jpg"),
        ("HTTP://i.example.invalid/a.jpg", "HTTP://i.example.invalid/a.jpg"),
        ("file:///tmp/a.png", None),
        ("https://", None),
        ("https:///a.jpg", None),
        ("https://i.example.invalid/" + "a" * 3000, None),
        ("https://i.example.invalid/" + "a" * (ART_URL_MAX - 26), "ok"),
        ("not a url", None),
    ],
)
def test_parse_metadata_art_url(url: str, expected: str | None) -> None:
    art = parse_metadata({"mpris:artUrl": Variant("s", url)}).art_url
    if expected == "ok":
        assert art == url
        assert len(url) == ART_URL_MAX
    else:
        assert art == expected


def test_parse_metadata_wrong_types_and_missing_keys_give_none() -> None:
    assert parse_metadata({"xesam:title": Variant("i", 5)}).title is None
    assert parse_metadata({"xesam:album": Variant("i", 5)}).album is None
    assert parse_metadata({"mpris:artUrl": Variant("i", 5)}).art_url is None
    assert parse_metadata({}) == NONE_TRACK


@pytest.mark.parametrize("value", [None, "tekst", 5, ["a"], [("a", 1)]])
def test_parse_metadata_non_mapping_gives_all_none(value: object) -> None:
    assert parse_metadata(value) == NONE_TRACK


def test_parse_metadata_blank_title_is_none() -> None:
    assert parse_metadata({"xesam:title": Variant("s", "  \n ")}).title is None


def test_properties_changed_rule() -> None:
    assert properties_changed_rule(PLAYER_NAME) == (
        f"type='signal',sender='{PLAYER_NAME}',path='/org/mpris/MediaPlayer2',"
        "interface='org.freedesktop.DBus.Properties',member='PropertiesChanged',"
        "arg0='org.mpris.MediaPlayer2.Player'"
    )


def changed(
    sender: str | None, *, interface: str = PLAYER_IFACE, path: str = MPRIS_PATH
) -> Message:
    return Message(
        message_type=MessageType.SIGNAL,
        sender=sender,
        path=path,
        interface="org.freedesktop.DBus.Properties",
        member="PropertiesChanged",
        signature="sa{sv}as",
        body=[interface, {"PlaybackStatus": Variant("s", "Playing")}, []],
        serial=1,
    )


def test_is_player_change_accepts_only_the_current_owner() -> None:
    assert is_player_change(changed(":1.7"), ":1.7")
    assert not is_player_change(changed(":1.8"), ":1.7")
    assert not is_player_change(changed(":1.7"), None)
    assert not is_player_change(changed(None), ":1.7")


def test_is_player_change_checks_path_interface_and_shape() -> None:
    assert not is_player_change(changed(":1.7", path="/inna"), ":1.7")
    assert not is_player_change(changed(":1.7", interface="org.mpris.MediaPlayer2"), ":1.7")
    other = Message.new_signal(MPRIS_PATH, "org.freedesktop.DBus.Properties", "Inny", "s", ["x"])
    other.sender = ":1.7"
    assert not is_player_change(other, ":1.7")


async def test_read_player_reads_status_and_track(private_bus: str, players: ExportPlayer) -> None:
    await players(status="Playing", metadata=track_metadata())
    bus = await MessageBus(bus_address=private_bus).connect()
    try:
        status, track = await read_player(bus, PLAYER_NAME)
    finally:
        bus.disconnect()
    assert status == "playing"
    assert track.title == "Tytuł"
    assert track.artist == "A, B"


async def test_read_player_without_owner_is_service_unknown(private_bus: str) -> None:
    bus = await MessageBus(bus_address=private_bus).connect()
    try:
        with pytest.raises(DBusCallError) as info:
            await read_player(bus, PLAYER_NAME)
    finally:
        bus.disconnect()
    assert info.value.name == "org.freedesktop.DBus.Error.ServiceUnknown"


class EmptyReplyBus:
    """Szyna, której `Properties.Get` odpowiada pustym ciałem (zepsuty odtwarzacz)."""

    connected = True

    async def call(self, msg: Message) -> Message:
        msg.serial = 1
        return Message.new_method_return(msg, "", [])


async def test_read_player_empty_reply_is_a_call_error() -> None:
    with pytest.raises(DBusCallError) as info:
        await read_player(EmptyReplyBus(), PLAYER_NAME)  # type: ignore[arg-type]
    assert info.value.name == "InvalidReply"
