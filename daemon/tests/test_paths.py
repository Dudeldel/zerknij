import os
import pwd
from pathlib import Path

import pytest

from zerknij import paths


def test_config_dir_override_wins_over_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "override"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_dir() == tmp_path / "override"


def test_config_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", "")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_dir() == tmp_path / "xdg" / "zerknij"


def test_config_dir_defaults_to_home(tmp_path: Path) -> None:
    assert paths.config_dir() == Path.home() / ".config" / "zerknij"
    assert paths.config_dir() == tmp_path / "home" / ".config" / "zerknij"


def test_state_dir_override_wins_over_xdg(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "override"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert paths.state_dir() == tmp_path / "override"


def test_state_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", "")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "xdg"))
    assert paths.state_dir() == tmp_path / "xdg" / "zerknij"


def test_state_dir_defaults_to_home(tmp_path: Path) -> None:
    assert paths.state_dir() == Path.home() / ".local" / "state" / "zerknij"
    assert paths.state_dir() == tmp_path / "home" / ".local" / "state" / "zerknij"


def test_files_live_in_their_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    assert paths.config_file() == tmp_path / "cfg" / "config.yaml"
    assert paths.api_token_file() == tmp_path / "cfg" / "api_token"
    assert paths.state_db_file() == tmp_path / "state" / "state.db"


def test_google_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", "/x")
    assert paths.google_dir() == Path("/x/google")
    assert paths.google_token_file("work") == Path("/x/google/token-work.json")
    assert paths.google_client_file("private") == Path("/x/google/client-private.json")


def test_claude_dir_override_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "inny-claude"))
    assert paths.claude_dir() == tmp_path / "inny-claude"


def test_claude_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "")
    assert paths.claude_dir() == Path.home() / ".claude"
    assert paths.claude_dir() == tmp_path / "home" / ".claude"


def test_claude_dir_defaults_to_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert paths.claude_dir() == tmp_path / "home" / ".claude"


def test_claude_files_live_in_their_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert paths.claude_settings_file() == tmp_path / "cc" / "settings.json"
    assert paths.claude_hook_script() == tmp_path / "cfg" / "claude-hook.sh"


def test_claude_settings_file_is_not_in_the_real_home(tmp_path: Path) -> None:
    real_home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    settings = paths.claude_settings_file()
    assert settings == tmp_path / "claude" / "settings.json"
    assert not settings.is_relative_to(real_home / ".claude")
    assert (
        paths.claude_hook_script() == tmp_path / "home" / ".config" / "zerknij" / "claude-hook.sh"
    )


def test_codex_home_override_wins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "inny-codex"))
    assert paths.codex_home() == tmp_path / "inny-codex"


def test_codex_home_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("CODEX_HOME", "")
    assert paths.codex_home() == tmp_path / "home" / ".codex"


def test_codex_home_defaults_to_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("CODEX_HOME")
    assert paths.codex_home() == Path.home() / ".codex"
    assert paths.codex_home() == tmp_path / "home" / ".codex"


def test_codex_hook_script_lives_in_the_config_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert paths.codex_hook_script() == tmp_path / "home" / ".config" / "zerknij" / "codex-hook.sh"
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "cfg"))
    assert paths.codex_hook_script() == tmp_path / "cfg" / "codex-hook.sh"


def test_extensions_dir_is_the_checkouts() -> None:
    """`daemon/extensions` of the checkout the package runs from (an editable install)."""
    daemon = Path(__file__).resolve().parents[1]
    assert paths.extensions_dir() == daemon / "extensions"
    assert (paths.extensions_dir() / "chrome" / "manifest.json").is_file()
    assert (paths.extensions_dir() / "thunderbird" / "manifest.json").is_file()
