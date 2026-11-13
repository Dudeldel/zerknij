"""`bundle-install`, `service-stop` and `bundle-uninstall` (`bundle_commands`) on a fake
`ServiceInstaller`, fake waits and the config and state directories in `tmp_path`."""

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from aiohttp import web
from pytest_aiohttp import AiohttpServer

from zerknij import bundle_commands, cli, paths, quit_marker
from zerknij.api.auth import ensure_api_token
from zerknij.bundle_commands import (
    DAEMON_RUNNING_EXIT,
    bundle_install,
    bundle_uninstall,
    minimal_config,
    service_stop,
    wait_api_gone,
    wait_api_up,
)
from zerknij.config import load_config
from zerknij.paths import Bundle
from zerknij.platform.service import ServiceError
from zerknij.quit_marker import QUIT_MARKER_FILE

URL = "http://127.0.0.1:8765"
STILL_RUNNING = "Daemon dalej działa (może uruchomiony ręcznie); zamknij go i spróbuj ponownie"


class FakeService:
    """Records the calls of the three commands in `events` (shared with the fake waits)."""

    def __init__(
        self,
        events: list[Any],
        *,
        install_lines: list[str] | None = None,
        stop_lines: list[str] | None = None,
        uninstall_lines: list[str] | None = None,
        error: ServiceError | None = None,
    ) -> None:
        self.events = events
        self.install_lines = ["zainstalowano"] if install_lines is None else install_lines
        self.stop_lines = stop_lines or []
        self.uninstall_lines = uninstall_lines or []
        self.error = error

    def install(self, executable: Path) -> list[str]:
        self.events.append(("install", executable))
        if self.error is not None:
            raise self.error
        return self.install_lines

    def stop(self) -> list[str]:
        self.events.append("stop")
        if self.error is not None:
            raise self.error
        return self.stop_lines

    def uninstall(self) -> list[str]:
        self.events.append("uninstall")
        if self.error is not None:
            raise self.error
        return self.uninstall_lines


class Waits:
    """Fake `wait_api_up` / `wait_api_gone` that record their arguments and answer `result`."""

    def __init__(self, events: list[Any], result: bool = True) -> None:
        self.events = events
        self.result = result

    async def up(self, url: str, token_file: Path, timeout_s: float) -> bool:
        self.events.append(("up", url, token_file, timeout_s))
        return self.result

    async def gone(self, url: str, timeout_s: float) -> bool:
        self.events.append(("gone", url, timeout_s))
        return self.result


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    config, state = tmp_path / "config", tmp_path / "state"
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(config))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(state))
    return SimpleNamespace(config=config, state=state, file=config / "config.yaml")


@pytest.fixture
def bundle(tmp_path: Path) -> Bundle:
    return Bundle(root=tmp_path / "app", version="0.1.0+abc1234", commit="abc1234", firmware=None)


@pytest.fixture
def events() -> list[Any]:
    return []


def install(
    bundle: Bundle,
    events: list[Any],
    *,
    waits: Waits | None = None,
    service: FakeService | None = None,
    report: Path | None = None,
) -> int:
    waits = waits or Waits(events)
    return bundle_install(
        bundle=bundle,
        service=service or FakeService(events),  # type: ignore[arg-type]
        executable=Path("C:/app/runtime/pythonw.exe"),
        wait_up=waits.up,
        report=report,
    )


# --- bundle-install ---


def test_install_writes_minimal_config_that_loads(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any]
) -> None:
    assert install(bundle, events) == 0
    config = load_config(dirs.file)
    assert config.ui.dir == bundle.share / "ui"
    assert config.display_usb.enabled is True
    assert dirs.file.read_bytes().startswith(b"version: 2\n")
    assert minimal_config(bundle.share / "ui") == {
        "version": 2,
        "ui": {"dir": str(bundle.share / "ui")},
        "display_usb": {"enabled": True},
        "claude": {"enabled": False},
    }


@pytest.mark.skipif(sys.platform != "linux", reason="file modes are a Linux notion")
def test_install_config_has_the_panels_mode_and_leaves_no_temp_files(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any]
) -> None:
    from zerknij.settings.save import NEW_CONFIG_MODE

    assert install(bundle, events) == 0
    assert stat.S_IMODE(dirs.file.stat().st_mode) == NEW_CONFIG_MODE
    assert [path.name for path in dirs.config.iterdir()] == ["config.yaml"]


@pytest.mark.parametrize(
    "content",
    [b"", b"version: 2\nui: {dir: C:/mine}\n", b"\xff\xfe not yaml: [", b"version: 99\n"],
    ids=["empty", "valid", "garbage", "unknown version"],
)
def test_install_keeps_existing_config(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], content: bytes
) -> None:
    dirs.config.mkdir(parents=True)
    dirs.file.write_bytes(content)
    before = dirs.file.stat()
    install(bundle, events)  # 1 for a config that does not load (#101), here only the file counts
    assert dirs.file.read_bytes() == content
    assert dirs.file.stat().st_mtime_ns == before.st_mtime_ns
    assert [path.name for path in dirs.config.iterdir()] == ["config.yaml"]


def test_install_keeps_invalid_config(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any]
) -> None:
    dirs.config.mkdir(parents=True)
    broken = b"version: 2\napi: [not, a, mapping\n"
    dirs.file.write_bytes(broken)
    assert install(bundle, events) == 1
    assert dirs.file.read_bytes() == broken


def test_install_names_the_config_error_without_waiting(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """#101: the error `zerknij run` would exit with, at once instead of the API timeout; the
    autostart is installed all the same (it starts the daemon once the file is fixed)."""
    dirs.config.mkdir(parents=True)
    dirs.file.write_text("version: 2\napi:\n  listen: nie-adres\n", encoding="utf-8")
    report = tmp_path / "bundle-install.txt"
    assert install(bundle, events, report=report) == 1
    assert events == [("install", Path("C:/app/runtime/pythonw.exe"))]  # no wait for the API
    message = (
        f"{dirs.file}: błędy konfiguracji:\n"
        "  - api: api.listen musi mieć postać host:port, jest 'nie-adres'"
    )
    out = capsys.readouterr()
    assert (out.out, out.err) == ("zainstalowano\n", f"{message}\n")
    assert report.read_text(encoding="utf-8") == f"{message}\n"


def test_install_names_the_secrets_error(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    dirs.config.mkdir(parents=True)
    secrets = dirs.config / "secrets.yaml"
    secrets.write_bytes(b"version: 2\nweather: [not, a, mapping\n")
    restrict_secrets(secrets)
    report = tmp_path / "bundle-install.txt"
    assert install(bundle, events, report=report) == 1
    assert [e[0] for e in events] == ["install"]
    message = report.read_text(encoding="utf-8")
    assert message.startswith(str(secrets))
    assert capsys.readouterr().err == message


def restrict_secrets(path: Path) -> None:
    from zerknij.platform import private_files

    private_files.restrict(path)


def test_install_registers_service_with_executable(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    service = FakeService(events, install_lines=["jedna", "dwie"])
    assert install(bundle, events, service=service) == 0
    assert events[0] == ("install", Path("C:/app/runtime/pythonw.exe"))
    out = capsys.readouterr()
    assert out.out == "jedna\ndwie\n"
    assert out.err == ""


def test_install_waits_for_api(dirs: SimpleNamespace, bundle: Bundle, events: list[Any]) -> None:
    dirs.config.mkdir(parents=True)
    dirs.file.write_text("version: 2\napi:\n  listen: 127.0.0.1:18765\n", encoding="utf-8")
    assert install(bundle, events) == 0
    # After the service is registered, for 20 s, at the configured address with the token file.
    assert [e[0] if isinstance(e, tuple) else e for e in events] == ["install", "up"]
    assert events[1] == ("up", "http://127.0.0.1:18765", dirs.config / "api_token", 20.0)


def test_install_timeout_message_names_log(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    log = tmp_path / "logs" / "zerknij.log"
    monkeypatch.setattr(paths, "log_file", lambda: log)
    report = tmp_path / "bundle-install.txt"
    assert install(bundle, events, waits=Waits(events, result=False), report=report) == 1
    message = f"Daemon nie odpowiada po 20 s; szczegóły w {log}"
    assert capsys.readouterr().err == f"{message}\n"
    assert report.read_text(encoding="utf-8") == f"{message}\n"


def test_install_timeout_without_log_file(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(paths, "log_file", lambda: None)  # a journal, as on Linux
    assert install(bundle, events, waits=Waits(events, result=False)) == 1
    assert capsys.readouterr().err == "Daemon nie odpowiada po 20 s\n"


def test_bundle_install_removes_marker_first(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    quit_marker.write(dirs.state, "2-133500000000000000")
    seen: list[bool] = []

    class Service(FakeService):
        def install(self, executable: Path) -> list[str]:
            seen.append(quit_marker.exists(dirs.state))
            return super().install(executable)

    assert install(bundle, events, service=Service(events)) == 0
    assert seen == [False]  # gone before the service (re)starts the daemon
    assert not (dirs.state / QUIT_MARKER_FILE).exists()
    assert install(bundle, events) == 0  # without a marker as well


def test_marker_remove_failure_stops_install(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    marker = dirs.state / QUIT_MARKER_FILE
    marker.mkdir(parents=True)  # a directory in its place cannot be removed as a file
    (marker / "x").write_text("x", encoding="utf-8")
    report = tmp_path / "bundle-install.txt"
    assert install(bundle, events, report=report) == 1
    message = report.read_text(encoding="utf-8")
    assert message.startswith(f"Nie można usunąć {marker}: ")
    assert capsys.readouterr().err == message
    assert events == []  # neither installed nor waited for


def test_install_service_error_to_report_file(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    report = tmp_path / "bundle-install.txt"
    service = FakeService(events, error=ServiceError("Harmonogram zadań: błąd 0x80070005 ąę"))
    assert install(bundle, events, service=service, report=report) == 1
    assert capsys.readouterr().err == "Harmonogram zadań: błąd 0x80070005 ąę\n"
    assert report.read_bytes() == "Harmonogram zadań: błąd 0x80070005 ąę\n".encode()
    assert not any(isinstance(e, tuple) and e[0] == "up" for e in events)  # no waiting after it


def test_install_unwritable_config_to_report_file(
    dirs: SimpleNamespace,
    bundle: Bundle,
    events: list[Any],
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    dirs.config.parent.mkdir(parents=True, exist_ok=True)
    dirs.config.write_text("a file where the directory should be", encoding="utf-8")
    report = tmp_path / "bundle-install.txt"
    assert install(bundle, events, report=report) == 1
    message = report.read_text(encoding="utf-8")
    assert message.startswith(f"Nie można zapisać {dirs.file}: ")
    assert capsys.readouterr().err == message
    assert events == []  # the service is not registered without a config


def test_install_failure_without_report_option(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], tmp_path: Path
) -> None:
    service = FakeService(events, error=ServiceError("boom"))
    assert install(bundle, events, service=service, report=None) == 1
    assert list(tmp_path.glob("*.txt")) == []


def test_install_success_removes_old_report(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], tmp_path: Path
) -> None:
    report = tmp_path / "bundle-install.txt"
    report.write_text("old failure\n", encoding="utf-8")
    assert install(bundle, events, report=report) == 0
    assert not report.exists()
    assert install(bundle, events, report=report) == 0  # a missing report is fine too


def test_install_failure_replaces_old_report(
    dirs: SimpleNamespace, bundle: Bundle, events: list[Any], tmp_path: Path
) -> None:
    report = tmp_path / "bundle-install.txt"
    report.write_text("old failure, longer than the new one\n", encoding="utf-8")
    service = FakeService(events, error=ServiceError("new"))
    assert install(bundle, events, service=service, report=report) == 1
    assert report.read_text(encoding="utf-8") == "new\n"


def test_install_refused_without_bundle(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    events: list[Any],
) -> None:
    monkeypatch.setattr(paths, "bundle", lambda prefix=None: None)
    monkeypatch.setattr(
        "zerknij.platform.current_platform",
        lambda: SimpleNamespace(service=FakeService(events)),
    )
    assert cli.main(["bundle-install"]) == 1
    assert capsys.readouterr().err == "Ta komenda działa tylko w instalacji z instalatora\n"
    assert events == []
    assert not dirs.config.exists()


def test_install_early_failures_go_to_the_report_file(
    dirs: SimpleNamespace,
    bundle: Bundle,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    report = tmp_path / "bundle-install.txt"
    monkeypatch.setattr(paths, "bundle", lambda prefix=None: None)
    assert cli.main(["bundle-install", "--report", str(report)]) == 1
    message = "Ta komenda działa tylko w instalacji z instalatora\n"
    assert report.read_text(encoding="utf-8") == message
    assert capsys.readouterr().err == message

    def broken(prefix: Path | None = None) -> Bundle:
        raise paths.BundleError("bundle.json: nieczytelny")

    monkeypatch.setattr(paths, "bundle", broken)
    assert cli.main(["bundle-install", "--report", str(report)]) == 1
    assert report.read_text(encoding="utf-8") == "bundle.json: nieczytelny\n"

    monkeypatch.setattr(paths, "bundle", lambda prefix=None: bundle)
    monkeypatch.setattr("zerknij.platform.current_platform", lambda: SimpleNamespace(service=None))
    assert cli.main(["bundle-install", "--report", str(report)]) == 1
    assert report.read_text(encoding="utf-8") == "Brak ServiceInstaller na tej platformie\n"
    assert not dirs.config.exists()


def test_install_command_passes_bundle_report_and_executable(
    dirs: SimpleNamespace,
    bundle: Bundle,
    monkeypatch: pytest.MonkeyPatch,
    events: list[Any],
    tmp_path: Path,
) -> None:
    service = FakeService(events)
    monkeypatch.setattr(paths, "bundle", lambda prefix=None: bundle)
    monkeypatch.setattr(
        "zerknij.platform.current_platform", lambda: SimpleNamespace(service=service)
    )
    seen: dict[str, Any] = {}

    def fake_install(**kwargs: Any) -> int:
        seen.update(kwargs)
        return 7

    monkeypatch.setattr(bundle_commands, "bundle_install", fake_install)
    report = tmp_path / "r.txt"
    assert cli.main(["bundle-install", "--report", str(report)]) == 7
    assert seen["bundle"] is bundle
    assert seen["service"] is service
    assert seen["report"] == report
    assert seen["executable"].name.startswith(("python", "zerknij"))
    monkeypatch.setattr(bundle_commands, "bundle_install", fake_install)
    cli.main(["bundle-install"])
    assert seen["report"] is None


def answer(status: int) -> Any:
    """An async handler that answers with `status`."""

    async def handler(request: web.Request) -> web.Response:
        return web.Response(status=status)

    return handler


# --- service-stop ---


def stop(
    events: list[Any],
    *,
    service: FakeService | None = None,
    waits: Waits | None = None,
    url: str = URL,
) -> int:
    waits = waits or Waits(events)
    return service_stop(
        service=service or FakeService(events),  # type: ignore[arg-type]
        client_url=url,
        wait_gone=waits.gone,
    )


def test_stop_waits_until_api_gone(events: list[Any], capsys: pytest.CaptureFixture[str]) -> None:
    service = FakeService(events, stop_lines=["Zatrzymano zadanie Zerknij"])
    assert stop(events, service=service) == 0
    assert events == ["stop", ("gone", URL, 10.0)]
    assert capsys.readouterr().out == "Zatrzymano zadanie Zerknij\n"


def test_stop_nothing_running(events: list[Any], capsys: pytest.CaptureFixture[str]) -> None:
    assert stop(events) == 0  # `stop()` gave [] and nothing answers
    out = capsys.readouterr()
    assert (out.out, out.err) == ("", "")


def test_stop_fails_when_api_still_answers(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    assert stop(events, waits=Waits(events, result=False)) == 1
    assert capsys.readouterr().err == f"{STILL_RUNNING}\n"


def test_stop_service_error(events: list[Any], capsys: pytest.CaptureFixture[str]) -> None:
    service = FakeService(events, error=ServiceError("Harmonogram zadań: błąd 0x80070005"))
    assert stop(events, service=service) == 1
    assert capsys.readouterr().err == "Harmonogram zadań: błąd 0x80070005\n"
    assert events == ["stop"]  # an error is not followed by a wait that could pass


def test_stop_command_uses_the_configured_address(
    dirs: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, events: list[Any]
) -> None:
    dirs.config.mkdir(parents=True)
    dirs.file.write_text("version: 2\napi:\n  listen: 127.0.0.1:18765\n", encoding="utf-8")
    monkeypatch.setattr(
        "zerknij.platform.current_platform", lambda: SimpleNamespace(service=FakeService(events))
    )
    seen: dict[str, Any] = {}

    def fake_stop(**kwargs: Any) -> int:
        seen.update(kwargs)
        return 0

    monkeypatch.setattr(bundle_commands, "service_stop", fake_stop)
    assert cli.main(["service-stop"]) == 0  # works without a bundle: also in a checkout
    assert seen["client_url"] == "http://127.0.0.1:18765"


async def test_stop_never_succeeds_while_the_api_answers(
    events: list[Any], monkeypatch: pytest.MonkeyPatch, aiohttp_server: AiohttpServer
) -> None:
    """The real wait against a server that keeps answering, with a short timeout."""
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(bundle_commands, "GONE_TIMEOUT_S", 0.1)
    app = web.Application()
    app.router.add_get("/api/v1/state", answer(401))
    server = await aiohttp_server(app)
    code = await asyncio.to_thread(
        service_stop,
        service=FakeService(events),  # type: ignore[arg-type]
        client_url=f"http://127.0.0.1:{server.port}",
    )
    assert code == 1


# --- bundle-uninstall ---


def uninstall(
    events: list[Any],
    *,
    service: FakeService | None = None,
    waits: Waits | None = None,
    codes: dict[str, int] | None = None,
) -> int:
    waits = waits or Waits(events)
    codes = codes or {}

    def run_command(argv: list[str]) -> int:
        events.append(("command", argv))
        return codes.get(argv[0], 0)

    return bundle_uninstall(
        service=service or FakeService(events),  # type: ignore[arg-type]
        executable=EXECUTABLE,
        client_url=URL,
        wait_gone=waits.gone,
        run_command=run_command,
    )


EXECUTABLE = Path("C:/app/runtime/pythonw.exe")


class FailingService(FakeService):
    """A `FakeService` whose `failing` methods raise `error` and the others succeed."""

    def __init__(self, events: list[Any], failing: set[str], error: Exception) -> None:
        super().__init__(events)
        self.failing = failing
        self.exc = error

    def _call(self, name: str, event: Any, lines: list[str]) -> list[str]:
        self.events.append(event)
        if name in self.failing:
            raise self.exc
        return lines

    def install(self, executable: Path) -> list[str]:
        return self._call("install", ("install", executable), self.install_lines)

    def stop(self) -> list[str]:
        return self._call("stop", "stop", self.stop_lines)

    def uninstall(self) -> list[str]:
        return self._call("uninstall", "uninstall", self.uninstall_lines)


def test_uninstall_runs_every_step_in_order(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    service = FakeService(
        events,
        stop_lines=["Zatrzymano zadanie Zerknij"],
        uninstall_lines=["Usunięto zadanie Zerknij"],
    )
    assert uninstall(events, service=service) == 0
    # The daemon is gone before anything is removed (#102).
    assert events == [
        "stop",
        ("gone", URL, 10.0),
        "uninstall",
        ("command", ["claude-hooks", "uninstall"]),
        ("command", ["codex-hooks", "uninstall"]),
    ]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("Zatrzymano zadanie Zerknij\nUsunięto zadanie Zerknij\n", "")


def test_uninstall_removes_nothing_while_the_daemon_runs(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    """#102: a daemon started by hand holds the program's files; the autostart that `stop`
    disabled is registered again and the uninstaller is told to stop."""
    code = uninstall(events, waits=Waits(events, result=False))
    assert code == DAEMON_RUNNING_EXIT == 3
    assert events == ["stop", ("gone", URL, 10.0), ("install", EXECUTABLE)]
    out = capsys.readouterr()
    assert (out.out, out.err) == ("zainstalowano\n", f"{STILL_RUNNING}\n")


@pytest.mark.parametrize("error", [ServiceError("Harmonogram zadań: błąd 0x80070005"), OSError()])
def test_uninstall_daemon_running_restore_failure_is_reported(
    events: list[Any], capsys: pytest.CaptureFixture[str], error: Exception
) -> None:
    service = FailingService(events, {"stop", "install"}, error)
    code = uninstall(events, service=service, waits=Waits(events, result=False))
    assert code == DAEMON_RUNNING_EXIT
    assert events == ["stop", ("gone", URL, 10.0), ("install", EXECUTABLE)]
    err = capsys.readouterr().err.splitlines()
    if isinstance(error, ServiceError):
        assert err == [error.message, STILL_RUNNING, error.message]
    else:
        assert err == [
            "Nie można zatrzymać autostartu (OSError)",
            STILL_RUNNING,
            "Nie można przywrócić autostartu (OSError)",
        ]


def test_uninstall_stop_error_does_not_matter_once_the_daemon_is_gone(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    error = ServiceError("Harmonogram zadań: błąd 0x80070005")
    service = FailingService(events, {"stop"}, error)
    assert uninstall(events, service=service) == 0
    assert events[:3] == ["stop", ("gone", URL, 10.0), "uninstall"]
    assert capsys.readouterr().err == f"{error.message}\n"


def test_uninstall_continues_after_failures(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    error = ServiceError("Harmonogram zadań: błąd 0x80070005")
    code = uninstall(
        events,
        service=FailingService(events, {"uninstall"}, error),
        codes={"claude-hooks": 1, "codex-hooks": 2},
    )
    assert code == 1
    assert events == [
        "stop",
        ("gone", URL, 10.0),
        "uninstall",
        ("command", ["claude-hooks", "uninstall"]),
        ("command", ["codex-hooks", "uninstall"]),
    ]
    assert capsys.readouterr().err.splitlines() == [
        "Harmonogram zadań: błąd 0x80070005",
        "`claude-hooks uninstall` zakończyło się kodem 1",
        "`codex-hooks uninstall` zakończyło się kodem 2",
    ]


@pytest.mark.parametrize("failing", ["uninstall", "claude-hooks", "codex-hooks"])
def test_uninstall_one_failing_step_fails_the_command(events: list[Any], failing: str) -> None:
    service = (
        FailingService(events, {"uninstall"}, ServiceError("x")) if failing == "uninstall" else None
    )
    codes = {failing: 1} if failing.endswith("hooks") else None
    assert uninstall(events, service=service, codes=codes) == 1
    assert len(events) == 5  # the other steps ran


def test_uninstall_unexpected_error_in_the_service_step(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    class Exploding(FakeService):
        def uninstall(self) -> list[str]:
            self.events.append("uninstall")
            raise RuntimeError("secret detail")

    assert uninstall(events, service=Exploding(events)) == 1
    assert [e if isinstance(e, str) else e[0] for e in events] == [
        "stop",
        "gone",
        "uninstall",
        "command",
        "command",
    ]
    err = capsys.readouterr().err
    assert err == "Nie można usunąć autostartu (RuntimeError)\n"


def test_uninstall_raising_steps_do_not_stop_the_others(
    events: list[Any], capsys: pytest.CaptureFixture[str]
) -> None:
    async def broken_gone(url: str, timeout_s: float) -> bool:
        events.append("gone")
        raise OSError("secret detail")

    def run_command(argv: list[str]) -> int:
        events.append(argv[0])
        if argv[0] == "claude-hooks":
            raise SystemExit(2)  # argparse
        raise RuntimeError("secret detail")

    code = bundle_uninstall(
        service=FakeService(events),  # type: ignore[arg-type]
        executable=EXECUTABLE,
        client_url=URL,
        wait_gone=broken_gone,
        run_command=run_command,
    )
    # A check that cannot run does not block the uninstall for good.
    assert code == 1
    assert events == ["stop", "gone", "uninstall", "claude-hooks", "codex-hooks"]
    err = capsys.readouterr().err
    assert "secret detail" not in err
    assert len(err.splitlines()) == 3


def test_uninstall_refused_without_bundle(
    dirs: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    events: list[Any],
) -> None:
    monkeypatch.setattr(paths, "bundle", lambda prefix=None: None)
    monkeypatch.setattr(
        "zerknij.platform.current_platform", lambda: SimpleNamespace(service=FakeService(events))
    )
    assert cli.main(["bundle-uninstall"]) == 1
    assert capsys.readouterr().err == "Ta komenda działa tylko w instalacji z instalatora\n"
    assert events == []


def test_uninstall_hooks_not_installed_is_success(
    dirs: SimpleNamespace, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Today both hook commands say "Brak hooków Zerknij w <file>" and return 0 when nothing is
    installed (no settings file, no config), and touch nothing."""
    run = cli._module_command_runner()
    before = sorted(tmp_path.rglob("*"))
    assert run(["claude-hooks", "uninstall"]) == 0
    claude = capsys.readouterr()
    assert claude.out == f"Brak hooków Zerknij w {paths.claude_settings_file()}\n"
    assert claude.err == ""
    assert run(["codex-hooks", "uninstall"]) == 0
    codex = capsys.readouterr()
    assert codex.out == f"Brak hooków Zerknij w {Path(os.environ['CODEX_HOME']) / 'hooks.json'}\n"
    assert codex.err == ""
    assert sorted(tmp_path.rglob("*")) == before

    events: list[Any] = []
    code = bundle_uninstall(
        service=FakeService(events),  # type: ignore[arg-type]
        executable=EXECUTABLE,
        client_url=URL,
        wait_gone=Waits(events).gone,
        run_command=run,
    )
    assert code == 0
    assert capsys.readouterr().err == ""


def test_uninstall_removes_installed_hooks(
    dirs: SimpleNamespace, capsys: pytest.CaptureFixture[str]
) -> None:
    run = cli._module_command_runner()
    assert run(["claude-hooks", "install"]) == 0
    assert run(["codex-hooks", "install"]) == 0
    claude_settings = paths.claude_settings_file()
    assert "hooks" in json.loads(claude_settings.read_text(encoding="utf-8"))
    capsys.readouterr()

    events: list[Any] = []
    waits = Waits(events)
    code = bundle_uninstall(
        service=FakeService(events),  # type: ignore[arg-type]
        executable=EXECUTABLE,
        client_url=URL,
        wait_gone=waits.gone,
        run_command=run,
    )
    assert code == 0
    assert "hooks" not in json.loads(claude_settings.read_text(encoding="utf-8"))
    assert not paths.codex_hook_script().exists()
    assert paths.claude_hook_script().exists()  # the Claude script stays (§7.12)
    assert "Usunięto wpisy hooków Zerknij" in capsys.readouterr().out


def test_module_command_runner_rejects_a_core_command() -> None:
    with pytest.raises(ValueError, match="not a module command"):
        cli._module_command_runner()(["schema"])


# --- the waits against a real local server ---


async def test_wait_api_up_polls_until_ok(
    aiohttp_server: AiohttpServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    token_file = tmp_path / "api_token"
    token = ensure_api_token(token_file)
    seen: list[str | None] = []

    async def state(request: web.Request) -> web.Response:
        seen.append(request.headers.get("Authorization"))
        if len(seen) < 3:
            return web.Response(status=503)
        return web.json_response({"topics": {}})

    app = web.Application()
    app.router.add_get("/api/v1/state", state)
    server = await aiohttp_server(app)
    assert await wait_api_up(f"http://127.0.0.1:{server.port}", token_file, 5.0) is True
    assert seen == [f"Bearer {token}"] * 3


async def test_wait_api_up_waits_for_the_token_file(
    aiohttp_server: AiohttpServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    token_file = tmp_path / "later" / "api_token"
    app = web.Application()
    app.router.add_get("/api/v1/state", answer(200))
    server = await aiohttp_server(app)

    async def create() -> None:
        await asyncio.sleep(0.05)
        token_file.parent.mkdir()
        ensure_api_token(token_file)

    task = asyncio.create_task(create())
    assert await wait_api_up(f"http://127.0.0.1:{server.port}", token_file, 5.0) is True
    await task


async def test_wait_api_up_times_out_on_refused_connection(
    unused_tcp_port: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    token_file = tmp_path / "api_token"
    ensure_api_token(token_file)
    url = f"http://127.0.0.1:{unused_tcp_port}"
    assert await wait_api_up(url, token_file, 0.1) is False
    assert await wait_api_up(url, tmp_path / "no-token", 0.1) is False


async def test_wait_api_up_rejected_token_is_not_up(
    aiohttp_server: AiohttpServer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    token_file = tmp_path / "api_token"
    ensure_api_token(token_file)
    app = web.Application()
    app.router.add_get("/api/v1/state", answer(401))
    server = await aiohttp_server(app)
    assert await wait_api_up(f"http://127.0.0.1:{server.port}", token_file, 0.1) is False


async def test_wait_api_gone_on_refused_connection(
    unused_tcp_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    # Windows refuses a loopback connect to a closed port only after about 2 s (SYN retries).
    assert await wait_api_gone(f"http://127.0.0.1:{unused_tcp_port}", 5.0) is True


@pytest.mark.parametrize("status", [200, 401, 404, 500])
async def test_wait_api_gone_false_while_anything_answers(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    app = web.Application()
    app.router.add_get("/api/v1/state", answer(status))
    server = await aiohttp_server(app)
    assert await wait_api_gone(f"http://127.0.0.1:{server.port}", 0.1) is False


async def test_wait_api_gone_when_the_server_stops_meanwhile(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    app = web.Application()
    app.router.add_get("/api/v1/state", answer(200))
    server = await aiohttp_server(app)
    url = f"http://127.0.0.1:{server.port}"

    async def close() -> None:
        await asyncio.sleep(0.05)
        await server.close()

    task = asyncio.create_task(close())
    assert await wait_api_gone(url, 5.0) is True
    await task


async def test_wait_api_gone_on_slow_refusal(
    unused_tcp_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Windows refuses a connect to a closed port only after about 2 s: that is "gone", not a
    hang (the request timeout is patched far below the delay)."""
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(bundle_commands, "REQUEST_TIMEOUT_S", 0.05)

    async def slow_refusal(sock: Any, address: Any) -> None:
        await asyncio.sleep(0.2)
        raise ConnectionRefusedError(10061, "refused")

    monkeypatch.setattr(asyncio.get_running_loop(), "sock_connect", slow_refusal)
    assert await wait_api_gone(f"http://127.0.0.1:{unused_tcp_port}", 5.0) is True


async def test_waits_hold_their_budget_against_a_stalled_connect(
    unused_tcp_port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)

    async def stalled(sock: Any, address: Any) -> None:
        await asyncio.sleep(30)

    monkeypatch.setattr(asyncio.get_running_loop(), "sock_connect", stalled)
    started = time.monotonic()
    assert await wait_api_gone(f"http://127.0.0.1:{unused_tcp_port}", 0.3) is False
    assert time.monotonic() - started < 2.0


async def test_wait_api_gone_a_hanging_server_still_runs(
    aiohttp_server: AiohttpServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(bundle_commands, "POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(bundle_commands, "REQUEST_TIMEOUT_S", 0.05)

    async def hang(request: web.Request) -> web.Response:
        await asyncio.sleep(5)
        return web.Response()

    app = web.Application()
    app.router.add_get("/api/v1/state", hang)
    server = await aiohttp_server(app)
    assert await wait_api_gone(f"http://127.0.0.1:{server.port}", 0.2) is False
