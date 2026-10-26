"""Pure logic of the Windows launcher (`launcher_logic`), tested on both systems."""

import pytest

from zerknij.platform.windows import launcher_logic


def test_process_name_strips_exe() -> None:
    assert launcher_logic.process_name("chrome.exe") == "chrome"
    assert launcher_logic.process_name("Chrome.EXE") == "Chrome"
    assert launcher_logic.process_name("node") == "node"
    assert launcher_logic.process_name("a.exe.exe") == "a.exe"


def test_same_process_case_and_exe() -> None:
    assert launcher_logic.same_process("Chrome", "chrome.exe")
    assert launcher_logic.same_process("chrome.EXE", "CHROME")
    assert launcher_logic.same_process("Slack.exe", "slack.exe")
    assert not launcher_logic.same_process("chrome", "chromium.exe")
    assert not launcher_logic.same_process("chrome", "chrome.exe.mui")


def test_pick_browser_prefers_chrome_then_edge() -> None:
    chrome = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
    edge = "C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe"
    assert launcher_logic.pick_browser(chrome, edge) == [chrome]
    assert launcher_logic.pick_browser(chrome, None) == [chrome]
    assert launcher_logic.pick_browser(None, edge) == [edge]
    assert launcher_logic.pick_browser(None, None) is None
    assert launcher_logic.pick_browser("", edge) == [edge]
    assert launcher_logic.pick_browser("", "") is None


def test_merge_path_order_and_empties() -> None:
    assert launcher_logic.merge_path("C:\\Windows;C:\\Tools", "C:\\Users\\a\\bin") == (
        "C:\\Windows;C:\\Tools;C:\\Users\\a\\bin"
    )
    assert launcher_logic.merge_path("", "C:\\u") == "C:\\u"
    assert launcher_logic.merge_path("C:\\m", "") == "C:\\m"
    assert launcher_logic.merge_path("", "") == ""
    assert launcher_logic.merge_path("C:\\m;;", ";C:\\u") == "C:\\m;C:\\u"


def test_needs_cmd() -> None:
    assert launcher_logic.needs_cmd("C:\\npm\\ccusage.cmd")
    assert launcher_logic.needs_cmd("tool.BAT")
    assert not launcher_logic.needs_cmd("C:\\x\\chrome.exe")
    assert not launcher_logic.needs_cmd("cmd")


@pytest.mark.parametrize("char", ['"', "&", "|", "<", ">", "^", "%", "!", "\r", "\n"])
def test_cmd_safe_rejects_metacharacters(char: str) -> None:
    assert not launcher_logic.cmd_safe(["tool", f"a{char}b"])
    assert not launcher_logic.cmd_safe([f"{char}tool"])


def test_cmd_safe_accepts_plain_arguments() -> None:
    assert launcher_logic.cmd_safe(
        ["C:\\Program Files\\x.cmd", "--flag=1", "https://a.example/b?c=d"]
    )
    assert launcher_logic.cmd_safe([])


def test_merge_env_replaces_names_without_case() -> None:
    base = {"PATH": r"C:\a", "TEMP": r"C:\t"}
    assert launcher_logic.merge_env(base, {"Path": r"C:\b", "NEW": "1"}) == {
        "TEMP": r"C:\t",
        "Path": r"C:\b",
        "NEW": "1",
    }
    assert base == {"PATH": r"C:\a", "TEMP": r"C:\t"}


def test_same_user_compares_the_name_without_domain_and_case() -> None:
    assert launcher_logic.same_user(r"PC\Ala", "ala")
    assert launcher_logic.same_user(r"AzureAD\ALA", "Ala")
    assert launcher_logic.same_user("ala", "ala")
    assert not launcher_logic.same_user(r"PC\ola", "ala")
    assert not launcher_logic.same_user(r"NT AUTHORITY\SYSTEM", "ala")


def test_same_user_refuses_an_unknown_user() -> None:
    assert not launcher_logic.same_user(None, "ala")
    assert not launcher_logic.same_user("", "")
    assert not launcher_logic.same_user("PC\\", "")
    assert not launcher_logic.same_user(r"PC\ala", "")


def test_cmd_command_quotes_the_whole_line() -> None:
    line = launcher_logic.cmd_command(r"C:\a b\x.cmd", ["one", "two words"])
    assert line == r'cmd.exe /d /s /c ""C:\a b\x.cmd" one "two words""'
