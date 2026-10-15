"""Topic `bitbucket`: `my_state`, parser, source, privacy, `new_item` (spec §5.4, §7.5)."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import (
    CREDENTIALS,
    MY_UUID,
    OTHER_UUID,
    WORKSPACE,
    bitbucket_config,
    participant,
    pr_page,
    pull_request,
    user_body,
)
from tests.helpers.clock import FakeClock
from zerknij.catalog import full_catalog
from zerknij.core.clock import TZ
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate
from zerknij.core.seen import SeenStore
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.integrations.bitbucket import API, AUTH_HINT, BitbucketClient
from zerknij.sources.bitbucket import (
    BitbucketData,
    BitbucketSource,
    my_state,
    parse_reviews,
)

USER = f"{API}/user"
ALPHA = f"{API}/repositories/{WORKSPACE}/alpha/pullrequests"
BETA = f"{API}/repositories/{WORKSPACE}/beta/pullrequests"

# --- my_state ----------------------------------------------------------------------------


def test_my_state_approved() -> None:
    assert my_state([participant(MY_UUID, approved=True)], MY_UUID) == "approved"


def test_my_state_changes_requested() -> None:
    entries = [participant(MY_UUID, state="changes_requested")]
    assert my_state(entries, MY_UUID) == "changes_requested"


def test_my_state_approved_wins_over_changes_requested() -> None:
    entries = [participant(MY_UUID, approved=True, state="changes_requested")]
    assert my_state(entries, MY_UUID) == "approved"


def test_my_state_ignores_other_participants() -> None:
    entries = [
        participant(OTHER_UUID, approved=True),
        participant(OTHER_UUID, state="changes_requested"),
    ]
    assert my_state(entries, MY_UUID) == "none"


def test_my_state_without_decision_is_none() -> None:
    assert my_state([participant(MY_UUID)], MY_UUID) == "none"
    assert my_state([participant(MY_UUID, state="approved")], MY_UUID) == "none"
    assert my_state([], MY_UUID) == "none"


# --- parser ------------------------------------------------------------------------------


def parse(*raw: dict[str, Any], repo: str = "alpha") -> list[Any]:
    return parse_reviews(list(raw), workspace=WORKSPACE, repo=repo, uuid=MY_UUID)


def test_parse_maps_fields() -> None:
    (review,) = parse(
        pull_request(
            7,
            participants=[participant(MY_UUID, approved=True), participant(OTHER_UUID)],
            reviewers=3,
            draft=True,
            comment_count=4,
        )
    )
    assert review.id == "alpha#7"
    assert review.repo == "alpha"
    assert review.number == 7
    assert review.title == "Tytuł PR 7"
    assert review.author == "Autor Testowy"
    assert review.source_branch == "feature/DEMO-7-opis"
    assert review.destination_branch == "main"
    assert review.draft is True
    assert review.my_state == "approved"
    assert review.approvals == 1
    assert review.reviewers_count == 3
    assert review.comment_count == 4


def test_url_is_built_from_config_not_from_response_links() -> None:
    (review,) = parse(pull_request(7))
    assert review.url == "https://bitbucket.org/demo-ws/alpha/pull-requests/7"


def test_approvals_counts_every_approver() -> None:
    participants = [
        participant(MY_UUID, approved=True),
        participant(OTHER_UUID, approved=True),
        participant("{33333333-3333-3333-3333-333333333333}"),
    ]
    (review,) = parse(pull_request(7, participants=participants))
    assert review.approvals == 2


def test_missing_optional_fields_use_defaults() -> None:
    raw = pull_request(7)
    for field in ("draft", "comment_count", "reviewers", "participants"):
        del raw[field]
    (review,) = parse(raw)
    assert review.draft is False
    assert review.comment_count == 0
    assert review.reviewers_count == 0
    assert review.approvals == 0
    assert review.my_state == "none"


def test_null_optional_fields_are_like_missing_keys() -> None:
    raw = pull_request(7)
    for field in ("draft", "comment_count", "reviewers", "participants"):
        raw[field] = None
    (review,) = parse(raw)
    assert review.draft is False
    assert review.comment_count == 0
    assert review.reviewers_count == 0
    assert review.approvals == 0
    assert review.my_state == "none"


def test_author_missing_is_none() -> None:
    raw = pull_request(7)
    del raw["author"]
    (review,) = parse(raw)
    assert review.author is None
    raw["author"] = None
    (review,) = parse(raw)
    assert review.author is None


def test_times_are_converted_to_warsaw() -> None:
    (review,) = parse(pull_request(7, updated_on="2026-09-29T08:00:00.123456+00:00"))
    assert review.updated_at.isoformat() == "2026-09-29T10:00:00.123456+02:00"
    assert review.created_at.isoformat() == "2026-09-28T09:30:00+02:00"
    assert review.updated_at.utcoffset() == TZ.utcoffset(datetime(2026, 9, 29, 10))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("id", "SEKRET"),
        ("id", True),
        ("title", 5),
        ("updated_on", "SEKRET"),
        ("updated_on", "2026-09-29T08:00:00"),
        ("created_on", None),
        ("source", "SEKRET"),
        ("destination", {"branch": "SEKRET"}),
        ("draft", "SEKRET"),
        ("reviewers", "SEKRET"),
        ("comment_count", "SEKRET"),
        ("participants", "SEKRET"),
        ("participants", ["SEKRET"]),
    ],
)
def test_wrong_shape_is_internal_without_response_text(field: str, value: object) -> None:
    raw = pull_request(7)
    raw[field] = value
    with pytest.raises(SourceFailure) as info:
        parse(raw)
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message.startswith("Bitbucket: nieoczekiwany kształt odpowiedzi (")
    assert "SEKRET" not in info.value.message


def test_missing_required_field_is_internal() -> None:
    raw = pull_request(7, title="SEKRET")
    del raw["source"]
    with pytest.raises(SourceFailure) as info:
        parse(raw)
    assert info.value.message == "Bitbucket: nieoczekiwany kształt odpowiedzi (KeyError)"


def test_non_dict_entry_is_internal() -> None:
    with pytest.raises(SourceFailure) as info:
        parse_reviews(["SEKRET"], workspace=WORKSPACE, repo="alpha", uuid=MY_UUID)  # type: ignore[list-item]
    assert info.value.kind == ErrorKind.INTERNAL
    assert "SEKRET" not in info.value.message


# --- privacy when locked ---------------------------------------------------------------------


def topic_state(data: BitbucketData) -> TopicState:
    return TopicState(
        status=TopicStatus.OK,
        updated_at=datetime(2026, 9, 29, 10, 0, tzinfo=TZ),
        data=data.model_dump(mode="json"),
    )


def secret_data() -> BitbucketData:
    raw = [
        pull_request(
            n, title="SEKRET", participants=[participant(MY_UUID, approved=True)], reviewers=2
        )
        for n in (1, 2, 3)
    ]
    for entry in raw:
        entry["author"] = {"display_name": "SEKRET"}
        entry["source"] = {"branch": {"name": "SEKRET"}}
        entry["destination"] = {"branch": {"name": "SEKRET"}}
    return BitbucketData(
        reviews=parse_reviews(raw, workspace=WORKSPACE, repo="alpha", uuid=MY_UUID)
    )


def test_locked_state_has_only_the_count() -> None:
    state = topic_state(secret_data())
    assert "SEKRET" in state.model_dump_json()
    shown = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "bitbucket", state, active=False
    )
    assert shown.status == TopicStatus.REDACTED
    assert shown.data == {"count": 3}
    assert "SEKRET" not in shown.model_dump_json()


def test_locked_state_without_counts_has_no_data() -> None:
    state = topic_state(secret_data())
    hidden = PrivacyGate(show_counts=False, policy=full_catalog().privacy()).project_topic(
        "bitbucket", state, active=False
    )
    assert hidden.status == TopicStatus.REDACTED
    assert hidden.data is None
    assert "SEKRET" not in hidden.model_dump_json()


def test_active_state_passes_through() -> None:
    state = topic_state(secret_data())
    assert (
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
            "bitbucket", state, active=True
        )
        is state
    )


# --- source ------------------------------------------------------------------------------


@dataclass
class Rig:
    source: BitbucketSource
    events: EventBus
    subscription: EventSubscription


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def make_rig(http: httpx.AsyncClient, *, max_items: int = 20, **config: Any) -> Rig:
    events = EventBus(FakeClock())
    client = BitbucketClient(http, credentials=CREDENTIALS)
    source = BitbucketSource(
        client,
        bitbucket_config(**config),
        max_items=max_items,
        seen=SeenStore(Database(None)),
        events=events,
    )
    return Rig(source, events, events.subscribe())


def mock_bitbucket(
    respx_mock: respx.MockRouter,
    alpha: list[dict[str, Any]],
    beta: list[dict[str, Any]] | None = None,
) -> tuple[respx.Route, respx.Route, respx.Route]:
    user = respx_mock.get(USER).mock(return_value=httpx.Response(200, json=user_body()))
    first = respx_mock.get(ALPHA).mock(return_value=httpx.Response(200, json=pr_page(alpha)))
    second = respx_mock.get(BETA).mock(return_value=httpx.Response(200, json=pr_page(beta or [])))
    return user, first, second


async def new_items(rig: Rig) -> list[dict[str, Any]]:
    rig.events.emit("test.end", {})
    received: list[dict[str, Any]] = []
    while (event := await rig.subscription.next()).kind != "test.end":
        assert event.kind == "new_item"
        received.append(event.data)
    return received


async def test_interval_comes_from_config(http: httpx.AsyncClient) -> None:
    assert make_rig(http, interval_s=90).source.interval() == 90
    assert BitbucketSource.topic == "bitbucket"


async def test_two_repos_are_merged_and_sorted_by_updated_at(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    mock_bitbucket(
        respx_mock,
        [
            pull_request(1, updated_on="2026-09-29T08:00:00+00:00"),
            pull_request(2, updated_on="2026-09-29T12:00:00+00:00"),
        ],
        [pull_request(3, updated_on="2026-09-29T10:00:00+00:00")],
    )
    data = await make_rig(http).source.poll()
    assert isinstance(data, BitbucketData)
    assert [review.id for review in data.reviews] == ["alpha#2", "beta#3", "alpha#1"]


async def test_reviews_are_trimmed_to_max_items_but_all_are_announced(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http, max_items=1)
    mock_bitbucket(respx_mock, [pull_request(1, updated_on="2026-09-29T12:00:00+00:00")])
    await rig.source.poll()
    await new_items(rig)
    mock_bitbucket(
        respx_mock,
        [pull_request(1, updated_on="2026-09-29T12:00:00+00:00")],
        [pull_request(2, title="Poza listą", updated_on="2026-09-29T08:00:00+00:00")],
    )
    data = await rig.source.poll()
    assert [review.id for review in data.reviews] == ["alpha#1"]  # type: ignore[attr-defined]
    assert await new_items(rig) == [{"topic": "bitbucket", "id": "beta#2", "title": "Poza listą"}]


async def test_user_uuid_is_requested_once(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    user, alpha, beta = mock_bitbucket(respx_mock, [pull_request(1)])
    rig = make_rig(http)
    await rig.source.poll()
    await rig.source.poll()
    assert user.call_count == 1
    assert alpha.call_count == 2
    assert beta.call_count == 2
    assert alpha.calls.last.request.url.params["q"] == (
        'reviewers.uuid="{11111111-1111-1111-1111-111111111111}" AND state="OPEN"'
    )


async def test_failed_user_request_is_retried_on_the_next_poll(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    user = respx_mock.get(USER).mock(
        side_effect=[httpx.Response(503, text="SEKRET"), httpx.Response(200, json=user_body())]
    )
    respx_mock.get(ALPHA).mock(return_value=httpx.Response(200, json=pr_page([])))
    respx_mock.get(BETA).mock(return_value=httpx.Response(200, json=pr_page([])))
    rig = make_rig(http)
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.message == "Bitbucket: HTTP 503"
    await rig.source.poll()
    assert user.call_count == 2


async def test_my_state_reaches_the_topic(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    mock_bitbucket(
        respx_mock, [pull_request(1, participants=[participant(MY_UUID, approved=True)])]
    )
    data = await make_rig(http).source.poll()
    assert data.reviews[0].my_state == "approved"  # type: ignore[attr-defined]


async def test_server_error_on_second_repo_gives_no_partial_list(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(USER).mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(return_value=httpx.Response(200, json=pr_page([pull_request(1)])))
    respx_mock.get(BETA).mock(return_value=httpx.Response(503, text="SEKRET"))
    rig = make_rig(http)
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Bitbucket demo-ws/beta: HTTP 503"
    assert await new_items(rig) == []


async def test_not_found_repo_is_config_error(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(USER).mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(return_value=httpx.Response(200, json=pr_page([])))
    respx_mock.get(BETA).mock(return_value=httpx.Response(404, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await make_rig(http).source.poll()
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Bitbucket demo-ws/beta: HTTP 404"


async def test_unauthorized_has_auth_hint(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(USER).mock(return_value=httpx.Response(401, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await make_rig(http).source.poll()
    assert info.value.kind == ErrorKind.AUTH
    assert AUTH_HINT in info.value.message
    assert "SEKRET" not in info.value.message


async def test_foreign_next_url_is_internal_and_not_requested(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    evil = respx_mock.get("https://evil.example/steal").mock(return_value=httpx.Response(200))
    respx_mock.get(USER).mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(
        return_value=httpx.Response(
            200, json=pr_page([pull_request(1)], next_url="https://evil.example/steal")
        )
    )
    rig = make_rig(http)
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.kind == ErrorKind.INTERNAL
    assert evil.called is False
    assert await new_items(rig) == []


async def test_failure_message_has_no_response_text(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(USER).mock(return_value=httpx.Response(200, json=user_body()))
    respx_mock.get(ALPHA).mock(return_value=httpx.Response(500, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await make_rig(http).source.poll()
    assert info.value.message == "Bitbucket demo-ws/alpha: HTTP 500"


# --- new_item ----------------------------------------------------------------------------


async def test_first_poll_only_seeds_then_new_pr_is_announced(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http)
    mock_bitbucket(respx_mock, [pull_request(7)])
    await rig.source.poll()
    assert await new_items(rig) == []
    mock_bitbucket(respx_mock, [pull_request(7), pull_request(8, title="Nowy PR")])
    await rig.source.poll()
    assert await new_items(rig) == [{"topic": "bitbucket", "id": "alpha#8", "title": "Nowy PR"}]


async def test_seven_new_prs_become_one_summary_event(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http)
    mock_bitbucket(respx_mock, [pull_request(1)])
    await rig.source.poll()
    await new_items(rig)
    mock_bitbucket(respx_mock, [pull_request(1)] + [pull_request(n) for n in range(10, 17)])
    await rig.source.poll()
    assert await new_items(rig) == [{"topic": "bitbucket", "count": 7}]
