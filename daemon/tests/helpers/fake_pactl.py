"""`pactl` stand-in for tests (M7): a Python script with state in files, never the real program.

`FakePactl.microphone()` is a `LinuxMicrophone` running the stand-in; `install_fake_pactl` also
makes `linux_platform()` build such a microphone (for tests of the whole daemon and `doctor`).
Each call appends JSON
`{argv, LC_ALL}` to `calls.jsonl`. Failure modes (`mode`): `fail` (code 1, `SEKRET` on stderr),
`garbage` (prints `Wyciszenie: tak`), `sleep` (sleeps 30 s); they apply to all commands except
`subscribe`.
"""

import functools
import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from zerknij.platform.linux.microphone import LinuxMicrophone

SECRET = "SEKRET"

_SCRIPT = r"""#!{python}
import json, os, sys, time
D = {state_dir!r}

def read(name, default=""):
    try:
        with open(os.path.join(D, name)) as f:
            return f.read()
    except FileNotFoundError:
        return default

def write(name, text):
    tmp = os.path.join(D, name + ".tmp")
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, os.path.join(D, name))

args = sys.argv[1:]
with open(os.path.join(D, "calls.jsonl"), "a") as f:
    f.write(json.dumps({{"argv": args, "LC_ALL": os.environ.get("LC_ALL")}}) + "\n")

if args == ["subscribe"]:
    write("subscribe.pid", str(os.getpid()))
    offset = 0
    while not os.path.exists(os.path.join(D, "quit")):
        try:
            with open(os.path.join(D, "events"), "rb") as f:
                data = f.read()
        except FileNotFoundError:
            data = b""
        if len(data) > offset:
            sys.stdout.buffer.write(data[offset:])
            sys.stdout.buffer.flush()
            offset = len(data)
        time.sleep(0.02)
    sys.exit(0)

write("last.pid", str(os.getpid()))
mode = read("mode", "ok")
if mode == "fail":
    sys.stderr.write("{secret}\n")
    sys.exit(1)
if mode == "garbage":
    print("Wyciszenie: tak")
    sys.exit(0)
if mode == "sleep":
    time.sleep(30)
    sys.exit(0)

if args == ["get-default-source"]:
    print(read("source"))
elif args == ["get-source-mute", "@DEFAULT_SOURCE@"]:
    print("Mute: " + read("muted", "no"))
elif len(args) == 3 and args[:2] == ["set-source-mute", "@DEFAULT_SOURCE@"]:
    current = read("muted", "no") == "yes"
    value = {{"1": True, "0": False, "toggle": not current}}[args[2]]
    write("muted", "yes" if value else "no")
else:
    sys.stderr.write("nieznane polecenie\n")
    sys.exit(2)
"""


class FakePactl:
    def __init__(self, state_dir: Path, path: Path) -> None:
        self.state_dir = state_dir
        self.path = path

    def microphone(self, *, timeout_s: float = 5.0) -> LinuxMicrophone:
        return LinuxMicrophone(pactl=str(self.path), timeout_s=timeout_s)

    def _write(self, name: str, text: str) -> None:
        tmp = self.state_dir / f"{name}.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, self.state_dir / name)

    def set_state(
        self, *, muted: bool | None = None, source: str | None = None, mode: str | None = None
    ) -> None:
        if muted is not None:
            self._write("muted", "yes" if muted else "no")
        if source is not None:
            self._write("source", source)
        if mode is not None:
            self._write("mode", mode)

    def emit(self, line: str | bytes) -> None:
        raw = line if isinstance(line, bytes) else line.encode("utf-8")
        with (self.state_dir / "events").open("ab") as events:
            events.write(raw + b"\n")

    def quit(self) -> None:
        (self.state_dir / "quit").write_text("", encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        path = self.state_dir / "calls.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]

    def count(self, command: str) -> int:
        return sum(1 for call in self.calls() if call["argv"][:1] == [command])

    def subscribe_pid(self) -> int:
        return int((self.state_dir / "subscribe.pid").read_text(encoding="utf-8"))

    def last_pid(self) -> int:
        return int((self.state_dir / "last.pid").read_text(encoding="utf-8"))


def install_fake_pactl(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    muted: bool = False,
    source: str = "alsa_input.test",
) -> FakePactl:
    state_dir = tmp_path / "fake-pactl-state"
    state_dir.mkdir()
    path = tmp_path / "fake-pactl-bin" / "pactl"
    path.parent.mkdir()
    path.write_text(
        _SCRIPT.format(python=sys.executable, state_dir=str(state_dir), secret=SECRET),
        encoding="utf-8",
    )
    path.chmod(0o755)
    monkeypatch.setattr(
        "zerknij.platform.linux.LinuxMicrophone",
        functools.partial(LinuxMicrophone, pactl=str(path)),
    )
    fake = FakePactl(state_dir, path)
    fake.set_state(muted=muted, source=source, mode="ok")
    return fake


def pid_gone(pid: int) -> bool:
    """The process is not in `/proc`: killed and reaped (a zombie still has an entry)."""
    return not Path(f"/proc/{pid}").exists()
