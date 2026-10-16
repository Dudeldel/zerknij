"""Topic `jira`: status-name validation, parser, counters, privacy, `new_item` (spec §7.4)."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.clock import FakeClock
from tests.helpers.jira_fixtures import (
    ALL_STATUSES,
    CREDENTIALS,
    GATEWAY,
    SITE,
    STATUSES,
    issue,
    jira_config,
    search_page,
    status_list,
)
from tests.helpers.wait import wait_until
from zerknij.catalog import full_catalog
from zerknij.core.clock import TZ
from zerknij.core.db import Database
from zerknij.core.errors import SourceFailure
from zerknij.core.events import EventBus, EventSubscription
from zerknij.core.privacy import PrivacyGate
from zerknij.core.seen import SeenStore
from zerknij.core.store import StateStore
from zerknij.core.supervisor import Supervisor
from zerknij.core.topics import ErrorKind, TopicState, TopicStatus
from zerknij.modules.atlassian.jira import (
    JiraClient,
    JiraData,
    JiraSearchService,
    JiraSource,
    UnknownStatus,
    build_jira_data,
    find_unknown_statuses,
    format_unknown_statuses,
    parse_issues,
)

SEARCH = SITE + "/rest/api/3/search/jql"
STATUS = SITE + "/rest/api/3/status"


# --- status name validation --------------------------------------------------------------


def test_known_names_are_not_reported() -> None:
    assert find_unknown_statuses(STATUSES, ALL_STATUSES) == []


def test_name_without_space_gets_the_spaced_suggestion() -> None:
    assert find_unknown_statuses(["ToDev"], ALL_STATUSES) == [UnknownStatus("ToDev", ["To Dev"])]


def test_case_difference_is_unknown_with_the_exact_name_as_suggestion() -> None:
    (unknown,) = find_unknown_statuses(["in dev"], ALL_STATUSES)
    assert unknown.name == "in dev"
    assert unknown.suggestions[0] == "In Dev"


def test_trailing_space_is_unknown() -> None:
    (unknown,) = find_unknown_statuses(["To Dev "], ALL_STATUSES)
    assert unknown.suggestions[0] == "To Dev"


def test_nothing_similar_gives_no_suggestions() -> None:
    assert find_unknown_statuses(["Zzz"], ALL_STATUSES) == [UnknownStatus("Zzz", [])]


def test_suggestions_are_at_most_three_and_unique() -> None:
    known = ["Review A", "Review B", "Review C", "Review D"]
    (unknown,) = find_unknown_statuses(["Review"], known)
    assert len(unknown.suggestions) == 3
    assert len(set(unknown.suggestions)) == 3


def test_format_unknown_statuses() -> None:
    unknown = find_unknown_statuses(["ToDev", "Zzz"], ALL_STATUSES)
    assert format_unknown_statuses(unknown) == (
        'Jira: nieznane nazwy statusów: "ToDev" (najbliższe: "To Dev"); "Zzz" (brak podobnych)'
    )


def test_format_lists_several_suggestions_with_commas() -> None:
    text = format_unknown_statuses([UnknownStatus("X", ["A", "B"])])
    assert text.endswith('"X" (najbliższe: "A", "B")')


# --- parser ------------------------------------------------------------------------------


def test_parse_issues_maps_fields() -> None:
    (parsed,) = parse_issues([issue("DEMO-101", issuetype="Bug", project="DEMO")], SITE)
    assert parsed.key == "DEMO-101"
    assert parsed.summary == "Opis ticketu DEMO-101"
    assert parsed.status == "In Dev"
    assert parsed.type == "Bug"
    assert parsed.priority == "Medium"
    assert parsed.project == "DEMO"
    assert parsed.url == "https://demo.atlassian.net/browse/DEMO-101"


def test_priority_null_or_missing_is_none() -> None:
    missing = issue("DEMO-102")
    del missing["fields"]["priority"]
    first, second = parse_issues([issue("DEMO-101", priority=None), missing], SITE)
    assert first.priority is None
    assert second.priority is None


def test_updated_is_converted_to_warsaw_time() -> None:
    (parsed,) = parse_issues([issue("DEMO-101", updated="2026-09-29T10:21:00.000+0200")], SITE)
    assert parsed.updated_at.isoformat() == "2026-09-29T10:21:00+02:00"
    (utc,) = parse_issues([issue("DEMO-101", updated="2026-01-15T10:00:00.000+0000")], SITE)
    assert utc.updated_at.isoformat() == "2026-01-15T11:00:00+01:00"
    assert utc.updated_at.tzinfo is not None and utc.updated_at.utcoffset() == TZ.utcoffset(
        datetime(2026, 1, 15, 11)
    )


def test_missing_status_is_internal_without_response_text() -> None:
    broken = issue("DEMO-101", summary="SEKRET")
    del broken["fields"]["status"]
    with pytest.raises(SourceFailure) as info:
        parse_issues([broken], SITE)
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message == "Jira: nieoczekiwany kształt odpowiedzi (KeyError)"
    assert "SEKRET" not in info.value.message


@pytest.mark.parametrize(
    ("field", "value", "error"),
    [
        ("summary", 5, "TypeError"),
        ("updated", "SEKRET", "ValueError"),
        ("updated", "2026-09-29T10:21:00", "ValueError"),
        ("status", "SEKRET", "TypeError"),
    ],
)
def test_wrong_type_or_format_is_internal(field: str, value: object, error: str) -> None:
    broken = issue("DEMO-101")
    broken["fields"][field] = value
    with pytest.raises(SourceFailure) as info:
        parse_issues([broken], SITE)
    assert info.value.message == f"Jira: nieoczekiwany kształt odpowiedzi ({error})"
    assert "SEKRET" not in info.value.message


def test_non_dict_entry_is_internal() -> None:
    with pytest.raises(SourceFailure) as info:
        parse_issues(["SEKRET"], SITE)  # type: ignore[list-item]
    assert info.value.kind == ErrorKind.INTERNAL
    assert "SEKRET" not in info.value.message


# --- topic data --------------------------------------------------------------------------


def twenty_five() -> list[dict[str, Any]]:
    return [issue(f"DEMO-{n}", status="In Dev" if n <= 10 else "To Dev") for n in range(1, 26)]


def test_build_jira_data_trims_issues_but_counts_all() -> None:
    data = build_jira_data(parse_issues(twenty_five(), SITE), STATUSES, 20)
    assert len(data.issues) == 20
    assert [i.key for i in data.issues][:2] == ["DEMO-1", "DEMO-2"]
    assert data.counts == {"Draft": 0, "To Dev": 15, "In Dev": 10}
    assert list(data.counts) == ["Draft", "To Dev", "In Dev"]


def test_build_jira_data_adds_unexpected_status_names_after_configured_ones() -> None:
    issues = parse_issues([issue("DEMO-1", status="Zzz"), issue("DEMO-2", status="Draft")], SITE)
    assert build_jira_data(issues, STATUSES, 20).counts == {
        "Draft": 1,
        "To Dev": 0,
        "In Dev": 0,
        "Zzz": 1,
    }


# --- privacy when locked (Review Focus 4) --------------------------------------------------


def topic_state(data: JiraData) -> TopicState:
    return TopicState(
        status=TopicStatus.OK,
        updated_at=datetime(2026, 9, 29, 10, 0, tzinfo=TZ),
        data=data.model_dump(mode="json"),
    )


def test_locked_count_is_the_sum_of_counts_not_the_trimmed_list() -> None:
    data = build_jira_data(parse_issues(twenty_five(), SITE), STATUSES, 20)
    state = topic_state(data)
    assert len(state.data["issues"]) == 20  # type: ignore[index]
    shown = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
        "jira", state, active=False
    )
    assert shown.status == TopicStatus.REDACTED
    assert shown.data == {"count": 25}
    hidden = PrivacyGate(show_counts=False, policy=full_catalog().privacy()).project_topic(
        "jira", state, active=False
    )
    assert hidden.status == TopicStatus.REDACTED
    assert hidden.data is None


def test_active_state_passes_through() -> None:
    state = topic_state(build_jira_data(parse_issues(twenty_five(), SITE), STATUSES, 20))
    assert (
        PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_topic(
            "jira", state, active=True
        )
        is state
    )


def test_redacted_state_carries_no_content() -> None:
    secret = "SEKRET"
    raw = issue(secret, summary=secret, status=secret, project=secret)
    data = build_jira_data(parse_issues([raw], f"https://{secret}.example.invalid"), STATUSES, 20)
    assert data.counts[secret] == 1  # the status name is the `counts` key
    state = topic_state(data)
    assert secret in state.model_dump_json()
    for show_counts in (True, False):
        projected = PrivacyGate(
            show_counts=show_counts, policy=full_catalog().privacy()
        ).project_topic("jira", state, active=False)
        assert secret not in projected.model_dump_json()
        assert set(projected.model_dump()) == {"status", "updated_at", "error", "data"}
        assert projected.data in ({"count": 1}, None)


# --- source ------------------------------------------------------------------------------


@dataclass
class Rig:
    source: JiraSource
    events: EventBus
    subscription: EventSubscription
    seen: SeenStore


@pytest.fixture
async def http() -> AsyncIterator[httpx.AsyncClient]:
    async with httpx.AsyncClient() as client:
        yield client


def make_rig(http: httpx.AsyncClient, *, max_items: int = 20, **config: Any) -> Rig:
    events = EventBus(FakeClock())
    seen = SeenStore(Database(None))
    client = JiraClient(http, api_url=config.get("api_base") or SITE, credentials=CREDENTIALS)
    source = JiraSource(
        client, jira_config(**config), max_items=max_items, seen=seen, events=events
    )
    return Rig(source, events, events.subscribe(), seen)


def mock_jira(
    respx_mock: respx.MockRouter, issues: list[dict[str, Any]], names: list[str] | None = None
) -> tuple[respx.Route, respx.Route]:
    status = respx_mock.get(STATUS).mock(
        return_value=httpx.Response(200, json=status_list(names or ALL_STATUSES))
    )
    search = respx_mock.post(SEARCH).mock(
        return_value=httpx.Response(200, json=search_page(issues))
    )
    return status, search


async def new_items(rig: Rig) -> list[dict[str, Any]]:
    rig.events.emit("test.end", {})
    received: list[dict[str, Any]] = []
    while (event := await rig.subscription.next()).kind != "test.end":
        assert event.kind == "new_item"
        received.append(event.data)
    return received


async def test_interval_comes_from_config(http: httpx.AsyncClient) -> None:
    assert make_rig(http, interval_s=45).source.interval() == 45
    assert JiraSource.topic == "jira"


async def test_unknown_status_stops_before_any_search(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    status, search = mock_jira(respx_mock, [issue("DEMO-101")])
    rig = make_rig(http, statuses=["Draft", "ToDev"])
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.kind == ErrorKind.CONFIG
    assert '"ToDev" (najbliższe: "To Dev")' in info.value.message
    assert "SEKRET" not in info.value.message  # `description` from the /status response
    assert search.called is False
    assert status.call_count == 1


async def test_unknown_status_stops_the_source_under_supervisor(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    status, search = mock_jira(respx_mock, [issue("DEMO-101")])
    rig = make_rig(http, statuses=["Draft", "ToDev"])
    clock = FakeClock()
    store = StateStore(Database(None), clock)
    supervisor = Supervisor(store, EventBus(clock), clock, rand=lambda: 1.0)
    supervisor.add(rig.source)
    supervisor.start()
    try:
        await wait_until(
            lambda: (
                (state := store.get("jira")) is not None
                and state.error is not None
                and state.error.kind == ErrorKind.CONFIG
            )
        )
        tasks = list(supervisor._tasks)
        await asyncio.wait(tasks, timeout=2)
        assert all(task.done() for task in tasks)
        state = store.get("jira")
        assert state is not None and state.error is not None
        assert state.status == TopicStatus.ERROR
        assert "SEKRET" not in state.error.message
        assert status.call_count == 1
        assert search.called is False
    finally:
        await supervisor.stop()


async def test_validation_runs_once_after_success(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    status, search = mock_jira(respx_mock, [issue("DEMO-101")])
    rig = make_rig(http)
    await rig.source.poll()
    await rig.source.poll()
    assert status.call_count == 1
    assert search.call_count == 2


async def test_status_fetch_failure_is_retried_on_the_next_poll(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    status = respx_mock.get(STATUS).mock(
        side_effect=[
            httpx.Response(503, text="SEKRET"),
            httpx.Response(200, json=status_list(ALL_STATUSES)),
        ]
    )
    search = respx_mock.post(SEARCH).mock(return_value=httpx.Response(200, json=search_page([])))
    rig = make_rig(http)
    with pytest.raises(SourceFailure) as info:
        await rig.source.poll()
    assert info.value.kind == ErrorKind.NETWORK
    assert "SEKRET" not in info.value.message
    assert search.called is False
    await rig.source.poll()
    assert status.call_count == 2
    assert search.call_count == 1


async def test_auth_failure_on_status_fetch_is_auth(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(STATUS).mock(return_value=httpx.Response(401, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await make_rig(http).source.poll()
    assert info.value.kind == ErrorKind.AUTH


async def test_poll_returns_topic_data_with_gateway_search(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(GATEWAY + "/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(ALL_STATUSES))
    )
    respx_mock.post(GATEWAY + "/rest/api/3/search/jql").mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-101")]))
    )
    data = await make_rig(http, api_base=GATEWAY).source.poll()
    assert isinstance(data, JiraData)
    assert data.issues[0].url == "https://demo.atlassian.net/browse/DEMO-101"
    assert data.counts == {"Draft": 0, "To Dev": 0, "In Dev": 1}


async def test_search_failure_message_has_no_response_text(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    respx_mock.get(STATUS).mock(return_value=httpx.Response(200, json=status_list(ALL_STATUSES)))
    respx_mock.post(SEARCH).mock(return_value=httpx.Response(500, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await make_rig(http).source.poll()
    assert info.value.message == "Jira: HTTP 500"


async def test_first_poll_only_seeds_then_new_ticket_is_announced(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http)
    mock_jira(respx_mock, [issue("DEMO-101")])
    await rig.source.poll()
    assert await new_items(rig) == []
    respx_mock.post(SEARCH).mock(
        return_value=httpx.Response(
            200, json=search_page([issue("DEMO-102", summary="Nowy ticket"), issue("DEMO-101")])
        )
    )
    await rig.source.poll()
    assert await new_items(rig) == [{"topic": "jira", "id": "DEMO-102", "title": "Nowy ticket"}]


async def test_new_ticket_beyond_max_items_is_announced_too(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http, max_items=1)
    mock_jira(respx_mock, [issue("DEMO-101")])
    await rig.source.poll()
    await new_items(rig)
    mock_jira(respx_mock, [issue("DEMO-101"), issue("DEMO-102", summary="Poza listą")])
    data = await rig.source.poll()
    assert [i.key for i in data.issues] == ["DEMO-101"]  # type: ignore[attr-defined]
    assert await new_items(rig) == [{"topic": "jira", "id": "DEMO-102", "title": "Poza listą"}]


async def test_new_item_event_loses_content_when_locked(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http)
    mock_jira(respx_mock, [issue("DEMO-101")])
    await rig.source.poll()
    mock_jira(respx_mock, [issue("DEMO-101"), issue("DEMO-102", summary="SEKRET")])
    await rig.source.poll()
    rig.events.emit("test.end", {})
    event = await rig.subscription.next()
    assert event.kind == "new_item"
    projected = PrivacyGate(show_counts=True, policy=full_catalog().privacy()).project_event(
        event, active=False
    )
    assert projected.data == {"topic": "jira", "count": 1}


async def test_failed_poll_announces_nothing(
    respx_mock: respx.MockRouter, http: httpx.AsyncClient
) -> None:
    rig = make_rig(http)
    mock_jira(respx_mock, [issue("DEMO-101")])
    await rig.source.poll()
    broken = issue("DEMO-102")
    del broken["fields"]["status"]
    mock_jira(respx_mock, [issue("DEMO-101"), broken])
    with pytest.raises(SourceFailure):
        await rig.source.poll()
    assert await new_items(rig) == []


# The `JiraSearch` service


async def test_jira_search_service_parses_with_the_site(respx_mock: respx.MockRouter) -> None:
    respx_mock.post(SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-1")]))
    )
    async with httpx.AsyncClient() as http:
        service = JiraSearchService(JiraClient(http, api_url=SITE, credentials=CREDENTIALS), SITE)
        assert (service.available, service.site) == (True, SITE)
        (found,) = await service.search('key = "DEMO-1"')
    assert (found.key, found.url) == ("DEMO-1", f"{SITE}/browse/DEMO-1")


async def test_unavailable_jira_search_is_a_config_error() -> None:
    service = JiraSearchService(None, None)
    assert (service.available, service.site) == (False, None)
    with pytest.raises(SourceFailure) as info:
        await service.search("x")
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Jira: brak sekcji atlassian.jira w config.yaml"


async def test_jira_search_service_checks_status_names(respx_mock: respx.MockRouter) -> None:
    without_to_test = [name for name in ALL_STATUSES if name != "To Test"]
    respx_mock.get(f"{SITE}/rest/api/3/status").mock(
        return_value=httpx.Response(200, json=status_list(without_to_test))
    )
    async with httpx.AsyncClient() as http:
        service = JiraSearchService(JiraClient(http, api_url=SITE, credentials=CREDENTIALS), SITE)
        assert await service.check_statuses(["In Dev"]) is None
        problem = await service.check_statuses(["In Dev", "To Test"])
    assert problem == format_unknown_statuses(
        find_unknown_statuses(["In Dev", "To Test"], without_to_test)
    )
    assert problem is not None and problem.startswith('Jira: nieznane nazwy statusów: "To Test"')


async def test_unavailable_jira_search_cannot_check_statuses() -> None:
    with pytest.raises(SourceFailure) as info:
        await JiraSearchService(None, None).check_statuses(["In Dev"])
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Jira: brak sekcji atlassian.jira w config.yaml"
