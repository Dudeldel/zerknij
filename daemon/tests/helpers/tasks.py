"""`TasksClient` stand-in and a `TasksSource` factory for `tasks` topic tests."""

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import httpx
from pydantic import BaseModel

from tests.helpers.clock import FakeClock
from zerknij.modules.google.config import TasksConfig
from zerknij.modules.google.tasks import TasksData, TasksSource

SECRET = "SEKRET-TRESC"


def task(id: str, position: str = "00000000000000000000", **extra: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "kind": "tasks#task",
        "id": id,
        "etag": '"e"',
        "title": f"Zadanie {id}",
        "updated": "2026-09-28T10:00:00.000Z",
        "selfLink": f"https://www.googleapis.com/tasks/v1/lists/L/tasks/{id}",
        "position": position,
        "status": "needsAction",
    }
    base.update(extra)
    return base


def task_list(id: str, title: str) -> dict[str, Any]:
    return {"kind": "tasks#taskList", "id": id, "title": title, "updated": "2026-09-28T10:00:00Z"}


class FakeClient:
    """`TasksClient` stand-in: lists, tasks and recorded PATCHes."""

    def __init__(
        self,
        lists: list[dict[str, Any]],
        tasks: dict[str, list[dict[str, Any]]],
    ) -> None:
        self.lists = lists
        self.tasks_by_list = tasks
        self.calls: list[str] = []
        self.patches: list[tuple[str, str, dict[str, Any]]] = []
        self.patch_status = 200
        self.patch_error: Exception | None = None
        self.on_patch: Callable[[], None] | None = None
        self.patch_gate: asyncio.Event | None = None
        self.tasks_gate: asyncio.Event | None = None
        self.tasks_entered = asyncio.Event()

    async def task_lists(self) -> list[dict[str, Any]]:
        self.calls.append("lists")
        return self.lists

    async def tasks(self, list_id: str) -> list[dict[str, Any]]:
        self.calls.append(f"tasks:{list_id}")
        snapshot = list(self.tasks_by_list.get(list_id, []))
        self.tasks_entered.set()
        if self.tasks_gate is not None:
            await self.tasks_gate.wait()
        return snapshot

    async def patch_task(
        self, list_id: str, task_id: str, body: Mapping[str, Any]
    ) -> httpx.Response:
        self.patches.append((list_id, task_id, dict(body)))
        if self.on_patch is not None:
            self.on_patch()
        if self.patch_gate is not None:
            await self.patch_gate.wait()
        if self.patch_error is not None:
            raise self.patch_error
        return httpx.Response(
            self.patch_status,
            text=SECRET,
            request=httpx.Request("PATCH", f"https://x/{list_id}/{task_id}"),
        )


class Published:
    def __init__(self) -> None:
        self.items: list[TasksData] = []

    def __call__(self, data: BaseModel) -> None:
        assert isinstance(data, TasksData)
        self.items.append(data)

    @property
    def last_ids(self) -> list[str]:
        return [item.id for item in self.items[-1].tasks]


def make_source(
    client: FakeClient,
    *,
    lists: Any = "all",
    max_items: int = 20,
    initial: dict[str, Any] | None = None,
) -> tuple[TasksSource, Published]:
    published = Published()
    source = TasksSource(
        client,  # type: ignore[arg-type]
        TasksConfig(lists=lists),
        FakeClock(),
        publish=published,
        max_items=max_items,
        initial=lambda: initial,
    )
    return source, published


def simple_client() -> FakeClient:
    return FakeClient(
        [task_list("L1", "Praca"), task_list("L2", "Dom")],
        {"L1": [task("a", "001"), task("b", "002")], "L2": [task("c", "001")]},
    )
