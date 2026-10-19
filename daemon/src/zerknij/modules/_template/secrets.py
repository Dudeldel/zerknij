"""The module's part of `secrets.yaml` (section `example`): change the secret fields here.

Keep secrets out of `config.yaml`. Every `SecretStr` is masked in the logs by
`SecretsModel.mask_values`; a module without secrets leaves this file out.
"""

from pydantic import SecretStr

from zerknij.core.sections import SecretsModel


class ExampleSecrets(SecretsModel):
    api_token: SecretStr
