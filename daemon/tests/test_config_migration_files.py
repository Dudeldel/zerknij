"""Rewriting v1 config and secrets files to v2 on disk (`migrate_files`)."""

import os
import shutil
import stat
from pathlib import Path

import pytest
import yaml

from zerknij.config import ConfigError, config_from_raw, load_config
from zerknij.config_migration import migrate_files
from zerknij.secrets import SecretsError, secrets_from_raw

FIXTURES = Path(__file__).parent / "fixtures"
TOKEN = "ATATT3xFfGF0-secret-token-value"
SECRETS_V1 = f"jira:\n  email: jan@example.com\n  api_token: {TOKEN}\n"
CONFIG_V2 = "version: 2\n# a comment that must stay\napi:\n  listen: 127.0.0.1:8765\n"


@pytest.fixture
def files(tmp_path: Path) -> tuple[Path, Path]:
    directory = tmp_path / "config"
    directory.mkdir()
    return directory / "config.yaml", directory / "secrets.yaml"


def _write(path: Path, text: str, mode: int) -> bytes:
    path.write_text(text, encoding="utf-8")
    path.chmod(mode)
    return path.read_bytes()


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def _snapshot(directory: Path) -> dict[str, tuple[bytes | str, int]]:
    """Name -> (content or symlink target, mode) of every entry in the directory."""
    result: dict[str, tuple[bytes | str, int]] = {}
    for entry in directory.iterdir():
        if entry.is_symlink():
            result[entry.name] = (os.readlink(entry), 0)
        else:
            result[entry.name] = (entry.read_bytes(), _mode(entry))
    return result


def test_v1_config_is_rewritten_with_backup(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(config, (FIXTURES / "config_v1_full.yaml").read_text(), 0o640)
    reference = config.with_name("reference.yaml")
    reference.write_bytes(original)
    backup = config.with_name("config.yaml.bak-v1")

    report = migrate_files(config, secrets)

    assert report == [
        f"Konfiguracja przepisana do wersji 2: {config} "
        f"(kopia: {backup}; komentarze zostały tylko w kopii)"
    ]
    new = yaml.safe_load(config.read_text(encoding="utf-8"))
    assert new["version"] == 2 and next(iter(new)) == "version"
    assert config_from_raw(new, source="new") == load_config(reference)
    assert backup.read_bytes() == original
    assert _mode(config) == _mode(backup) == 0o640
    assert sorted(p.name for p in config.parent.iterdir()) == [
        "config.yaml",
        "config.yaml.bak-v1",
        "reference.yaml",
    ]
    assert not secrets.exists()


def test_migrated_config_is_left_alone_next_time(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, (FIXTURES / "config_v1_minimal.yaml").read_text(), 0o600)
    assert len(migrate_files(config, secrets)) == 1
    before = _snapshot(config.parent)

    assert migrate_files(config, secrets) == []
    assert _snapshot(config.parent) == before


def test_mode_is_kept_whatever_the_umask(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o664)
    old = os.umask(0o077)
    try:
        migrate_files(config, secrets)
    finally:
        os.umask(old)
    assert _mode(config) == _mode(config.with_name("config.yaml.bak-v1")) == 0o664


def test_taken_backup_names_are_never_overwritten(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    first = config.with_name("config.yaml.bak-v1")
    first.write_bytes(b"older backup\n")
    second = config.with_name("config.yaml.bak-v1.2")
    second.write_bytes(b"even older backup\n")
    # A dangling symlink takes the name too and is not followed.
    target = config.parent.parent / "outside"
    config.with_name("config.yaml.bak-v1.3").symlink_to(target)

    report = migrate_files(config, secrets)

    backup = config.with_name("config.yaml.bak-v1.4")
    assert f"(kopia: {backup};" in report[0]
    assert backup.read_bytes() == original
    assert first.read_bytes() == b"older backup\n"
    assert second.read_bytes() == b"even older backup\n"
    assert not target.exists()


def test_existing_backup_goes_to_next_name(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    old = config.with_name("config.yaml.bak-v1")
    old.write_bytes(b"older backup\n")

    report = migrate_files(config, secrets)

    backup = config.with_name("config.yaml.bak-v1.2")
    assert f"(kopia: {backup};" in report[0]
    assert backup.read_bytes() == original
    assert old.read_bytes() == b"older backup\n"


def test_v2_config_is_untouched(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, CONFIG_V2, 0o644)
    mtime = config.stat().st_mtime_ns
    before = _snapshot(config.parent)

    assert migrate_files(config, secrets) == []
    assert _snapshot(config.parent) == before
    assert config.stat().st_mtime_ns == mtime


def test_missing_files_give_no_report(files: tuple[Path, Path]) -> None:
    config, secrets = files
    assert migrate_files(config, secrets) == []
    assert list(config.parent.iterdir()) == []


@pytest.mark.parametrize(
    "text",
    [
        "api:\n  listen: 127.0.0.1:8765\nunknown_key: 1\n",  # does not validate
        "api: [unclosed\n",  # not YAML
        "- a list\n",  # not a mapping
    ],
)
def test_invalid_v1_config_is_not_rewritten(files: tuple[Path, Path], text: str) -> None:
    config, secrets = files
    _write(config, text, 0o600)
    before = _snapshot(config.parent)

    with pytest.raises(ConfigError, match=str(config)):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before


def test_v1_secrets_are_rewritten_with_private_backup(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(secrets, SECRETS_V1, 0o600)
    backup = secrets.with_name("secrets.yaml.bak-v1")

    report = migrate_files(config, secrets)

    assert report == [f"Sekrety przepisane do wersji 2: {secrets} (kopia: {backup})"]
    assert TOKEN not in "".join(report)
    new = yaml.safe_load(secrets.read_text(encoding="utf-8"))
    assert new == {
        "version": 2,
        "atlassian": {"jira": {"email": "jan@example.com", "api_token": TOKEN}},
    }
    assert secrets_from_raw(new, source="new") == secrets_from_raw(
        yaml.safe_load(SECRETS_V1), source="old"
    )
    assert backup.read_bytes() == original
    assert _mode(secrets) == _mode(backup) == 0o600


def test_v1_secrets_backup_is_private_even_if_name_taken(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(secrets, SECRETS_V1, 0o400)
    secrets.with_name("secrets.yaml.bak-v1").write_bytes(b"older\n")

    migrate_files(config, secrets)

    backup = secrets.with_name("secrets.yaml.bak-v1.2")
    assert backup.read_bytes() == SECRETS_V1.encode()
    assert _mode(backup) == 0o600
    assert _mode(secrets) == 0o600


def test_v2_secrets_are_untouched(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(
        secrets,
        f"version: 2\natlassian:\n  jira:\n    email: a@b.c\n    api_token: {TOKEN}\n",
        0o600,
    )
    before = _snapshot(secrets.parent)
    assert migrate_files(config, secrets) == []
    assert _snapshot(secrets.parent) == before


@pytest.mark.parametrize(
    "text",
    [
        f"jira:\n  email: jan@example.com\n  api_token: {TOKEN}: x\n",  # YAML error on that line
        f"jira:\n  email: jan@example.com\n  api_token:{TOKEN}\n",  # the token becomes a key
        f"{TOKEN}:\n  email: jan@example.com\n",  # the token as an unknown section
        f"jira:\n  email: jan@example.com\n  api_token: {TOKEN} with spaces\n",  # bad value
        f"jira: 2026-13-45{TOKEN}\n",
        f"- {TOKEN}\n",  # not a mapping
    ],
)
def test_invalid_v1_secrets_keep_the_token_out_of_errors(
    files: tuple[Path, Path], text: str
) -> None:
    config, secrets = files
    _write(secrets, text, 0o600)
    before = _snapshot(secrets.parent)

    with pytest.raises(SecretsError) as info:
        migrate_files(config, secrets)
    assert TOKEN not in str(info.value)
    assert TOKEN not in repr(info.value.__cause__)
    assert info.value.__suppress_context__ or info.value.__context__ is None
    assert _snapshot(secrets.parent) == before


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("config.yaml", "version: 3\napi: {}\n"),
        ("config.yaml", "version: two\n"),
        ("secrets.yaml", "version: 3\n"),
        ("secrets.yaml", f"version: {TOKEN}\n"),
        ("secrets.yaml", "version: true\njira: null\n"),
    ],
)
def test_unknown_versions_are_left_for_the_loaders(
    files: tuple[Path, Path], name: str, text: str
) -> None:
    config, secrets = files
    _write(config.with_name(name), text, 0o600)
    before = _snapshot(config.parent)
    assert migrate_files(config, secrets) == []
    assert _snapshot(config.parent) == before


def test_v1_secrets_readable_by_others_are_not_rewritten(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(secrets, SECRETS_V1, 0o644)
    before = _snapshot(secrets.parent)

    with pytest.raises(SecretsError, match="chmod 600"):
        migrate_files(config, secrets)
    assert _snapshot(secrets.parent) == before


def test_invalid_secrets_stop_the_config_rewrite_too(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    _write(secrets, "unknown: 1\n", 0o600)
    before = _snapshot(config.parent)

    with pytest.raises(SecretsError):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before


def test_both_files_are_reported_in_order(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    _write(secrets, SECRETS_V1, 0o600)

    report = migrate_files(config, secrets)

    assert [line.split(":")[0] for line in report] == [
        "Konfiguracja przepisana do wersji 2",
        "Sekrety przepisane do wersji 2",
    ]


def test_symlinked_v1_config_is_refused(files: tuple[Path, Path], tmp_path: Path) -> None:
    config, secrets = files
    target = tmp_path / "dotfiles" / "config.yaml"
    target.parent.mkdir()
    original = _write(target, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    config.symlink_to(target)
    before = _snapshot(config.parent)

    with pytest.raises(ConfigError, match="dowiązaniem symbolicznym"):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before
    assert target.read_bytes() == original
    assert list(target.parent.iterdir()) == [target]


def test_symlinked_v1_secrets_are_refused(files: tuple[Path, Path], tmp_path: Path) -> None:
    config, secrets = files
    target = tmp_path / "secrets-real.yaml"
    _write(target, SECRETS_V1, 0o600)
    secrets.symlink_to(target)

    with pytest.raises(SecretsError, match="dowiązaniem symbolicznym") as info:
        migrate_files(config, secrets)
    assert TOKEN not in str(info.value)
    assert target.read_bytes() == SECRETS_V1.encode()
    assert [p.name for p in secrets.parent.iterdir()] == ["secrets.yaml"]


def test_symlinked_v2_config_is_fine(files: tuple[Path, Path], tmp_path: Path) -> None:
    config, secrets = files
    target = tmp_path / "real.yaml"
    _write(target, CONFIG_V2, 0o600)
    config.symlink_to(target)
    assert migrate_files(config, secrets) == []
    assert config.is_symlink() and target.read_text() == CONFIG_V2


def test_unreadable_config_is_an_error(files: tuple[Path, Path]) -> None:
    config, secrets = files
    config.mkdir()
    with pytest.raises(ConfigError, match="nie można odczytać"):
        migrate_files(config, secrets)


@pytest.mark.parametrize("which", ["config", "secrets"])
def test_replace_failure_leaves_original_and_no_backup(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, which: str
) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    _write(secrets, SECRETS_V1, 0o600)
    before = _snapshot(config.parent)

    def failing_replace(src: object, dst: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", failing_replace)
    error = ConfigError if which == "config" else SecretsError
    if which == "secrets":
        # The config goes through first; the secrets replace fails.
        calls: list[object] = []

        def replace_once(src: object, dst: object) -> None:
            calls.append(dst)
            if len(calls) > 1:
                raise OSError(28, "No space left on device")
            shutil.move(str(src), str(dst))

        monkeypatch.setattr(os, "replace", replace_once)

    with pytest.raises(error, match="No space left on device") as info:
        migrate_files(config, secrets)
    assert TOKEN not in str(info.value)
    after = _snapshot(config.parent)
    if which == "config":
        assert after == before
    else:
        assert after["secrets.yaml"] == before["secrets.yaml"]
        assert "secrets.yaml.bak-v1" not in after
        assert set(after) == {"config.yaml", "config.yaml.bak-v1", "secrets.yaml"}
        assert f"Konfiguracja przepisana do wersji 2: {config}" in str(info.value)


def test_fsync_failure_leaves_original_and_no_backup(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    before = _snapshot(config.parent)
    calls: list[int] = []
    real_fsync = os.fsync

    def fsync(fd: int) -> None:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            calls.append(fd)
            if len(calls) == 2:  # the backup goes through, the new file does not
                raise OSError(5, "Input/output error")
        real_fsync(fd)

    monkeypatch.setattr(os, "fsync", fsync)
    with pytest.raises(ConfigError, match="Input/output error"):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before


def test_read_only_directory_leaves_original(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o600)
    _write(secrets, SECRETS_V1, 0o600)
    before = _snapshot(config.parent)
    config.parent.chmod(0o500)
    try:
        with pytest.raises(ConfigError, match="nie można zapisać kopii"):
            migrate_files(config, secrets)
    finally:
        config.parent.chmod(0o700)
    assert _snapshot(config.parent) == before


def test_v2_secrets_readable_by_others_are_left_for_the_loader(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(secrets, "version: 2\n", 0o644)
    assert migrate_files(config, secrets) == []
