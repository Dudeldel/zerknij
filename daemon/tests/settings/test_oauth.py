"""The `oauth` wizard step: `start`, the cookie-less callback and `result` (S15, plan note 8)."""

import logging
import re
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest

from tests.helpers.sample_modules import SampleWizard, wizard_module
from tests.settings.conftest import Api, OpenApi
from tests.settings.test_access import Reply
from tests.settings.test_wizard_api import call, line
from zerknij.i18n import core_catalog
from zerknij.settings.wizard import MAX_PENDING_OAUTH, OAUTH_TTL_S

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


CALLBACK = "/settings/oauth/callback"
MARKER = "zz-oauth-code-91ab"
EXPIRED = core_catalog("pl")["wizard.oauth_expired"]
BACK = core_catalog("pl")["wizard.back_to_panel"]
# What a browser sends on the redirect from the provider: no cookie, no Origin, cross-site.
REDIRECTED = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"}


@pytest.fixture
def wizard() -> SampleWizard:
    return SampleWizard()


@pytest.fixture
async def api(open_api: OpenApi, wizard: SampleWizard, config_dir: Path) -> Api:
    return await open_api(modules=[wizard_module(wizard)], sample={})


async def start(api: Api, **body: object) -> str:
    """Starts the consent step; returns the `state` of the authorization URL."""
    reply = await call(api, "consent", "start", **body)  # type: ignore[arg-type]
    assert reply.status == 200, reply.text
    url = reply.json()["url"]
    return parse_qs(urlsplit(url).query)["state"][0]


async def callback(api: Api, query: str) -> Reply:
    return await api.panel.request("GET", f"{CALLBACK}?{query}", headers=REDIRECTED)


async def result(api: Api) -> object:
    reply = await call(api, "consent", "result")
    assert reply.status == 200, reply.text
    return reply.json()


DONE = {
    "status": "done",
    "outcome": {
        "ok": True,
        "lines": [line("sample.setup.consent.title", True, "sample.setup.consent.ok")],
        "draft": {"signed_in": True},
        "values": [],
    },
}
PENDING = {"status": "pending", "outcome": None}


async def test_start_returns_url_with_state_and_redirect_uri(api: Api) -> None:
    reply = await call(api, "consent", "start")
    body = reply.json()
    assert set(body) == {"ok", "url"} and body["ok"] is True
    query = parse_qs(urlsplit(body["url"]).query)
    (state,) = query["state"]
    assert re.fullmatch(r"[A-Za-z0-9_-]{43}", state)  # 32 random bytes
    assert query["redirect_uri"] == [f"http://127.0.0.1:{api.panel.port}{CALLBACK}"]
    assert await start(api) != state


async def test_callback_without_cookie_uses_state(api: Api, wizard: SampleWizard) -> None:
    state = await start(api, draft={"level": 7}, draft_secrets={"token": "typed"})
    assert await result(api) == PENDING
    reply = await callback(api, f"state={state}&code=abc&scope=x")
    assert reply.status == 200
    assert wizard.finished == [({"verifier": "v-1"}, {"state": state, "code": "abc", "scope": "x"})]
    # `finish` gets the context the step started with.
    (started,) = wizard.contexts("consent")
    (finished,) = wizard.contexts("consent_finish")
    assert finished is started
    assert finished.draft == {"level": 7}
    assert finished.draft_secrets == {"token": "typed"}
    assert await result(api) == DONE
    assert await result(api) == PENDING  # delivered once


async def test_state_single_use_and_expiry(api: Api, wizard: SampleWizard) -> None:
    state = await start(api)
    assert (await callback(api, f"state={state}&code=abc")).status == 200
    replay = await callback(api, f"state={state}&code=abc")
    assert replay.status == 400
    assert EXPIRED in replay.text
    assert len(wizard.finished) == 1
    late = await start(api)
    api.panel.clock.advance(OAUTH_TTL_S + 1)
    assert (await callback(api, f"state={late}&code=abc")).status == 400
    in_time = await start(api)
    api.panel.clock.advance(OAUTH_TTL_S - 1)
    assert (await callback(api, f"state={in_time}&code=abc")).status == 200
    assert len(wizard.finished) == 2


async def test_unknown_state_page(api: Api, wizard: SampleWizard) -> None:
    state = await start(api)
    for query in (
        "code=abc",
        "state=&code=abc",
        f"state={state[:-1]}&code=abc",
        f"state={state}x&code=abc",
        f"state={state}&state={state}&code=abc",
        f"state={quote('ą' * 10)}",
        "state=" + "a" * 5000,
    ):
        reply = await callback(api, query)
        assert reply.status == 400, query
        assert EXPIRED in reply.text
        assert '<a href="/settings/">' in reply.text and BACK in reply.text
        assert "<script" not in reply.text.lower()
    assert wizard.finished == []
    # The real state still works: a forged one did not use it up.
    assert (await callback(api, f"state={state}&code=abc")).status == 200


async def test_error_parameter_gives_denied(api: Api, wizard: SampleWizard) -> None:
    state = await start(api)
    reply = await callback(api, f"state={state}&error=access_denied")
    assert reply.status == 200
    assert wizard.finished == []
    assert await result(api) == {
        "status": "done",
        "outcome": {
            "ok": False,
            "lines": [line("sample.setup.consent.title", False, "check.oauth_denied")],
            "draft": {},
            "values": [],
        },
    }


async def test_finish_failure_gives_a_constant_line(
    api: Api, wizard: SampleWizard, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    wizard.errors["consent_finish"] = RuntimeError(MARKER)
    state = await start(api)
    assert (await callback(api, f"state={state}&code={MARKER}")).status == 200
    body = await result(api)
    assert body == {
        "status": "done",
        "outcome": {
            "ok": False,
            "lines": [
                line(
                    "sample.setup.consent.title", False, "check.setup_failed", error="RuntimeError"
                )
            ],
            "draft": {},
            "values": [],
        },
    }
    assert MARKER not in repr(api.logs)
    assert MARKER not in caplog.text


async def test_start_failure(api: Api, wizard: SampleWizard) -> None:
    wizard.errors["consent"] = ValueError("nope")
    reply = await call(api, "consent", "start")
    assert reply.json() == {
        "ok": False,
        "lines": [
            line("sample.setup.consent.title", False, "check.setup_failed", error="ValueError")
        ],
    }


async def test_result_only_for_the_starting_session(api: Api) -> None:
    other_cookie, other_header = await api.panel.session()
    other = Api(api.panel, other_cookie, other_header, api.logs)
    state = await start(api)
    assert (await callback(api, f"state={state}&code=abc")).status == 200
    assert await result(other) == PENDING
    assert await result(api) == DONE
    # Nor can the other session see a pending start of this one.
    await start(api)
    assert await result(other) == PENDING


async def test_callback_page_has_no_script_and_refreshes(api: Api) -> None:
    state = await start(api)
    reply = await callback(api, f"state={state}&code=abc")
    target = "/settings/#/setup/sample"
    assert f'<meta http-equiv="refresh" content="0; url={target}">' in reply.text
    assert f'<a href="{target}">{BACK}</a>' in reply.text
    assert "<script" not in reply.text.lower()
    assert "abc" not in reply.text and state not in reply.text
    assert "script-src" in reply.headers["Content-Security-Policy"]
    assert reply.headers["Referrer-Policy"] == "no-referrer"
    assert reply.headers["Cache-Control"] == "no-store"
    assert "Set-Cookie" not in reply.headers


async def test_head_does_not_use_up_the_state(api: Api, wizard: SampleWizard) -> None:
    state = await start(api)
    reply = await api.panel.request(
        "HEAD", f"{CALLBACK}?state={state}&code=abc", headers=REDIRECTED
    )
    # Not the callback (another route refuses it): `finish` does not run.
    assert reply.status >= 400
    assert wizard.finished == []
    assert (await callback(api, f"state={state}&code=abc")).status == 200


async def test_callback_still_checks_host(api: Api) -> None:
    state = await start(api)
    url = f"http://{api.panel.own}{CALLBACK}?state={state}&code=abc"
    async with api.panel.http.get(url, headers={"Host": "evil.example"}) as reply:
        assert reply.status == 403
    assert (await callback(api, f"state={state}&code=abc")).status == 200


async def test_pending_entries_capped(api: Api, wizard: SampleWizard) -> None:
    assert MAX_PENDING_OAUTH == 4
    other_cookie, other_header = await api.panel.session()
    other = Api(api.panel, other_cookie, other_header, api.logs)
    kept = await start(other)
    states = [await start(api) for _ in range(MAX_PENDING_OAUTH + 6)]
    for state in states[:-MAX_PENDING_OAUTH]:
        assert (await callback(api, f"state={state}&code=abc")).status == 400
    for state in states[-MAX_PENDING_OAUTH:]:
        assert (await callback(api, f"state={state}&code=abc")).status == 200
    # Another session's entry survives the flood.
    assert (await callback(api, f"state={kept}&code=abc")).status == 200


async def test_code_and_state_never_logged(
    api: Api, wizard: SampleWizard, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    state = await start(api)
    reply = await callback(api, f"state={state}&code={MARKER}")
    assert MARKER not in reply.text
    assert (await result(api))["status"] == "done"  # type: ignore[index]
    for text in (repr(api.logs), caplog.text):
        assert MARKER not in text
        assert state not in text
