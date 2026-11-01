"""`standup` macro (spec §10.3): cutoff date, JQL, pushes, text and `StandupMacro`."""

import functools
import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime
from pathlib import Path
from typing import Any

import aiohttp
import httpx
import pytest
import respx
from structlog.testing import capture_logs

from tests.helpers.clock import PinnedClock
from tests.helpers.config import make_secrets
from tests.helpers.fake_dbus import export_desktop
from tests.helpers.jira_fixtures import CREDENTIALS, SITE, issue, jira_config, search_page
from tests.helpers.macros import macro_ids, start_macros
from tests.helpers.wait import wait_until
from tests.test_app import (
    AUTH,
    NO_BUS,
    make_daemon,
    receive_until,
    session_active,
    snapshot_with_session,
)
from zerknij.app import Daemon
from zerknij.contracts.atlassian import JiraSearch
from zerknij.core.clock import TZ
from zerknij.core.git import FIELD_SEP
from zerknij.modules.atlassian.config import BranchConfig
from zerknij.modules.atlassian.jira import JiraClient, JiraSearchService
from zerknij.modules.macros.config import MacroConfig, StandupConfig, Weekday
from zerknij.modules.macros.standup import (
    StandupCommit,
    StandupIssue,
    StandupMacro,
    StandupPush,
    commits_label,
    done_jql,
    in_progress_jql,
    parse_pushes,
    standup_since,
    standup_text,
    ticket_pattern,
)

pytestmark = pytest.mark.linux_only

REGEX = BranchConfig().pattern
SEARCH = SITE + "/rest/api/3/search/jql"
DEFAULT_DAYS: list[Weekday] = ["mon", "tue", "wed", "thu", "fri"]


class FixedClock:
    def __init__(self, now: datetime) -> None:
        self._now = now

    def now(self) -> datetime:
        return self._now

    def monotonic(self) -> float:
        return 0.0


def at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=TZ)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 10, 5), "2026-10-02T00:00:00+02:00"),
        (date(2026, 10, 6), "2026-10-05T00:00:00+02:00"),
        (date(2026, 10, 10), "2026-10-09T00:00:00+02:00"),
        (date(2026, 10, 11), "2026-10-09T00:00:00+02:00"),
        (date(2026, 10, 26), "2026-10-23T00:00:00+02:00"),
    ],
)
def test_standup_since_default_workdays(today: date, expected: str) -> None:
    assert standup_since(today, DEFAULT_DAYS).isoformat() == expected


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 10, 7), "2026-10-05"),
        (date(2026, 10, 8), "2026-10-07"),
        (date(2026, 10, 5), "2026-09-30"),
    ],
)
def test_standup_since_custom_workdays(today: date, expected: str) -> None:
    since = standup_since(today, ["mon", "wed"])
    assert since.date().isoformat() == expected
    assert (since.hour, since.minute, since.tzinfo) == (0, 0, TZ)


def test_standup_since_after_dst_change_uses_winter_offset() -> None:
    assert (
        standup_since(date(2026, 10, 27), DEFAULT_DAYS).isoformat() == "2026-10-26T00:00:00+01:00"
    )


def test_done_jql_is_literal() -> None:
    assert done_jql("In Dev", "To Test", at("2026-10-02")) == (
        'status CHANGED FROM "In Dev" TO "To Test" AFTER "2026/10/02 00:00" '
        "AND (assignee = currentUser() OR assignee WAS currentUser()) ORDER BY updated DESC"
    )


def test_done_jql_escapes_status_names() -> None:
    jql = done_jql('In "Dev"', "To\\Test", at("2026-10-02"))
    assert jql.startswith('status CHANGED FROM "In \\"Dev\\"" TO "To\\\\Test" AFTER ')


def test_in_progress_jql_escapes_quotes() -> None:
    assert in_progress_jql('In "Dev"') == ('assignee = currentUser() AND status = "In \\"Dev\\""')


def test_ticket_pattern_without_branch_info_is_the_atlassian_default() -> None:
    assert ticket_pattern(None) == REGEX

    class Branch:
        pattern = re.compile(r"^feature/([A-Z]+-\d+)")

        def ticket_from_branch(self, branch: str) -> str | None:
            return None

        def branch_actions(self) -> frozenset[str]:
            return frozenset()

    assert ticket_pattern(Branch()) is Branch.pattern


def line(sha: str, source: str, subject: str, when: str) -> str:
    return FIELD_SEP.join([sha, source, subject, when])


def test_parse_pushes_groups_and_sorts() -> None:
    raw = "\n".join(
        [
            line("a1", "refs/remotes/origin/DEMO-1-a", "Nowszy żółć", "2026-10-02T12:00:00+02:00"),
            line("b1", "origin/test/x", "Środkowy", "2026-10-03T08:00:00+02:00"),
            "zła linia bez separatorów",
            line("", "origin/DEMO-9", "Bez sha", "2026-10-02T12:00:00+02:00"),
            line("c1", "origin/DEMO-8", "Zła data", "wczoraj"),
            line("a2", "origin/DEMO-1-a", "x" * 200, "2026-10-02T09:00:00+02:00"),
        ]
    )
    pushes = parse_pushes(raw, repo="work", ticket_regex=REGEX)
    # The newest commit decides the order: `test/x` (10-03) before `DEMO-1-a` (10-02 12:00).
    assert [push.branch for push in pushes] == ["test/x", "DEMO-1-a"]
    assert pushes[0].ticket is None
    wf1 = pushes[1]
    assert (wf1.repo, wf1.ticket) == ("work", "DEMO-1")
    assert [commit.sha for commit in wf1.commits] == ["a1", "a2"]
    assert wf1.commits[0].subject == "Nowszy żółć"
    assert len(wf1.commits[1].subject) == 140


def test_parse_pushes_both_source_forms_give_one_branch() -> None:
    raw = "\n".join(
        [
            line("a", "refs/remotes/origin/DEMO-1-a", "A", "2026-10-02T12:00:00+02:00"),
            line("b", "origin/DEMO-1-a", "B", "2026-10-02T11:00:00+02:00"),
        ]
    )
    (push,) = parse_pushes(raw, repo="r", ticket_regex=REGEX)
    assert (push.branch, push.ticket, len(push.commits)) == ("DEMO-1-a", "DEMO-1", 2)


def test_parse_pushes_strips_only_the_first_origin() -> None:
    raw = line("a", "origin/feature/origin/x", "A", "2026-10-02T12:00:00+02:00")
    (push,) = parse_pushes(raw, repo="r", ticket_regex=REGEX)
    assert push.branch == "feature/origin/x"


@pytest.mark.parametrize("n", [2, 3, 4, 22, 24, 102])
def test_commits_label_plural_few(n: int) -> None:
    assert commits_label(n) == "commity"


@pytest.mark.parametrize("n", [0, 5, 11, 12, 13, 14, 21, 25, 112])
def test_commits_label_plural_many(n: int) -> None:
    assert commits_label(n) == "commitów"


def test_commits_label_one() -> None:
    assert commits_label(1) == "commit"


def commit_obj(subject: str) -> StandupCommit:
    return StandupCommit(sha="x", subject=subject, at=at("2026-10-02"))


EXAMPLE_TEXT = (
    "Standup (od pt 02.10)\n"
    "Zrobione (In Dev → To Test):\n"
    "• DEMO-40092 Lista filtrów zmiana reguły\n"
    "W toku (In Dev):\n"
    "• DEMO-40106 Błędny zapis\n"
    "Pushe:\n"
    "• DEMO-40076-zbiorcze: 3 commity (ostatni: „DEMO-40076: Scalenie”)\n"
    "Blokery: —"
)


def example_args() -> dict[str, Any]:
    return {
        "since": at("2026-10-02"),
        "from_status": "In Dev",
        "to_status": "To Test",
        "done": [StandupIssue(key="DEMO-40092", summary="Lista filtrów zmiana reguły", url="u")],
        "in_progress": [StandupIssue(key="DEMO-40106", summary="Błędny zapis", url="u")],
        "pushes": [
            StandupPush(
                repo="r",
                branch="DEMO-40076-zbiorcze",
                ticket="DEMO-40076",
                commits=[
                    commit_obj("DEMO-40076: Scalenie"),
                    commit_obj("DEMO-40076: b"),
                    commit_obj("DEMO-40076: c"),
                ],
            )
        ],
        "warnings": [],
    }


def test_standup_text_example() -> None:
    assert standup_text(**example_args()) == EXAMPLE_TEXT


def test_standup_text_empty_sections() -> None:
    args = example_args() | {"done": [], "in_progress": [], "pushes": []}
    assert standup_text(**args) == (
        "Standup (od pt 02.10)\n"
        "Zrobione (In Dev → To Test): —\n"
        "W toku (In Dev): —\n"
        "Pushe: —\n"
        "Blokery: —"
    )


def test_standup_text_warnings_at_the_end() -> None:
    args = example_args() | {"warnings": ["Jira: HTTP 503", "git fetch work: git: kod wyjścia 128"]}
    assert standup_text(**args) == (
        EXAMPLE_TEXT + "\nUwagi:\n• Jira: HTTP 503\n• git fetch work: git: kod wyjścia 128"
    )


def test_standup_text_truncates_items_to_60() -> None:
    args = example_args() | {
        "done": [StandupIssue(key="DEMO-1", summary="d" * 100, url="u")],
    }
    text = standup_text(**args)
    assert f"• DEMO-1 {'d' * 59}…" in text


# --- StandupMacro ---

NOW = at("2026-10-05T10:00:00")  # Monday: since = Fri 2026-10-02
DONE_JQL = done_jql("In Dev", "To Test", at("2026-10-02"))
PROGRESS_JQL = in_progress_jql("In Dev")


def config(tmp_path: Path, **overrides: Any) -> StandupConfig:
    values: dict[str, Any] = {
        "repos": [tmp_path / "brak-repo"],
        "author_email": "ja@example.invalid",
    }
    values.update(overrides)
    return StandupConfig(**values)


def macro(
    cfg: StandupConfig, *, jira: JiraSearch | None, http: httpx.AsyncClient | None = None
) -> StandupMacro:
    return StandupMacro(cfg, jira=jira, ticket_regex=REGEX, clock=FixedClock(NOW))


def test_macro_id_and_label(tmp_path: Path) -> None:
    # User decision 2026-10-06: label "Podsumowanie wczoraj", id unchanged.
    standup = macro(config(tmp_path), jira=None)
    assert (standup.id, standup.label) == ("standup", "Podsumowanie wczoraj")


def test_macro_look(tmp_path: Path) -> None:
    standup = macro(config(tmp_path), jira=None)
    assert (standup.icon, standup.color) == ("record_voice_over", "purple")


def jira_client(http: httpx.AsyncClient) -> JiraSearch:
    return JiraSearchService(JiraClient(http, api_url=SITE, credentials=CREDENTIALS), SITE)


def mock_search(router: respx.MockRouter, **by_jql: httpx.Response) -> respx.Route:
    def respond(request: httpx.Request) -> httpx.Response:
        jql = json.loads(request.content)["jql"]
        return by_jql[jql]

    return router.post(SEARCH).mock(side_effect=respond)


async def test_macro_reads_jira_with_both_queries(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    route = mock_search(
        respx_mock,
        **{
            DONE_JQL: httpx.Response(200, json=search_page([issue("DEMO-1", summary="Zrobione")])),
            PROGRESS_JQL: httpx.Response(
                200, json=search_page([issue("DEMO-2", summary="W toku")])
            ),
        },
    )
    async with httpx.AsyncClient() as http:
        outcome = await macro(config(tmp_path), jira=jira_client(http)).run()
    assert route.call_count == 2
    assert outcome.ok is True and outcome.error is None
    assert outcome.result is not None
    assert outcome.result["done"] == [
        {"key": "DEMO-1", "summary": "Zrobione", "url": f"{SITE}/browse/DEMO-1"}
    ]
    assert outcome.result["in_progress"][0]["url"] == f"{SITE}/browse/DEMO-2"
    assert outcome.result["since"] == "2026-10-02T00:00:00+02:00"
    # The config repo does not exist: the only warning.
    assert outcome.result["warnings"] == ["git brak-repo: brak repozytorium"]


async def test_jira_503_gives_partial_result(respx_mock: respx.MockRouter, tmp_path: Path) -> None:
    respx_mock.post(SEARCH).mock(return_value=httpx.Response(503))
    cfg = config(tmp_path, repos=[tmp_path])  # directory without a repo: skipped below
    async with httpx.AsyncClient() as http:
        outcome = await macro(cfg, jira=jira_client(http)).run()
    assert outcome.ok is True
    assert outcome.result is not None
    assert outcome.result["done"] == [] and outcome.result["in_progress"] == []
    assert outcome.result["warnings"][0] == "Jira: HTTP 503"
    assert outcome.result["warnings"].count("Jira: HTTP 503") == 1
    assert outcome.result["text"].endswith(
        "Uwagi:\n• Jira: HTTP 503\n" + "\n".join(f"• {w}" for w in outcome.result["warnings"][1:])
    )


async def test_one_failing_query_keeps_the_other(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    mock_search(
        respx_mock,
        **{
            DONE_JQL: httpx.Response(503),
            PROGRESS_JQL: httpx.Response(200, json=search_page([issue("DEMO-2")])),
        },
    )
    async with httpx.AsyncClient() as http:
        outcome = await macro(config(tmp_path), jira=jira_client(http)).run()
    assert outcome.result is not None
    assert outcome.result["done"] == []
    assert [item["key"] for item in outcome.result["in_progress"]] == ["DEMO-2"]
    assert outcome.result["warnings"][0] == "Jira: HTTP 503"


async def test_unavailable_jira_search_warns(tmp_path: Path) -> None:
    outcome = await macro(config(tmp_path), jira=JiraSearchService(None, None)).run()
    assert outcome.ok is True and outcome.result is not None
    assert outcome.result["warnings"].count("Jira: brak sekcji atlassian.jira w config.yaml") == 1
    assert outcome.result["done"] == [] and outcome.result["in_progress"] == []


async def test_without_jira_warns(tmp_path: Path) -> None:
    outcome = await macro(config(tmp_path), jira=None).run()
    assert outcome.ok is True and outcome.result is not None
    assert outcome.result["warnings"][0] == "Jira: brak sekcji atlassian.jira w config.yaml"
    assert outcome.result["warnings"].count("Jira: brak sekcji atlassian.jira w config.yaml") == 1
    assert outcome.result["done"] == []


async def test_secret_summary_stays_out_of_logs(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    respx_mock.post(SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-1", summary="SEKRET")]))
    )
    with capture_logs() as logs:
        async with httpx.AsyncClient() as http:
            outcome = await macro(config(tmp_path), jira=jira_client(http)).run()
    assert outcome.result is not None
    assert "SEKRET" in outcome.result["text"]  # the content is in the result but not in the logs
    assert any(entry["event"] == "standup_done" for entry in logs)
    assert "SEKRET" not in repr(logs)


GIT_ENV_BASE = {
    "GIT_AUTHOR_DATE": "2026-10-02T09:00:00+02:00",
    "GIT_COMMITTER_DATE": "2026-10-02T09:00:00+02:00",
    "GIT_AUTHOR_NAME": "A",
    "GIT_AUTHOR_EMAIL": "ja@example.invalid",
    "GIT_COMMITTER_NAME": "A",
    "GIT_COMMITTER_EMAIL": "ja@example.invalid",
}


def make_work_repo(tmp_path: Path, subject: str) -> tuple[Path, Path]:
    """`(origin.git, work)`: branch `DEMO-7-x` with one commit after `since`, pushed to origin."""
    origin = tmp_path / "origin.git"
    work = tmp_path / "work"
    subprocess.run(
        ["git", "init", "--bare", "-b", "master", str(origin)], check=True, capture_output=True
    )
    work.mkdir()
    env = {**GIT_ENV_BASE, "PATH": os.environ["PATH"], "HOME": str(tmp_path)}
    for args in (
        ["init", "-b", "DEMO-7-x"],
        ["remote", "add", "origin", str(origin)],
        ["commit", "--allow-empty", "-m", subject],
        ["push", "origin", "DEMO-7-x"],
    ):
        subprocess.run(["git", "-C", str(work), *args], check=True, capture_output=True, env=env)
    return origin, work


async def test_macro_with_real_git_repo(respx_mock: respx.MockRouter, tmp_path: Path) -> None:
    _, work = make_work_repo(tmp_path, "DEMO-7: coś")
    respx_mock.post(SEARCH).mock(return_value=httpx.Response(200, json=search_page([])))
    async with httpx.AsyncClient() as http:
        outcome = await macro(config(tmp_path, repos=[work]), jira=jira_client(http)).run()
    assert outcome.result is not None
    assert outcome.result["warnings"] == []
    (push,) = outcome.result["pushes"]
    assert (push["repo"], push["branch"], push["ticket"]) == ("work", "DEMO-7-x", "DEMO-7")
    assert "DEMO-7-x: 1 commit (ostatni: „DEMO-7: coś”)" in outcome.result["text"]


async def test_missing_origin_warns_and_keeps_local_pushes(
    respx_mock: respx.MockRouter, tmp_path: Path
) -> None:
    origin, work = make_work_repo(tmp_path, "DEMO-7: lokalny")
    shutil.rmtree(origin)
    respx_mock.post(SEARCH).mock(return_value=httpx.Response(200, json=search_page([])))
    async with httpx.AsyncClient() as http:
        outcome = await macro(config(tmp_path, repos=[work]), jira=jira_client(http)).run()
    assert outcome.result is not None
    assert outcome.result["warnings"][0].startswith("git fetch work: git: kod wyjścia")
    assert [push["branch"] for push in outcome.result["pushes"]] == ["DEMO-7-x"]


# --- Daemon ---


def macro_finished(message: dict[str, Any]) -> bool:
    return message["type"] == "event" and message["kind"] == "macro.finished"


def standup_daemon(private_bus: str, tmp_path: Path, repos: list[Path]) -> Daemon:
    return make_daemon(
        private_bus,
        tmp_path / "state.db",
        jira=jira_config(),
        standup=StandupConfig(repos=repos, author_email="ja@example.invalid"),
        macros=[OTHER],
        secrets=make_secrets(jira=CREDENTIALS),
        clock=PinnedClock(NOW),
    )


OTHER = MacroConfig.model_validate(
    {"id": "inne", "label": "Inne", "steps": [{"wait": {"seconds": 0.01}}]}
)


async def test_daemon_registers_standup_after_config_macros(tmp_path: Path) -> None:
    daemon = standup_daemon(NO_BUS, tmp_path, [tmp_path / "brak"])
    try:
        start_macros(daemon)
        assert macro_ids(daemon) == ["inne", "standup", "branch.open_ticket", "settings.open"]
    finally:
        await daemon.stop()


async def test_daemon_without_standup_section_has_no_standup(tmp_path: Path) -> None:
    daemon = make_daemon(NO_BUS, tmp_path / "state.db")
    try:
        start_macros(daemon)
        assert "standup" not in macro_ids(daemon)
    finally:
        await daemon.stop()


async def test_daemon_macro_run_standup_over_http(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    respx_mock.post(SEARCH).mock(
        return_value=httpx.Response(200, json=search_page([issue("DEMO-1", summary="Opis")]))
    )
    _, work = make_work_repo(tmp_path, "DEMO-7: coś")
    desktop = await export_desktop(private_bus)
    daemon = standup_daemon(private_bus, tmp_path, [work])
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        url = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with aiohttp.ClientSession(headers=AUTH) as http:
            response = await http.post(f"{url}/api/v1/actions/macro.run", json={"id": "standup"})
            assert response.status == 200
            body = await response.json()
        result = body["result"]
        assert set(result) == {"since", "done", "in_progress", "pushes", "warnings", "text"}
        assert result["done"][0]["key"] == "DEMO-1"
        assert result["pushes"][0]["branch"] == "DEMO-7-x"
        assert result["warnings"] == []
    finally:
        await daemon.stop()
        desktop.bus.disconnect()


async def test_daemon_standup_finished_after_lock_has_only_id_and_ok(
    private_bus: str, tmp_path: Path, respx_mock: respx.MockRouter
) -> None:
    desktop = await export_desktop(private_bus)
    assert desktop.session is not None
    daemon = standup_daemon(private_bus, tmp_path, [tmp_path / "brak"])

    async def lock_then_answer(request: httpx.Request) -> httpx.Response:
        # Lock during the Jira query: the macro finishes with the session already locked.
        assert desktop.session is not None
        desktop.session.set_locked(True)
        await wait_until(lambda: not session_active(daemon), timeout=3)
        return httpx.Response(200, json=search_page([issue("DEMO-1", summary="SEKRET")]))

    respx_mock.post(SEARCH).mock(side_effect=lock_then_answer)
    await daemon.start()
    try:
        await wait_until(functools.partial(session_active, daemon), timeout=3)
        url = f"http://127.0.0.1:{daemon.server.bound_port}"
        async with (
            aiohttp.ClientSession(headers=AUTH) as http,
            http.ws_connect(f"{url}/api/v1/ws") as ws,
        ):
            await ws.receive_json(timeout=3)
            await receive_until(ws, snapshot_with_session("active"))
            await ws.send_json(
                {
                    "v": 1,
                    "type": "action",
                    "id": "a1",
                    "name": "macro.run",
                    "params": {"id": "standup"},
                }
            )
            event = await receive_until(ws, macro_finished)
        assert event["data"] == {"id": "standup", "ok": True}
    finally:
        await daemon.stop()
        desktop.bus.disconnect()
