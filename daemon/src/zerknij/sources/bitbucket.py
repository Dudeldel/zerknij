"""`bitbucket` topic (spec §5.4, §7.5): open PRs where I am a reviewer."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from zerknij.config import BitbucketConfig
from zerknij.core.clock import TZ
from zerknij.core.events import EventBus
from zerknij.core.seen import SeenStore
from zerknij.core.supervisor import PollingSource
from zerknij.integrations.atlassian import shape_failure
from zerknij.integrations.bitbucket import (
    PARSE_ERROR_EVENT,
    SERVICE,
    BitbucketClient,
    pr_url,
)
from zerknij.sources.new_items import announce_new_items

MyState = Literal["none", "approved", "changes_requested"]


class BitbucketReview(BaseModel):
    id: str
    repo: str
    number: int
    title: str
    author: str | None
    source_branch: str
    destination_branch: str
    url: str
    created_at: datetime
    updated_at: datetime
    draft: bool
    my_state: MyState
    approvals: int
    reviewers_count: int
    comment_count: int


class BitbucketData(BaseModel):
    reviews: list[BitbucketReview]


def my_state(participants: list[dict[str, Any]], uuid: str) -> MyState:
    """My decision from `participants` (spec §7.5): `approved` before `changes_requested`."""
    # An entry without `user` (e.g. a deleted account) is not my decision. An entry that is not an
    # object ends in AttributeError, i.e. `internal` in `parse_reviews`.
    mine = [entry for entry in participants if (entry.get("user") or {}).get("uuid") == uuid]
    if any(entry.get("approved") is True for entry in mine):
        return "approved"
    if any(entry.get("state") == "changes_requested" for entry in mine):
        return "changes_requested"
    return "none"


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise TypeError("expected str")
    return value


def _number(value: object) -> int:
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError("expected int")
    return value


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise TypeError("expected bool")
    return value


def _time(value: object) -> datetime:
    parsed = datetime.fromisoformat(_text(value))
    if parsed.tzinfo is None:
        raise ValueError("no timezone")
    return parsed.astimezone(TZ)


def _items(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise TypeError("expected list")
    return value


def _optional(raw: dict[str, Any], key: str, default: object) -> Any:
    """Field value; a missing key and `null` mean the same (`default`). The caller checks the
    type."""
    value = raw.get(key)
    return default if value is None else value


def _parse_review(raw: dict[str, Any], *, workspace: str, repo: str, uuid: str) -> BitbucketReview:
    number = _number(raw["id"])
    author = raw.get("author")
    participants = _items(_optional(raw, "participants", []))
    return BitbucketReview(
        id=f"{repo}#{number}",
        repo=repo,
        number=number,
        title=_text(raw["title"]),
        author=None if author is None else _text(author["display_name"]),
        source_branch=_text(raw["source"]["branch"]["name"]),
        destination_branch=_text(raw["destination"]["branch"]["name"]),
        # From the config, not from the response `links`: a URL from the server response never
        # reaches the browser.
        url=pr_url(workspace, repo, number),
        created_at=_time(raw["created_on"]),
        updated_at=_time(raw["updated_on"]),
        draft=_flag(_optional(raw, "draft", False)),
        my_state=my_state(participants, uuid),
        approvals=sum(1 for entry in participants if entry.get("approved") is True),
        reviewers_count=len(_items(_optional(raw, "reviewers", []))),
        comment_count=_number(_optional(raw, "comment_count", 0)),
    )


def parse_reviews(
    raw: list[dict[str, Any]], *, workspace: str, repo: str, uuid: str
) -> list[BitbucketReview]:
    try:
        return [_parse_review(entry, workspace=workspace, repo=repo, uuid=uuid) for entry in raw]
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise shape_failure(exc, service=SERVICE, event=PARSE_ERROR_EVENT) from exc


class BitbucketSource(PollingSource):
    topic = "bitbucket"

    def __init__(
        self,
        client: BitbucketClient,
        config: BitbucketConfig,
        *,
        max_items: int,
        seen: SeenStore,
        events: EventBus,
    ) -> None:
        self._client = client
        self._config = config
        self._max_items = max_items
        self._seen = seen
        self._events = events
        self._uuid: str | None = None

    async def poll(self) -> BitbucketData:
        if self._uuid is None:
            self._uuid = await self._client.user_uuid()
        workspace = self._config.workspace
        reviews: list[BitbucketReview] = []
        # An error in any repo aborts the read: the topic stays `stale`, never a partial list.
        for repo in self._config.repos:
            raw = await self._client.review_prs(workspace, repo, self._uuid)
            reviews += parse_reviews(raw, workspace=workspace, repo=repo, uuid=self._uuid)
        reviews.sort(key=lambda review: review.updated_at, reverse=True)
        data = BitbucketData(reviews=reviews[: self._max_items])
        # At the very end, no `await` before the return: the Supervisor publishes the topic in the
        # same loop step.
        announce_new_items(self._seen, self._events, self.topic, [(r.id, r.title) for r in reviews])
        return data

    def interval(self) -> float:
        return self._config.interval_s
