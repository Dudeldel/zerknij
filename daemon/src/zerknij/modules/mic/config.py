"""The `mic` config section: no settings, it only allows `enabled: false`."""

from zerknij.core.model import Strict
from zerknij.core.sections import SecretsModel, SectionSpec


class MicConfig(Strict):
    pass


MIC_SECTION: SectionSpec[MicConfig, SecretsModel] = SectionSpec(
    id="mic", model=MicConfig, default_enabled=True
)
