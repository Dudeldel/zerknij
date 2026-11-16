"""Saving the config and secrets: `SettingsWriter` and `PUT /api/v1/settings/config` (plan S11)."""

import errno
import json
import logging
import os
import stat
import threading
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.settings.conftest import Api, OpenApi
from zerknij.layout.config import LayoutConfig
from zerknij.settings import save as save_module
from zerknij.settings.api import CONFIG_PATH
from zerknij.settings.files import SettingsFileError, revision
from zerknij.settings.save import (
    BACKUP_SUFFIX,
    Conflict,
    Rejected,
    Saved,
    SaveFailed,
    SecretChange,
    SettingsWriter,
    apply_secret_changes,
)

pytestmark = pytest.mark.linux_only  # a Linux daemon (`make_daemon`); Windows: settings plan S24


MARKER = "zz-secret-marker-7f3a"
JIRA = {"site": "https://example.atlassian.net", "statuses": ["In Dev"]}
CONFIG_TEXT = "version: 2\n# a hand comment\nweather:\n  latitude: 52.2\n  longitude: 21.0\n"
SECRETS_TEXT = (
    "version: 2\natlassian:\n  jira:\n    email: me@example.com\n    api_token: old-token\n"
)


def weather(latitude: float = 52.2) -> dict[str, Any]:
    return {"version": 2, "weather": {"latitude": latitude, "longitude": 21.0}}


def with_jira(latitude: float = 52.2) -> dict[str, Any]:
    return {**weather(latitude), "atlassian": {"jira": JIRA}}


def token(value: str) -> SecretChange:
    return SecretChange("atlassian", ("jira", "api_token"), "set", value)


class Files:
    """`config.yaml` and `secrets.yaml` in one directory, with a writer over them."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.config = directory / "config.yaml"
        self.secrets = directory / "secrets.yaml"
        self.writer = SettingsWriter(self.config, self.secrets)

    def write(self, config: str | None = CONFIG_TEXT, secrets: str | None = SECRETS_TEXT) -> None:
        if config is not None:
            self.config.write_text(config, encoding="utf-8")
            self.config.chmod(0o644)
        if secrets is not None:
            self.secrets.write_text(secrets, encoding="utf-8")
            self.secrets.chmod(0o600)

    def revision(self) -> str:
        return revision(_bytes(self.config), _bytes(self.secrets))

    def save(
        self, config: dict[str, Any], changes: Sequence[SecretChange] = ()
    ) -> Saved | Rejected | Conflict:
        return self.writer.save(config, list(changes), self.revision())

    def backup(self, path: Path) -> Path:
        return path.with_name(path.name + BACKUP_SUFFIX)

    def snapshot(self) -> dict[str, tuple[bytes | str, int, int]]:
        """Every entry: its bytes (a link: its target), mode and inode."""
        entries: dict[str, tuple[bytes | str, int, int]] = {}
        for entry in self.dir.iterdir():
            info = entry.lstat()
            content: bytes | str = os.readlink(entry) if entry.is_symlink() else entry.read_bytes()
            entries[entry.name] = (content, stat.S_IMODE(info.st_mode), info.st_ino)
        return entries

    def loaded(self, path: Path) -> Any:
        return yaml.safe_load(path.read_text(encoding="utf-8"))


def _bytes(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


@pytest.fixture
def files(tmp_path: Path) -> Files:
    directory = tmp_path / "cfg"
    directory.mkdir()
    return Files(directory)


async def put(api: Api, config: dict[str, Any], changes: Sequence[dict[str, Any]] = ()) -> Any:
    current = await api.json(CONFIG_PATH)
    body = {"revision": current["revision"], "config": config, "secret_changes": list(changes)}
    return await api.put(CONFIG_PATH, body)


def change(path: str, value: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"section": "atlassian", "path": path.split(".")}
    if value is None:
        item["op"] = "remove"
    else:
        item |= {"op": "set", "value": value}
    return item


# --- the writer -----------------------------------------------------------------------------------


def test_writes_both_files_atomically_with_backups(files: Files) -> None:
    files.write(secrets=SECRETS_TEXT)
    before = files.snapshot()
    result = files.save(with_jira(10.0), [token("new-token")])
    assert result == Saved(changed=True, secrets_changed=True)
    assert files.loaded(files.config) == with_jira(10.0)
    assert files.config.read_text(encoding="utf-8").startswith("version: 2\n")
    secrets = files.loaded(files.secrets)
    assert secrets == {
        "version": 2,
        "atlassian": {"jira": {"email": "me@example.com", "api_token": "new-token"}},
    }
    # The originals went to the backups; the files were replaced (new inodes), not rewritten.
    assert files.backup(files.config).read_text(encoding="utf-8") == CONFIG_TEXT
    assert files.backup(files.secrets).read_text(encoding="utf-8") == SECRETS_TEXT
    after = files.snapshot()
    assert after["config.yaml"][2] != before["config.yaml"][2]
    assert after["secrets.yaml"][2] != before["secrets.yaml"][2]
    # Nothing else is left in the directory (no temporary files).
    assert set(after) == {
        "config.yaml",
        "secrets.yaml",
        "config.yaml.bak-panel",
        "secrets.yaml.bak-panel",
    }


def test_backups_overwritten_and_0600(files: Files, tmp_path: Path) -> None:
    files.write()
    stale = files.backup(files.config)
    stale.write_text("stale\n", encoding="utf-8")
    stale.chmod(0o644)
    # A link at the backup's name is replaced, never followed.
    outside = tmp_path / "outside"
    outside.write_text("keep\n", encoding="utf-8")
    files.backup(files.secrets).symlink_to(outside)
    assert files.save(with_jira(1.0), [token("first")]) == Saved(changed=True, secrets_changed=True)
    for path, original in ((files.config, CONFIG_TEXT), (files.secrets, SECRETS_TEXT)):
        backup = files.backup(path)
        assert not backup.is_symlink()
        assert backup.read_text(encoding="utf-8") == original
        assert _mode(backup) == 0o600
    assert outside.read_text(encoding="utf-8") == "keep\n"
    first_config, first_secrets = files.config.read_bytes(), files.secrets.read_bytes()
    assert files.save(with_jira(2.0), [token("second")]) == Saved(
        changed=True, secrets_changed=True
    )
    assert files.backup(files.config).read_bytes() == first_config
    assert files.backup(files.secrets).read_bytes() == first_secrets
    assert _mode(files.backup(files.config)) == 0o600


def test_config_mode_kept_secrets_0600(files: Files, monkeypatch: pytest.MonkeyPatch) -> None:
    files.write(secrets=None)
    files.config.chmod(0o640)
    modes: list[tuple[str, int]] = []
    real = save_module.write_temp

    def spy(directory: Path, name: str, data: bytes, mode: int) -> Path:
        modes.append((name, mode))
        return real(directory, name, data, mode)

    monkeypatch.setattr(save_module, "write_temp", spy)
    assert files.save(with_jira(), [token("t"), change_email()]) == Saved(
        changed=True, secrets_changed=True
    )
    assert _mode(files.config) == 0o640
    assert _mode(files.secrets) == 0o600
    assert _mode(files.backup(files.config)) == 0o600
    # No secrets file before the save: nothing to back up.
    assert not files.backup(files.secrets).exists()
    # Every temporary file holding secrets is created 0600.
    assert ("secrets.yaml", 0o600) in modes
    assert all(mode == 0o600 for name, mode in modes if name.startswith("secrets"))


def change_email() -> SecretChange:
    return SecretChange("atlassian", ("jira", "email"), "set", "me@example.com")


def test_secrets_file_created_only_with_content(files: Files) -> None:
    files.write(secrets=None)
    assert files.save(weather(1.0)) == Saved(changed=True)
    assert not files.secrets.exists()
    assert not files.backup(files.secrets).exists()


async def test_empty_secret_means_unchanged(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    local = Files(config_dir)
    local.write()
    before = local.snapshot()
    reply = await put(api, weather(), [change("jira.api_token", "")])
    assert (reply.status, reply.json()) == (200, {"ok": True, "restart": "none"})
    assert local.snapshot() == before
    # With another change, the empty value still leaves the token as it is.
    reply = await put(api, with_jira(3.0), [change("jira.api_token", "")])
    assert reply.status == 200
    assert local.loaded(local.secrets)["atlassian"]["jira"]["api_token"] == "old-token"


def test_remove_deletes_secret_and_empty_parents(files: Files) -> None:
    bitbucket = "  bitbucket:\n    email: b@example.com\n    api_token: bb-token\n"
    files.write(secrets=SECRETS_TEXT + bitbucket)
    removals = [remove("atlassian", "jira", "api_token"), remove("atlassian", "jira", "email")]
    assert files.save(weather(), removals) == Saved(changed=True, secrets_changed=True)
    assert files.loaded(files.secrets)["atlassian"] == {
        "bitbucket": {"email": "b@example.com", "api_token": "bb-token"}
    }
    removals = [
        remove("atlassian", "bitbucket", "email"),
        remove("atlassian", "bitbucket", "api_token"),
    ]
    assert files.save(weather(), removals) == Saved(changed=True, secrets_changed=True)
    assert files.loaded(files.secrets) == {"version": 2}
    assert apply_secret_changes({"a": {"j": {"t": "v"}}, "b": 1}, [remove("a", "j", "t")]) == {
        "b": 1
    }


def remove(section: str, *path: str) -> SecretChange:
    return SecretChange(section, path, "remove")


@pytest.mark.parametrize("same_bytes", [True, False])
def test_no_change_writes_nothing(files: Files, same_bytes: bool) -> None:
    if same_bytes:
        files.write(config="version: 2\nweather:\n  latitude: 52.2\n  longitude: 21.0\n")
    else:
        files.write()  # with a comment: the same content, other bytes
    before = files.snapshot()
    mtimes = {p: p.stat().st_mtime_ns for p in (files.config, files.secrets)}
    assert files.save(weather()) == Saved(changed=False)
    assert files.snapshot() == before
    assert {p: p.stat().st_mtime_ns for p in (files.config, files.secrets)} == mtimes


def test_only_the_changed_file_is_replaced(files: Files) -> None:
    files.write()
    before = files.snapshot()
    assert files.save(weather(7.0)) == Saved(changed=True)
    after = files.snapshot()
    assert after["secrets.yaml"] == before["secrets.yaml"]
    assert "secrets.yaml.bak-panel" not in after
    assert files.backup(files.config).read_text(encoding="utf-8") == CONFIG_TEXT


def test_whole_float_as_int_is_not_a_change(files: Files) -> None:
    files.write(config="version: 2\nweather:\n  latitude: 52.0\n  longitude: 21.0\n")
    before = files.snapshot()
    # The browser's JSON turns `52.0` into `52`: the same value, nothing to write.
    config = {"version": 2, "weather": {"latitude": 52, "longitude": 21.0}}
    assert files.save(config) == Saved(changed=False)
    assert files.snapshot() == before


def test_bool_for_int_is_a_change(files: Files) -> None:
    text = "version: 2\nweather:\n  enabled: false\n  latitude: 1\n"
    files.write(config=text)
    # `True == 1` in Python; in the file it is another value.
    assert files.save({"version": 2, "weather": {"enabled": False, "latitude": True}}) == Saved(
        changed=True
    )
    assert "latitude: true\n" in files.config.read_text(encoding="utf-8")


async def test_untouched_config_from_the_browser_is_not_saved(
    open_api: OpenApi, config_dir: Path
) -> None:
    api = await open_api()
    local = Files(config_dir)
    local.write(config="version: 2\n# my note\nweather:\n  latitude: 52.2\n  longitude: 21.0\n")
    before = local.config.read_bytes()
    current = await api.json(CONFIG_PATH)
    assert current["config"]["weather"]["longitude"] == 21.0
    # What the panel sends back after `JSON.parse` and `JSON.stringify`: `21.0` became `21`.
    body = {
        "revision": current["revision"],
        "config": {"version": 2, "weather": {"latitude": 52.2, "longitude": 21}},
        "secret_changes": [],
    }
    reply = await api.send("PUT", CONFIG_PATH, json.dumps(body).encode())
    assert (reply.status, reply.json()) == (200, {"ok": True, "restart": "none"})
    assert local.config.read_bytes() == before
    assert local.writer.save(body["config"], [], local.revision()) == Saved(changed=False)


def test_switched_off_section_compared_in_its_json_form(files: Files) -> None:
    text = "version: 2\nweather:\n  enabled: false\n  since: 2026-01-01\n  1: x\n"
    files.write(config=text)
    before = files.snapshot()
    # As GET `/config` gives it: the date as text, the key as text.
    json_form = {"enabled": False, "since": "2026-01-01", "1": "x"}
    assert files.save({"version": 2, "weather": json_form}) == Saved(changed=False)
    assert files.snapshot() == before
    # With another change, the section is written in that form.
    changed = {"version": 2, "privacy": {"show_counts": True}, "weather": json_form}
    assert files.save(changed) == Saved(changed=True)
    assert files.loaded(files.config) == changed


def test_invalid_config_writes_nothing(files: Files) -> None:
    files.write()
    before = files.snapshot()
    result = files.save({"version": 2, "weather": {"latitude": 100, "longitude": 1}})
    assert isinstance(result, Rejected)
    assert [(e.path, e.code) for e in result.errors] == [
        (("weather", "latitude"), "less_than_equal")
    ]
    assert files.snapshot() == before
    result = files.save({"version": 1, "weather": {"latitude": 1, "longitude": 1}})
    assert isinstance(result, Rejected)
    assert [e.code for e in result.errors] == ["core.error.config_version"]
    assert files.snapshot() == before


def test_missing_required_secret_rejected(files: Files) -> None:
    files.write(secrets=None)
    before = files.snapshot()
    result = files.save(with_jira())
    assert isinstance(result, Rejected)
    assert [(e.path, e.code) for e in result.errors] == [
        (("secrets", "atlassian", "jira"), "core.error.secret_required")
    ]
    result = files.save(with_jira(), [token("only-the-token")])
    assert isinstance(result, Rejected)
    assert [(e.path, e.code) for e in result.errors] == [
        (("secrets", "atlassian", "jira", "email"), "missing")
    ]
    assert files.snapshot() == before


def test_revision_conflict(files: Files) -> None:
    files.write()
    old = files.revision()
    files.config.write_text(CONFIG_TEXT + "privacy:\n  show_counts: true\n", encoding="utf-8")
    before = files.snapshot()
    assert files.writer.save(weather(5.0), [], old) == Conflict()
    assert files.snapshot() == before


@pytest.mark.parametrize("name", ["config.yaml", "secrets.yaml"])
def test_symlinked_file_refused(files: Files, tmp_path: Path, name: str) -> None:
    files.write()
    path = files.dir / name
    target = tmp_path / f"real-{name}"
    target.write_bytes(path.read_bytes())
    target.chmod(0o600)
    path.unlink()
    path.symlink_to(target)
    before = files.snapshot()
    with pytest.raises(SettingsFileError) as caught:
        files.save(weather(9.0), [token("t")])
    assert caught.value.to_json() == {"code": "core.error.symlink", "params": {"path": str(path)}}
    assert files.snapshot() == before
    assert target.read_bytes() == (CONFIG_TEXT if name == "config.yaml" else SECRETS_TEXT).encode()


STEPS = [
    ("temp", "config.yaml", 1),
    ("temp", "secrets.yaml", 1),
    ("temp", "config.yaml", 2),  # the config to put back after a failed secrets rename
    ("temp", "config.yaml.bak-panel", 1),
    ("replace", "config.yaml.bak-panel", 1),
    ("temp", "secrets.yaml.bak-panel", 1),
    ("replace", "secrets.yaml.bak-panel", 1),
    ("replace", "config.yaml", 1),
    ("replace", "secrets.yaml", 1),
]
# Steps before any backup is written: the previous backups stay as they were.
BEFORE_BACKUPS = 3
OLD_BACKUPS = {"config.yaml": "older config\n", "secrets.yaml": "older secrets\n"}


def inject(monkeypatch: pytest.MonkeyPatch, kind: str, name: str, nth: int = 1) -> list[str]:
    """Make the `nth` `write_temp` or `os.replace` aimed at `name` fail; returns the failures."""
    hits: list[str] = []
    seen = [0]
    real_temp = save_module.write_temp
    real_replace = os.replace

    def aimed(target: str) -> bool:
        if target != name:
            return False
        seen[0] += 1
        return seen[0] == nth

    def temp(directory: Path, target: str, data: bytes, mode: int) -> Path:
        if kind == "temp" and aimed(target):
            hits.append(target)
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_temp(directory, target, data, mode)

    def replace(src: Any, dst: Any) -> None:
        if kind == "replace" and aimed(Path(dst).name):
            hits.append(name)
            raise OSError(errno.EIO, "Input/output error")
        real_replace(src, dst)

    monkeypatch.setattr(save_module, "write_temp", temp)
    monkeypatch.setattr(save_module.os, "replace", replace)
    return hits


@pytest.mark.parametrize(("kind", "name", "nth"), STEPS, ids=[f"{k}-{n}-{i}" for k, n, i in STEPS])
def test_failure_at_each_write_step_leaves_files_consistent(
    files: Files, monkeypatch: pytest.MonkeyPatch, kind: str, name: str, nth: int
) -> None:
    files.write()
    for target, text in OLD_BACKUPS.items():
        backup = files.backup(files.dir / target)
        backup.write_text(text, encoding="utf-8")
        backup.chmod(0o600)
    hits = inject(monkeypatch, kind, name, nth)
    with pytest.raises(SaveFailed) as caught:
        files.save(with_jira(10.0), [token(MARKER)])
    assert hits == [name]
    assert MARKER not in repr(caught.value) and MARKER not in str(caught.value)
    # Both files as before, with their modes; no temporary file left.
    assert files.config.read_text(encoding="utf-8") == CONFIG_TEXT
    assert files.secrets.read_text(encoding="utf-8") == SECRETS_TEXT
    assert (_mode(files.config), _mode(files.secrets)) == (0o644, 0o600)
    names = {entry.name for entry in files.dir.iterdir()}
    assert not [n for n in names if n.endswith(".tmp")]
    # A backup holds the previous backup, or the current bytes once its step was reached; before
    # the backups, both are the previous ones.
    for path in (files.config, files.secrets):
        backup = files.backup(path)
        old = OLD_BACKUPS[path.name].encode()
        if STEPS.index((kind, name, nth)) < BEFORE_BACKUPS:
            assert backup.read_bytes() == old
        else:
            assert backup.read_bytes() in (old, path.read_bytes())
        assert _mode(backup) == 0o600
    monkeypatch.undo()
    # The writer is usable again: the next save goes through.
    assert files.save(with_jira(10.0), [token("t")]) == Saved(changed=True, secrets_changed=True)


def test_rollback_needs_no_new_write(files: Files, monkeypatch: pytest.MonkeyPatch) -> None:
    files.write()
    hits = inject(monkeypatch, "replace", "secrets.yaml")
    real_temp = save_module.write_temp
    late: list[str] = []

    def temp(directory: Path, target: str, data: bytes, mode: int) -> Path:
        if hits:  # after the failed rename, the disk takes no new file
            late.append(target)
            raise OSError(errno.ENOSPC, "No space left on device")
        return real_temp(directory, target, data, mode)

    monkeypatch.setattr(save_module, "write_temp", temp)
    with pytest.raises(SaveFailed):
        files.save(with_jira(10.0), [token("t")])
    assert (hits, late) == (["secrets.yaml"], [])
    assert files.config.read_text(encoding="utf-8") == CONFIG_TEXT
    assert _mode(files.config) == 0o644
    assert not [e.name for e in files.dir.iterdir() if e.name.endswith(".tmp")]


def test_rollback_syncs_the_directory(files: Files, monkeypatch: pytest.MonkeyPatch) -> None:
    files.write()
    synced: list[Path] = []
    real_sync = save_module.sync_dir
    hits = inject(monkeypatch, "replace", "secrets.yaml")

    def sync(directory: Path) -> None:
        synced.append(directory)
        real_sync(directory)

    monkeypatch.setattr(save_module, "sync_dir", sync)
    with pytest.raises(SaveFailed):
        files.save(with_jira(10.0), [token("t")])
    assert hits == ["secrets.yaml"]
    # Once after the backups, once after putting the config back.
    assert synced == [files.dir, files.dir]


def test_concurrent_saves_are_serialized(files: Files, monkeypatch: pytest.MonkeyPatch) -> None:
    files.write()
    old = files.revision()
    real = save_module.write_temp
    guard = threading.Lock()
    inside = [0, 0]  # now, most at once

    def slow(directory: Path, name: str, data: bytes, mode: int) -> Path:
        with guard:
            inside[0] += 1
            inside[1] = max(inside)
        try:
            time.sleep(0.05)
            return real(directory, name, data, mode)
        finally:
            with guard:
                inside[0] -= 1

    monkeypatch.setattr(save_module, "write_temp", slow)

    def one(latitude: float) -> Saved | Rejected | Conflict:
        return files.writer.save(weather(latitude), [], old)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(one, [1.0, 2.0]))
    # The second save sees the first one's files: its revision is stale.
    assert sorted(type(result).__name__ for result in results) == ["Conflict", "Saved"]
    assert inside[1] == 1


def test_switched_off_section_kept(files: Files) -> None:
    files.write()
    off = {"enabled": False, "latitude": "not a number", "extra": [1, {"x": None}]}
    # `version` sent last stays first in the file.
    assert files.save({"weather": off, "version": 2}) == Saved(changed=True)
    text = files.config.read_text(encoding="utf-8")
    assert text.startswith("version: 2\n")
    assert files.loaded(files.config) == {"version": 2, "weather": off}


# --- the endpoint ---------------------------------------------------------------------------------


async def test_put_saves_and_answers(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    local = Files(config_dir)
    local.write()
    reply = await put(api, with_jira(4.0), [change("jira.api_token", "fresh")])
    # Not run as the service: the panel says to restart by hand.
    assert (reply.status, reply.json()) == (200, {"ok": True, "restart": "manual"})
    assert local.loaded(local.config) == with_jira(4.0)
    assert local.loaded(local.secrets)["atlassian"]["jira"]["api_token"] == "fresh"


async def test_put_goes_through_the_guard(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    local = Files(config_dir)
    local.write()
    before = local.snapshot()
    current = await api.json(CONFIG_PATH)
    body = {"revision": current["revision"], "config": weather(7.0), "secret_changes": []}
    data = json.dumps(body).encode()
    panel, origin = api.panel, {"Origin": api.panel.origin}
    json_type = {"Content-Type": "application/json"}
    for headers, status in (
        ({**json_type, **api.session}, 403),  # no Origin
        ({**json_type, "Origin": "http://evil.example", **api.session}, 403),
        ({**json_type, **origin}, 401),  # no `X-Zerknij-Session`
        ({**json_type, **origin, "Sec-Fetch-Site": "cross-site", **api.session}, 403),
    ):
        reply = await panel.request(
            "PUT", CONFIG_PATH, cookie=api.cookie, headers=headers, body=data
        )
        assert reply.status == status, headers
        assert local.snapshot() == before
    # The same body with everything the guard asks for is saved.
    reply = await api.put(CONFIG_PATH, body)
    assert reply.status == 200
    assert local.loaded(local.config) == weather(7.0)


async def test_put_error_shapes(open_api: OpenApi, config_dir: Path) -> None:
    api = await open_api()
    local = Files(config_dir)
    local.write()
    reply = await api.put(
        CONFIG_PATH, {"revision": "stale", "config": weather(), "secret_changes": []}
    )
    assert reply.status == 409
    assert reply.json()["error"]["code"] == "config_changed"
    assert reply.json()["ok"] is False
    reply = await put(api, {"version": 2, "weather": {"latitude": 100, "longitude": 1}})
    assert reply.status == 400
    assert reply.json() == {
        "ok": False,
        "errors": [
            {"path": ["weather", "latitude"], "code": "less_than_equal", "params": {"le": "90"}}
        ],
    }
    for body in (
        {"config": weather()},
        {"revision": 1, "config": weather()},
        {"revision": "x", "config": []},
        b'{"revision": "x", "config": {"version": 2, "weather": {"latitude": NaN}}}',
    ):
        reply = await api.put(CONFIG_PATH, body)
        assert reply.status == 400, body
        assert reply.json()["error"]["code"] == "bad_request"
    local.config.write_text("weather: [\n", encoding="utf-8")
    reply = await api.put(
        CONFIG_PATH, {"revision": local.revision(), "config": weather(), "secret_changes": []}
    )
    assert reply.status == 409
    assert reply.json() == {
        "error": {"code": "core.error.config_unreadable", "params": {"path": str(local.config)}}
    }


async def test_secret_marker_never_in_responses_or_logs(
    open_api: OpenApi,
    config_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    api = await open_api()
    local = Files(config_dir)
    local.write()
    texts: list[str] = []
    marked = [change("jira.api_token", MARKER), change("jira.email", "me@example.com")]
    # An invalid config next to the marked changes.
    reply = await put(api, {"version": 2, "weather": {"latitude": MARKER}}, marked)
    texts.append(reply.text)
    assert reply.status == 400
    # A failed write.
    hits = inject(monkeypatch, "replace", "secrets.yaml")
    reply = await put(api, with_jira(6.0), marked)
    texts.append(reply.text)
    assert (reply.status, hits) == (500, ["secrets.yaml"])
    assert reply.json() == {
        "ok": False,
        "error": {"code": "write_failed", "message": save_module.WRITE_FAILED_MESSAGE},
    }
    monkeypatch.undo()
    # A save, then a conflict and the config read.
    reply = await put(api, with_jira(6.0), marked)
    texts.append(reply.text)
    assert reply.status == 200
    reply = await api.put(
        CONFIG_PATH, {"revision": "old", "config": with_jira(), "secret_changes": marked}
    )
    texts.append(reply.text)
    texts.append((await api.get(CONFIG_PATH)).text)
    for text in texts:
        assert MARKER not in text
    assert MARKER not in repr(api.logs)
    assert MARKER not in caplog.text
    # Only the secrets file holds it.
    assert MARKER in local.secrets.read_text(encoding="utf-8")
    for path in (local.config, local.backup(local.config), local.backup(local.secrets)):
        assert MARKER not in path.read_text(encoding="utf-8")


# --- the layout key -------------------------------------------------------------------------------

LAYOUT = {
    "bar": ["mail", {"counter": "tasks"}],
    "screens": [
        {
            "name": "Main",
            "icon": "home",
            "color": "blue",
            "widgets": [
                {"type": "mail", "at": [0, 0], "size": [3, 2]},
                {"type": "list", "at": [3, 0], "size": [3, 4], "options": {"topic": "tasks"}},
            ],
        }
    ],
}


def test_panel_save_keeps_layout(files: Files) -> None:
    from zerknij.settings.api import core_model
    from zerknij.settings.schema_export import section_schema

    files.write(config=yaml.safe_dump({**weather(), "layout": LAYOUT}))
    # The panel shows no form for the layout; its save sends the key as it read it.
    assert "layout" not in section_schema(core_model())["properties"]
    saved = files.save({**weather(10.0), "layout": LAYOUT})
    assert saved == Saved(changed=True)
    assert files.loaded(files.config) == {**weather(10.0), "layout": LAYOUT}
    # The result carries the validated config that was written.
    assert isinstance(saved, Saved) and saved.config is not None
    assert saved.config.layout == LayoutConfig.model_validate(LAYOUT)
