"""Google Tasks (spec §7.9, §9): the client, the `tasks` topic and checking off tasks with an
immediate topic change (`tasks.complete`, `tasks.uncomplete`).
"""

import re
from collections.abc import Callable, Mapping
from datetime import date, datetime
from typing import Any, TypeGuard
from urllib.parse import quote

import httpx
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from zerknij.core.actions import ActionError, ActionRegistry
from zerknij.core.clock import Clock
from zerknij.core.errors import SourceFailure
from zerknij.core.preview import preview
from zerknij.core.supervisor import PollingSource, Supervisor
from zerknij.core.topics import ErrorKind
from zerknij.modules.google.account import GoogleAccount
from zerknij.modules.google.auth import SCOPE_TASKS
from zerknij.modules.google.config import TasksConfig
from zerknij.modules.google.http import check_google_response, google_json, google_request

log = structlog.get_logger(__name__)

API = "https://tasks.googleapis.com/tasks/v1"
SERVICE = "Google Tasks"
# Without `maxResults` the API returns 20 lists and 20 tasks per page; 100 is the maximum for both.
MAX_RESULTS = 100


def _segment(value: str) -> str:
    return quote(value, safe="")


def _shape_failure(value: object) -> SourceFailure:
    return SourceFailure(
        ErrorKind.INTERNAL,
        f"{SERVICE}: nieoczekiwany kształt odpowiedzi ({type(value).__name__})",
    )


class TasksClient:
    def __init__(self, http: httpx.AsyncClient, account: GoogleAccount) -> None:
        self._http = http
        self._account = account

    async def _all_pages(self, url: str, params: Mapping[str, str | int]) -> list[dict[str, Any]]:
        """`items` from all pages; elements in API order, without checking their shape."""
        items: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            query = dict(params)
            if page_token is not None:
                query["pageToken"] = page_token
            body = await google_json(
                self._http,
                self._account,
                url,
                service=SERVICE,
                scopes=(SCOPE_TASKS,),
                params=query,
            )
            if not isinstance(body, dict):
                raise _shape_failure(body)
            page = body.get("items", [])
            if not isinstance(page, list):
                raise _shape_failure(page)
            items.extend(page)
            next_token = body.get("nextPageToken")
            if next_token is None or next_token == "":
                return items
            if not isinstance(next_token, str):
                raise _shape_failure(next_token)
            page_token = next_token

    async def task_lists(self) -> list[dict[str, Any]]:
        return await self._all_pages(f"{API}/users/@me/lists", {"maxResults": MAX_RESULTS})

    async def tasks(self, list_id: str) -> list[dict[str, Any]]:
        params: dict[str, str | int] = {
            "showCompleted": "false",
            "showHidden": "false",
            "maxResults": MAX_RESULTS,
        }
        return await self._all_pages(f"{API}/lists/{_segment(list_id)}/tasks", params)

    async def patch_task(
        self, list_id: str, task_id: str, body: Mapping[str, Any]
    ) -> httpx.Response:
        """Unchecked response: 404 and other codes are classified by the caller."""
        url = f"{API}/lists/{_segment(list_id)}/tasks/{_segment(task_id)}"
        return await google_request(
            self._http,
            self._account,
            "PATCH",
            url,
            service=SERVICE,
            scopes=(SCOPE_TASKS,),
            json=body,
        )


# List and task identifiers that reach the topic and then PATCH paths (spec §9).
ID_PATTERN = re.compile(r"[A-Za-z0-9_=-]{1,200}")
NO_TITLE = "(bez tytułu)"
INVALID_ID = "id: oczekiwano <lista>/<zadanie>"


class TaskItem(BaseModel):
    id: str
    list_id: str
    list_title: str
    title: str
    due: date | None
    notes_preview: str | None


class TasksData(BaseModel):
    tasks: list[TaskItem]


def _valid_id(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def split_task_id(task_id: str) -> tuple[str, str]:
    """`<list>/<task>` into both parts, or `invalid_params`."""
    parts = task_id.split("/")
    if len(parts) != 2 or not all(_valid_id(part) for part in parts):
        raise ActionError("invalid_params", INVALID_ID)
    return parts[0], parts[1]


def _due(value: object) -> date | None:
    """Tasks stores just the day as midnight UTC (RFC 3339), so we take the date without a
    timezone."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("due nie jest tekstem")
    return datetime.fromisoformat(value).date()


def _text(value: object) -> str:
    return preview(value) if isinstance(value, str) else ""


def _parse_task(
    raw: Mapping[str, Any], task_id: str, list_id: str, list_title: str
) -> TaskItem | None:
    """`None` for a task that is checked off or deleted; an exception on a bad shape."""
    if raw.get("deleted") is True or raw.get("status") == "completed":
        return None
    return TaskItem(
        id=f"{list_id}/{task_id}",
        list_id=list_id,
        list_title=list_title,
        title=_text(raw.get("title")) or NO_TITLE,
        due=_due(raw.get("due")),
        notes_preview=_text(raw.get("notes")) or None,
    )


def _sort_key(entry: tuple[TaskItem, int, str]) -> tuple[bool, date, int, str]:
    item, list_index, position = entry
    return (item.due is None, item.due or date.min, list_index, position)


class TasksSource(PollingSource):
    topic = "tasks"

    def __init__(
        self,
        client: TasksClient,
        config: TasksConfig,
        clock: Clock,
        *,
        publish: Callable[[BaseModel], None],
        max_items: int,
        initial: Callable[[], dict[str, Any] | None] = lambda: None,
    ) -> None:
        self._client = client
        self._config = config
        self._clock = clock
        self._publish = publish
        self._max_items = max_items
        self._initial = initial
        # The full list (without trimming and hiding) from the last read, before it from
        # `initial()`.
        self._full: list[TaskItem] | None = None
        self._known_lists: frozenset[str] = frozenset()
        self._polls_started = 0
        # Locally hidden tasks: None when a PATCH is in progress, and after success the number of
        # the last read started before the PATCH ended. A counter, not a time, because a read
        # started at the same clock instant as the PATCH end must not lift the hiding.
        self._hidden: dict[str, int | None] = {}

    # --- read -------------------------------------------------------------------------------

    async def poll(self) -> TasksData:
        self._polls_started += 1
        number = self._polls_started
        selected = self._select(await self._client.task_lists())
        entries: list[tuple[TaskItem, int, str]] = []
        for list_index, (list_id, list_title) in enumerate(selected):
            raw_tasks = await self._client.tasks(list_id)
            entries.extend(self._parse_tasks(raw_tasks, list_id, list_title, list_index))
        # From here on no `await`: source state and the returned topic change together.
        self._full = [item for item, _, _ in sorted(entries, key=_sort_key)]
        self._known_lists = frozenset(list_id for list_id, _ in selected)
        self._hidden = {
            task_id: done
            for task_id, done in self._hidden.items()
            if done is None or done >= number
        }
        return self._visible()

    def interval(self) -> float:
        return self._config.interval_s

    def _select(self, raw_lists: list[dict[str, Any]]) -> list[tuple[str, str]]:
        """Lists from `google.tasks.lists` in API order, as (id, title for the topic)."""
        lists: list[tuple[object, str]] = []
        for index, raw in enumerate(raw_lists):
            if not isinstance(raw, Mapping):
                log.warning("tasks_list_skipped", index=index, error="not_object")
                continue
            title = raw.get("title")
            lists.append((raw.get("id"), title if isinstance(title, str) else ""))
        if self._config.lists != "all":
            wanted = set(self._config.lists)
            missing = wanted - {title for _, title in lists}
            if missing:
                # No list names: the message goes to `health`, which is visible while locked.
                raise SourceFailure(
                    ErrorKind.CONFIG,
                    f"{SERVICE}: nieznane listy w google.tasks.lists ({len(missing)}), "
                    "szczegóły w zerknij doctor",
                )
            lists = [(list_id, title) for list_id, title in lists if title in wanted]
        selected: list[tuple[str, str]] = []
        for index, (list_id, title) in enumerate(lists):
            if not _valid_id(list_id):
                log.warning("tasks_list_skipped", index=index, error="invalid_id")
                continue
            selected.append((list_id, preview(title)))
        return selected

    def _parse_tasks(
        self, raw_tasks: list[dict[str, Any]], list_id: str, list_title: str, list_index: int
    ) -> list[tuple[TaskItem, int, str]]:
        entries: list[tuple[TaskItem, int, str]] = []
        for index, raw in enumerate(raw_tasks):
            try:
                if not isinstance(raw, Mapping):
                    raise TypeError("zadanie nie jest obiektem")
                task_id = raw.get("id")
                if not _valid_id(task_id):
                    log.warning("tasks_item_skipped", list_id=list_id, index=index, error="id")
                    continue
                item = _parse_task(raw, task_id, list_id, list_title)
            except (KeyError, TypeError, ValueError) as exc:
                # Only identifiers and the exception class: the message could carry response
                # content.
                log.warning(
                    "tasks_item_skipped", list_id=list_id, index=index, error=type(exc).__name__
                )
                continue
            if item is not None:
                position = raw.get("position")
                entries.append((item, list_index, position if isinstance(position, str) else ""))
        return entries

    # --- topic state ------------------------------------------------------------------------

    def _baseline(self) -> list[TaskItem]:
        if self._full is None:
            self._full = self._restored()
            self._known_lists = frozenset(item.list_id for item in self._full)
        return self._full

    def _restored(self) -> list[TaskItem]:
        data = self._initial()
        if data is None:
            return []
        try:
            return TasksData.model_validate(data).tasks
        except ValidationError:
            log.warning("tasks_initial_invalid")
            return []

    def _visible(self) -> TasksData:
        tasks = [item for item in self._baseline() if item.id not in self._hidden]
        return TasksData(tasks=tasks[: self._max_items])

    # --- actions ----------------------------------------------------------------------------

    async def _patch(self, action: str, task_id: str, body: Mapping[str, Any]) -> None:
        list_id, raw_task_id = split_task_id(task_id)
        try:
            response = await self._client.patch_task(list_id, raw_task_id, body)
            if response.status_code == 404:
                raise ActionError("not_found", f"{action}: zadanie nie istnieje w Google Tasks")
            check_google_response(response, SERVICE, self._config.account)
        except SourceFailure as failure:
            log.warning("tasks_patch_failed", action=action, task=task_id, kind=str(failure.kind))
            raise ActionError("failed", f"{action}: {failure.message}") from failure
        except ActionError as exc:
            log.warning("tasks_patch_failed", action=action, task=task_id, code=exc.code)
            raise
        log.info("tasks_patched", action=action, task=task_id)

    async def complete(self, task_id: str) -> None:
        split_task_id(task_id)
        if all(item.id != task_id for item in self._baseline()):
            raise ActionError("not_found", "tasks.complete: brak zadania o tym id w temacie tasks")
        self._hidden[task_id] = None
        self._publish(self._visible())
        try:
            await self._patch("tasks.complete", task_id, {"status": "completed"})
        except BaseException:
            # Also CancelledError (action limit, shutdown): the task returns to the topic.
            self._hidden.pop(task_id, None)
            self._publish(self._visible())
            raise
        self._hidden[task_id] = self._polls_started

    async def uncomplete(self, task_id: str) -> None:
        list_id, _ = split_task_id(task_id)
        self._baseline()
        if list_id not in self._known_lists:
            raise ActionError("not_found", "tasks.uncomplete: nieznana lista zadań")
        await self._patch("tasks.uncomplete", task_id, {"status": "needsAction", "completed": None})
        if task_id in self._hidden:
            del self._hidden[task_id]
            self._publish(self._visible())


class TaskIdParams(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # `<list>/<task>`, each part up to 200 characters; the shape is checked by the source.
    id: str = Field(min_length=3, max_length=401)


def register_tasks_actions(
    registry: ActionRegistry, source: TasksSource, supervisor: Supervisor
) -> None:
    async def complete(params: TaskIdParams) -> dict[str, Any]:
        await source.complete(params.id)
        supervisor.refresh(source.topic)
        return {}

    async def uncomplete(params: TaskIdParams) -> dict[str, Any]:
        await source.uncomplete(params.id)
        supervisor.refresh(source.topic)
        return {}

    registry.register("tasks.complete", TaskIdParams, complete)
    registry.register("tasks.uncomplete", TaskIdParams, uncomplete)
