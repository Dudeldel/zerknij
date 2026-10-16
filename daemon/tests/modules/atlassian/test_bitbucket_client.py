"""Bitbucket client: user uuid, PRs awaiting review with pagination (spec §7.5)."""

import base64

import httpx
import pytest
import respx

from tests.helpers.bitbucket_fixtures import (
    CREDENTIALS,
    MY_UUID,
    WORKSPACE,
    pr_page,
    pull_request,
    user_body,
)
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.modules.atlassian.bitbucket import (
    API,
    AUTH_HINT,
    MAX_PAGES,
    REVIEW_FIELDS,
    SERVICE,
    WEB,
    BitbucketClient,
    bbql_string,
    new_pr_url,
    pr_url,
)

PULLS = f"{API}/repositories/{WORKSPACE}/alpha/pullrequests"
QUERY = 'reviewers.uuid="{11111111-1111-1111-1111-111111111111}" AND state="OPEN"'


def test_constants() -> None:
    assert API == "https://api.bitbucket.org/2.0"
    assert WEB == "https://bitbucket.org"
    assert SERVICE == "Bitbucket"
    assert REVIEW_FIELDS == "+values.participants,+values.reviewers"
    assert (
        AUTH_HINT == "sprawdź atlassian.bitbucket w secrets.yaml (token API z zakresami Bitbucketa)"
    )


def test_bbql_string_quotes_and_escapes() -> None:
    assert bbql_string(MY_UUID) == '"{11111111-1111-1111-1111-111111111111}"'
    assert bbql_string('a"b') == '"a\\"b"'
    assert bbql_string("a\\b") == '"a\\\\b"'
    assert bbql_string('\\"') == '"\\\\\\""'


def test_pr_url() -> None:
    assert pr_url("demo-ws", "alpha", 7) == "https://bitbucket.org/demo-ws/alpha/pull-requests/7"


def test_new_pr_url_encodes_the_branch() -> None:
    assert new_pr_url("demo-ws", "alpha", "feature/DEMO-1-x") == (
        "https://bitbucket.org/demo-ws/alpha/pull-requests/new?source=feature%2FDEMO-1-x"
    )
    assert new_pr_url("demo-ws", "alpha", "a&b=c d").endswith("?source=a%26b%3Dc+d")


async def review_prs(repo: str = "alpha") -> list[dict[str, object]]:
    async with httpx.AsyncClient() as http:
        client = BitbucketClient(http, credentials=CREDENTIALS)
        return await client.review_prs(WORKSPACE, repo, MY_UUID)


async def test_user_uuid(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(200, json=user_body()))
    async with httpx.AsyncClient() as http:
        assert await BitbucketClient(http, credentials=CREDENTIALS).user_uuid() == MY_UUID
    expected = base64.b64encode(b"ktos@example.invalid:test-token-bb-123").decode()
    assert route.calls.last.request.headers["Authorization"] == f"Basic {expected}"


@pytest.mark.parametrize("body", [{}, {"uuid": 5}, {"uuid": None}, ["SEKRET"], "SEKRET"])
async def test_user_uuid_wrong_shape_is_internal(
    respx_mock: respx.MockRouter, body: object
) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(200, json=body))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await BitbucketClient(http, credentials=CREDENTIALS).user_uuid()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message.startswith("Bitbucket: nieoczekiwany kształt odpowiedzi (")
    assert "SEKRET" not in info.value.message


async def test_user_uuid_auth_error_has_hint(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(f"{API}/user").mock(return_value=httpx.Response(401, text="SEKRET"))
    async with httpx.AsyncClient() as http:
        with pytest.raises(SourceFailure) as info:
            await BitbucketClient(http, credentials=CREDENTIALS).user_uuid()
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == f"Bitbucket: HTTP 401, {AUTH_HINT}"


async def test_query_params_are_encoded_by_httpx(respx_mock: respx.MockRouter) -> None:
    """Review Focus 3: `+` in `fields` must go out as `%2B`, otherwise `participants` is missing."""
    route = respx_mock.get(PULLS).mock(return_value=httpx.Response(200, json=pr_page([])))
    assert await review_prs() == []
    request = route.calls.last.request
    assert "fields=%2Bvalues.participants%2C%2Bvalues.reviewers" in request.url.query.decode()
    assert request.url.params["fields"] == "+values.participants,+values.reviewers"
    assert request.url.params["q"] == QUERY
    assert request.url.params["pagelen"] == "50"


async def test_single_page_returns_values(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(PULLS).mock(
        return_value=httpx.Response(200, json=pr_page([pull_request(7), pull_request(8)]))
    )
    assert [pr["id"] for pr in await review_prs()] == [7, 8]


async def test_follows_next_exactly(respx_mock: respx.MockRouter) -> None:
    second = f"{PULLS}?page=2&q=abc&pagelen=50"
    route = respx_mock.get(PULLS).mock(
        side_effect=[
            httpx.Response(200, json=pr_page([pull_request(7)], next_url=second)),
            httpx.Response(200, json=pr_page([pull_request(8)])),
        ]
    )
    assert [pr["id"] for pr in await review_prs()] == [7, 8]
    first_request, second_request = (call.request for call in route.calls)
    assert first_request.url.params["fields"] == "+values.participants,+values.reviewers"
    assert str(second_request.url) == second


async def test_foreign_next_is_internal_and_never_requested(respx_mock: respx.MockRouter) -> None:
    """Review Focus 2: Basic auth must not be sent to a foreign host."""
    evil = respx_mock.get("https://evil.example/steal").mock(return_value=httpx.Response(200))
    respx_mock.get(PULLS).mock(
        return_value=httpx.Response(
            200, json=pr_page([pull_request(7)], next_url="https://evil.example/steal")
        )
    )
    with pytest.raises(SourceFailure) as info:
        await review_prs()
    assert info.value.kind == ErrorKind.INTERNAL
    assert "evil" not in info.value.message
    assert evil.called is False


async def test_stops_at_page_limit(respx_mock: respx.MockRouter) -> None:
    route = respx_mock.get(PULLS).mock(
        return_value=httpx.Response(
            200, json=pr_page([pull_request(7)], next_url=f"{PULLS}?page=2")
        )
    )
    assert len(await review_prs()) == MAX_PAGES
    assert route.call_count == MAX_PAGES


@pytest.mark.parametrize("body", [{}, {"values": "SEKRET"}, "SEKRET", {"values": None}])
async def test_unexpected_page_shape_is_internal(
    respx_mock: respx.MockRouter, body: object
) -> None:
    respx_mock.get(PULLS).mock(return_value=httpx.Response(200, json=body))
    with pytest.raises(SourceFailure) as info:
        await review_prs()
    assert info.value.kind == ErrorKind.INTERNAL
    assert info.value.message.startswith("Bitbucket: nieoczekiwany kształt odpowiedzi (")
    assert "SEKRET" not in info.value.message


async def test_error_messages_name_the_repo_and_hide_the_body(
    respx_mock: respx.MockRouter,
) -> None:
    respx_mock.get(PULLS).mock(return_value=httpx.Response(503, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await review_prs()
    assert info.value.kind == ErrorKind.NETWORK
    assert info.value.message == "Bitbucket demo-ws/alpha: HTTP 503"


async def test_404_is_config(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(PULLS).mock(return_value=httpx.Response(404, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await review_prs()
    assert info.value.kind == ErrorKind.CONFIG
    assert info.value.message == "Bitbucket demo-ws/alpha: HTTP 404"


async def test_401_has_auth_hint(respx_mock: respx.MockRouter) -> None:
    respx_mock.get(PULLS).mock(return_value=httpx.Response(401, text="SEKRET"))
    with pytest.raises(SourceFailure) as info:
        await review_prs()
    assert info.value.kind == ErrorKind.AUTH
    assert info.value.message == f"Bitbucket demo-ws/alpha: HTTP 401, {AUTH_HINT}"
