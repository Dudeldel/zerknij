"""Tray icon (Windows, Linux): the daemon's state in the notification area, with a menu that opens
the display and the settings panel and quits until the next login. No topics: it follows `health`.
"""

from zerknij.contracts.desktop import DESKTOP_SHELL
from zerknij.core.modules import Module, ModuleContext, ModuleParts
from zerknij.core.sections import SecretsModel
from zerknij.modules.tray.checks import tray_checks
from zerknij.modules.tray.config import TRAY_SECTION, TrayConfig
from zerknij.modules.tray.runner import TrayRunner
from zerknij.modules.tray.view import default_icons
from zerknij.platform.base import Capability

__all__ = ["MODULE", "TRAY_SECTION"]


def _build(ctx: ModuleContext[TrayConfig, SecretsModel]) -> ModuleParts:
    tray = ctx.platform.tray
    assert tray is not None  # `requires_platform`
    checks = tray_checks(tray)
    shell = ctx.optional_service(DESKTOP_SHELL)
    if shell is None:  # `doctor` and the settings wizard: nothing to run, only the check
        return ModuleParts(checks=checks)
    runner = TrayRunner(tray=tray, store=ctx.store, shell=shell, icons=default_icons())
    return ModuleParts(checks=checks, on_start=[runner.start], on_stop=[runner.stop])


MODULE: Module[TrayConfig, SecretsModel] = Module(
    id="tray",
    name="Ikona w zasobniku",
    package=__name__,
    section=TRAY_SECTION,
    build=_build,
    requires_platform=frozenset({Capability.TrayIcon}),
    optional_requires=(DESKTOP_SHELL,),
)
