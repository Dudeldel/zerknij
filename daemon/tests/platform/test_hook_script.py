"""Hook forwarder scripts (`zerknij.platform.hook_script`): the Linux texts byte for byte as before
W14, and the Windows backend's text on every system (it is pure).
"""

from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from zerknij.platform import hook_script
from zerknij.platform.windows import hook_script as windows

TOKEN_FILE = PurePosixPath("/home/u/.config/zerknij/api_token")
CLAUDE_TITLE = (
    "Claude Code hook for the Zerknij daemon (spec §7.12), from `zerknij claude-hooks install`."
)
CODEX_TITLE = "Codex hook for the Zerknij daemon, from `zerknij codex-hooks install`."
CODEX_NOTE = "Codex expects JSON on stdout from Stop and accepts nothing from the other events."

# What `claude/hooks.py` and `codex/hooks.py` wrote before W14 (computed from that code).
CLAUDE_SCRIPT_BEFORE = (
    "#!/bin/sh\n"
    f"# {CLAUDE_TITLE}\n"
    "curl -q --noproxy '*' -s -m 1 -X POST"
    ' -H "Authorization: Bearer $(cat /home/u/.config/zerknij/api_token 2>/dev/null)"'
    " -H 'Content-Type: application/json' --data-binary @- "
    "http://127.0.0.1:8765/hooks/claude >/dev/null 2>&1; exit 0\n"
)
CODEX_SCRIPT_BEFORE = (
    "#!/bin/sh\n"
    f"# {CODEX_TITLE}\n"
    "curl -q --noproxy '*' -s -m 1 -X POST"
    ' -H "Authorization: Bearer $(cat /home/u/.config/zerknij/api_token 2>/dev/null)"'
    " -H 'Content-Type: application/json' --data-binary @- "
    "http://127.0.0.1:8765/hooks/codex >/dev/null 2>&1\n"
    f"# {CODEX_NOTE}\n"
    "if [ \"$1\" = Stop ]; then printf '{}\\n'; fi\n"
    "exit 0\n"
)


@pytest.mark.linux_only
def test_linux_script_bytes_unchanged() -> None:
    assert hook_script.script_name("claude-hook") == "claude-hook.sh"
    claude = hook_script.forwarder_script(
        Path(TOKEN_FILE), "http://127.0.0.1:8765/hooks/claude", title=CLAUDE_TITLE
    )
    assert claude == CLAUDE_SCRIPT_BEFORE
    codex = hook_script.forwarder_script(
        Path(TOKEN_FILE),
        "http://127.0.0.1:8765/hooks/codex",
        title=CODEX_TITLE,
        braces_for="Stop",
        braces_note=CODEX_NOTE,
    )
    assert codex == CODEX_SCRIPT_BEFORE


@pytest.mark.linux_only
def test_linux_command_unchanged() -> None:
    assert hook_script.hook_command(Path("/home/u/a b/claude-hook.sh")) == (
        "'/home/u/a b/claude-hook.sh'"
    )
    assert hook_script.hook_command(Path("/home/u/a b/codex-hook.sh"), "Stop") == (
        "'/home/u/a b/codex-hook.sh' Stop"
    )
    assert hook_script.required_programs() == ("curl",)


@pytest.mark.linux_only
def test_linux_native_command_is_the_sh_command() -> None:
    script = Path("/home/u/a b/codex-hook.sh")
    assert hook_script.native_hook_command(script, "Stop") == "'/home/u/a b/codex-hook.sh' Stop"


@pytest.mark.windows_only
def test_windows_dispatch() -> None:
    assert hook_script.script_name("claude-hook") == "claude-hook.ps1"
    assert hook_script.required_programs() == ()


WINDOWS_TOKEN = PureWindowsPath(r"C:\Users\Zażółć O'Brien\AppData\Roaming\zerknij\api_token")


def windows_script(**braces: str) -> str:
    return windows.forwarder_script(
        WINDOWS_TOKEN,  # type: ignore[arg-type]
        "http://127.0.0.1:8765/hooks/claude",
        title="Claude Code hook for the Zerknij daemon.",
        **braces,  # type: ignore[arg-type]
    )


def test_windows_script_text_shape() -> None:
    script = windows_script()
    assert windows.script_name("claude-hook") == "claude-hook.ps1"
    # A UTF-8 BOM first: Windows PowerShell 5.1 reads a file without one in the ANSI code page.
    assert script.startswith("\ufeff# Claude Code hook for the Zerknij daemon.\n")
    # The token path as a single-quoted literal (nothing expands, `'` doubled), read at each run.
    assert (
        r"[IO.File]::ReadAllText('C:\Users\Zażółć O''Brien\AppData\Roaming\zerknij\api_token')"
        in script
    )
    assert "[Net.HttpWebRequest]::Create('http://127.0.0.1:8765/hooks/claude')" in script
    assert "$request.Proxy = $null" in script
    assert "$request.AllowAutoRedirect = $false" in script
    assert "$request.ServicePoint.Expect100Continue = $false" in script
    assert "$request.Timeout = 1000" in script
    assert "$request.ReadWriteTimeout = 1000" in script
    assert "$request.ContentType = 'application/json'" in script
    assert "$request.Headers.Add('Authorization', 'Bearer ' + $token)" in script
    assert "[Console]::OpenStandardInput().CopyTo($buffer)" in script
    assert "} catch {}" in script
    assert script.endswith("exit 0\n")
    assert "$args" not in script
    assert windows.required_programs() == ()


def test_windows_script_braces_for_one_event() -> None:
    script = windows_script(braces_for="Stop", braces_note="Codex expects JSON from Stop only.")
    assert "# Codex expects JSON from Stop only.\n" in script
    assert (
        "if ($args.Count -gt 0 -and $args[0] -eq 'Stop') { [Console]::Out.Write(\"{}`n\") }\n"
        "exit 0\n"
    ) in script


def test_windows_command_quoting_with_spaces() -> None:
    script = PureWindowsPath(r"C:\Users\Jan Kowalski\AppData\Roaming\zerknij\claude-hook.ps1")
    assert windows.hook_command(script) == (  # type: ignore[arg-type]
        "powershell -NoProfile -ExecutionPolicy Bypass -File"
        ' "C:/Users/Jan Kowalski/AppData/Roaming/zerknij/claude-hook.ps1"'
    )
    assert windows.hook_command(script, "Stop").endswith('claude-hook.ps1" Stop')  # type: ignore[arg-type]


def test_windows_command_escapes_what_git_bash_expands() -> None:
    script = PureWindowsPath(r"C:\Users\a$b`c\zerknij\claude-hook.ps1")
    command = windows.hook_command(script, "two words")  # type: ignore[arg-type]
    assert command.endswith(' -File "C:/Users/a\\$b\\`c/zerknij/claude-hook.ps1" "two words"')


def test_windows_native_command_is_a_script_block() -> None:
    """For Codex, which runs hook commands in PowerShell (W15, LX1): the script's text as a script
    block (no execution policy applies), the path a single-quoted literal with its quotes doubled,
    plain arguments as they are and others as literals."""
    script = PureWindowsPath(r"C:\Users\Zażółć O'Brien O’Neil\zerknij\codex-hook.ps1")
    assert windows.native_hook_command(script, "Stop") == (  # type: ignore[arg-type]
        "& ([scriptblock]::Create([IO.File]::ReadAllText("
        r"'C:\Users\Zażółć O''Brien O’’Neil\zerknij\codex-hook.ps1'"
        "))) Stop"
    )
    assert windows.native_hook_command(script, "two words", "$x").endswith(  # type: ignore[arg-type]
        "))) 'two words' '$x'"
    )


def test_windows_literals_double_typographic_quotes() -> None:
    """PowerShell takes `‘ ’ ‚ ‛` for single quotes too."""
    script = windows.forwarder_script(
        PureWindowsPath("C:/Users/O’Neil/api_token"),  # type: ignore[arg-type]
        "http://127.0.0.1:8765/hooks/claude",
        title="t",
    )
    assert r"ReadAllText('C:\Users\O’’Neil\api_token')" in script
