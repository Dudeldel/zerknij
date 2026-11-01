import os
import sys
from pathlib import Path

import pytest

from zerknij import paths
from zerknij.platform import paths as platform_paths

if sys.platform == "linux":
    import pwd

# The platform's base-directory variable and the default below the home directory.
if sys.platform == "win32":
    CONFIG_VAR, CONFIG_DEFAULT = "APPDATA", ("AppData", "Roaming")
    STATE_VAR, STATE_DEFAULT = "LOCALAPPDATA", ("AppData", "Local")
    REAL_HOME = Path.home()  # before the autouse fixture points `USERPROFILE` at `tmp_path`
else:
    CONFIG_VAR, CONFIG_DEFAULT = "XDG_CONFIG_HOME", (".config",)
    STATE_VAR, STATE_DEFAULT = "XDG_STATE_HOME", (".local", "state")


def real_home() -> Path:
    if sys.platform == "win32":
        return REAL_HOME
    return Path(pwd.getpwuid(os.getuid()).pw_dir)


def test_config_dir_override_wins_over_the_base(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "override"))
    monkeypatch.setenv(CONFIG_VAR, str(tmp_path / "base"))
    assert paths.config_dir() == tmp_path / "override"


def test_config_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", "")
    monkeypatch.setenv(CONFIG_VAR, str(tmp_path / "base"))
    assert paths.config_dir() == tmp_path / "base" / "zerknij"


def test_config_dir_defaults_to_the_profile(tmp_path: Path) -> None:
    assert paths.config_dir() == Path.home().joinpath(*CONFIG_DEFAULT, "zerknij")
    assert paths.config_dir() == tmp_path.joinpath("home", *CONFIG_DEFAULT, "zerknij")


def test_state_dir_override_wins_over_the_base(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "override"))
    monkeypatch.setenv(STATE_VAR, str(tmp_path / "base"))
    assert paths.state_dir() == tmp_path / "override"


def test_state_dir_ignores_empty_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", "")
    monkeypatch.setenv(STATE_VAR, str(tmp_path / "base"))
    assert paths.state_dir() == tmp_path / "base" / "zerknij"


def test_state_dir_defaults_to_the_profile(tmp_path: Path) -> None:
    assert paths.state_dir() == Path.home().joinpath(*STATE_DEFAULT, "zerknij")
    assert paths.state_dir() == tmp_path.joinpath("home", *STATE_DEFAULT, "zerknij")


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


# The forwarder script: `sh` on Linux, PowerShell on Windows (W14).
HOOK_SCRIPT = "claude-hook.ps1" if sys.platform == "win32" else "claude-hook.sh"


def test_claude_files_live_in_their_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    assert paths.claude_settings_file() == tmp_path / "cc" / "settings.json"
    assert paths.claude_hook_script() == tmp_path / "cfg" / HOOK_SCRIPT


def test_claude_settings_file_is_not_in_the_real_home(tmp_path: Path) -> None:
    settings = paths.claude_settings_file()
    assert settings == tmp_path / "claude" / "settings.json"
    assert not settings.is_relative_to(real_home() / ".claude")
    assert (
        paths.claude_hook_script()
        == tmp_path.joinpath("home", *CONFIG_DEFAULT, "zerknij") / HOOK_SCRIPT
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


# Like Claude's (W15).
CODEX_HOOK_SCRIPT = "codex-hook.ps1" if sys.platform == "win32" else "codex-hook.sh"


def test_codex_hook_script_lives_in_the_config_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    config = tmp_path.joinpath("home", *CONFIG_DEFAULT, "zerknij")
    assert paths.codex_hook_script() == config / CODEX_HOOK_SCRIPT
    monkeypatch.setenv("ZERKNIJ_CONFIG_DIR", str(tmp_path / "cfg"))
    assert paths.codex_hook_script() == tmp_path / "cfg" / CODEX_HOOK_SCRIPT


def test_log_file_is_none_with_journal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(platform_paths, "uses_journal", lambda: True)
    assert paths.log_file() is None


def test_log_file_under_state_dir_without_journal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(platform_paths, "uses_journal", lambda: False)
    monkeypatch.setenv("ZERKNIJ_STATE_DIR", str(tmp_path / "state"))
    assert paths.log_file() == tmp_path / "state" / "logs" / "zerknij.log"


def test_extensions_dir_is_the_checkouts() -> None:
    """`daemon/extensions` of the checkout the package runs from (an editable install)."""
    daemon = Path(__file__).resolve().parents[1]
    assert paths.extensions_dir() == daemon / "extensions"
    assert (paths.extensions_dir() / "chrome" / "manifest.json").is_file()
    assert (paths.extensions_dir() / "thunderbird" / "manifest.json").is_file()
