"""Pure Discord logic: `summary` parsing and the state machine (fictitious data)."""

from datetime import UTC, datetime, timedelta

import pytest
import structlog

from zerknij.modules.discord import logic as dl
from zerknij.modules.discord.logic import (
    APP_URI,
    DiscordState,
    NewItem,
    Summary,
    conversation_id,
    parse_summary,
)
from zerknij.platform.notifications import (
    CloseCall,
    LauncherUpdate,
    NameAppeared,
    NameVanished,
    NotifyCall,
    NotifyReply,
)

FSI = "⁨"
PDI = "⁩"
T0 = datetime(2026, 10, 6, 9, 0, tzinfo=UTC)
MARTA = "Marta Wiśniewska"
MARTA_ID = "efef2f90929703ff"
GROUP = "Paweł, Ola, Kuba"
GROUP_ID = "cd1513823a140f81"


def iso(text: str) -> str:
    return f"{FSI}{text}{PDI}"


# --- constants ---


def test_constants() -> None:
    assert dl.TOPIC == "discord"
    assert dl.DISCORD_COMM == "Discord"
    assert dl.APP_URI == "application://discord_discord"
    assert (dl.ID_CHARS, dl.MAX_PENDING, dl.MAX_TRACKED_IDS) == (16, 64, 256)


# --- parse_summary ---


@pytest.mark.parametrize(
    ("text", "sender", "conversation", "kind"),
    [
        (iso(MARTA), MARTA, MARTA, "dm"),
        (f"{iso('Ola')} ({iso(GROUP)})", "Ola", GROUP, "group"),
        (
            f"{iso('Kuba')} ({iso('#ogólny, Ekipa z serwera')})",
            "Kuba",
            "#ogólny, Ekipa z serwera",
            "channel",
        ),
        (f"{iso('Jan (praca)')} ({iso('Ekipa (stara)')})", "Jan (praca)", "Ekipa (stara)", "group"),
        ("Jan (praca) (A, B)", "Jan (praca)", "A, B", "group"),
        ("Jan (Ekipa (stara))", "Jan", "Ekipa (stara)", "group"),
        ("Jan (", "Jan (", "Jan (", "dm"),
        ("Jan)", "Jan)", "Jan)", "dm"),
        ("Jan ()", "Jan", "Jan", "dm"),
        ("", "Discord", "Discord", "dm"),
        (f"{FSI}{PDI}", "Discord", "Discord", "dm"),
        (iso("Ola\n  Nowak"), "Ola Nowak", "Ola Nowak", "dm"),
    ],
)
def test_parse_summary(text: str, sender: str, conversation: str, kind: str) -> None:
    assert parse_summary(text) == Summary(sender, conversation, kind)  # type: ignore[arg-type]


def test_parse_summary_extra_cases() -> None:
    # Leading isolates without a second part and isolates in the middle without a pair.
    assert parse_summary(f"{FSI}Ola{PDI} ()") == Summary("Ola", "Ola", "dm")
    assert parse_summary("(A)") == Summary("(A)", "(A)", "dm")
    assert parse_summary("⁦Jan⁧ (⁨#x⁩)") == Summary("Jan", "#x", "channel")
    assert parse_summary(f"{FSI}{PDI} ({iso('X')})") == Summary("Discord", "Discord", "dm")


def test_parse_summary_dm_with_trailing_parenthesis_in_name() -> None:
    # Probe: a DM is a single isolate; a parenthesis in the sender name is not a conversation name.
    assert parse_summary(iso("Kuba (he/him)")) == Summary("Kuba (he/him)", "Kuba (he/him)", "dm")
    assert parse_summary(iso("Ola (he/him)")) == Summary("Ola (he/him)", "Ola (he/him)", "dm")
    assert parse_summary(iso("Ola (a)\n (b)")) == Summary("Ola (a) (b)", "Ola (a) (b)", "dm")


def test_two_dms_with_the_same_suffix_are_different_conversations() -> None:
    state, clock = make_state(10)
    say(state, clock, "Kuba", iso("Kuba (he/him)"))
    say(state, clock, "Ola", iso("Ola (he/him)"))
    ids = {row.id for row in state.data().conversations}
    assert len(ids) == 2


# --- conversation_id ---


@pytest.mark.parametrize(
    ("name", "expected"),
    [(MARTA, MARTA_ID), (GROUP, GROUP_ID), ("Ekipa z serwera", "cc21e1297ea6feb8")],
)
def test_conversation_id(name: str, expected: str) -> None:
    assert conversation_id(name) == expected


def test_long_names_differing_after_preview_get_different_ids() -> None:
    first, second = "a" * 299 + "x", "a" * 299 + "y"
    assert conversation_id(first) != conversation_id(second)
    state = DiscordState(max_items=10)
    state.add_connection(":1.50")
    for index, name in enumerate((first, second)):
        state.apply(NotifyCall(":1.50", index + 1, 0, f"{iso('Ola')} ({iso(name)})", "t"), T0)
    rows = state.data().conversations
    assert len(rows) == 2
    assert rows[0].id != rows[1].id
    assert {row.name for row in rows} == {"a" * 139 + "…"}
    assert all(len(row.name) == 140 for row in rows)


# --- state machine ---


class Clock:
    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=1)
        return self.now


def make_state(max_items: int = 10, *names: str) -> tuple[DiscordState, Clock]:
    state = DiscordState(max_items=max_items)
    for name in names or (":1.50",):
        state.add_connection(name)
    return state, Clock()


def say(
    state: DiscordState,
    clock: Clock,
    who: str,
    summary: str,
    text: str = "t",
    *,
    sender: str = ":1.50",
    serial: int = 1,
    replaces: int = 0,
) -> NewItem | None:
    return state.apply(NotifyCall(sender, serial, replaces, summary, text), clock())


def dm(name: str) -> str:
    return iso(name)


def test_sequence_from_probe() -> None:
    state, clock = make_state(10)
    state.add_connection(":1.50")
    assert state.data() == dl.DiscordData(running=True, unread=0, conversations=[])
    assert state.running is True
    assert state.connections == frozenset({":1.50"})

    text = "Wrzucisz zrzut ekranu z błędem?"
    item = state.apply(NotifyCall(":1.50", 10, 0, dm(MARTA), text), T0)
    assert item == NewItem(MARTA_ID, MARTA)
    (row,) = state.data().conversations
    assert (row.id, row.name, row.kind, row.unread) == (MARTA_ID, MARTA, "dm", 1)
    assert (row.last.sender, row.last.text, row.last.at) == (MARTA, text, T0)

    before = state.data()
    assert state.apply(NotifyCall(":1.42", 10, 0, dm(MARTA), text), clock()) is None
    assert state.data() == before

    assert state.apply(NotifyReply(":1.50", 10, 1454), clock()) is None
    assert state.apply(NotifyReply(":1.42", 99, 1460), clock()) is None
    assert state.data() == before

    state.apply(NotifyCall(":1.50", 11, 1454, dm(MARTA), "Halo?"), clock())
    assert state.data().conversations[0].unread == 2
    assert state.data().conversations[0].last.text == "Halo?"

    group_summary = f"{iso('Ola')} ({iso(GROUP)})"
    state.apply(NotifyCall(":1.50", 12, 0, group_summary, "Gramy dziś o 20?"), clock())
    state.apply(NotifyReply(":1.50", 12, 1460), clock())
    data = state.data()
    assert [row.id for row in data.conversations] == [GROUP_ID, MARTA_ID]
    assert data.conversations[0].kind == "group"
    assert data.conversations[0].last.sender == "Ola"
    assert data.unread == 3

    state.apply(LauncherUpdate(":1.50", APP_URI, 5), clock())
    assert state.data().unread == 5

    state.apply(CloseCall(":1.50", 1454), clock())
    assert [row.id for row in state.data().conversations] == [GROUP_ID]
    snapshot = state.data()
    state.apply(CloseCall(":1.50", 9999), clock())
    state.apply(CloseCall(":1.42", 1460), clock())
    assert state.data() == snapshot

    state.apply(LauncherUpdate(":1.42", APP_URI, 0), clock())
    state.apply(LauncherUpdate(":1.50", "application://other", 0), clock())
    assert state.data() == snapshot
    state.apply(LauncherUpdate(":1.50", APP_URI, 0), clock())
    assert state.data() == dl.DiscordData(running=True, unread=0, conversations=[])

    state.apply(NameVanished(":1.50"), clock())
    assert state.data() == dl.DiscordData(running=False, unread=0, conversations=[])
    assert state.running is False


def test_name_appeared_changes_nothing() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"))
    before = state.data()
    assert state.apply(NameAppeared(":1.77"), clock()) is None
    assert state.data() == before
    assert state.connections == frozenset({":1.50"})


def test_replacement_between_conversations() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"), serial=1)
    state.apply(NotifyReply(":1.50", 1, 7), clock())
    say(state, clock, "", dm("Y"), serial=2, replaces=7)
    state.apply(CloseCall(":1.50", 7), clock())
    assert [row.name for row in state.data().conversations] == ["X"]


def test_close_before_new_message_in_same_conversation() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"), serial=1)
    state.apply(NotifyReply(":1.50", 1, 7), clock())
    state.apply(CloseCall(":1.50", 7), clock())
    assert state.data().conversations == []
    say(state, clock, "", dm("X"), serial=2)
    (row,) = state.data().conversations
    assert (row.name, row.unread) == ("X", 1)
    # A used identifier no longer removes anything.
    state.apply(CloseCall(":1.50", 7), clock())
    assert len(state.data().conversations) == 1


def test_max_items_keeps_newest() -> None:
    state, clock = make_state(3)
    for index, name in enumerate("ABCD"):
        say(state, clock, "", dm(name), serial=index + 1)
    assert [row.name for row in state.data().conversations] == ["D", "C", "B"]
    say(state, clock, "", dm("B"), serial=9)
    assert [row.name for row in state.data().conversations] == ["B", "D", "C"]


def test_pending_replies_are_capped() -> None:
    state, clock = make_state(100)
    for serial in range(1, dl.MAX_PENDING + 2):
        say(state, clock, "", dm(f"R{serial}"), serial=serial)
    state.apply(NotifyReply(":1.50", 1, 501), clock())  # the oldest pending entry dropped out
    state.apply(CloseCall(":1.50", 501), clock())
    assert "R1" in [row.name for row in state.data().conversations]
    state.apply(NotifyReply(":1.50", dl.MAX_PENDING + 1, 502), clock())
    state.apply(CloseCall(":1.50", 502), clock())
    assert f"R{dl.MAX_PENDING + 1}" not in [row.name for row in state.data().conversations]


def test_tracked_ids_are_capped() -> None:
    state, clock = make_state(500)
    total = dl.MAX_TRACKED_IDS + 1
    for index in range(total):
        say(state, clock, "", dm(f"C{index}"), serial=index + 1, replaces=1000 + index)
    state.apply(CloseCall(":1.50", 1000), clock())  # the oldest identifier dropped out
    assert "C0" in [row.name for row in state.data().conversations]
    state.apply(CloseCall(":1.50", 1000 + total - 1), clock())
    assert f"C{total - 1}" not in [row.name for row in state.data().conversations]


def test_refreshing_an_id_protects_it_from_eviction() -> None:
    state, clock = make_state(500)
    say(state, clock, "", dm("Old"), serial=1, replaces=1000)
    for index in range(dl.MAX_TRACKED_IDS - 1):
        say(state, clock, "", dm(f"C{index}"), serial=index + 2, replaces=2000 + index)
    say(state, clock, "", dm("Old"), serial=900, replaces=1000)  # entry refresh
    say(state, clock, "", dm("Last"), serial=901, replaces=3000)
    state.apply(CloseCall(":1.50", 1000), clock())
    assert "Old" not in [row.name for row in state.data().conversations]


def test_two_connections() -> None:
    state, clock = make_state(10, ":1.50", ":1.51")
    say(state, clock, "", dm("X"), sender=":1.51", serial=5)
    say(state, clock, "", dm("Y"), sender=":1.50", serial=6)
    assert len(state.data().conversations) == 2
    state.apply(NameVanished(":1.50"), clock())
    data = state.data()
    assert data.running is True
    assert len(data.conversations) == 2
    state.apply(NotifyReply(":1.50", 6, 11), clock())
    state.apply(CloseCall(":1.51", 11), clock())
    assert len(state.data().conversations) == 2  # the :1.50 pending entry disappeared
    state.apply(NotifyReply(":1.51", 5, 12), clock())
    state.apply(NameVanished(":1.51"), clock())
    assert state.data() == dl.DiscordData(running=False, unread=0, conversations=[])
    assert state.connections == frozenset()


def test_vanishing_of_unknown_name_changes_nothing() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"))
    before = state.data()
    state.apply(NameVanished(":1.99"), clock())
    assert state.data() == before


def test_reappearing_discord_starts_from_scratch() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"))
    state.apply(LauncherUpdate(":1.50", APP_URI, 9), clock())
    assert state.data().unread == 9
    state.apply(NameVanished(":1.50"), clock())
    state.add_connection(":1.60")
    assert state.data() == dl.DiscordData(running=True, unread=0, conversations=[])
    say(state, clock, "", dm("X"), sender=":1.60")
    assert state.data().unread == 1  # the sum of rows again


def test_unread_without_launcher_update_is_row_sum() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"), serial=1)
    say(state, clock, "", dm("X"), serial=2)
    say(state, clock, "", dm("Y"), serial=3)
    assert state.data().unread == 3
    state.apply(LauncherUpdate(":1.50", APP_URI, 50), clock())
    assert state.data().unread == 50  # count greater than the sum of rows
    assert all(row.unread >= 0 for row in state.data().conversations)


def test_text_is_flattened_and_truncated() -> None:
    state, clock = make_state()
    say(state, clock, "", dm("X"), "linia 1\nlinia\t2")
    assert state.data().conversations[0].last.text == "linia 1 linia 2"
    say(state, clock, "", dm("X"), "z" * 300, serial=2)
    text = state.data().conversations[0].last.text
    assert len(text) == 140
    assert text.endswith("…")


def test_state_never_logs() -> None:
    with structlog.testing.capture_logs() as logs:
        state, clock = make_state(2, ":1.50", ":1.51")
        secret = f"{iso('tajny-nadawca-xyz')} ({iso('tajna-rozmowa-xyz')})"
        for serial in range(1, 80):
            say(state, clock, "", secret, "tajny-tekst-xyz", serial=serial)
        state.apply(NotifyReply(":1.50", 79, 5), clock())
        state.apply(CloseCall(":1.50", 5), clock())
        state.apply(LauncherUpdate(":1.50", APP_URI, 3), clock())
        state.apply(LauncherUpdate(":1.50", APP_URI, 0), clock())
        state.apply(NameVanished(":1.50"), clock())
        state.apply(NameVanished(":1.51"), clock())
    assert logs == []
