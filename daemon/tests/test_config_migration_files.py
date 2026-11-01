"""Rewriting v1 config and secrets files to v2 on disk (`migrate_files`)."""

import os
import re
import shutil
import stat
from pathlib import Path

import pytest
import yaml

from tests.helpers.config import absolute_paths
from zerknij import config_files, config_migration
from zerknij.config import ConfigError, config_from_raw, load_config
from zerknij.config_migration import migrate_files
from zerknij.platform import private_files
from zerknij.secrets import SecretsError, load_secrets, secrets_from_raw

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
    private_files.apply_mode(path, mode)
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


@pytest.mark.linux_only  # file modes
def test_v1_config_is_rewritten_with_backup(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(
        config,
        absolute_paths((FIXTURES / "config_v1_full.yaml").read_text(encoding="utf-8")),
        0o640,
    )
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
    _write(config, (FIXTURES / "config_v1_minimal.yaml").read_text(encoding="utf-8"), 0o600)
    assert len(migrate_files(config, secrets)) == 1
    before = _snapshot(config.parent)

    assert migrate_files(config, secrets) == []
    assert _snapshot(config.parent) == before


@pytest.mark.linux_only  # file modes and the umask
def test_mode_is_kept_whatever_the_umask(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\n", 0o664)
    old = os.umask(0o077)
    try:
        migrate_files(config, secrets)
    finally:
        os.umask(old)
    assert _mode(config) == _mode(config.with_name("config.yaml.bak-v1")) == 0o664


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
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


def test_invalid_v1_config_is_not_rewritten(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, "api:\n  listen: 127.0.0.1:8765\nunknown_key: 1\n", 0o600)
    before = _snapshot(config.parent)

    with pytest.raises(ConfigError, match=f"{re.escape(str(config))}: błędy konfiguracji"):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before


ARGV_V1 = (
    "macros:\n"
    "- id: echo\n"
    "  label: Echo\n"
    "  steps:\n"
    '  - launch: {argv: [echo, "x y\\u0085z", "p\\u2028q", "r\\u2029s", "zażółć"]}\n'
)


def test_line_break_characters_survive_the_rewrite(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(config, ARGV_V1, 0o600)
    reference = config.with_name("reference.yaml")
    reference.write_text(ARGV_V1, encoding="utf-8")

    assert len(migrate_files(config, secrets)) == 1

    assert load_config(config) == load_config(reference)
    argv = yaml.safe_load(config.read_text(encoding="utf-8"))["macros"]["items"][0]["steps"][0]
    assert argv["launch"]["argv"] == ["echo", "x y\u0085z", "p\u2028q", "r\u2029s", "zażółć"]
    assert "zażółć" in config.read_text(encoding="utf-8")  # Unicode stays readable


def test_plain_safe_dump_would_change_the_text(files: tuple[Path, Path]) -> None:
    # Why the dumper escapes them: PyYAML writes these raw and they come back changed.
    data = yaml.safe_load(ARGV_V1)
    assert yaml.safe_load(yaml.safe_dump(data, allow_unicode=True)) != data


@pytest.mark.parametrize(("name", "text"), [("config.yaml", ARGV_V1), ("secrets.yaml", SECRETS_V1)])
def test_text_that_does_not_round_trip_is_not_written(
    files: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, name: str, text: str
) -> None:
    monkeypatch.setattr(config_files, "YamlDumper", yaml.SafeDumper)
    if name == "secrets.yaml":
        # A dump that loses a key (still valid YAML and a valid v2 file).
        monkeypatch.setattr(config_migration.yaml, "dump", lambda *a, **k: "version: 2\n")
    config, secrets = files
    path = config.with_name(name)
    _write(path, text, 0o600)
    before = _snapshot(config.parent)

    error = ConfigError if name == "config.yaml" else SecretsError
    with pytest.raises(
        error, match="nie można zapisać treści w wersji 2; plik nie został zmieniony"
    ):
        migrate_files(config, secrets)
    assert _snapshot(config.parent) == before


@pytest.mark.linux_only  # file modes; Windows: test_v1_secrets_are_rewritten_owner_only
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


@pytest.mark.linux_only  # file modes
def test_v1_secrets_backup_is_private_even_if_name_taken(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(secrets, SECRETS_V1, 0o400)
    secrets.with_name("secrets.yaml.bak-v1").write_bytes(b"older\n")

    migrate_files(config, secrets)

    backup = secrets.with_name("secrets.yaml.bak-v1.2")
    assert backup.read_bytes() == SECRETS_V1.encode()
    assert _mode(backup) == 0o600
    assert _mode(secrets) == 0o600


@pytest.mark.windows_only
def test_v1_secrets_are_rewritten_owner_only(files: tuple[Path, Path]) -> None:
    config, secrets = files
    original = _write(secrets, SECRETS_V1, 0o600)
    secrets.with_name("secrets.yaml.bak-v1").write_bytes(b"older\n")

    report = migrate_files(config, secrets)

    backup = secrets.with_name("secrets.yaml.bak-v1.2")
    assert report == [f"Sekrety przepisane do wersji 2: {secrets} (kopia: {backup})"]
    assert backup.read_bytes() == original
    assert private_files.is_private(backup)
    assert private_files.is_private(secrets)
    assert load_secrets(secrets, config_from_raw({}, source="test")).sections


@pytest.mark.windows_only
def test_exposed_secrets_are_left_for_the_loader(files: tuple[Path, Path]) -> None:
    config, secrets = files
    _write(secrets, SECRETS_V1, 0o644)  # the directory's inherited ACL
    before = _snapshot(secrets.parent)

    assert migrate_files(config, secrets) == []
    assert _snapshot(secrets.parent) == before
    assert not private_files.is_private(secrets)
    with pytest.raises(SecretsError, match="icacls"):
        load_secrets(secrets, config_from_raw({}, source="test"))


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
        f"{TOKEN}:\n  email: jan@example.com\n",  # the token as an unknown section
        f"jira:\n  email: jan@example.com\n  api_token: {TOKEN} with spaces\n",  # bad value
        f"jira: 2026-13-45{TOKEN}\n",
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
        ("config.yaml", "api: [unclosed\n"),  # not YAML
        ("config.yaml", "- a list\n"),  # not a mapping
        ("config.yaml", "api: \xff\n"),  # not UTF-8 once encoded as latin-1 below
        ("secrets.yaml", f"jira:\n  email: a@b.c\n  api_token: {TOKEN}: x\n"),  # YAML error
        ("secrets.yaml", f"- {TOKEN}\n"),  # not a mapping
        ("secrets.yaml", f"jira:\n  email: a@b.c\n  api_token:{TOKEN}\n"),  # no space: YAML error
        ("secrets.yaml", "jira: \xff\n"),
    ],
)
def test_unknown_versions_and_broken_files_are_left_for_the_loaders(
    files: tuple[Path, Path], name: str, text: str
) -> None:
    config, secrets = files
    path = config.with_name(name)
    path.write_bytes(text.encode("latin-1" if "\xff" in text else "utf-8"))
    path.chmod(0o600)
    before = _snapshot(config.parent)
    assert migrate_files(config, secrets) == []
    assert _snapshot(config.parent) == before


@pytest.mark.linux_only  # Linux mode in the message; Windows: test_exposed_secrets_are_left_for_the_loader
@pytest.mark.parametrize("text", [SECRETS_V1, "jira: [unclosed\n"])
def test_secrets_readable_by_others_are_left_for_the_loader(
    files: tuple[Path, Path], text: str
) -> None:
    config, secrets = files
    _write(secrets, text, 0o644)
    before = _snapshot(secrets.parent)

    assert migrate_files(config, secrets) == []
    assert _snapshot(secrets.parent) == before
    # load_secrets reports the mode first, before the YAML, as before the migration existed.
    with pytest.raises(SecretsError, match="chmod 600"):
        load_secrets(secrets, config_from_raw({}, source="test"))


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


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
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


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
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


@pytest.mark.linux_only  # creating a symlink needs a privilege on Windows (WinError 1314)
def test_symlinked_v2_config_is_fine(files: tuple[Path, Path], tmp_path: Path) -> None:
    config, secrets = files
    target = tmp_path / "real.yaml"
    _write(target, CONFIG_V2, 0o600)
    config.symlink_to(target)
    assert migrate_files(config, secrets) == []
    assert config.is_symlink() and target.read_text(encoding="utf-8") == CONFIG_V2


@pytest.mark.linux_only  # chmod 0 only sets the read-only attribute on Windows
@pytest.mark.parametrize("name", ["config.yaml", "secrets.yaml"])
def test_unreadable_files_are_left_for_the_loaders(files: tuple[Path, Path], name: str) -> None:
    config, secrets = files
    config.with_name(name).mkdir()
    unreadable = config.with_name("other.yaml")
    assert migrate_files(config, secrets) == []
    unreadable.write_text("api: {}\n", encoding="utf-8")
    unreadable.chmod(0)
    assert migrate_files(unreadable, secrets) == []
    assert migrate_files(config.with_name("missing.yaml"), unreadable) == []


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


@pytest.mark.linux_only  # a 0500 directory is not read-only on Windows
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
