import pytest
from pydantic import Field, SecretStr

from zerknij.core.model import Strict
from zerknij.core.sections import SecretsModel, SectionSpec


class _Inner(SecretsModel):
    token: SecretStr


class _Secrets(SecretsModel):
    a: SecretStr | None = None
    inner: _Inner | None = None
    many: dict[str, _Inner] = Field(default_factory=dict)


class _Cfg(Strict):
    x: int = 1


def test_mask_values_finds_nested_secrets() -> None:
    secrets = _Secrets(
        a=SecretStr("one"),
        inner=_Inner(token=SecretStr("two")),
        many={"k": _Inner(token=SecretStr("three"))},
    )
    assert sorted(secrets.mask_values()) == ["one", "three", "two"]
    assert _Secrets().mask_values() == []


@pytest.mark.parametrize("bad", ["", "Abc", "1a", "a-b", "a b"])
def test_invalid_id_raises(bad: str) -> None:
    with pytest.raises(ValueError):
        SectionSpec(id=bad, model=_Cfg)


def test_defaults() -> None:
    spec = SectionSpec(id="a_1", model=_Cfg)
    assert not spec.default_enabled
    assert spec.secrets_model is None
    assert spec.required_secrets(_Cfg()) == ()
