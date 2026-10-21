"""The `example` config section: change the fields, their validation and the required secrets.

The settings panel renders the section's form from its JSON Schema, so every field needs one of
the shapes of `zerknij.settings.shapes` (`tests/settings/test_shapes_contract.py`): `string`,
`path`, `integer`, `number`, `boolean`, `enum` (`Literal`), `string_list`, `number_list`,
`object_list` (a list of nested models), `object` (a nested model), `secret` (`SecretStr`, in
`secrets.py`), `optional` (`X | None`), `fixed_key_map` (`dict[Literal[...], Model]`),
`constant_or` (`Literal[...] | X`) and `tagged_union_list` (a list of a tagged union written as
`{kind: {fields}}`). A `default_factory` is called for the form's default.
"""

from pydantic import Field, field_validator

from zerknij.core.model import Strict, custom_error
from zerknij.core.sections import SectionSpec
from zerknij.core.urls import is_web_url
from zerknij.modules._template.secrets import ExampleSecrets


class ExampleConfig(Strict):
    url: str = "https://api.example.com/status"
    interval_s: float = Field(default=300, ge=30)

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        if not is_web_url(value):
            raise custom_error(
                "example.error.web_url", "musi być adresem http lub https z nazwą hosta"
            )
        return value


def _required_secrets(_config: ExampleConfig) -> tuple[str, ...]:
    """Fields of `ExampleSecrets` that `secrets.yaml` must have while this section is enabled."""
    return ("api_token",)


EXAMPLE_SECTION: SectionSpec[ExampleConfig, ExampleSecrets] = SectionSpec(
    id="example",
    model=ExampleConfig,
    secrets_model=ExampleSecrets,
    required_secrets=_required_secrets,
)
