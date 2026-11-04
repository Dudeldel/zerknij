"""The `tray` config section: no settings, it only allows `enabled: false`."""

from zerknij.core.model import Strict
from zerknij.core.sections import SecretsModel, SectionSpec


class TrayConfig(Strict):
    pass


TRAY_SECTION: SectionSpec[TrayConfig, SecretsModel] = SectionSpec(
    id="tray", model=TrayConfig, default_enabled=True
)
