"""Process-name matching of the macro checks (`_candidates`), independent of the OS.

Not marked `linux_only`, so it runs on both systems; `test_checks.py` holds the Linux launcher
tests.
"""

from zerknij.modules.macros.checks import _candidates


def test_candidates_ignore_exe_suffix() -> None:
    names = {"Slack", "slackd", "other"}
    # The process list has no `.exe`; `argv[0]` of a Windows step has it, in any case.
    assert _candidates("x", "slack.exe", names) == ["Slack", "slackd"]
    assert _candidates("x", "SLACK.EXE", names) == ["Slack", "slackd"]
    assert _candidates("x", "slack", names) == ["Slack", "slackd"]
    # Only the suffix goes: the rest of the name still counts.
    assert _candidates("x", "slack.exe.bak", names) == []


def test_powershell_is_generic() -> None:
    names = {"powershell", "pwsh", "cmd", "other"}
    for program in ("powershell", "pwsh", "cmd", "powershell.exe", "PWSH.EXE", "cmd.exe"):
        # An interpreter or launcher says nothing about the application; only `name` counts.
        assert _candidates("app", program, names) == []
    assert _candidates("pwsh", "powershell.exe", names) == ["pwsh"]
