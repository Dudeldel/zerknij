"""Module status for the settings panel (plan S14): the doctor's checks run inside the daemon.

The core lines are the doctor's apart from those that query the daemon's own API (plan, note 22):
the config, token and secrets files as they are now, lock detection, the serial ports when the
config file enables the USB display, and the service. The module lines are each built module's
`parts.checks` as the running daemon built them; modules run in parallel, each module's checks in
order, a module limited to `STATUS_TIMEOUT_S`. A disabled module has no lines, only the loader's
reason.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from zerknij.core.checks import Check, check_to_json
from zerknij.core.clock import Clock
from zerknij.core.i18n import Message
from zerknij.core.loader import BuiltModule, Resolution
from zerknij.core.modules import Module
from zerknij.doctor import (
    check_config,
    check_secrets,
    check_token,
    lock_checks,
    log_checks,
    run_module_checks,
    serial_checks,
    service_checks,
)
from zerknij.platform import Platform

__all__ = [
    "STATUS_TIMEOUT_S",
    "ModuleStatus",
    "StatusBoard",
    "StatusReport",
    "report_to_json",
]

# How long one module's checks (or one group of core lines) may take.
STATUS_TIMEOUT_S = 30


@dataclass(frozen=True)
class ModuleStatus:
    enabled: bool
    reason: Message | None  # the loader's reason for a disabled module
    checks: list[Check]


@dataclass(frozen=True)
class StatusReport:
    checked_at: datetime
    core: list[Check]
    modules: dict[str, ModuleStatus]  # registry order


def report_to_json(report: StatusReport) -> dict[str, Any]:
    return {
        "checked_at": report.checked_at.isoformat(),
        "core": [check_to_json(check) for check in report.core],
        "modules": {
            id: {
                "enabled": status.enabled,
                "reason": None if status.reason is None else status.reason.to_json(),
                "checks": [check_to_json(check) for check in status.checks],
            }
            for id, status in report.modules.items()
        },
    }


def _error(exc: Exception) -> Message:
    return Message("check.check_failed", {"error": type(exc).__name__})


async def _limited(
    lines: Awaitable[list[Check]], failed: Callable[[Message], Check]
) -> list[Check]:
    """`lines` within `STATUS_TIMEOUT_S`; otherwise (or on an exception) the one ✘ line `failed`
    makes of what happened."""
    timeout = STATUS_TIMEOUT_S
    scope = asyncio.timeout(timeout)
    try:
        async with scope:
            return await lines
    except TimeoutError as exc:
        if scope.expired():
            return [failed(Message("check.timeout", {"seconds": f"{timeout:g}"}))]
        return [failed(_error(exc))]  # a check's own timeout, not this limit
    except Exception as exc:
        return [failed(_error(exc))]


def _or_failed[T](
    check: Callable[[], tuple[Check, T]], failed: Callable[[Message], Check]
) -> tuple[Check, T | None]:
    """A file check's line and value; on an exception the ✘ line `failed` makes, and no value."""
    try:
        return check()
    except Exception as exc:
        return failed(_error(exc)), None


class StatusBoard:
    """The last status report, and one run at a time to make a new one."""

    def __init__(
        self,
        *,
        modules: Sequence[Module[Any, Any]],
        resolution: Resolution,
        built: Sequence[BuiltModule],
        platform: Platform,
        clock: Clock,
        config_path: Path,
        secrets_path: Path,
        token_path: Path,
    ) -> None:
        self._modules = tuple(modules)
        self._reasons = {disabled.module.id: disabled.reason for disabled in resolution.disabled}
        self._built = {item.module.id: item for item in built}
        self._platform = platform
        self._clock = clock
        self._config_path = config_path
        self._secrets_path = secrets_path
        self._token_path = token_path
        self.last: StatusReport | None = None
        self._running: asyncio.Task[StatusReport] | None = None

    async def refresh(self) -> StatusReport:
        """Runs the checks, or joins the run in progress, and keeps its report."""
        if self._running is None:
            self._running = asyncio.create_task(self._run())
        # Shielded: a caller that goes away (a closed request) does not end the run for others.
        return await asyncio.shield(self._running)

    async def close(self) -> None:
        """Cancel a run in progress (the daemon is stopping)."""
        running, self._running = self._running, None
        if running is not None:
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)

    async def _run(self) -> StatusReport:
        try:
            core, modules = await asyncio.gather(
                self._core(), asyncio.gather(*(self._module(module) for module in self._modules))
            )
            report = StatusReport(
                checked_at=self._clock.now(),
                core=core,
                modules={
                    module.id: status for module, status in zip(self._modules, modules, strict=True)
                },
            )
            self.last = report
            return report
        finally:
            # A cancelled run may end after `close()` and a newer run started: keep that one.
            if self._running is asyncio.current_task():
                self._running = None

    async def _core(self) -> list[Check]:
        def files() -> tuple[list[Check], bool]:
            config_check, config = _or_failed(
                lambda: check_config(self._config_path),
                lambda message: Check.from_message("check_name.config", False, message),
            )
            token_check, _token = _or_failed(
                lambda: check_token(self._token_path),
                lambda message: Check.from_message("check_name.api_token", False, message),
            )
            secrets_check, _secrets = _or_failed(
                lambda: check_secrets(config, self._secrets_path),
                lambda message: Check.from_message("check_name.secrets", False, message),
            )
            usb = config is not None and config.display_usb.enabled
            return [config_check, token_check, secrets_check], usb

        lines, usb = await asyncio.to_thread(files)
        platform = self._platform
        groups = [
            _limited(
                lock_checks(platform),
                lambda message: Check.from_message("check_name.lock", False, message),
            )
        ]
        if usb:
            groups.append(
                _limited(
                    serial_checks(platform),
                    lambda message: Check.from_message("check_name.display_usb", False, message),
                )
            )
        groups.append(
            _limited(
                service_checks(platform),
                lambda message: Check.from_message("check_name.service", False, message),
            )
        )
        for group in await asyncio.gather(*groups):
            lines.extend(group)
        lines.extend(log_checks())
        return lines

    async def _module(self, module: Module[Any, Any]) -> ModuleStatus:
        item = self._built.get(module.id)
        if item is None:
            return ModuleStatus(enabled=False, reason=self._reasons.get(module.id), checks=[])
        checks = await _limited(
            run_module_checks(module, item.parts.checks),
            lambda message: Check.from_message(
                "check_name.module", False, message, name_params={"id": module.id}
            ),
        )
        return ModuleStatus(enabled=True, reason=None, checks=checks)
