"""`doctor` checks of the Claude module without network and without the real ccusage."""

import json
import shutil
import sys
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import httpx
import pytest
import respx

from tests.helpers.clock import FakeClock
from tests.helpers.doctor_lines import line, name
from tests.helpers.processes import script_argv
from tests.modules.claude.test_usage import EXPIRED_AT, write_credentials
from tests.modules.claude.test_usage import TOKEN as CLAUDE_TOKEN
from tests.modules.claude.test_usage import fixture as usage_fixture
from zerknij import paths
from zerknij.config import ApiConfig
from zerknij.core.checks import Check
from zerknij.core.clock import TZ
from zerknij.core.http import make_http_client
from zerknij.logging_setup import masker
from zerknij.modules.claude import hooks as claude_hooks
from zerknij.modules.claude.checks import (
    check_ccusage,
    check_claude_hooks,
    check_claude_usage,
    claude_checks,
)
from zerknij.modules.claude.config import ClaudeConfig
from zerknij.modules.claude.usage import EXPIRED_MESSAGE, MISSING_MESSAGE, USAGE_URL

CCUSAGE_FIXTURE = Path(__file__).parents[2] / "fixtures" / "ccusage_daily.json"
HOOKS_HINT = "(zerknij claude-hooks install)"


@pytest.fixture
def clean_masker() -> Iterator[None]:
    masker.clear()
    yield
    masker.clear()


@pytest.fixture
def fixed_clock() -> FakeClock:
    """`doctor` clock at 2026-09-29 10:20 (Europe/Warsaw), before the credentials' `VALID_UNTIL`."""
    return FakeClock()


def fake_ccusage(directory: Path, body: str) -> list[str]:
    """Fake ccusage in tmp_path (Python, `body` its code): the real ccusage does not start."""
    script = directory / "ccusage-fake"
    script.write_text(f"#!{sys.executable}\nimport sys\n{body}\n", encoding="utf-8")
    return script_argv(script)


def claude_config(credentials: Path, command: list[str] | None = None) -> ClaudeConfig:
    return ClaudeConfig(
        credentials_file=credentials, ccusage_command=command or ["/nonexistent/ccusage"]
    )


async def usage_check(config: ClaudeConfig, clock: FakeClock) -> Check:
    """`check_claude_usage` with a client closed afterwards, as `doctor` closes its clients."""
    clients: list[httpx.AsyncClient] = []

    def http() -> httpx.AsyncClient:
        clients.append(make_http_client())
        return clients[-1]

    try:
        return await check_claude_usage(config, clock=clock, http_factory=http, mask=masker.add)
    finally:
        for client in clients:
            await client.aclose()


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_reports_limits_without_token(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    route = respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    check = await usage_check(claude_config(credentials), fixed_clock)
    detail = "5h: 23% (reset 16:00), tydzień: 42% (reset wt 11:00), token ważny do 2026-10-01 18:00"
    assert line(check) == f"✔ claude: limity: {detail}"
    assert CLAUDE_TOKEN not in line(check)
    assert route.call_count == 1
    assert route.calls.last.request.headers["Authorization"] == f"Bearer {CLAUDE_TOKEN}"
    assert masker.mask_text(CLAUDE_TOKEN) != CLAUDE_TOKEN


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_closes_its_client(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    # The daemon runs this check on every "Sprawdź teraz": a client left open would pile up.
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    clients: list[httpx.AsyncClient] = []

    def http() -> httpx.AsyncClient:
        clients.append(make_http_client())
        return clients[-1]

    config = claude_config(credentials)
    await check_claude_usage(config, clock=fixed_clock, http_factory=http, mask=masker.add)
    assert len(clients) == 1
    assert clients[0].is_closed


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_shows_dash_for_missing_values(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials, expires_at=None)
    usage = usage_fixture()
    usage["five_hour"] = None
    usage["seven_day"]["resets_at"] = None
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage))
    check = await usage_check(claude_config(credentials), fixed_clock)
    detail = "5h: — (reset —), tydzień: 42% (reset —), token ważny do —"
    assert line(check) == f"✔ claude: limity: {detail}"


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_expired_token_makes_no_request(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials, expires_at=EXPIRED_AT)
    check = await usage_check(claude_config(credentials), fixed_clock)
    assert line(check) == f"✘ claude: limity: {EXPIRED_MESSAGE}"
    assert len(respx_mock.calls) == 0  # an unmocked request would be a test error anyway


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_http_401(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(401, text=f"zły token {CLAUDE_TOKEN}")
    )
    check = await usage_check(claude_config(credentials), fixed_clock)
    assert line(check) == "✘ claude: limity: Anthropic: HTTP 401"


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_rate_limit_passes(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    # The credentials are good; the endpoint only refuses another query for now.
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(
        return_value=httpx.Response(429, headers={"Retry-After": "120"}, text=CLAUDE_TOKEN)
    )
    check = await usage_check(claude_config(credentials), fixed_clock)
    assert check.ok
    assert line(check).startswith(
        "✔ claude: limity: Anthropic chwilowo ogranicza zapytania o limity (HTTP 429)"
    )
    assert CLAUDE_TOKEN not in line(check)


@pytest.mark.usefixtures("clean_masker")
async def test_check_claude_usage_without_credentials_file(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    check = await usage_check(claude_config(tmp_path / "brak.json"), fixed_clock)
    assert line(check) == f"✘ claude: limity: {MISSING_MESSAGE}"
    assert len(respx_mock.calls) == 0


async def test_check_ccusage_reports_costs(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 10, 2, 12, 0, tzinfo=TZ))
    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    check = await check_ccusage(claude_config(tmp_path / "c.json", command), clock=clock)
    detail = "dziś: 300 000 tokenów, $1.25; miesiąc: $13.60 (szacunek po cenach API)"
    assert line(check) == f"✔ claude: ccusage: {detail}"


async def test_check_ccusage_exit_code(tmp_path: Path) -> None:
    command = fake_ccusage(tmp_path, "sys.stderr.write('tajne'); sys.exit(1)")
    check = await check_ccusage(claude_config(tmp_path / "c.json", command), clock=FakeClock())
    assert line(check) == "✘ claude: ccusage: ccusage: kod wyjścia 1"


def install_hooks() -> None:
    """Like `zerknij claude-hooks install` with the default API, on files from `isolated_home`."""
    claude_hooks.install(
        paths.claude_settings_file(),
        paths.claude_hook_script().absolute(),
        token_file=paths.api_token_file().absolute(),
        url=f"{ApiConfig().client_url}{claude_hooks.HOOK_URL_PATH}",
        now=datetime(2026, 10, 2, 12, 0),
    )


@pytest.fixture
def with_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")


def stale_script_detail() -> str:
    return f"skrypt {paths.claude_hook_script().absolute()} nieaktualny {HOOKS_HINT}"


DEFAULT_URL = ApiConfig().client_url


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_after_install() -> None:
    install_hooks()
    detail = f"6 hooków, skrypt {paths.claude_hook_script().absolute()}"
    assert line(check_claude_hooks(DEFAULT_URL)) == f"✔ claude: hooki: {detail}"


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_without_settings() -> None:
    events = "SessionStart, UserPromptSubmit, Notification, PostToolUse, Stop, SessionEnd"
    assert (
        line(check_claude_hooks(DEFAULT_URL))
        == f"✘ claude: hooki: brak hooków: {events} {HOOKS_HINT}"
    )
    assert not paths.claude_settings_file().exists()
    assert not paths.claude_hook_script().exists()


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_missing_stop() -> None:
    install_hooks()
    settings = paths.claude_settings_file()
    document = json.loads(settings.read_text(encoding="utf-8"))
    del document["hooks"]["Stop"]
    settings.write_text(json.dumps(document), encoding="utf-8")
    assert (
        line(check_claude_hooks(DEFAULT_URL)) == f"✘ claude: hooki: brak hooków: Stop {HOOKS_HINT}"
    )


@pytest.mark.usefixtures("with_curl")
@pytest.mark.parametrize("change", ["mode", "content", "missing"])
def test_check_claude_hooks_stale_script(change: str) -> None:
    install_hooks()
    script = paths.claude_hook_script()
    if change == "mode":
        if sys.platform == "win32":  # a new file: the directory's inherited ACL, not owner-only
            content = script.read_bytes()
            script.unlink()
            script.write_bytes(content)
        else:
            script.chmod(0o755)
    elif change == "content":
        script.write_text(script.read_text(encoding="utf-8") + "# zmiana\n", encoding="utf-8")
    else:
        script.unlink()
    assert line(check_claude_hooks(DEFAULT_URL)) == f"✘ claude: hooki: {stale_script_detail()}"


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_script_for_other_api_address() -> None:
    install_hooks()
    check = check_claude_hooks(ApiConfig(listen="127.0.0.1:9999").client_url)
    assert line(check) == f"✘ claude: hooki: {stale_script_detail()}"


@pytest.mark.usefixtures("with_curl")
def test_check_claude_hooks_bad_json() -> None:
    settings = paths.claude_settings_file()
    settings.parent.mkdir(parents=True)
    settings.write_text('{"hooks": ', encoding="utf-8")
    with pytest.raises(claude_hooks.HooksError) as info:
        claude_hooks.load_settings(settings)
    assert line(check_claude_hooks(DEFAULT_URL)) == f"✘ claude: hooki: {info.value!s}"
    assert settings.read_text(encoding="utf-8") == '{"hooks": '


@pytest.mark.windows_only
def test_check_claude_hooks_needs_no_program_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    """The PowerShell script needs no `curl` (W14)."""
    install_hooks()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert check_claude_hooks(DEFAULT_URL).ok


@pytest.mark.linux_only  # the sh script's curl
def test_check_claude_hooks_without_curl(monkeypatch: pytest.MonkeyPatch) -> None:
    install_hooks()
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert line(check_claude_hooks(DEFAULT_URL)) == "✘ claude: hooki: brak curl w PATH"


@pytest.mark.usefixtures("clean_masker", "with_curl")
async def test_module_checks_are_one_line_each_in_todays_order(
    tmp_path: Path, respx_mock: respx.MockRouter, fixed_clock: FakeClock
) -> None:
    credentials = tmp_path / ".credentials.json"
    write_credentials(credentials)
    respx_mock.get(USAGE_URL).mock(return_value=httpx.Response(200, json=usage_fixture()))
    command = fake_ccusage(tmp_path, f"sys.stdout.write(open({str(CCUSAGE_FIXTURE)!r}).read())")
    install_hooks()
    issued: list[httpx.AsyncClient] = []

    def http() -> httpx.AsyncClient:
        issued.append(make_http_client())
        return issued[-1]

    checks = claude_checks(
        claude_config(credentials, command),
        clock=fixed_clock,
        http_factory=http,
        mask=masker.add,
        client_url=DEFAULT_URL,
    )
    assert issued == []  # a client only when the limits check runs
    found = [result for check in checks for result in await check()]
    for client in issued:
        await client.aclose()
    assert [(name(result), result.ok) for result in found] == [
        ("claude: limity", True),
        ("claude: ccusage", True),
        ("claude: hooki", True),
    ]
    assert len(issued) == 1
