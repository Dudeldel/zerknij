"""`LinuxMediaControl`: MPRIS parsing, player reading and the capability calls (M7, task 2).

Watching on the private bus is covered through `MediaSource` in `tests/sources/test_media.py`.
"""

import pytest
from dbus_fast import Message, MessageType, Variant
from dbus_fast.aio import MessageBus

from tests.helpers.fake_mpris import PLAYER_NAME, ExportPlayer, track_metadata
from zerknij.platform.linux import linux_platform
from zerknij.platform.linux import media as linux_media
from zerknij.platform.linux.dbus import DBusCallError
from zerknij.platform.linux.media import (
    ART_URL_MAX,
    MPRIS_PATH,
    PLAYER_IFACE,
    LinuxMediaControl,
    is_player_change,
    parse_metadata,
    parse_status,
    properties_changed_rule,
    read_player,
)
from zerknij.platform.media import MediaControl, MediaError, Track

pytestmark = pytest.mark.linux_only

NONE_TRACK = Track(title=None, artist=None, album=None, art_url=None)


def test_constants() -> None:
    assert linux_media.MPRIS_PREFIX == "org.mpris.MediaPlayer2."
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
    """A bus whose `Properties.Get` replies with an empty body (a broken player)."""

    connected = True

    async def call(self, msg: Message) -> Message:
        msg.serial = 1
        return Message.new_method_return(msg, "", [])


async def test_read_player_empty_reply_is_a_call_error() -> None:
    with pytest.raises(DBusCallError) as info:
        await read_player(EmptyReplyBus(), PLAYER_NAME)  # type: ignore[arg-type]
    assert info.value.name == "InvalidReply"


NO_BUS = "unix:path=/nonexistent/zerknij-media-bus"


def test_linux_platform_has_media_control() -> None:
    media: MediaControl | None = linux_platform().media
    assert isinstance(media, LinuxMediaControl)


async def test_linux_platform_passes_the_session_bus_to_media(
    private_bus: str, players: ExportPlayer
) -> None:
    await players()
    media = linux_platform(session_bus_address=private_bus).media
    assert media is not None
    assert await media.player_running("testplayer")


async def test_player_running(private_bus: str, players: ExportPlayer) -> None:
    media = LinuxMediaControl(bus_address=private_bus)
    assert not await media.player_running("testplayer")
    await players()
    assert await media.player_running("testplayer")
    assert not await media.player_running("innyplayer")


async def test_player_running_without_bus_is_media_error() -> None:
    with pytest.raises(MediaError) as info:
        await LinuxMediaControl(bus_address=NO_BUS).player_running("testplayer")
    assert info.value.message == "DBus: brak szyny sesji"


async def test_art_is_not_held_by_the_platform() -> None:
    with pytest.raises(MediaError) as info:
        await LinuxMediaControl().art("zerknij-art:0123456789abcdef")
    assert info.value.message == "Okładka: brak"


async def test_command_without_watch_uses_its_own_connection(
    private_bus: str, players: ExportPlayer
) -> None:
    handle = await players(status="Playing")
    await LinuxMediaControl(bus_address=private_bus).command("testplayer", "Next")
    assert handle.player.calls == ["Next"]


async def test_command_error_is_media_error_with_the_dbus_name(
    private_bus: str, players: ExportPlayer
) -> None:
    handle = await players(status="Playing")
    handle.player.fail_with = "org.example.Error.Broken"
    with pytest.raises(MediaError) as info:
        await LinuxMediaControl(bus_address=private_bus).command("testplayer", "PlayPause")
    assert info.value.message == "org.example.Error.Broken"


async def test_command_without_player_is_media_error(private_bus: str) -> None:
    with pytest.raises(MediaError) as info:
        await LinuxMediaControl(bus_address=private_bus).command("testplayer", "PlayPause")
    assert info.value.message == "org.freedesktop.DBus.Error.ServiceUnknown"


async def test_watch_without_bus_is_media_error() -> None:
    with pytest.raises(MediaError) as info:
        await LinuxMediaControl(bus_address=NO_BUS).watch("testplayer", lambda reading: None)
    assert info.value.message == "DBus: brak szyny sesji"
