"""Tab markers, `gnome-terminal` argv and the `/proc` scan (spec §10.1, decision 1)."""

import json
import os
import secrets
import shlex
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

from tests.helpers.fake_proc import add_process, add_tab, add_terminal_server
from zerknij.platform.linux.launcher import LinuxLauncher
from zerknij.platform.linux.terminal import (
    GNOME_TERMINAL,
    MARKER_ENV,
    LinuxTerminal,
    tab_argv,
    terminal_argv,
)
from zerknij.platform.terminal import TerminalTabSpec

pytestmark = pytest.mark.linux_only

REPO = Path("/home/user/work/app")
SYSTEM_PYTHON = "/usr/bin/python3"


def running_markers(prefix: str, *, proc: Path = Path("/proc"), uid: int | None = None) -> set[str]:
    return LinuxTerminal(LinuxLauncher(), proc=proc, uid=uid).running_markers(prefix)


def command_values(argv: list[str]) -> list[str]:
    return [arg.removeprefix("--command=") for arg in argv if arg.startswith("--command=")]


def test_constants() -> None:
    assert GNOME_TERMINAL == "gnome-terminal"
    assert MARKER_ENV == "ZERKNIJ_TAB"
    assert LinuxTerminal(LinuxLauncher())._proc == Path("/proc")


def test_tab_argv_with_command() -> None:
    tab = TerminalTabSpec(cwd=REPO, command="claude")
    assert tab_argv(tab, "startup/4/1") == [
        "env",
        "ZERKNIJ_TAB=startup/4/1",
        "bash",
        "-ic",
        "claude\nexec bash",
    ]


def test_tab_argv_without_command() -> None:
    tab = TerminalTabSpec(cwd=REPO)
    assert tab_argv(tab, "startup/4/0") == ["env", "ZERKNIJ_TAB=startup/4/0", "bash"]


def two_tabs() -> list[tuple[TerminalTabSpec, str]]:
    return [
        (TerminalTabSpec(cwd=REPO), "startup/4/0"),
        (TerminalTabSpec(cwd=REPO, command="claude"), "startup/4/1"),
    ]


def test_terminal_argv_two_tabs() -> None:
    tabs = two_tabs()
    first = shlex.join(tab_argv(*tabs[0]))
    second = shlex.join(tab_argv(*tabs[1]))
    assert terminal_argv(tabs) == [
        "gnome-terminal",
        "--window",
        "--working-directory=/home/user/work/app",
        f"--command={first}",
        "--tab",
        "--working-directory=/home/user/work/app",
        f"--command={second}",
    ]
    assert [shlex.split(value) for value in command_values(terminal_argv(tabs))] == [
        tab_argv(tab, marker) for tab, marker in tabs
    ]


def test_terminal_argv_single_tab_opens_window() -> None:
    tab = TerminalTabSpec(cwd=Path("/tmp"), command="htop")
    assert terminal_argv([(tab, "m/0/0")]) == [
        "gnome-terminal",
        "--window",
        "--working-directory=/tmp",
        f"--command={shlex.join(tab_argv(tab, 'm/0/0'))}",
    ]


def test_terminal_argv_rejects_empty() -> None:
    with pytest.raises(ValueError):
        terminal_argv([])


TRICKY_COMMANDS = [
    'echo "a\'b" && ls',
    "printf '%s\\n' $HOME `id` \\$x",
    "echo 'zażółć' # komentarz ~ * ? [a] {b,c}",
    "a;b|c&d<e>f(g)",
    "npm run dev &",
    "echo x;",
    "claude # notatka",
]


@pytest.mark.parametrize("command", TRICKY_COMMANDS)
def test_command_survives_join_and_split(command: str) -> None:
    tab = TerminalTabSpec(cwd=REPO, command=command)
    argv = tab_argv(tab, "startup/4/1")
    assert argv[-1] == f"{command}\nexec bash"
    [value] = command_values(terminal_argv([(tab, "startup/4/1")]))
    assert shlex.split(value) == argv


@pytest.mark.skipif(
    not os.access(SYSTEM_PYTHON, os.X_OK)
    or subprocess.run(
        [SYSTEM_PYTHON, "-c", "from gi.repository import GLib"],
        capture_output=True,
        check=False,
    ).returncode
    != 0,
    reason="brak systemowego Pythona z GLib (gi)",
)
def test_command_matches_g_shell_parse_argv() -> None:
    """`gnome-terminal` splits `--command` with `g_shell_parse_argv`: the same result."""
    tabs = [
        (TerminalTabSpec(cwd=REPO, command=command), f"startup/4/{i}")
        for i, command in enumerate(TRICKY_COMMANDS)
    ]
    tabs.append((TerminalTabSpec(cwd=REPO), "startup/4/9"))
    values = command_values(terminal_argv(tabs))
    script = (
        "import json, sys\n"
        "from gi.repository import GLib\n"
        "print(json.dumps([GLib.shell_parse_argv(v)[1] for v in json.load(sys.stdin)]))\n"
    )
    done = subprocess.run(
        [SYSTEM_PYTHON, "-c", script],
        input=json.dumps(values),
        capture_output=True,
        text=True,
        check=True,
        timeout=10,
    )
    assert json.loads(done.stdout) == [tab_argv(tab, marker) for tab, marker in tabs]


# Decision 7: `exec bash` on a separate line works after `&`, `;` and a comment.
SHELL_ENDINGS = ["npm run dev &", "echo x;", "claude # notatka"]


@pytest.mark.parametrize("command", SHELL_ENDINGS)
def test_tab_script_syntax_is_valid(command: str) -> None:
    """`bash -n` only checks syntax, runs nothing."""
    script = tab_argv(TerminalTabSpec(cwd=REPO, command=command), "m/0/0")[-1]
    done = subprocess.run(
        ["bash", "-n", "-c", script], capture_output=True, text=True, check=False, timeout=10
    )
    assert (done.returncode, done.stderr) == (0, "")


@pytest.mark.parametrize("command", ["sleep 0 &", "echo x;", "true # notatka"])
def test_tab_script_reaches_exec_bash(command: str, tmp_path: Path) -> None:
    """Tab script under the real `bash -c`; `bash` from `PATH` is a fake that reports itself."""
    fake_bin = tmp_path / "fake-bin"
    fake_bin.mkdir()
    fake_bash = fake_bin / "bash"
    fake_bash.write_text("#!/bin/sh\necho REACHED\n", encoding="utf-8")
    fake_bash.chmod(0o755)
    real_bash = shutil.which("bash")
    assert real_bash is not None
    script = tab_argv(TerminalTabSpec(cwd=REPO, command=command), "m/0/0")[-1]
    done = subprocess.run(
        [real_bash, "-c", script],
        env={**os.environ, "PATH": os.pathsep.join([str(fake_bin), os.environ["PATH"]])},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert done.stdout.splitlines()[-1:] == ["REACHED"]


# --- running_markers ---


@pytest.fixture
def proc_tree(tmp_path: Path) -> Path:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 100, "startup/4/0", extra=b"A=1\0")
    (proc / "100" / "environ").write_bytes(b"A=1\0ZERKNIJ_TAB=startup/4/0\0B=2\0")
    add_tab(proc, 101, "startup/4/1")
    add_tab(proc, 102, "other/1/0")
    add_tab(proc, 103, "startup/4/2")
    (proc / "103" / "environ").chmod(0o000)
    (proc / "self").mkdir()
    add_process(proc, 104)  # without `environ`
    return proc


@pytest.mark.skipif(os.getuid() == 0, reason="root czyta pliki z trybem 000")
def test_running_markers_on_tree(proc_tree: Path) -> None:
    assert running_markers("startup/4/", proc=proc_tree) == {"startup/4/0", "startup/4/1"}


def test_running_markers_other_uid_is_empty(proc_tree: Path) -> None:
    assert running_markers("startup/4/", proc=proc_tree, uid=os.getuid() + 1) == set()


def test_linux_terminal_defaults() -> None:
    assert LinuxTerminal(LinuxLauncher()).program == GNOME_TERMINAL


def test_running_markers_prefix_is_exact_step(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 100, "startup/40/1")
    add_tab(proc, 101, "startup/3/0")
    add_tab(proc, 102, "startup/4/1")
    assert running_markers("startup/4/", proc=proc) == {"startup/4/1"}


def test_only_tab_shells_count(tmp_path: Path) -> None:
    """Decision 6: only a direct child of `gnome-terminal-server` counts."""
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 100, "startup/0/0")
    marker = b"ZERKNIJ_TAB=startup/0/1\0"
    # A program started in a tab: inherits the marker, but its parent is the shell.
    add_process(proc, 101, marker, ppid=100, comm="claude")
    # A program that outlived a closed tab and ended up under `systemd --user`.
    add_process(proc, 60, b"", ppid=1, comm="systemd")
    add_process(proc, 102, marker, ppid=60, comm="node")
    # A parent with another name (e.g. a different terminal emulator) and a parent that is gone.
    add_process(proc, 61, b"", ppid=1, comm="gnome-terminal")
    add_process(proc, 103, marker, ppid=61)
    add_process(proc, 104, marker, ppid=999)
    assert running_markers("startup/0/", proc=proc) == {"startup/0/0"}


@pytest.mark.parametrize(
    "comm",
    ["ba) S 50 (sh", "a b", ")"],
)
def test_parent_pid_survives_paren_in_comm(tmp_path: Path, comm: str) -> None:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_process(proc, 100, b"ZERKNIJ_TAB=startup/0/0\0", comm=comm)
    # `comm` imitates `stat` fields with parent 50; the real parent (7) is not the server. Reading
    # from the first `)` would give a false match.
    add_process(proc, 101, b"ZERKNIJ_TAB=startup/0/1\0", comm="x) S 50 (y", ppid=7)
    assert running_markers("startup/0/", proc=proc) == {"startup/0/0"}


def test_malformed_stat_is_skipped(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 100, "startup/0/0")
    add_tab(proc, 101, "startup/0/1")
    (proc / "101" / "stat").write_bytes(b"101 (bash")
    add_tab(proc, 102, "startup/0/2")
    (proc / "102" / "stat").write_bytes(b"102 (bash) S x 1")
    assert running_markers("startup/0/", proc=proc) == {"startup/0/0"}


def test_running_markers_ignores_bad_utf8_and_unrelated_entries(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_process(proc, 200, b"ZERKNIJ_TAB=startup/0/\xff0\0XZERKNIJ_TAB=startup/0/7\0")
    add_process(proc, 201, b"ZERKNIJ_TAB_X=startup/0/8\0ZERKNIJ_TAB=\0")
    add_process(proc, "abc", b"ZERKNIJ_TAB=startup/0/9\0")
    (proc / "202").write_bytes(b"ZERKNIJ_TAB=startup/0/6\0")  # a file instead of a directory
    assert running_markers("startup/0/", proc=proc) == {"startup/0/0"}


def test_running_markers_missing_proc_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        running_markers("startup/0/", proc=tmp_path / "nie-ma")


def fd_path(fd: int) -> str:
    return os.readlink(f"/proc/self/fd/{fd}")


def test_environ_read_through_opened_process_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pid taken by another process after `fstat`: `stat` and `environ` still from the old dir.

    In the real `/proc` the old directory returns an error then; here it stays readable, so the
    test sees where the read came from. Opening `environ` by path instead of through `dir_fd`
    breaks it.
    """
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 400, "startup/0/0")
    real_fstat = os.fstat
    swapped: list[bool] = []

    def swapping_fstat(fd: int) -> os.stat_result:
        result = real_fstat(fd)
        if not swapped and fd_path(fd) == str(proc / "400"):
            swapped.append(True)
            (proc / "400").rename(proc / "400-old")
            add_tab(proc, 400, "startup/0/1")
        return result

    monkeypatch.setattr(os, "fstat", swapping_fstat)
    assert running_markers("startup/0/", proc=proc) == {"startup/0/0"}
    assert swapped == [True]


@pytest.mark.parametrize("failing", ["300/stat", "300/environ"])
@pytest.mark.parametrize("error", [ProcessLookupError, PermissionError, OSError])
def test_running_markers_skips_process_failing_mid_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: type[OSError], failing: str
) -> None:
    """A process vanishes or refuses to be read midway (e.g. `ESRCH` on `exec`): only it drops."""
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 300, "startup/0/0")
    add_tab(proc, 301, "startup/0/1")
    real_read = os.read

    def flaky_read(fd: int, size: int) -> bytes:
        if fd_path(fd) == str(proc / failing):
            raise error
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", flaky_read)
    assert running_markers("startup/0/", proc=proc) == {"startup/0/1"}


def test_unreadable_parent_comm_means_no_tab(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proc = tmp_path / "proc"
    add_terminal_server(proc)
    add_tab(proc, 300, "startup/0/0")
    real_read = os.read

    def flaky_read(fd: int, size: int) -> bytes:
        if fd_path(fd).endswith("/comm"):
            raise ProcessLookupError
        return real_read(fd, size)

    monkeypatch.setattr(os, "read", flaky_read)
    assert running_markers("startup/0/", proc=proc) == set()


# --- real /proc --------


def wait_for_marker(prefix: str, marker: str, *, present: bool, limit_s: float = 1.0) -> bool:
    """Waits up to `limit_s` until the marker's presence in the real `/proc` equals `present`."""
    deadline = time.monotonic() + limit_s
    while True:
        found = marker in running_markers(prefix)
        if found == present or time.monotonic() >= deadline:
            return found
        time.sleep(0.02)


def wait_for_environ(pid: int, entry: str, limit_s: float = 1.0) -> bool:
    """Waits up to `limit_s` until `entry` appears in `/proc/<pid>/environ` of our own process."""
    expected = entry.encode()
    deadline = time.monotonic() + limit_s
    while True:
        try:
            found = expected in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            found = False
        if found or time.monotonic() >= deadline:
            return found
        time.sleep(0.02)


def test_running_markers_real_proc() -> None:
    """The real `/proc` without `gnome-terminal`: the parent sets its own `comm` to the server's.

    Tab 0 is a child of the "server" after `exec` (`env` → `sleep`); tab 1 is a child of pytest,
    so it does not count. After the process group is killed there is none.
    """
    env_program = shutil.which("env")
    assert env_program is not None
    prefix = f"pytest-{secrets.token_hex(6)}/"
    tab, orphan = f"{prefix}0/0", f"{prefix}0/1"
    script = (
        f"printf gnome-terminal- > /proc/$$/comm\n"
        f"{env_program} {MARKER_ENV}={tab} bash -c 'exec sleep 30' &\n"
        "wait\n"
    )
    server = subprocess.Popen(
        ["bash", "-c", script],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    other: subprocess.Popen[bytes] | None = None
    try:
        other = subprocess.Popen(
            [env_program, f"{MARKER_ENV}={orphan}", "sleep", "30"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        assert wait_for_marker(prefix, tab, present=True) is True
        # The marker must already be in the `sleep` environment (after `exec` from `env`), otherwise
        # the check below would pass even if the parent were not taken into account.
        assert wait_for_environ(other.pid, f"{MARKER_ENV}={orphan}") is True
        assert orphan not in running_markers(prefix)
    finally:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait(timeout=5)
        if other is not None:
            other.kill()
            other.wait(timeout=5)
    assert wait_for_marker(prefix, tab, present=False) is False
