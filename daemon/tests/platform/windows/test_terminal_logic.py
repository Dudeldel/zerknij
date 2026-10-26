"""Pure logic of the Windows Terminal tabs (`terminal_logic`), tested on both systems.

`wt` splits every argument at an unescaped `;` (`\\;` keeps it), then joins the shell's arguments
again, putting quotes around those that contain a space without escaping anything inside; the
shell splits that line by the MSVC rules (live check LWT1). `simulate_wt` replays both steps.
"""

import re
from collections.abc import Sequence
from pathlib import Path, PureWindowsPath

import pytest

from zerknij.platform.terminal import TerminalTabSpec
from zerknij.platform.windows import terminal_logic
from zerknij.platform.windows.terminal_logic import (
    MARKER_VARIABLE,
    marker_statement,
    markers_in,
    tab_argv,
    wt_argv,
)

REPO = Path(r"C:\Users\user\work\app")
POLISH = Path(r"C:\Users\user\kat ż")

_UNESCAPED_SEMICOLON = re.compile(r"(?<!\\);")


def msvc_split(line: str) -> list[str]:
    """Splits a command line by the MSVC rules (`CommandLineToArgvW` after the program name)."""
    args: list[str] = []
    i, n = 0, len(line)
    while i < n:
        while i < n and line[i] in " \t":
            i += 1
        if i >= n:
            break
        arg: list[str] = []
        quoted = False
        while i < n and (quoted or line[i] not in " \t"):
            if line[i] == "\\":
                j = i
                while j < n and line[j] == "\\":
                    j += 1
                count = j - i
                if j < n and line[j] == '"':
                    arg.append("\\" * (count // 2))
                    if count % 2:
                        arg.append('"')
                        j += 1
                else:
                    arg.append("\\" * count)
                i = j
            elif line[i] == '"':
                if quoted and i + 1 < n and line[i + 1] == '"':
                    arg.append('"')
                    i += 2
                else:
                    quoted = not quoted
                    i += 1
            else:
                arg.append(line[i])
                i += 1
        args.append("".join(arg))
    return args


def simulate_wt(argv: Sequence[str]) -> list[tuple[str, str, list[str]]]:
    """`(title, cwd, shell argv)` of each tab as the shell receives them from `wt`."""
    assert list(argv[:3]) == ["wt.exe", "-w", "0"]
    commands: list[list[str]] = [[]]
    for arg in argv[3:]:
        if arg == ";":
            commands.append([])
            continue
        assert _UNESCAPED_SEMICOLON.search(arg) is None, arg  # wt would split here
        commands[-1].append(arg.replace("\\;", ";"))
    tabs = []
    for command in commands:
        assert command[:2] == ["new-tab", "--title"]
        assert command[3] == "-d"
        title, cwd, shell = command[2], command[4], command[5:]
        line = " ".join(f'"{arg}"' if " " in arg else arg for arg in shell)
        tabs.append((title, cwd, msvc_split(line)))
    return tabs


def test_marker_statement_and_validation() -> None:
    assert MARKER_VARIABLE == "ZERKNIJ_TAB"
    assert marker_statement("startup/4/1") == "$env:ZERKNIJ_TAB='startup/4/1'"
    assert marker_statement("dev.web_app-2/0/0") == "$env:ZERKNIJ_TAB='dev.web_app-2/0/0'"
    for bad in ("", "a b", "a'b", "a;b", "a$b", 'a"b', "zażółć", "a\nb", "a`b"):
        with pytest.raises(ValueError):
            marker_statement(bad)


def test_tab_argv_with_and_without_command() -> None:
    with_command = TerminalTabSpec(cwd=REPO, command="git status")
    assert tab_argv(with_command, "m/0/1") == [
        "powershell",
        "-NoExit",
        "-Command",
        "$env:ZERKNIJ_TAB='m/0/1'; git status",
    ]
    assert tab_argv(TerminalTabSpec(cwd=REPO), "m/0/0") == [
        "powershell",
        "-NoExit",
        "-Command",
        "$env:ZERKNIJ_TAB='m/0/0'",
    ]
    with pytest.raises(ValueError):
        tab_argv(with_command, "m 0")


def test_wt_argv_order_titles_and_separators() -> None:
    tabs = [
        (TerminalTabSpec(cwd=REPO, command="git status"), "m/2/0"),
        (TerminalTabSpec(cwd=POLISH), "m/2/1"),
        (TerminalTabSpec(cwd=Path("C:\\")), "m/2/2"),
    ]
    assert wt_argv(tabs) == [
        "wt.exe",
        "-w",
        "0",
        "new-tab",
        "--title",
        "app",
        "-d",
        str(REPO),
        "powershell",
        "-NoExit",
        "-Command",
        "$env:ZERKNIJ_TAB='m/2/0'\\; git status",
        ";",
        "new-tab",
        "--title",
        "kat ż",
        "-d",
        str(POLISH),
        "powershell",
        "-NoExit",
        "-Command",
        "$env:ZERKNIJ_TAB='m/2/1'",
        ";",
        "new-tab",
        "--title",
        "C:\\",  # a drive root has no last component: the whole path
        "-d",
        "C:\\",
        "powershell",
        "-NoExit",
        "-Command",
        "$env:ZERKNIJ_TAB='m/2/2'",
    ]
    assert terminal_logic.WT == "wt.exe"
    with pytest.raises(ValueError):
        wt_argv([])
    with pytest.raises(ValueError):
        wt_argv([(TerminalTabSpec(cwd=REPO), "bad marker")])


def test_semicolons_and_polish_characters_survive() -> None:
    commands = [
        "Write-Output 'zażółć'; git status",
        'Write-Output "a b"; Write-Output "x\\"',
        "Write-Output 'a\\;b' 'semi;colon' C:\\dir\\ ;",
        'cd "C:\\Program Files\\"; dir C:\\dir\\',
        'echo \\"quoted\\" \\\\"',
        "Write-Output end\\",
    ]
    cwd = Path(r"C:\Users\user\kat;ś b")
    tabs = [(TerminalTabSpec(cwd=cwd, command=c), f"m/0/{i}") for i, c in enumerate(commands)]
    tabs.append((TerminalTabSpec(cwd=POLISH), "m/0/9"))
    received = simulate_wt(wt_argv(tabs))
    assert received == [
        (PureWindowsPath(tab.cwd).name, str(tab.cwd), tab_argv(tab, marker)) for tab, marker in tabs
    ]
    # The form the live check confirmed (LWT1, variants V5 and V7).
    argv = wt_argv(
        [(TerminalTabSpec(cwd=REPO, command='Write-Output "a b"; echo zażółć'), "m/1/0")]
    )
    assert argv[-1] == "$env:ZERKNIJ_TAB='m/1/0'\\; Write-Output \\\"a b\\\"\\; echo zażółć"
    argv = wt_argv([(TerminalTabSpec(cwd=cwd), "m/1/1")])
    assert argv[5] == "kat\\;ś b"
    assert argv[7] == "C:\\Users\\user\\kat\\;ś b"


def test_title_and_folder_starting_with_a_dash() -> None:
    # wt reads the token after `--title` and `-d` as their value even when it starts with `-`,
    # also when it is an option's name (live check LWT4: cwd `...\-foo` and `...\-d`).
    for name in ("-foo", "-d"):
        cwd = Path(rf"C:\Users\user\{name}")
        argv = wt_argv([(TerminalTabSpec(cwd=cwd, command="git status"), "m/0/0")])
        assert argv[3:8] == ["new-tab", "--title", name, "-d", str(cwd)]
        assert simulate_wt(argv) == [
            (name, str(cwd), tab_argv(TerminalTabSpec(cwd=cwd, command="git status"), "m/0/0"))
        ]


def test_markers_in_finds_prefix_only() -> None:
    shell = ["powershell", "-NoExit", "-Command"]
    assert markers_in([*shell, "$env:ZERKNIJ_TAB='m/2/0'; git status"], "m/2/") == "m/2/0"
    assert markers_in([*shell, "$env:ZERKNIJ_TAB='m/2/1'"], "m/2/") == "m/2/1"
    assert markers_in([*shell, "$env:ZERKNIJ_TAB='m/3/0'"], "m/2/") is None
    assert markers_in([*shell, "$env:ZERKNIJ_TAB='m/20/0'"], "m/2/") is None
    # Not the statement the daemon writes: elsewhere in the script, or a different form.
    assert markers_in([*shell, "git status; $env:ZERKNIJ_TAB='m/2/0'"], "m/2/") is None
    assert markers_in([*shell, "$env:ZERKNIJ_TAB='m/2/0'x"], "m/2/") is None
    assert markers_in([*shell, "$env:ZERKNIJ_TAB = 'm/2/0'"], "m/2/") is None
    assert markers_in(["powershell", "-NoExit", "$env:ZERKNIJ_TAB='m/2/0'"], "m/2/") is None
    assert markers_in(["powershell", "-Command"], "m/2/") is None
    assert markers_in([], "m/2/") is None
    # Whatever `tab_argv` builds is found again.
    tab = TerminalTabSpec(cwd=REPO, command="claude")
    assert markers_in(tab_argv(tab, "m/2/4"), "m/2/") == "m/2/4"
