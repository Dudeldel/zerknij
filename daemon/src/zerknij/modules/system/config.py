"""The `system` config section: no settings, it only allows `enabled: false`."""

from zerknij.core.model import Strict
from zerknij.core.sections import SecretsModel, SectionSpec


class SystemConfig(Strict):
    pass


SYSTEM_SECTION: SectionSpec[SystemConfig, SecretsModel] = SectionSpec(
    id="system", model=SystemConfig, default_enabled=True
)
