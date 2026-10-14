"""`doctor`: the "ekran USB" lines from `health.display_usb` and "ekran USB: ModemManager"."""

import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from tests.helpers.platform import fake_platform
from tests.test_app import FAKE_CCUSAGE, TOKEN
from zerknij import doctor, paths
from zerknij.config import ApiConfig
from zerknij.core.checks import Check
from zerknij.doctor import check_display_usb, check_modemmanager, run_checks

SINCE = "2026-10-02T10:15:00+00:00"  # in Europe/Warsaw (CEST): 12:15
RULE = (
    'ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", '
    'ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"'
)


def state_body(display_usb: dict[str, Any], *, status: str = "ok") -> dict[str, Any]:
    return {
        "topics": {
            "session": {"status": "ok", "data": {"state": "active"}},
            "health": {
                "status": status,
                "data": {
                    "session_detection": {"logind": "ok", "gnome": "ok"},
                    "extensions": {},
                    "display_usb": display_usb,
                },
            },
        }
    }


async def serve_json(
    aiohttp_server: AiohttpServer, body: Any, *, http_status: int = 200
) -> ApiConfig:
    async def state(_request: web.Request) -> web.Response:
        return web.json_response(body, status=http_status)

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    server = await aiohttp_server(app)
    return ApiConfig(listen=f"127.0.0.1:{server.port}")


@pytest.mark.parametrize(
    ("display_usb", "expected"),
    [
        (
            {"state": "disabled"},
            Check("ekran USB", True, "wyłączony (display_usb.enabled: false)"),
        ),
        (
            {"state": "searching"},
            Check("ekran USB", True, "brak podłączonej płytki"),
        ),
        (
            {"state": "searching", "port": "/dev/ttyACM0", "problem": "permission"},
            Check(
                "ekran USB",
                False,
                "brak dostępu do portu /dev/ttyACM0: reguła udev z docs/setup.md",
            ),
        ),
        (
            {"state": "searching", "port": "/dev/ttyACM0", "problem": "version"},
            Check(
                "ekran USB",
                False,
                "płytka z niezgodną wersją łącza: wgraj aktualny firmware",
            ),
        ),
        (
            {
                "state": "connected",
                "port": "/dev/ttyACM1",
                "firmware": "0.1.0",
                "since": SINCE,
            },
            Check("ekran USB", True, "podłączony: /dev/ttyACM1, firmware 0.1.0, od 12:15"),
        ),
    ],
    ids=["disabled", "searching", "permission", "version", "connected"],
)
async def test_check_display_usb_line_per_state(
    aiohttp_server: AiohttpServer, display_usb: dict[str, Any], expected: Check
) -> None:
    api = await serve_json(aiohttp_server, state_body(display_usb))
    assert await check_display_usb(api, TOKEN) == [expected]


@pytest.mark.parametrize(
    ("display_usb", "expected"),
    [
        (
            {"state": "connected", "port": "/dev/ttyACM1", "firmware": "1", "problem": "version"},
            Check(
                "ekran USB",
                False,
                "płytka z niezgodną wersją łącza: wgraj aktualny firmware",
            ),
        ),
        (
            # `port` is the connected board's port, not the inaccessible one: no number is shown
            {
                "state": "connected",
                "port": "/dev/ttyACM1",
                "firmware": "1",
                "problem": "permission",
            },
            Check(
                "ekran USB",
                False,
                "brak dostępu do portu —: reguła udev z docs/setup.md",
            ),
        ),
    ],
    ids=["connected-version", "connected-permission"],
)
async def test_check_display_usb_connected_with_problem_fails(
    aiohttp_server: AiohttpServer, display_usb: dict[str, Any], expected: Check
) -> None:
    api = await serve_json(aiohttp_server, state_body(display_usb))
    assert await check_display_usb(api, TOKEN) == [expected]


@pytest.mark.parametrize(
    "port",
    [
        "/dev/ttyACM",
        "/dev/ttyACM0/../x",
        "/dev/ttyUSB0",
        "x /dev/ttyACM0",
        "/dev/ttyACM0\n",
        "\x1b[31m",
    ],
)
async def test_check_display_usb_distrusts_foreign_port(
    aiohttp_server: AiohttpServer, port: str
) -> None:
    body = state_body({"state": "connected", "port": port, "firmware": "1.0"})
    [check] = await check_display_usb(await serve_json(aiohttp_server, body), TOKEN)
    assert check == Check("ekran USB", True, "podłączony: —, firmware 1.0")


async def test_check_display_usb_filters_firmware_escape_sequences(
    aiohttp_server: AiohttpServer,
) -> None:
    firmware = "\x1b]0;evil\x07v1\x00\n" + "x" * 40
    body = state_body({"state": "connected", "port": "/dev/ttyACM2", "firmware": firmware})
    [check] = await check_display_usb(await serve_json(aiohttp_server, body), TOKEN)
    expected = "]0;evilv1" + "x" * 23  # without control characters, at most 32 characters
    assert check == Check("ekran USB", True, f"podłączony: /dev/ttyACM2, firmware {expected}")


async def test_check_display_usb_firmware_without_printable_chars_is_missing(
    aiohttp_server: AiohttpServer,
) -> None:
    body = state_body({"state": "connected", "port": "/dev/ttyACM2", "firmware": "\x1b\x07"})
    [check] = await check_display_usb(await serve_json(aiohttp_server, body), TOKEN)
    assert check == Check("ekran USB", True, "podłączony: /dev/ttyACM2, firmware —")


async def test_check_display_usb_sends_token(aiohttp_server: AiohttpServer) -> None:
    seen: list[str] = []

    async def state(request: web.Request) -> web.Response:
        seen.append(request.headers.get("Authorization", ""))
        return web.json_response(state_body({"state": "searching"}))

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    server = await aiohttp_server(app)
    api = ApiConfig(listen=f"127.0.0.1:{server.port}")
    assert len(await check_display_usb(api, TOKEN)) == 1
    assert seen == [f"Bearer {TOKEN}"]


@pytest.mark.parametrize(
    "body",
    [
        state_body({"state": "searching"}, status="stale"),
        state_body({"state": "searching"}, status="error"),
        state_body({"state": "bogus"}),
        {"topics": {"health": {"status": "ok", "data": {"extensions": {}}}}},
        {"topics": []},
        [1, 2],
    ],
    ids=["stale", "error", "bad-state", "no-display-usb", "foreign", "not-object"],
)
async def test_check_display_usb_is_empty_without_usable_health(
    aiohttp_server: AiohttpServer, body: Any
) -> None:
    assert await check_display_usb(await serve_json(aiohttp_server, body), TOKEN) == []


async def test_check_display_usb_is_empty_on_http_error(aiohttp_server: AiohttpServer) -> None:
    api = await serve_json(aiohttp_server, state_body({"state": "searching"}), http_status=500)
    assert await check_display_usb(api, TOKEN) == []


async def test_check_display_usb_never_echoes_foreign_text(
    aiohttp_server: AiohttpServer,
) -> None:
    body = state_body({"state": "searching", "port": "/dev/ttyACM0", "problem": "sekret-xyz"})
    checks = await check_display_usb(await serve_json(aiohttp_server, body), TOKEN)
    assert all("sekret-xyz" not in check.detail for check in checks)


# --- ModemManager -------------------------------------------------------------------------------


def rule_dirs(tmp_path: Path, **files: str) -> list[Path]:
    """Two rule directories; `files` is a file name in the first directory -> content."""
    first, second = tmp_path / "rules-a", tmp_path / "rules-b"
    first.mkdir()
    second.mkdir()
    for name, content in files.items():
        (first / name.replace("_", "-")).write_text(content, encoding="utf-8")
    return [first, second, tmp_path / "rules-missing"]


def test_modemmanager_inactive_is_ok(tmp_path: Path) -> None:
    check = check_modemmanager(rule_dirs(tmp_path), is_active=lambda: False)
    assert check == Check("ekran USB: ModemManager", True, "nieaktywny")


def test_modemmanager_active_with_rule_is_ok(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_zerknij_esp.rules": f"# komentarz\n{RULE}\n"})
    check = check_modemmanager(dirs, is_active=lambda: True)
    assert check == Check("ekran USB: ModemManager", True, "reguła udev obecna")


def test_modemmanager_rule_in_second_directory_counts(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[1] / "70-x.rules").write_text(RULE + "\n", encoding="utf-8")
    assert check_modemmanager(dirs, is_active=lambda: True).ok


@pytest.mark.parametrize(
    "content",
    [
        "",
        f"# {RULE}\n",
        f"   # {RULE}\n",
        'ATTRS{idVendor}=="303a", ATTRS{idProduct}=="1001", TAG+="uaccess"\n',
        'ATTRS{idVendor}=="1234", ENV{ID_MM_DEVICE_IGNORE}="1"\n',
    ],
    ids=["empty", "commented", "indented-comment", "no-ignore", "other-vendor"],
)
def test_modemmanager_active_without_rule_fails(tmp_path: Path, content: str) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.rules": content})
    check = check_modemmanager(dirs, is_active=lambda: True)
    assert check == Check(
        "ekran USB: ModemManager",
        False,
        "ModemManager może sondować płytkę: brak reguły udev (docs/setup.md)",
    )


def test_modemmanager_ignores_files_without_rules_suffix(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path, **{"70_x.txt": RULE})
    assert not check_modemmanager(dirs, is_active=lambda: True).ok


def test_modemmanager_unreadable_rule_file_is_skipped(tmp_path: Path) -> None:
    dirs = rule_dirs(tmp_path)
    (dirs[0] / "70-dir.rules").mkdir()  # a directory instead of a file: read error
    (dirs[0] / "71-ok.rules").write_text(RULE + "\n", encoding="utf-8")
    assert check_modemmanager(dirs, is_active=lambda: True).ok


def test_modemmanager_default_command_and_dirs_are_replaceable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Guard from conftest: without a replacement, default constants don't reach the real system."""
    monkeypatch.setattr(doctor, "UDEV_RULE_DIRS", tuple(rule_dirs(tmp_path)))
    monkeypatch.setattr(doctor, "MODEMMANAGER_COMMAND", ("/nonexistent/systemctl",))
    assert check_modemmanager() == Check("ekran USB: ModemManager", True, "nieaktywny")


def test_modemmanager_active_uses_command_output(tmp_path: Path) -> None:
    script = tmp_path / "fake-systemctl"
    script.write_text('#!/bin/sh\necho "$*" > "$0.args"\necho active\n', encoding="utf-8")
    script.chmod(0o700)
    assert doctor.modemmanager_active((str(script), "is-active", "ModemManager"))
    assert (tmp_path / "fake-systemctl.args").read_text().strip() == "is-active ModemManager"
    script.write_text("#!/bin/sh\necho inactive\nexit 3\n", encoding="utf-8")
    assert not doctor.modemmanager_active((str(script), "is-active", "ModemManager"))
    assert not doctor.modemmanager_active(("/nonexistent/systemctl",))


# --- run_checks ---------------------------------------------------------------------------------


async def run_with_daemon(
    aiohttp_server: AiohttpServer,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    *,
    display_usb: dict[str, Any],
    enabled: bool = True,
    status: str = "ok",
    with_token: bool = True,
) -> list[Check]:
    api = await serve_json(aiohttp_server, state_body(display_usb, status=status))
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    ccusage = tmp_path / "ccusage-fake"
    ccusage.write_text(FAKE_CCUSAGE)
    ccusage.chmod(0o700)
    config = {
        "api": {"listen": api.listen},
        "claude": {"ccusage_command": [str(ccusage)]},
        "display_usb": {"enabled": enabled},
    }
    (config_dir / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config_dir))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", "unix:path=/nonexistent/ds-system")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent/ds-session")
    monkeypatch.setattr(shutil, "which", lambda name: None)

    async def no_usage(_config: Any) -> Check:
        return Check("claude: limity", True, "fake")

    class NoService:
        async def diagnose(self) -> list[Check]:
            return [Check("usługa systemd", True, "fake")]

    monkeypatch.setattr(doctor, "check_claude_usage", no_usage)
    if with_token:
        paths.api_token_file().write_text(TOKEN, encoding="utf-8")
        paths.api_token_file().chmod(0o600)
    return await run_checks(platform=fake_platform(service=NoService()))


async def test_run_checks_lists_display_usb_after_extensions(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    checks = await run_with_daemon(
        aiohttp_server, monkeypatch, tmp_path, display_usb={"state": "searching"}
    )
    names = [check.name for check in checks]
    daemon_at = names.index("API daemona")
    assert names[daemon_at : daemon_at + 2] == ["API daemona", "ekran USB"]
    assert "ekran USB: ModemManager" in names
    assert dict((c.name, c.detail) for c in checks)["ekran USB: ModemManager"] == "nieaktywny"


async def test_run_checks_skips_modemmanager_when_display_usb_disabled(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    checks = await run_with_daemon(
        aiohttp_server,
        monkeypatch,
        tmp_path,
        display_usb={"state": "disabled"},
        enabled=False,
    )
    names = [check.name for check in checks]
    assert "ekran USB" in names
    assert "ekran USB: ModemManager" not in names


async def test_run_checks_has_no_display_usb_line_when_health_is_stale(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    checks = await run_with_daemon(
        aiohttp_server,
        monkeypatch,
        tmp_path,
        display_usb={"state": "searching"},
        status="stale",
    )
    names = [check.name for check in checks]
    assert "ekran USB" not in names


async def test_run_checks_lists_modemmanager_without_token(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The ModemManager line depends only on the config: valid before the first service start."""
    checks = await run_with_daemon(
        aiohttp_server,
        monkeypatch,
        tmp_path,
        display_usb={"state": "searching"},
        with_token=False,
    )
    names = [check.name for check in checks]
    assert "API daemona" not in names
    assert "ekran USB" not in names
    assert "ekran USB: ModemManager" in names
