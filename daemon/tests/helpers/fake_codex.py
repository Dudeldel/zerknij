#!/usr/bin/env python3
"""A fake `codex` program for tests: `--version` and `app-server` replaying recorded exchanges.

Usage: `fake_codex.py [--scenario NAME] [--pid-file PATH] [--record PATH] [--hook-script PATH]
<codex arguments>`.
Its own options come before the Codex arguments; without `--scenario` it plays `success`.

- `--version` prints `codex-cli 0.159.3`.
- `app-server` reads JSONL requests on stdin and answers them from
  `tests/modules/codex/recordings/<scenario>.jsonl`: each request is matched with the recorded
  `send` of the same method, and the `recv` lines after that `send` (up to the next one) are
  written back, the response `id` set to the live request id; a request with no recorded
  `send` gets the error -32601 (method not found). The `hooks_*` scenarios answer
  as `success.jsonl` and `hooks/list` from `hooks_list_<status>.json`
  (`hooks_missing`: no hooks); with `--hook-script PATH` the recorded probe commands
  (`/home/user/bin/probe_hook.py <Event>`) name that script instead, as zerknij's own entries
  would (`hook_command` of `zerknij.modules.codex.hooks`). Further scenarios are synthesized: `hang` (reads stdin, never
  answers), `exit_early` (exits after the first request), `garbage` (a non-JSON line),
  `long_line` (a line over 1 MiB), `other_error` (code -32603 with the logged-out phrase) and
  `invalid_request` (code -32600 without it).
- Every `app-server` run writes a log line with the marker `SEKRET` to stderr, as the real
  app-server logs to stderr; the client must never read it.
- `--pid-file` gets the fake's PID; in `app-server` the fake first starts a sleeping child in its
  process group (with its own stdio on `/dev/null`) and writes its PID on a second line, so tests
  can check that the whole group is killed. `--record` gets a first line `{"argv", "codex_home"}` and then every received message, one
  JSON object per line.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

RECORDINGS = Path(__file__).resolve().parents[1] / "modules" / "codex" / "recordings"
VERSION = "codex-cli 0.159.3"
MARKER = "SEKRET"
OWN_OPTIONS = ("--scenario", "--pid-file", "--record", "--hook-script")
SYNTHETIC = ("hang", "exit_early", "garbage", "long_line", "other_error", "invalid_request")
# Error code and message of the synthesized error scenarios.
ERRORS = {
    "other_error": (-32603, f"{MARKER} authentication required"),
    "invalid_request": (-32600, f"{MARKER} invalid request"),
}
HOOK_SCENARIOS = ("hooks_untrusted", "hooks_trusted", "hooks_modified", "hooks_missing")
# The probe script D0 recorded `hooks/list` with.
PROBE_SCRIPT = "/home/user/bin/probe_hook.py"
LONG_LINE_BYTES = 2 * 1024 * 1024
METHOD_NOT_FOUND = -32601


def fake_codex_command(scenario: str = "success", *options: str) -> list[str]:
    """`codex_command` for tests: this script under the current interpreter with a scenario.

    `-P`: the script's own directory stays off `sys.path`, where `tests/helpers/platform.py`
    would shadow the standard `platform` module for `--hook-script`'s import of zerknij."""
    return [sys.executable, "-P", str(Path(__file__).resolve()), "--scenario", scenario, *options]


def _write(message: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


def _load_jsonl(name: str) -> list[dict[str, Any]]:
    lines = (RECORDINGS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def _replies_by_method(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """For each recorded `send`, the `recv` messages that follow it up to the next `send`."""
    replies: dict[str, list[dict[str, Any]]] = {}
    current: list[dict[str, Any]] | None = None
    for entry in entries:
        if entry["dir"] == "send":
            current = replies.setdefault(entry["msg"]["method"], [])
        elif current is not None:
            current.append(entry["msg"])
    return replies


def _hooks_reply(scenario: str, hook_script: str | None) -> dict[str, Any]:
    if scenario == "hooks_missing":
        result = {"data": [{"cwd": "/", "hooks": [], "warnings": [], "errors": []}]}
        return {"id": 0, "result": result}
    status = scenario.removeprefix("hooks_")
    entry = json.loads((RECORDINGS / f"hooks_list_{status}.json").read_text(encoding="utf-8"))
    message: dict[str, Any] = entry["msg"]
    if hook_script is not None:
        # Imported here: only the `--hook-script` runs pay for loading the module.
        from zerknij.modules.codex.hooks import hook_command

        for listed in message["result"]["data"]:
            for hook in listed["hooks"]:
                event = hook["command"].removeprefix(f"{PROBE_SCRIPT} ")
                hook["command"] = hook_command(Path(hook_script), event)
    return message


def _scripted_replies(scenario: str, hook_script: str | None) -> dict[str, list[dict[str, Any]]]:
    if scenario in HOOK_SCENARIOS:
        replies = _replies_by_method(_load_jsonl("success"))
        return {**replies, "hooks/list": [_hooks_reply(scenario, hook_script)]}
    return _replies_by_method(_load_jsonl(scenario))


def _answer(replies: dict[str, list[dict[str, Any]]], request: dict[str, Any]) -> None:
    method = request.get("method", "")
    if method not in replies and "id" in request:
        # A request the scenario has no recording for gets JSON-RPC's "Method not found" at once
        # (e.g. the `hooks/list` of `doctor` in a limits scenario), instead of a timeout.
        _write({"error": {"code": METHOD_NOT_FOUND, "message": "unknown"}, "id": request["id"]})
        return
    for message in replies.get(method, []):
        if "method" not in message and "id" in request:
            message = {**message, "id": request["id"]}
        _write(message)


def _synthetic(scenario: str, request: dict[str, Any]) -> None:
    """Plays one request of a synthesized scenario."""
    if scenario == "hang":
        return
    if scenario == "exit_early":
        sys.exit(1)
    if scenario == "garbage":
        sys.stdout.write(f"{MARKER} this is not JSON\n")
        sys.stdout.flush()
    elif scenario == "long_line":
        padding = MARKER + "x" * LONG_LINE_BYTES
        _write({"id": request.get("id"), "result": {"padding": padding}})
    elif request.get("method") == "initialize":  # the error scenarios
        _answer(_replies_by_method(_load_jsonl("success")), request)
    elif "id" in request:
        code, message = ERRORS[scenario]
        _write({"error": {"code": code, "message": message}, "id": request["id"]})


def _app_server(
    scenario: str, pid_file: str | None, record: str | None, hook_script: str | None
) -> None:
    if pid_file is not None:
        child = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        Path(pid_file).write_text(f"{os.getpid()}\n{child.pid}\n", encoding="utf-8")
    sys.stderr.write(f"2026-10-19T10:00:00Z INFO codex_app_server: {MARKER} account details\n")
    sys.stderr.flush()
    replies = {} if scenario in SYNTHETIC else _scripted_replies(scenario, hook_script)
    for line in sys.stdin:
        request = json.loads(line)
        if record is not None:
            with open(record, "a", encoding="utf-8") as handle:
                handle.write(json.dumps({"msg": request}) + "\n")
        if scenario in SYNTHETIC:
            _synthetic(scenario, request)
        else:
            _answer(replies, request)
    if scenario == "hang":
        time.sleep(60)


def main(argv: list[str]) -> int:
    options: dict[str, str] = {}
    while argv and argv[0] in OWN_OPTIONS:
        options[argv[0]] = argv[1]
        argv = argv[2:]
    scenario = options.get("--scenario", "success")
    pid_file = options.get("--pid-file")
    record = options.get("--record")
    if record is not None:
        with open(record, "a", encoding="utf-8") as handle:
            first = {"argv": argv, "codex_home": os.environ.get("CODEX_HOME")}
            handle.write(json.dumps(first) + "\n")
    if pid_file is not None and argv != ["app-server"]:
        Path(pid_file).write_text(f"{os.getpid()}\n", encoding="utf-8")
    if argv == ["--version"]:
        print(VERSION)
        return 0
    if argv == ["app-server"]:
        _app_server(scenario, pid_file, record, options.get("--hook-script"))
        return 0
    sys.stderr.write(f"fake codex: unexpected arguments {argv}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
