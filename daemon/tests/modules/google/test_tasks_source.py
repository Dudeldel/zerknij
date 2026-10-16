import asyncio
import json
from datetime import date
from typing import Any

import pytest

from tests.helpers.tasks import SECRET, FakeClient, make_source, simple_client, task, task_list
from zerknij.catalog import full_catalog
from zerknij.core.actions import ActionError
from zerknij.core.errors import SourceFailure
from zerknij.core.privacy import PrivacyGate
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.google.tasks import TaskItem, TasksData


def ids(data: TasksData) -> list[str]:
    return [item.id for item in data.tasks]


# --- read -----------------------------------------------------------------------------------


async def test_poll_sorts_by_due_then_list_order_then_position() -> None:
    client = FakeClient(
        [task_list("L1", "Praca"), task_list("L2", "Dom")],
        {
            "L1": [
                task("nodue-b", "002"),
                task("late", "009", due="2026-10-05T00:00:00.000Z"),
                task("nodue-a", "001"),
                task("early-l1", "005", due="2026-10-02T00:00:00.000Z"),
            ],
            "L2": [
                task("early-l2", "000", due="2026-10-02T00:00:00.000Z"),
                task("nodue-c", "000"),
            ],
        },
    )
    source, _ = make_source(client)
    data = await source.poll()
    assert ids(data) == [
        "L1/early-l1",
        "L2/early-l2",
        "L1/late",
        "L1/nodue-a",
        "L1/nodue-b",
        "L2/nodue-c",
    ]
    assert client.calls == ["lists", "tasks:L1", "tasks:L2"]


async def test_poll_maps_fields() -> None:
    long_notes = "x" * 300
    client = FakeClient(
        [task_list("L1", "Praca")],
        {
            "L1": [
                task("a", due="2026-10-02T00:00:00.000Z", notes=long_notes),
                task("b", title=""),
                task("c", notes="  krótka\nnotatka "),
            ]
        },
    )
    source, _ = make_source(client)
    data = await source.poll()
    a, b, c = data.tasks
    assert a == TaskItem(
        id="L1/a",
        list_id="L1",
        list_title="Praca",
        title="Zadanie a",
        due=date(2026, 10, 2),
        notes_preview="x" * 139 + "…",
    )
    assert len(a.notes_preview or "") == 140
    assert b.title == "(bez tytułu)"
    assert b.due is None
    assert b.notes_preview is None
    assert c.notes_preview == "krótka notatka"
    dumped = data.model_dump(mode="json")
    assert dumped["tasks"][0]["due"] == "2026-10-02"


async def test_poll_skips_completed_deleted_and_invalid_ids() -> None:
    client = FakeClient(
        [task_list("L1", "Praca"), task_list("../zle", "Zła")],
        {
            "L1": [
                task("a"),
                task("done", status="completed"),
                task("gone", deleted=True),
                task("a/b"),
                task("x" * 201),
            ],
            "../zle": [task("z")],
        },
    )
    source, _ = make_source(client)
    data = await source.poll()
    assert ids(data) == ["L1/a"]
    assert "tasks:../zle" not in client.calls


async def test_poll_trims_to_max_items() -> None:
    client = FakeClient(
        [task_list("L1", "Praca")], {"L1": [task(f"t{i:02d}", f"{i:03d}") for i in range(25)]}
    )
    source, _ = make_source(client, max_items=20)
    data = await source.poll()
    assert ids(data) == [f"L1/t{i:02d}" for i in range(20)]


async def test_poll_selects_lists_by_title_with_duplicates() -> None:
    client = FakeClient(
        [task_list("L1", "Praca"), task_list("L2", "Dom"), task_list("L3", "Praca")],
        {"L1": [task("a")], "L2": [task("b")], "L3": [task("c")]},
    )
    source, _ = make_source(client, lists=["Praca"])
    data = await source.poll()
    assert ids(data) == ["L1/a", "L3/c"]
    assert client.calls == ["lists", "tasks:L1", "tasks:L3"]


async def test_unknown_list_title_is_config_without_name() -> None:
    client = simple_client()
    source, _ = make_source(client, lists=["Praca", "Nieistnieje"])
    with pytest.raises(SourceFailure) as info:
        await source.poll()
    assert info.value.kind is ErrorKind.CONFIG
    assert info.value.message == (
        "Google Tasks: nieznane listy w google.tasks.lists (1), szczegóły w zerknij doctor"
    )
    assert "Nieistnieje" not in info.value.message


async def test_unexpected_item_shape_is_skipped() -> None:
    client = FakeClient(
        [task_list("L1", "Praca"), "nie-lista"],  # type: ignore[list-item]
        {"L1": [task("a"), [SECRET], task("b", due=SECRET)]},
    )
    source, _ = make_source(client)
    data = await source.poll()
    assert ids(data) == ["L1/a"]


async def test_interval_from_config() -> None:
    source, _ = make_source(simple_client())
    assert source.interval() == 300


async def test_client_failure_propagates() -> None:
    client = simple_client()

    async def failing() -> list[dict[str, Any]]:
        raise SourceFailure(ErrorKind.NETWORK, "Google Tasks: HTTP 500")

    client.task_lists = failing  # type: ignore[method-assign]
    source, _ = make_source(client)
    with pytest.raises(SourceFailure) as info:
        await source.poll()
    assert info.value.kind is ErrorKind.NETWORK


# --- complete -------------------------------------------------------------------------------


async def test_complete_hides_before_patch_and_keeps_hidden() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    seen_at_patch: list[list[str]] = []
    client.on_patch = lambda: seen_at_patch.append(published.last_ids)
    await source.complete("L1/a")
    assert seen_at_patch == [["L1/b", "L2/c"]]
    assert client.patches == [("L1", "a", {"status": "completed"})]
    assert published.last_ids == ["L1/b", "L2/c"]


async def test_complete_500_restores_and_fails() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    client.patch_status = 500
    with pytest.raises(ActionError) as info:
        await source.complete("L1/a")
    assert info.value.code == "failed"
    assert info.value.message == "tasks.complete: Google Tasks: HTTP 500"
    assert SECRET not in info.value.message
    assert [ids(item) for item in published.items] == [
        ["L1/b", "L2/c"],
        ["L1/a", "L1/b", "L2/c"],
    ]
    assert ids(await source.poll()) == ["L1/a", "L1/b", "L2/c"]


async def test_complete_404_is_not_found_and_restores() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    client.patch_status = 404
    with pytest.raises(ActionError) as info:
        await source.complete("L1/a")
    assert info.value.code == "not_found"
    assert info.value.message == "tasks.complete: zadanie nie istnieje w Google Tasks"
    assert published.last_ids == ["L1/a", "L1/b", "L2/c"]


async def test_complete_transport_failure_is_failed() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    client.patch_error = SourceFailure(ErrorKind.AUTH, "Google Tasks: brak tokenu")
    with pytest.raises(ActionError) as info:
        await source.complete("L1/a")
    assert info.value.code == "failed"
    assert info.value.message == "tasks.complete: Google Tasks: brak tokenu"
    assert published.last_ids == ["L1/a", "L1/b", "L2/c"]


async def test_complete_cancelled_restores() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    client.patch_gate = asyncio.Event()  # PATCH never finishes
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(source.complete("L1/a"), 0.05)
    assert published.last_ids == ["L1/a", "L1/b", "L2/c"]
    assert ids(await source.poll()) == ["L1/a", "L1/b", "L2/c"]


async def test_poll_started_before_patch_does_not_restore_task() -> None:
    client = simple_client()
    source, _ = make_source(client)
    await source.poll()
    client.tasks_gate = asyncio.Event()
    client.tasks_entered.clear()
    racing = asyncio.create_task(source.poll())
    await client.tasks_entered.wait()  # read in progress, the L1 response still has task a
    await source.complete("L1/a")
    client.tasks_by_list["L1"] = [task("b", "002")]  # Google already without the ticked-off task
    client.tasks_gate.set()
    data = await racing
    assert ids(data) == ["L1/b", "L2/c"]
    # The next read started after PATCH: the hiding is cleared.
    client.tasks_gate = None
    data = await source.poll()
    assert ids(data) == ["L1/b", "L2/c"]
    client.tasks_by_list["L1"] = [task("a", "001"), task("b", "002")]  # e.g. unticked in Google
    assert ids(await source.poll()) == ["L1/a", "L1/b", "L2/c"]


async def test_poll_during_pending_patch_keeps_task_hidden() -> None:
    client = simple_client()
    source, _ = make_source(client)
    await source.poll()
    client.patch_gate = asyncio.Event()
    action = asyncio.create_task(source.complete("L1/a"))
    await asyncio.sleep(0)
    assert client.patches
    assert ids(await source.poll()) == ["L1/b", "L2/c"]
    client.patch_gate.set()
    await action


@pytest.mark.parametrize("bad", ["../x/y", "a/b/c", "a?b/c", "a/", "/b", "ab"])
async def test_complete_invalid_id_without_request(bad: str) -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    with pytest.raises(ActionError) as info:
        await source.complete(bad)
    assert info.value.code == "invalid_params"
    assert info.value.message == "id: oczekiwano <lista>/<zadanie>"
    assert client.patches == []
    assert published.items == []


async def test_complete_unknown_task_without_request() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    with pytest.raises(ActionError) as info:
        await source.complete("L1/nieznane")
    assert info.value.code == "not_found"
    assert info.value.message == "tasks.complete: brak zadania o tym id w temacie tasks"
    assert client.patches == []
    assert published.items == []


async def test_complete_before_first_poll_uses_initial() -> None:
    client = simple_client()
    initial = TasksData(
        tasks=[
            TaskItem(
                id="L1/a",
                list_id="L1",
                list_title="Praca",
                title="Zadanie a",
                due=None,
                notes_preview=None,
            )
        ]
    ).model_dump(mode="json")
    source, published = make_source(client, initial=initial)
    await source.complete("L1/a")
    assert client.patches == [("L1", "a", {"status": "completed"})]
    assert published.last_ids == []
    with pytest.raises(ActionError) as info:
        await source.complete("L1/b")
    assert info.value.code == "not_found"


async def test_complete_before_first_poll_without_initial_is_not_found() -> None:
    client = simple_client()
    source, _ = make_source(client, initial=None)
    with pytest.raises(ActionError) as info:
        await source.complete("L1/a")
    assert info.value.code == "not_found"
    assert client.patches == []


async def test_complete_task_beyond_max_items_is_allowed() -> None:
    client = FakeClient(
        [task_list("L1", "Praca")], {"L1": [task(f"t{i:02d}", f"{i:03d}") for i in range(3)]}
    )
    source, published = make_source(client, max_items=2)
    await source.poll()
    await source.complete("L1/t02")
    assert published.last_ids == ["L1/t00", "L1/t01"]
    await source.complete("L1/t00")
    assert published.last_ids == ["L1/t01"]


# --- uncomplete -----------------------------------------------------------------------------


async def test_uncomplete_restores_task_completed_in_this_session() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    await source.complete("L1/a")
    assert published.last_ids == ["L1/b", "L2/c"]
    await source.uncomplete("L1/a")
    assert client.patches[-1] == ("L1", "a", {"status": "needsAction", "completed": None})
    assert published.last_ids == ["L1/a", "L1/b", "L2/c"]


async def test_uncomplete_task_outside_topic_in_known_list() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    await source.uncomplete("L2/dawno-odhaczone")
    assert client.patches == [
        ("L2", "dawno-odhaczone", {"status": "needsAction", "completed": None})
    ]
    assert published.items == []


async def test_uncomplete_empty_list_from_poll_is_known() -> None:
    client = FakeClient([task_list("L1", "Praca"), task_list("L9", "Pusta")], {"L1": [task("a")]})
    source, _ = make_source(client)
    await source.poll()
    await source.uncomplete("L9/x")
    assert client.patches == [("L9", "x", {"status": "needsAction", "completed": None})]


async def test_uncomplete_unknown_list_without_request() -> None:
    client = simple_client()
    source, _ = make_source(client)
    await source.poll()
    with pytest.raises(ActionError) as info:
        await source.uncomplete("L7/a")
    assert info.value.code == "not_found"
    assert info.value.message == "tasks.uncomplete: nieznana lista zadań"
    assert client.patches == []


async def test_uncomplete_before_first_poll_uses_initial_lists() -> None:
    client = simple_client()
    initial = {
        "tasks": [
            {
                "id": "L2/c",
                "list_id": "L2",
                "list_title": "Dom",
                "title": "Zadanie c",
                "due": None,
                "notes_preview": None,
            }
        ]
    }
    source, _ = make_source(client, initial=initial)
    await source.uncomplete("L2/x")
    assert client.patches == [("L2", "x", {"status": "needsAction", "completed": None})]
    with pytest.raises(ActionError) as info:
        await source.uncomplete("L1/x")
    assert info.value.code == "not_found"


@pytest.mark.parametrize("bad", ["../x/y", "a/b/c", "a?b/c"])
async def test_uncomplete_invalid_id(bad: str) -> None:
    client = simple_client()
    source, _ = make_source(client)
    await source.poll()
    with pytest.raises(ActionError) as info:
        await source.uncomplete(bad)
    assert info.value.code == "invalid_params"
    assert client.patches == []


async def test_uncomplete_errors() -> None:
    client = simple_client()
    source, _ = make_source(client)
    await source.poll()
    client.patch_status = 404
    with pytest.raises(ActionError) as info:
        await source.uncomplete("L1/x")
    assert info.value.code == "not_found"
    assert info.value.message == "tasks.uncomplete: zadanie nie istnieje w Google Tasks"
    client.patch_status = 503
    with pytest.raises(ActionError) as info:
        await source.uncomplete("L1/x")
    assert info.value.code == "failed"
    assert info.value.message == "tasks.uncomplete: Google Tasks: HTTP 503"
    assert SECRET not in info.value.message


async def test_uncomplete_failure_keeps_hidden_task_hidden() -> None:
    client = simple_client()
    source, published = make_source(client)
    await source.poll()
    await source.complete("L1/a")
    client.patch_status = 500
    with pytest.raises(ActionError):
        await source.uncomplete("L1/a")
    assert published.last_ids == ["L1/b", "L2/c"]


# --- privacy --------------------------------------------------------------------------------


async def test_privacy_projection_hides_titles_and_notes() -> None:
    client = FakeClient(
        [task_list("L1", "Tajna lista")],
        {"L1": [task("a", title="Tajny tytuł", notes="Tajna notatka"), task("b")]},
    )
    source, _ = make_source(client)
    data = await source.poll()
    state = TopicState(status=TopicStatus.OK, data=data.model_dump(mode="json"))
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "tasks", state, active=False
    )
    assert projected.status == TopicStatus.REDACTED
    assert projected.data == {"count": 2}
    dumped = json.dumps(projected.model_dump(mode="json"))
    for secret in ("Tajny tytuł", "Tajna notatka", "Tajna lista", "Zadanie b"):
        assert secret not in dumped
