import json
import re
import stat
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from tests.helpers.google import EMAIL, OLD_TOKEN, token_info
from zerknij.core.errors import SourceFailure
from zerknij.core.topics import ErrorKind
from zerknij.devtools import chat_recording
from zerknij.devtools.chat_recording import anonymize, main, record, select_spaces
from zerknij.logging_setup import masker
from zerknij.modules.google.auth import SCOPES_CHAT, SCOPES_IDENTITY, write_token_file
from zerknij.platform import private_files

TOKEN = "ya29.ATRAPA-TOKEN-chat"
SUB = "111222333444"
SECRET_BODY = "SEKRET-TRESC-BLEDU"
LAST_READ_9 = "2026-09-30T09:59:00.123456789Z"
REPO = Path(chat_recording.__file__).resolve().parents[3]
NOW = datetime(2026, 10, 1, 12, 0, 30, 123456, tzinfo=UTC)
# Now − chat.lookback_days (default 7), as in the source from task 5.
LOOKBACK_7 = 'createTime > "2026-09-24T12:00:30Z"'

CONFIG = f"""
google:
  accounts:
    work: {{email: {EMAIL}}}
chat: {{}}
"""

SPACES = [
    {
        "name": "spaces/AAAAzespol",
        "displayName": "Zespół Fakturowania Kowalskiego",
        "spaceType": "SPACE",
        "lastActiveTime": "2026-09-30T12:00:00+02:00",
    },
    {
        "name": "spaces/AAAAstara",
        "displayName": "Stara przestrzeń Nowaka",
        "spaceType": "SPACE",
        "lastActiveTime": "2026-09-30T09:00:00Z",
    },
    {
        "name": "spaces/AAAAdmJan",
        "displayName": "",
        "spaceType": "DIRECT_MESSAGE",
        "lastActiveTime": "2026-09-30T08:00:00.123456Z",
    },
    {
        "name": "spaces/AAAAgrupa",
        "spaceType": "GROUP_CHAT",
        "lastActiveTime": "2026-09-29T08:00:00Z",
    },
]

READSTATES: dict[str, dict[str, Any]] = {
    "AAAAzespol": {
        "name": "users/me/spaces/AAAAzespol/spaceReadState",
        "lastReadTime": LAST_READ_9,
    },
    "AAAAstara": {
        "name": "users/me/spaces/AAAAstara/spaceReadState",
        "lastReadTime": "2026-09-30T08:59:00Z",
    },
    "AAAAdmJan": {
        "name": "users/me/spaces/AAAAdmJan/spaceReadState",
        "lastReadTime": "2026-09-30T07:00:00Z",
    },
    # No `lastReadTime`: conversation never read.
    "AAAAgrupa": {"name": "users/me/spaces/AAAAgrupa/spaceReadState"},
}


def message(
    space: str,
    msg_id: str,
    sender: str,
    sender_name: str,
    created: str,
    text: str,
) -> dict[str, Any]:
    return {
        "name": f"spaces/{space}/messages/{msg_id}.{msg_id}",
        "sender": {"name": sender, "displayName": sender_name, "type": "HUMAN"},
        "createTime": created,
        "text": text,
        "formattedText": f"*{text}*",
        "argumentText": "",
        "thread": {"name": f"spaces/{space}/threads/Watek{msg_id}"},
        "space": {"name": f"spaces/{space}"},
        "annotations": [
            {
                "type": "USER_MENTION",
                "startIndex": 0,
                "length": 4,
                "userMention": {
                    "user": {"name": "users/333", "displayName": "Anna Nowak", "type": "HUMAN"},
                    "type": "MENTION",
                },
            }
        ],
        # Fields outside the allowlist, an enum with content and a resource of an unknown
        # collection.
        "privateNote": "Tajne PESEL 90010112345",
        "cardsV2": [{"cardId": f"karta-{msg_id}", "card": {"header": {"type": f"Typ {text}"}}}],
        "attachment": [
            {
                "name": f"spaces/{space}/messages/{msg_id}/attachments/Zal{msg_id}",
                "source": "DRIVE_FILE",
            }
        ],
    }


OLD_MSG = message(
    "AAAAzespol", "MsgStara", "users/222", "Jan Kowalski", "2026-09-30T09:58:00.5Z", "Stara faktura"
)
NEW_MSG = message(
    "AAAAzespol",
    "MsgNowa",
    "users/222",
    "Jan Kowalski",
    "2026-09-30T10:00:00.000000001Z",
    "Faktura dla Kowalskiego gotowa",
)
OWN_MSG = message(
    "AAAAdmJan", "MsgMoja", f"users/{SUB}", "", "2026-09-30T07:30:00Z", "Odpowiedź Anny"
)
DM_MSG = message(
    "AAAAdmJan", "MsgJan", "users/222", "", "2026-09-30T08:00:00Z", "Cześć, tu Jan z Firmy"
)
GROUP_MSG = message(
    "AAAAgrupa", "MsgGrupa", "users/444", "Ewa Zielińska", "2026-09-29T08:00:00Z", "Grupa pyta"
)

UNREAD: dict[str, dict[str, Any]] = {
    "AAAAzespol": {"messages": [NEW_MSG]},
    "AAAAstara": {},
    "AAAAdmJan": {"messages": [DM_MSG, OWN_MSG]},
    "AAAAgrupa": {"messages": [GROUP_MSG]},
}
RECENT: dict[str, dict[str, Any]] = {
    "AAAAzespol": {"messages": [NEW_MSG, OLD_MSG]},
    "AAAAstara": {},
    "AAAAdmJan": {"messages": [DM_MSG, OWN_MSG]},
    "AAAAgrupa": {"messages": [GROUP_MSG]},
}


def membership(space: str, user: str, name: str, email: str) -> dict[str, Any]:
    return {
        "name": f"spaces/{space}/members/{user}",
        "state": "JOINED",
        "role": "ROLE_MEMBER",
        "member": {
            "name": f"users/{user}",
            "displayName": name,
            "type": "HUMAN",
            "email": email,
        },
        "createTime": "2026-09-01T10:00:00.000Z",
    }


MEMBERS: dict[str, dict[str, Any]] = {
    "AAAAzespol": {
        "memberships": [
            membership("AAAAzespol", "222", "Jan Kowalski", "jan.kowalski@firma.example"),
            membership("AAAAzespol", SUB, "Anna Nowak", "anna.nowak@firma.example"),
            membership("AAAAzespol", "555", "", "bez.nazwy@firma.example"),
        ]
    },
    "AAAAstara": {
        "memberships": [membership("AAAAstara", "222", "Jan Kowalski", "jk@firma.example")]
    },
    "AAAAgrupa": {
        "memberships": [
            membership("AAAAgrupa", "444", "Ewa Zielińska", "ewa@firma.example"),
            membership("AAAAgrupa", "222", "Jan Kowalski", "jan.kowalski@firma.example"),
        ]
    },
}


def google_error(code: int, status: str, reason: str) -> dict[str, Any]:
    return {
        "error": {
            "code": code,
            "message": f"{SECRET_BODY} komunikat serwera",
            "status": status,
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
                    "reason": reason,
                    "metadata": {"space": SECRET_BODY},
                }
            ],
        }
    }


class FakeChat:
    """Chat API stand-in: responses by path and parameters, records all requests."""

    def __init__(
        self,
        *,
        desc_ok: bool = True,
        token: str = TOKEN,
        readstate_404: frozenset[str] = frozenset(),
        unread_403: frozenset[str] = frozenset(),
    ) -> None:
        self.desc_ok = desc_ok
        self.token = token
        self.readstate_404 = readstate_404
        self.unread_403 = unread_403
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.headers["Authorization"] == f"Bearer {self.token}"
        path = request.url.path
        params = dict(request.url.params)
        if path == "/v1/spaces":
            return httpx.Response(200, json={"spaces": SPACES})
        if match := re.fullmatch(r"/v1/users/me/spaces/([^/]+)/spaceReadState", path):
            if match[1] in self.readstate_404:
                return httpx.Response(404, json=google_error(404, "NOT_FOUND", "notFound"))
            return httpx.Response(200, json=READSTATES[match[1]])
        if match := re.fullmatch(r"/v1/spaces/([^/]+)/messages", path):
            if params["orderBy"] == "createTime desc" and not self.desc_ok:
                return httpx.Response(400, json=google_error(400, "INVALID_ARGUMENT", "badRequest"))
            if params["pageSize"] == "25":
                if match[1] in self.unread_403:
                    return httpx.Response(
                        403, json=google_error(403, "PERMISSION_DENIED", "forbidden")
                    )
                return httpx.Response(200, json=UNREAD[match[1]])
            return httpx.Response(200, json=RECENT[match[1]])
        if match := re.fullmatch(r"/v1/spaces/([^/]+)/members", path):
            if match[1] == "AAAAdmJan":
                return httpx.Response(
                    403,
                    json=google_error(403, "PERMISSION_DENIED", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"),
                )
            return httpx.Response(200, json=MEMBERS[match[1]])
        return httpx.Response(404, json=google_error(404, "NOT_FOUND", "notFound"))

    def calls(self) -> list[tuple[str, dict[str, str]]]:
        return [(r.url.path, dict(r.url.params)) for r in self.requests]


class FakeAccount:
    """`GoogleAccount` stand-in for `google_request`."""

    name = "work"
    sub = SUB

    def __init__(self, error: SourceFailure | None = None) -> None:
        self.error = error
        self.scopes: list[tuple[str, ...]] = []

    async def access_token(self, scopes: Any) -> str:
        self.scopes.append(tuple(scopes))
        if self.error is not None:
            raise self.error
        return TOKEN

    def invalidate(self) -> None:
        pass


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "config"
    directory.mkdir()
    (directory / "config.yaml").write_text(CONFIG, encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(directory))
    return directory


@pytest.fixture(autouse=True)
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "projekt"
    root.mkdir()
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    return root


async def run_record(
    respx_mock: respx.MockRouter,
    out: Path,
    project: Path,
    *,
    spaces: int = 6,
    **fake_options: Any,
) -> tuple[int, FakeChat]:
    fake = FakeChat(**fake_options)
    respx_mock.route(host="chat.googleapis.com").mock(side_effect=fake)
    code = await record(out, spaces, project_root=project, account=FakeAccount(), now=lambda: NOW)
    return code, fake


def read_dir(directory: Path) -> dict[str, Any]:
    return {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(directory.iterdir())
    }


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def symlink(link: Path, target: Path) -> Path:
    link.symlink_to(target)
    return link


def expected_files(count: int) -> set[str]:
    names = {"me.json", "spaces.json", "summary.json"}
    for i in range(1, count + 1):
        names |= {f"space-{i}-{kind}.json" for kind in ("readstate", "unread", "recent", "members")}
    return names


# --- record ---


@pytest.mark.linux_only  # directory and file modes
async def test_record_writes_private_files(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    out = tmp_path / "nagrania" / "glebiej" / "chat"
    code, _ = await run_record(respx_mock, out, project)
    assert code == 0
    assert {p.name for p in out.iterdir()} == expected_files(4)
    for directory in (out, out.parent, out.parent.parent):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    for path in out.iterdir():
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    files = read_dir(out)
    assert files["me.json"] == {"user": f"users/{SUB}"}
    assert files["spaces.json"] == {"spaces": SPACES}
    # Order by lastActiveTime descending (timezone offset accounted for).
    assert files["space-1-readstate.json"] == READSTATES["AAAAzespol"]
    assert files["space-2-readstate.json"] == READSTATES["AAAAstara"]
    assert files["space-3-readstate.json"] == READSTATES["AAAAdmJan"]
    assert files["space-4-readstate.json"] == READSTATES["AAAAgrupa"]
    assert files["space-1-recent.json"] == RECENT["AAAAzespol"]


@pytest.mark.windows_only
async def test_record_writes_owner_only_files(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    out = tmp_path / "nagrania" / "glebiej" / "chat"
    code, _ = await run_record(respx_mock, out, project)
    assert code == 0
    assert {p.name for p in out.iterdir()} == expected_files(4)
    for path in (out, out.parent, out.parent.parent, *out.iterdir()):
        assert private_files.is_private(path), path


async def test_record_sends_exact_params(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    code, fake = await run_record(respx_mock, tmp_path / "chat", project, spaces=3)
    assert code == 0
    unread = {"orderBy": "createTime desc", "pageSize": "25"}
    recent = {"orderBy": "createTime desc", "pageSize": "10"}
    members = {"pageSize": "1000"}
    assert fake.calls() == [
        (
            "/v1/spaces",
            {
                "pageSize": "1000",
                "fields": "spaces(name,displayName,spaceType,lastActiveTime),nextPageToken",
            },
        ),
        ("/v1/users/me/spaces/AAAAzespol/spaceReadState", {}),
        ("/v1/spaces/AAAAzespol/messages", {**unread, "filter": f'createTime > "{LAST_READ_9}"'}),
        ("/v1/spaces/AAAAzespol/messages", recent),
        ("/v1/spaces/AAAAzespol/members", members),
        ("/v1/users/me/spaces/AAAAdmJan/spaceReadState", {}),
        (
            "/v1/spaces/AAAAdmJan/messages",
            {**unread, "filter": 'createTime > "2026-09-30T07:00:00Z"'},
        ),
        ("/v1/spaces/AAAAdmJan/messages", recent),
        ("/v1/spaces/AAAAdmJan/members", members),
        # Without lastReadTime: filter from now − lookback_days, as in the source.
        ("/v1/users/me/spaces/AAAAgrupa/spaceReadState", {}),
        ("/v1/spaces/AAAAgrupa/messages", {**unread, "filter": LOOKBACK_7}),
        ("/v1/spaces/AAAAgrupa/messages", recent),
        ("/v1/spaces/AAAAgrupa/members", members),
    ]


async def test_record_summary_and_http_errors(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "chat"
    code, _ = await run_record(respx_mock, out, project)
    assert code == 0
    files = read_dir(out)
    assert files["space-3-members.json"] == {
        "_status": 403,
        "_reasons": ["ACCESS_TOKEN_SCOPE_INSUFFICIENT"],
    }
    summary = files["summary.json"]
    assert summary == {
        "spaces_total": 4,
        "spaces_by_type": {"DIRECT_MESSAGE": 1, "GROUP_CHAT": 1, "SPACE": 2},
        "dm_without_display_name": 1,
        "messages_total": 5,
        "sender_display_name_filled": 3,
        "sender_display_name_empty": 2,
        "own_messages": 1,
        "members_total": 6,
        "member_display_name_filled": 5,
        "member_display_name_empty": 1,
        "read_state_without_last_read_time": 1,
        "order_by_ok": "createTime desc",
        "http_errors": {"space-3-members.json": 403},
    }
    printed = capsys.readouterr().out
    assert json.loads(printed[printed.index("{") :]) == summary


async def test_record_retries_unread_with_upper_desc_after_400(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    out = tmp_path / "chat"
    code, fake = await run_record(respx_mock, out, project, spaces=1, desc_ok=False)
    assert code == 0
    messages = [params for path, params in fake.calls() if path.endswith("/messages")]
    unread = {"pageSize": "25", "filter": f'createTime > "{LAST_READ_9}"'}
    assert messages == [
        {**unread, "orderBy": "createTime desc"},
        {**unread, "orderBy": "createTime DESC"},
        # `recent` right away with the variant that passed for `unread`.
        {"orderBy": "createTime DESC", "pageSize": "10"},
    ]
    files = read_dir(out)
    assert files["space-1-unread.json"] == UNREAD["AAAAzespol"]
    assert files["space-1-recent.json"] == RECENT["AAAAzespol"]
    assert files["summary.json"]["order_by_ok"] == "createTime DESC"
    assert files["summary.json"]["http_errors"] == {}


async def test_record_retries_recent_with_upper_desc_when_unread_undecided(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    out = tmp_path / "chat"
    code, fake = await run_record(
        respx_mock, out, project, spaces=1, desc_ok=False, unread_403=frozenset({"AAAAzespol"})
    )
    assert code == 0
    messages = [params for path, params in fake.calls() if path.endswith("/messages")]
    unread = {"pageSize": "25", "filter": f'createTime > "{LAST_READ_9}"'}
    recent = {"pageSize": "10"}
    assert messages == [
        {**unread, "orderBy": "createTime desc"},
        {**unread, "orderBy": "createTime DESC"},
        {**recent, "orderBy": "createTime desc"},
        {**recent, "orderBy": "createTime DESC"},
    ]
    files = read_dir(out)
    assert files["space-1-unread.json"] == {"_status": 403, "_reasons": ["forbidden"]}
    assert files["space-1-recent.json"] == RECENT["AAAAzespol"]
    assert files["summary.json"]["order_by_ok"] is None


async def test_record_failed_readstate_uses_lookback_from_config(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path, config_dir: Path
) -> None:
    (config_dir / "config.yaml").write_text(
        CONFIG.replace("chat: {}", "chat: {lookback_days: 3}"), encoding="utf-8"
    )
    out = tmp_path / "chat"
    code, fake = await run_record(
        respx_mock, out, project, spaces=1, readstate_404=frozenset({"AAAAzespol"})
    )
    assert code == 0
    unread = next(params for path, params in fake.calls() if path.endswith("/messages"))
    assert unread == {
        "orderBy": "createTime desc",
        "pageSize": "25",
        "filter": 'createTime > "2026-09-28T12:00:30Z"',
    }
    files = read_dir(out)
    assert files["space-1-readstate.json"] == {"_status": 404, "_reasons": ["notFound"]}
    assert files["summary.json"]["http_errors"] == {"space-1-readstate.json": 404}


async def test_record_has_no_token_or_error_body_in_output(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    out = tmp_path / "chat"
    code, _ = await run_record(respx_mock, out, project, desc_ok=False)
    assert code == 0
    captured = capsys.readouterr()
    for text in [
        captured.out,
        captured.err,
        *(p.read_text(encoding="utf-8") for p in out.iterdir()),
    ]:
        assert TOKEN not in text
        assert SECRET_BODY not in text


@pytest.mark.parametrize("inside", ["", "nagrania", "tests/fixtures/google_chat"])
async def test_record_refuses_out_inside_project(
    respx_mock: respx.MockRouter, project: Path, inside: str
) -> None:
    out = project / inside if inside else project
    account = FakeAccount()
    code = await record(out, 6, project_root=project, account=account)
    assert code == 2
    assert respx_mock.calls.call_count == 0
    assert account.scopes == []
    assert not (project / "nagrania").exists()
    assert not (project / "tests").exists()


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
async def test_record_refuses_symlink_into_project(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    link = tmp_path / "skrot"
    link.symlink_to(project)
    code = await record(link / "chat", 6, project_root=project, account=FakeAccount())
    assert code == 2
    assert respx_mock.calls.call_count == 0
    assert not (project / "chat").exists()


async def test_record_default_project_root_is_repository(
    respx_mock: respx.MockRouter,
) -> None:
    assert (REPO / "pyproject.toml").is_file()
    target = REPO / "tests" / "fixtures" / "nie-tworzyc-nagranie"
    code = await record(target, 6, account=FakeAccount())
    assert code == 2
    assert respx_mock.calls.call_count == 0
    assert not target.exists()


async def test_record_without_chat_section_is_usage_error(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    config_dir: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (config_dir / "config.yaml").write_text(
        f"google:\n  accounts:\n    work: {{email: {EMAIL}}}\n", encoding="utf-8"
    )
    out = tmp_path / "chat"
    code = await record(out, 6, project_root=project, account=FakeAccount())
    assert code == 2
    assert "Brak sekcji google.chat w configu" in capsys.readouterr().err
    assert respx_mock.calls.call_count == 0
    assert not out.exists()


async def test_record_auth_failure_prints_message_and_writes_nothing(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    message = "Google (work): brak tokenu, uruchom zerknij auth google --account work"
    account = FakeAccount(SourceFailure(ErrorKind.AUTH, message))
    out = tmp_path / "chat"
    code = await record(out, 6, project_root=project, account=account)
    assert code == 1
    assert message in capsys.readouterr().err
    assert respx_mock.calls.call_count == 0
    assert not out.exists()


def test_main_record_uses_account_from_config(
    respx_mock: respx.MockRouter, tmp_path: Path, config_dir: Path
) -> None:
    info = token_info(scopes=sorted([*SCOPES_IDENTITY, *SCOPES_CHAT]), sub=SUB)
    write_token_file(config_dir / "google" / "token-work.json", info)
    fake = FakeChat(token=OLD_TOKEN)
    respx_mock.route(host="chat.googleapis.com").mock(side_effect=fake)
    out = tmp_path / "chat"
    assert main(["record", "--out", str(out), "--spaces", "1"]) == 0
    assert read_dir(out)["me.json"] == {"user": f"users/{SUB}"}
    assert len(fake.requests) == 5
    for path in out.iterdir():
        assert OLD_TOKEN not in path.read_text(encoding="utf-8")


def test_select_spaces_keeps_each_type_and_recency() -> None:
    chosen = select_spaces(SPACES, 3)
    assert [s["name"] for s in chosen] == [
        "spaces/AAAAzespol",
        "spaces/AAAAdmJan",
        "spaces/AAAAgrupa",
    ]
    assert [s["name"] for s in select_spaces(SPACES, 1)] == ["spaces/AAAAzespol"]
    assert len(select_spaces(SPACES, 6)) == 4


@pytest.mark.linux_only  # directory and file modes
async def test_record_keeps_mode_of_existing_out(
    respx_mock: respx.MockRouter, tmp_path: Path, project: Path
) -> None:
    out = tmp_path / "istniejacy"
    out.mkdir(mode=0o755)
    out.chmod(0o755)
    parent_mode = mode(tmp_path)
    code, _ = await run_record(respx_mock, out, project, spaces=1)
    assert code == 0
    assert mode(out) == 0o755
    assert mode(tmp_path) == parent_mode
    for path in out.iterdir():
        assert mode(path) == 0o600


@pytest.mark.parametrize("layout", ["out_is_file", "parent_is_file"])
async def test_record_refuses_non_directory_out(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
    layout: str,
) -> None:
    blocker = tmp_path / "plik"
    blocker.write_text("nie katalog", encoding="utf-8")
    out = blocker if layout == "out_is_file" else blocker / "chat"
    account = FakeAccount()
    code = await record(out, 6, project_root=project, account=account)
    assert code == 2
    assert "--out" in capsys.readouterr().err
    assert respx_mock.calls.call_count == 0
    assert account.scopes == []
    assert blocker.read_text(encoding="utf-8") == "nie katalog"


@pytest.mark.linux_only  # a 0500 directory is not read-only on Windows
async def test_record_refuses_unwritable_out_before_requests(
    respx_mock: respx.MockRouter,
    tmp_path: Path,
    project: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    locked = tmp_path / "zamkniety"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        for out in (locked, locked / "chat"):
            account = FakeAccount()
            code = await record(out, 6, project_root=project, account=account)
            assert code == 2
            err = capsys.readouterr().err
            assert "--out" in err and "Traceback" not in err
            assert account.scopes == []
        assert respx_mock.calls.call_count == 0
        assert list(locked.iterdir()) == []
    finally:
        locked.chmod(0o700)


# --- anonymize ---


@pytest.fixture
async def recording(respx_mock: respx.MockRouter, tmp_path: Path, project: Path) -> Path:
    out = tmp_path / "nagranie"
    code, _ = await run_record(respx_mock, out, project, desc_ok=False)
    assert code == 0
    return out


ENUM_KEYS = {
    "spaceType",
    "type",
    "state",
    "role",
    "@type",
    "spaceThreadingState",
    "_status",
    "_reasons",
    "order_by_ok",
}


def input_strings(value: Any, key: str | None = None) -> set[str]:
    """Input strings that must not reach the output: no keys, empty strings or enums."""
    if isinstance(value, dict):
        return set().union(*(input_strings(v, k) for k, v in value.items()), set())
    if isinstance(value, list):
        return set().union(*(input_strings(v, key) for v in value), set())
    if isinstance(value, str) and value and key not in ENUM_KEYS:
        return {value}
    return set()


def run_anonymize(recording: Path, tmp_path: Path, project: Path) -> tuple[Path, dict[str, Any]]:
    out = project / "tests" / "fixtures" / "google_chat"
    assert anonymize(recording, out, project_root=project) == 0
    return out, read_dir(out)


async def test_anonymize_leaks_no_input_string(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    raw = read_dir(recording)
    secrets = set().union(*(input_strings(body) for body in raw.values()))
    assert "Jan Kowalski" in secrets and "jan.kowalski@firma.example" in secrets
    out, files = run_anonymize(recording, tmp_path, project)
    assert set(files) == set(raw)
    for name, body in files.items():
        dumped = json.dumps(body, ensure_ascii=False)
        for secret in secrets:
            assert secret not in dumped, (name, secret)
        written = (out / name).read_text(encoding="utf-8")
        assert SUB not in written and "firma.example" not in written


async def test_anonymize_replaces_by_whitelist(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    _, files = run_anonymize(recording, tmp_path, project)
    spaces = files["spaces.json"]["spaces"]
    assert [s["spaceType"] for s in spaces] == ["SPACE", "SPACE", "DIRECT_MESSAGE", "GROUP_CHAT"]
    assert [s["displayName"] for s in spaces[:3]] == ["Przestrzeń 1", "Przestrzeń 2", ""]
    assert "displayName" not in spaces[3]
    assert all(re.fullmatch(r"spaces/SPACE\d{4}", s["name"]) for s in spaces)
    msg = files["space-1-unread.json"]["messages"][0]
    assert re.fullmatch(r"spaces/SPACE\d{4}/messages/MSG\d{4}", msg["name"])
    assert msg["name"].split("/")[1] == spaces[0]["name"].split("/")[1]
    assert re.fullmatch(r"spaces/SPACE\d{4}/threads/THREAD\d{4}", msg["thread"]["name"])
    assert re.fullmatch(r"Wiadomość testowa \d+", msg["text"])
    assert re.fullmatch(r"Wiadomość testowa \d+", msg["formattedText"])
    assert msg["argumentText"] == ""
    assert re.fullmatch(r"Osoba \d+", msg["sender"]["displayName"])
    assert msg["sender"]["type"] == "HUMAN"
    assert msg["privateNote"] == "x"
    assert msg["cardsV2"] == [{"cardId": "x", "card": {"header": {"type": "x"}}}]
    assert msg["attachment"] == [{"name": "x", "source": "x"}]
    mention = msg["annotations"][0]
    assert mention["type"] == "USER_MENTION" and mention["startIndex"] == 0
    assert mention["length"] == 4 and mention["userMention"]["type"] == "MENTION"
    member = files["space-1-members.json"]["memberships"][0]
    assert member["state"] == "JOINED" and member["role"] == "ROLE_MEMBER"
    assert re.fullmatch(r"osoba\d+@example\.com", member["member"]["email"])
    readstate = files["space-1-readstate.json"]
    assert re.fullmatch(r"users/me/spaces/SPACE\d{4}/spaceReadState", readstate["name"])
    assert files["space-3-members.json"] == {
        "_status": 403,
        "_reasons": ["ACCESS_TOKEN_SCOPE_INSUFFICIENT"],
    }


async def test_anonymize_keeps_empty_display_name(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    _, files = run_anonymize(recording, tmp_path, project)
    dm = files["space-3-unread.json"]["messages"]
    assert [m["sender"]["displayName"] for m in dm] == ["", ""]
    assert files["space-1-members.json"]["memberships"][2]["member"]["displayName"] == ""
    assert files["spaces.json"]["spaces"][2]["displayName"] == ""


async def test_anonymize_maps_users_consistently(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    _, files = run_anonymize(recording, tmp_path, project)
    me = files["me.json"]["user"]
    assert re.fullmatch(r"users/1\d{9}", me)
    jan_message = files["space-1-unread.json"]["messages"][0]["sender"]
    zespol = files["space-1-members.json"]["memberships"]
    grupa = files["space-4-members.json"]["memberships"]
    jan = jan_message["name"]
    assert re.fullmatch(r"users/1\d{9}", jan) and jan != me
    assert zespol[0]["member"]["name"] == jan == grupa[1]["member"]["name"]
    assert zespol[0]["member"]["displayName"] == jan_message["displayName"]
    jan_id = jan.removeprefix("users/")
    space_id = files["spaces.json"]["spaces"][0]["name"]
    assert zespol[0]["name"] == f"{space_id}/members/{jan_id}"
    # Our user: me.json, membership and own message in the DM.
    assert zespol[1]["member"]["name"] == me
    own = files["space-3-unread.json"]["messages"][1]["sender"]["name"]
    assert own == me


async def test_anonymize_shifts_timestamps_keeping_form_and_order(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    _, files = run_anonymize(recording, tmp_path, project)
    last_read = files["space-1-readstate.json"]["lastReadTime"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}Z", last_read)
    assert last_read != LAST_READ_9
    old = files["space-1-recent.json"]["messages"][1]["createTime"]
    new = files["space-1-recent.json"]["messages"][0]["createTime"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.5Z", old)

    def parse(text: str) -> datetime:
        # A fraction of up to 6 digits is enough for comparison in the test.
        head, _, rest = text.partition(".")
        frac = rest.rstrip("Z")[:6] if rest else "0"
        return datetime.fromisoformat(f"{head}.{frac:0<6}+00:00")

    assert parse(old) < parse(last_read) < parse(new)
    assert (parse(last_read) - parse(old)).total_seconds() == pytest.approx(59.623456, abs=1e-6)
    space = files["spaces.json"]["spaces"][0]["lastActiveTime"]
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+02:00", space)
    # The earliest marker (membership 2026-09-01T10:00:00.000Z) falls on 2026-01-05T09:00:00.
    member_time = files["space-1-members.json"]["memberships"][0]["createTime"]
    assert member_time == "2026-01-05T09:00:00.000Z"


async def test_anonymize_summary_equals_input(
    recording: Path, tmp_path: Path, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary_in = read_dir(recording)["summary.json"]
    capsys.readouterr()
    out, files = run_anonymize(recording, tmp_path, project)
    assert files["summary.json"] == summary_in
    printed = capsys.readouterr().out
    assert '"messages_total": 5' in printed
    assert f'grep -rniE "<nazwa firmy>|<nazwisko>|@" {out}' in printed
    assert "fixture'y przejrzane" in printed


async def test_anonymize_is_deterministic(recording: Path, tmp_path: Path, project: Path) -> None:
    _, first = run_anonymize(recording, tmp_path, project)
    second_out = tmp_path / "drugi"
    assert anonymize(recording, second_out, project_root=project) == 0
    assert read_dir(second_out) == first


async def test_anonymize_removes_stale_recording_files(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    out = project / "tests" / "fixtures" / "google_chat"
    out.mkdir(parents=True)
    (out / "space-9-unread.json").write_text('{"stare": true}', encoding="utf-8")
    (out / "README").write_text("zostaje", encoding="utf-8")
    assert anonymize(recording, out, project_root=project) == 0
    assert not (out / "space-9-unread.json").exists()
    assert (out / "README").exists()


async def test_anonymize_rejects_changed_summary(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    summary = json.loads((recording / "summary.json").read_text(encoding="utf-8"))
    summary["messages_total"] = 99
    (recording / "summary.json").write_text(json.dumps(summary))
    out = tmp_path / "wyjscie"
    assert anonymize(recording, out, project_root=project) == 1
    assert not out.exists()


def test_anonymize_refuses_input_inside_project(tmp_path: Path, project: Path) -> None:
    src = project / "nagranie"
    src.mkdir()
    (src / "summary.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "wyjscie"
    assert anonymize(src, out, project_root=project) == 2
    assert not out.exists()


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
async def test_anonymize_refuses_out_same_as_or_inside_input(
    recording: Path, tmp_path: Path, project: Path
) -> None:
    before = read_dir(recording)
    link = symlink(tmp_path / "skrot-do-nagrania", recording)
    for out in (recording, recording / "anon", link):
        assert anonymize(recording, out, project_root=project) == 2
    # Without the `anon` subdirectory and without changes to the recording files.
    assert read_dir(recording) == before


def test_anonymize_refuses_bad_out(
    tmp_path: Path, project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    src = tmp_path / "nagranie"
    src.mkdir()
    (src / "summary.json").write_text("{}", encoding="utf-8")
    blocker = tmp_path / "plik"
    blocker.write_text("nie katalog", encoding="utf-8")
    for out in (blocker, blocker / "anon"):
        assert anonymize(src, out, project_root=project) == 2
        err = capsys.readouterr().err
        assert "--out" in err and "Traceback" not in err
    assert blocker.read_text(encoding="utf-8") == "nie katalog"


def test_anonymize_missing_input_is_usage_error(tmp_path: Path, project: Path) -> None:
    assert anonymize(tmp_path / "brak", tmp_path / "wyjscie", project_root=project) == 2


async def test_main_anonymize(recording: Path, tmp_path: Path) -> None:
    out = tmp_path / "przez-main"
    assert main(["anonymize", "--in", str(recording), "--out", str(out)]) == 0
    assert (out / "summary.json").exists()
