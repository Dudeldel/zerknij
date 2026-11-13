"""`bundle-install`, `service-stop` and `bundle-uninstall`: what the installer's Inno Setup script
calls (it only copies files). Neutral: everything OS-specific is behind `ServiceInstaller`.

"Stopped" means the API no longer answers (plan note 7): that also catches a daemon started by
hand, which would hold the runtime's files as well. A failure of `bundle-install` goes to stderr
and to the `--report` file too (plan note 6): Inno cannot read a hidden process's stderr.
`bundle-install` removes the quit marker first, so that an upgrade after "Zakończ" in the tray
starts the daemon (tray plan T3). It names a config or secrets error right away (#101), and
`bundle-uninstall` removes nothing while the daemon still runs (#102).
"""

import asyncio
import os
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path

import aiohttp

from zerknij import paths, quit_marker
from zerknij.api.auth import TokenFileError, read_api_token
from zerknij.config import ApiConfig, ConfigError, load_config
from zerknij.config_files import dump_yaml, sync_dir, write_temp
from zerknij.paths import Bundle
from zerknij.platform.service import ServiceError, ServiceInstaller
from zerknij.secrets import SecretsError, load_secrets
from zerknij.settings.save import NEW_CONFIG_MODE

__all__ = [
    "BUNDLE_ONLY_MESSAGE",
    "DAEMON_RUNNING_EXIT",
    "bundle_install",
    "bundle_uninstall",
    "minimal_config",
    "remove_quit_marker",
    "report_failure",
    "service_stop",
    "up_timeout_message",
    "wait_api_gone",
    "wait_api_up",
]

BUNDLE_ONLY_MESSAGE = "Ta komenda działa tylko w instalacji z instalatora"
STILL_RUNNING_MESSAGE = (
    "Daemon dalej działa (może uruchomiony ręcznie); zamknij go i spróbuj ponownie"
)

# `bundle-uninstall`'s exit code when the daemon still runs and nothing was removed; the
# uninstaller (zerknij.iss) then stops before it deletes anything.
DAEMON_RUNNING_EXIT = 3

UP_TIMEOUT_S = 20.0
GONE_TIMEOUT_S = 10.0
# Between two polls of the API (tests patch it).
POLL_INTERVAL_S = 0.5
# A daemon that does not answer a request within this counts as running.
REQUEST_TIMEOUT_S = 2.0
# Windows refuses a loopback connect to a closed port only after about 2 s (SYN retries), so
# the connect gets more room than `REQUEST_TIMEOUT_S`: a refusal must not look like a hang.
CONNECT_TIMEOUT_S = 5.0
STATE_PATH = "/api/v1/state"
HTTP_OK = 200

type WaitUp = Callable[[str, Path, float], Coroutine[object, object, bool]]
type WaitGone = Callable[[str, float], Coroutine[object, object, bool]]


def minimal_config(ui_dir: Path) -> dict[str, object]:
    """The first config of an installation: the web display from the bundle, the board on and the
    Claude module off until its wizard turns it on (on by default, it would report Claude Code's
    missing hooks and ccusage on a machine that may have neither; I6)."""
    return {
        "version": 2,
        "ui": {"dir": str(ui_dir)},
        "display_usb": {"enabled": True},
        "claude": {"enabled": False},
    }


def _client_timeout() -> aiohttp.ClientTimeout:
    return aiohttp.ClientTimeout(
        total=None, sock_connect=CONNECT_TIMEOUT_S, sock_read=REQUEST_TIMEOUT_S
    )


async def _poll(check: Callable[[], Awaitable[bool]], timeout_s: float) -> bool:
    """Runs `check` every `POLL_INTERVAL_S` until it is true; false after `timeout_s`. A single
    `check` is cut off at the deadline too, so the budget holds."""
    deadline = time.monotonic() + timeout_s
    while True:
        try:
            async with asyncio.timeout(max(deadline - time.monotonic(), 0)):
                if await check():
                    return True
        except TimeoutError:
            pass
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        await asyncio.sleep(min(POLL_INTERVAL_S, remaining))


async def wait_api_gone(client_url: str, timeout_s: float) -> bool:
    """Whether the API stopped answering within `timeout_s`: a refused connection is "gone";
    an answer of any status (or a hang) means it still runs."""
    timeout = _client_timeout()

    async def gone() -> bool:
        try:
            async with (
                aiohttp.ClientSession(timeout=timeout) as http,
                http.get(f"{client_url}{STATE_PATH}"),
            ):
                return False
        except aiohttp.ClientConnectorError:
            return True
        except (aiohttp.ClientError, TimeoutError):
            return False

    return await _poll(gone, timeout_s)


async def wait_api_up(client_url: str, token_file: Path, timeout_s: float) -> bool:
    """Whether `GET /api/v1/state` with the token from `token_file` answers 200 within
    `timeout_s`; a missing token file and a refused connection are retried."""
    timeout = _client_timeout()

    async def up() -> bool:
        try:
            token = read_api_token(token_file)
        except (FileNotFoundError, TokenFileError):
            return False  # the daemon creates it on its first start
        try:
            async with (
                aiohttp.ClientSession(
                    headers={"Authorization": f"Bearer {token}"}, timeout=timeout
                ) as http,
                http.get(f"{client_url}{STATE_PATH}") as response,
            ):
                return response.status == HTTP_OK
        except (aiohttp.ClientError, TimeoutError):
            return False

    return await _poll(up, timeout_s)


def _client_url() -> str:
    """From the config when it loads, else the default `api` (as `CommandContext.client_url`).

    The twin of `cli._client_url`; read after the config is written, so that a first install
    polls the address of the config it just made.
    """
    try:
        return load_config(paths.config_file()).api.client_url
    except ConfigError:
        return ApiConfig().client_url


def _config_failure(config: Path) -> str | None:
    """The config or secrets error that would stop `zerknij run`, worded as it prints it;
    `None` when both load."""
    try:
        load_secrets(paths.secrets_file(), load_config(config))
    except (ConfigError, SecretsError) as exc:
        return str(exc)
    return None


def _reason(exc: OSError) -> str:
    return exc.strerror or type(exc).__name__


def _write_minimal_config(path: Path, ui_dir: Path) -> None:
    """Creates `path` the way the settings panel creates `config.yaml` (a temporary file with
    the panel's mode, synced, renamed); an `OSError` is the caller's."""
    directory = path.parent
    directory.mkdir(parents=True, exist_ok=True)
    temp = write_temp(directory, path.name, dump_yaml(minimal_config(ui_dir)), NEW_CONFIG_MODE)
    try:
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    sync_dir(directory)


def up_timeout_message(timeout_s: float = UP_TIMEOUT_S) -> str:
    """What a command says when the daemon's API did not come up within `timeout_s`."""
    log_file = paths.log_file()
    detail = "" if log_file is None else f"; szczegóły w {log_file}"
    return f"Daemon nie odpowiada po {timeout_s:g} s{detail}"


def remove_quit_marker() -> str | None:
    """Removes the quit marker ("Zakończ" in the tray) before the daemon is started; the error
    message when it cannot be removed (a daemon started with it would exit at once)."""
    state_dir = paths.state_dir()
    try:
        quit_marker.remove(state_dir)
    except OSError as exc:
        return f"Nie można usunąć {quit_marker.path(state_dir)}: {_reason(exc)}"
    return None


def report_failure(message: str, report: Path | None) -> int:
    """Prints `message` to stderr and writes it to the `report` file; returns exit code 1."""
    print(message, file=sys.stderr)
    if report is not None:
        try:
            report.write_text(f"{message}\n", encoding="utf-8", newline="\n")  # LF on Windows too
        except OSError:
            pass  # stderr has it; the installer then says it has no details
    return 1


def bundle_install(
    *,
    bundle: Bundle,
    service: ServiceInstaller,
    executable: Path,
    wait_up: WaitUp = wait_api_up,
    report: Path | None,
) -> int:
    """First config (never touching an existing file, valid or not), the autostart, then waits
    for the daemon's API. Exit code 0 or 1; failures also go to the `report` file.

    A config or secrets error is reported at once instead of the API timeout (the daemon would
    only exit with it). The autostart is installed all the same: its repetition starts the
    daemon by itself once the file is fixed.
    """
    config = paths.config_file()
    # `lexists`: a dangling link or a directory there is an existing entry too.
    if not os.path.lexists(config):
        try:
            _write_minimal_config(config, bundle.share / "ui")
        except OSError as exc:
            return report_failure(f"Nie można zapisać {config}: {_reason(exc)}", report)
    config_failure = _config_failure(config)
    # An upgrade after "Zakończ" must start the daemon, not a daemon that exits at once.
    failure = remove_quit_marker()
    if failure is not None:
        return report_failure(failure, report)
    try:
        lines = service.install(executable)
    except ServiceError as exc:
        return report_failure(exc.message, report)
    for line in lines:
        print(line)
    if config_failure is not None:
        return report_failure(config_failure, report)
    if not asyncio.run(wait_up(_client_url(), paths.api_token_file(), UP_TIMEOUT_S)):
        return report_failure(up_timeout_message(), report)
    if report is not None:
        try:
            report.unlink(missing_ok=True)  # a report of an earlier run is no longer true
        except OSError:
            pass
    return 0


def service_stop(
    *, service: ServiceInstaller, client_url: str, wait_gone: WaitGone = wait_api_gone
) -> int:
    """Asks the service manager to stop the daemon, then waits until the API is gone. 0 only when
    nothing answers any more."""
    try:
        lines = service.stop()
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    if not asyncio.run(wait_gone(client_url, GONE_TIMEOUT_S)):
        print(STILL_RUNNING_MESSAGE, file=sys.stderr)
        return 1
    return 0


HOOK_COMMANDS = (["claude-hooks", "uninstall"], ["codex-hooks", "uninstall"])


def _stop_daemon(service: ServiceInstaller, client_url: str, wait_gone: WaitGone) -> bool:
    """Stops the autostart's daemon and waits until the API is gone; false only when a daemon
    still answers. A check that cannot run counts as gone (reported): a broken check must not
    block the uninstall for good."""
    try:
        for line in service.stop():
            print(line)
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)  # the API decides whether the daemon still runs
    except Exception as exc:
        print(f"Nie można zatrzymać autostartu ({type(exc).__name__})", file=sys.stderr)
    try:
        gone = asyncio.run(wait_gone(client_url, GONE_TIMEOUT_S))
    except Exception as exc:
        print(f"Nie można sprawdzić, czy daemon działa ({type(exc).__name__})", file=sys.stderr)
        return True
    if not gone:
        print(STILL_RUNNING_MESSAGE, file=sys.stderr)
    return gone


def _restore_autostart(service: ServiceInstaller, executable: Path) -> None:
    """Registers the autostart again after `stop` disabled it, so that a cancelled uninstall
    leaves it as it was."""
    try:
        for line in service.install(executable):
            print(line)
    except ServiceError as exc:
        print(exc.message, file=sys.stderr)
    except Exception as exc:
        print(f"Nie można przywrócić autostartu ({type(exc).__name__})", file=sys.stderr)


def bundle_uninstall(
    *,
    service: ServiceInstaller,
    executable: Path,
    client_url: str,
    wait_gone: WaitGone = wait_api_gone,
    run_command: Callable[[list[str]], int],
) -> int:
    """Stops the daemon, then removes the autostart and the Claude Code and Codex hooks.

    A daemon that still runs (started by hand) holds the program's files: then nothing is
    removed, the autostart is registered again and the exit code is `DAEMON_RUNNING_EXIT`.
    Otherwise every step runs even when an earlier one failed; exit code 1 if any did.
    """
    if not _stop_daemon(service, client_url, wait_gone):
        _restore_autostart(service, executable)
        return DAEMON_RUNNING_EXIT
    failed = False

    def fail(message: str) -> None:
        nonlocal failed
        failed = True
        print(message, file=sys.stderr)

    try:
        for line in service.uninstall():
            print(line)
    except ServiceError as exc:
        fail(exc.message)
    except Exception as exc:
        fail(f"Nie można usunąć autostartu ({type(exc).__name__})")
    for argv in HOOK_COMMANDS:
        name = " ".join(argv)
        try:
            code = run_command(argv)
        except (Exception, SystemExit) as exc:
            fail(f"`{name}` nie powiodło się ({type(exc).__name__})")
            continue
        if code != 0:
            fail(f"`{name}` zakończyło się kodem {code}")
    return 1 if failed else 0
