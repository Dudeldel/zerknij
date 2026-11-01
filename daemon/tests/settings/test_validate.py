"""`POST /api/v1/settings/validate`: the posted config and secret changes, checked (plan S10)."""

from pathlib import Path
from typing import Any

import pytest

from tests.settings.conftest import OpenApi
from zerknij.settings.api import MASK, VALIDATE_PATH
from zerknij.settings.save import SecretChange, apply_secret_changes

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


JIRA = {"site": "https://example.atlassian.net", "statuses": ["In Dev"]}


def change(path: str, value: str | None = None, *, section: str = "atlassian") -> dict[str, Any]:
    item: dict[str, Any] = {"section": section, "path": path.split(".")}
    if value is None:
        item["op"] = "remove"
    else:
        item |= {"op": "set", "value": value}
    return item


async def test_errors_with_paths_and_codes(open_api: OpenApi) -> None:
    api = await open_api()
    config = {
        "version": 2,
        "weather": {"latitude": 100, "longitude": "east"},
        "privacy": {"show_counts": "maybe"},
        "bogus": 1,
    }
    reply = await api.post(VALIDATE_PATH, {"config": config, "secret_changes": []})
    assert reply.status == 200
    body = reply.json()
    assert body["ok"] is False
    assert body["errors"] == [
        {"path": ["privacy", "show_counts"], "code": "bool_parsing", "params": {}},
        {"path": ["weather", "latitude"], "code": "less_than_equal", "params": {"le": "90"}},
        {"path": ["weather", "longitude"], "code": "float_parsing", "params": {}},
        {"path": ["bogus"], "code": "core.error.unknown_key", "params": {}},
    ]
    valid = {"version": 2, "weather": {"latitude": 52.2, "longitude": 21.0}}
    reply = await api.post(VALIDATE_PATH, {"config": valid})
    assert reply.json() == {"ok": True, "errors": []}


async def test_custom_validator_code_and_params(open_api: OpenApi) -> None:
    api = await open_api()
    macro = {"id": "standup", "label": "x", "steps": [{"wait": {"seconds": 1}}]}
    config = {"version": 2, "api": {"listen": "nope"}, "macros": {"items": [macro]}}
    body = (await api.post(VALIDATE_PATH, {"config": config})).json()
    assert body["errors"] == [
        {"path": ["api"], "code": "core.error.listen_format", "params": {"listen": "'nope'"}},
        {
            "path": ["macros", "items", 0, "id"],
            "code": "macros.error.macro_id_reserved",
            "params": {"value": "standup"},
        },
    ]


async def test_secret_required_error(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    config = {"version": 2, "atlassian": {"jira": JIRA}}
    body = (await api.post(VALIDATE_PATH, {"config": config})).json()
    assert body["errors"] == [
        {
            "path": ["secrets", "atlassian", "jira"],
            "code": "core.error.secret_required",
            "params": {"section": "atlassian", "field": "jira"},
        }
    ]
    changes = [change("jira.email", "me@example.com"), change("jira.api_token", "tok3n")]
    body = (await api.post(VALIDATE_PATH, {"config": config, "secret_changes": changes})).json()
    assert body == {"ok": True, "errors": []}
    # Errors in the secrets go under `secrets`; the file itself is never written.
    changes = [change("jira.api_token", "tok3n")]
    body = (await api.post(VALIDATE_PATH, {"config": config, "secret_changes": changes})).json()
    assert body["errors"] == [
        {"path": ["secrets", "atlassian", "jira", "email"], "code": "missing", "params": {}}
    ]
    assert not (config_dir / "secrets.yaml").exists()
    # A removal applies to the file's secrets.
    (config_dir / "secrets.yaml").write_text(
        "version: 2\natlassian:\n  jira:\n    email: a@example.com\n    api_token: t\n",
        encoding="utf-8",
    )
    assert (await api.post(VALIDATE_PATH, {"config": config})).json()["ok"] is True
    changes = [change("jira.email"), change("jira.api_token")]
    body = (await api.post(VALIDATE_PATH, {"config": config, "secret_changes": changes})).json()
    assert [error["code"] for error in body["errors"]] == ["core.error.secret_required"]


async def test_secret_change_values_not_echoed(open_api: OpenApi) -> None:
    api = await open_api()
    marker = "SEKRET-value"
    # The posted value fails its validator; another field's error would quote it.
    standup = {"repos": ["/repo"], "author_email": marker}
    config = {"version": 2, "atlassian": {"jira": JIRA}, "macros": {"standup": standup}}
    changes = [change("jira.email", marker), change("jira.api_token", f"bad {marker}")]
    reply = await api.post(VALIDATE_PATH, {"config": config, "secret_changes": changes})
    assert reply.status == 200
    assert marker not in reply.text
    errors = reply.json()["errors"]
    assert {
        "path": ["macros", "standup", "author_email"],
        "code": "macros.error.invalid_email",
        "params": {"value": MASK},
    } in errors
    assert {
        "path": ["secrets", "atlassian", "jira", "api_token"],
        "code": "atlassian.error.no_whitespace",
        "params": {},
    } in errors
    # Bad requests do not echo either.
    for bad in (
        [change("jira.api_tokn", marker)],
        [change("jira.api_token", marker, section="weather")],
        [{**change("jira.api_token", marker), "op": "replace"}],
        [{**change("jira.api_token"), "value": marker}],
        [{**change("jira.api_token", marker), "extra": marker}],
        [change("jira", marker)],
    ):
        reply = await api.post(VALIDATE_PATH, {"config": config, "secret_changes": bad})
        assert reply.status == 400, bad
        assert reply.json()["error"]["code"] == "bad_request"
        assert marker not in reply.text
    for body in (b"{", b"[]", b'{"config": []}', b'{"config": {}, "secret_changes": {}}'):
        assert (await api.post(VALIDATE_PATH, body)).status == 400, body
    assert marker not in repr(api.logs)


@pytest.mark.parametrize(
    ("raw", "changes", "expected"),
    [
        ({}, [SecretChange("a", ("j", "t"), "set", "v")], {"a": {"j": {"t": "v"}}}),
        ({"a": {"j": None}}, [SecretChange("a", ("j", "t"), "set", "v")], {"a": {"j": {"t": "v"}}}),
        (
            {"a": {"j": {"t": "v", "e": "x"}}},
            [SecretChange("a", ("j", "t"), "remove")],
            {"a": {"j": {"e": "x"}}},
        ),
        ({"a": {"j": {"t": "v"}}, "b": 1}, [SecretChange("a", ("j", "t"), "remove")], {"b": 1}),
        ({"a": {"j": "text"}}, [SecretChange("a", ("j", "t"), "remove")], {"a": {"j": "text"}}),
    ],
)
def test_apply_secret_changes(
    raw: dict[str, Any], changes: list[SecretChange], expected: dict[str, Any]
) -> None:
    before = repr(raw)
    assert apply_secret_changes(raw, changes) == expected
    assert repr(raw) == before  # the input is not changed
    assert "v" not in repr(SecretChange("a", ("j",), "set", "secret-value")).replace("'set'", "")


async def test_validate_reads_only_the_secrets_file(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    # The config comes from the body: a broken `config.yaml` does not matter here.
    (config_dir / "config.yaml").write_text("weather: [\n", encoding="utf-8")
    reply = await api.post(VALIDATE_PATH, {"config": {"version": 2}})
    assert (reply.status, reply.json()) == (200, {"ok": True, "errors": []})
    (config_dir / "secrets.yaml").write_text("atlassian: [\n", encoding="utf-8")
    reply = await api.post(VALIDATE_PATH, {"config": {"version": 2}})
    assert reply.status == 409
    assert reply.json()["error"]["code"] == "core.error.secrets_unreadable"


async def test_deeply_nested_json_is_a_bad_request(open_api: OpenApi) -> None:
    api = await open_api()
    depth = 100_000
    bodies = [
        b"[" * depth + b"]" * depth,
        b'{"config": {"weather": ' + b'{"a": ' * depth + b"1" + b"}" * depth + b"}}",
    ]
    for body in bodies:
        reply = await api.post(VALIDATE_PATH, body)
        assert reply.status == 400
        assert reply.json()["error"]["code"] == "bad_request"
    # Deep but within the parser's limit: still an answer, not a crash.
    nested: Any = 1
    for _ in range(400):
        nested = {"a": nested}
    reply = await api.post(VALIDATE_PATH, {"config": {"version": 2, "weather": nested}})
    assert reply.status in (200, 400)
    assert (await api.post(VALIDATE_PATH, {"config": {"version": 2}})).json()["ok"] is True


async def test_nan_and_infinity_are_a_bad_request(open_api: OpenApi) -> None:
    # As for the save: YAML would write them, but they do not read back equal.
    api = await open_api()
    for constant in (b"NaN", b"Infinity", b"-Infinity"):
        body = b'{"config": {"version": 2, "weather": {"latitude": ' + constant + b"}}}"
        reply = await api.post(VALIDATE_PATH, body)
        assert reply.status == 400, constant
        assert reply.json()["ok"] is False
        assert reply.json()["error"]["code"] == "bad_request"
