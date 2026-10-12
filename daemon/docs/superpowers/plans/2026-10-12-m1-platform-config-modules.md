# M1 plan 1/3: platform layer, config v2, module core — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put all OS-specific code behind platform capability interfaces with a Linux implementation (#19), move `config.yaml`/`secrets.yaml` to version 2 with sections owned by module ids and an automatic migration (#16), and add the module contract, topic catalog and loader to the daemon (#15 groundwork), all with unchanged behaviour.

**Architecture:** Spec: `daemon/docs/superpowers/specs/2026-10-12-modules-design.md`. Three parts, each merged to `main` on its own: **A** platform layer, **B** config v2, **C** module core. The order differs from the spec's "Order of work" on purpose: the module contract (C) uses the `Platform` type from A and the `SectionSpec` type from B. No integration becomes a module in this plan (that is plan 2/3); after part C the registry of built-in modules is empty and the daemon is still wired by hand, with the module machinery covered by tests that use a sample module.

**Tech Stack:** Python 3.12, uv, pydantic 2, aiohttp, dbus-fast, pytest (+ pytest-asyncio, respx), mypy strict, ruff.

**How to read this plan:** as agreed for this project (`daemon/CLAUDE.local.md`, "Tempo pracy"), plans contain requirements, interfaces and acceptance tests, not code. The implementer writes the code in TDD: acceptance tests first (red for the right reason), then the code. Interfaces (names, signatures, file paths) in this plan are binding, because later tasks and plan 2 rely on them; internals are up to the implementer. User-facing texts stay in Polish; comments, docstrings and commits in English.

**Issues:** after part A: #19 and #18 done. After part B: #16 done. After part C: #14 is already done (spec accepted); #15 stays open until plan 2 removes the hand wiring from `app.py` ("`app.py` no longer imports integrations directly").

---

## Ground rules for every task

- Work in a git worktree (one per part): `git worktree add ../zerknij-m1-<part> -b feat/m1-<part>` from `main`, then `cd ../zerknij-m1-<part>/daemon && uv sync`. Never run `uv sync` in `/home/pc30/Desktop/zerknij/daemon` (the live service runs from there) and never read `~/.config/zerknij*` or `~/.config/deskstation*`.
- Behaviour stays identical: same topics, topic data, actions, events, privacy projection, `protocol/schema.json` (byte for byte), doctor results (wording may only change where a task says so), CLI commands.
- Every task ends green: `uv run pytest -q && uv run mypy src && uv run ruff check src tests && uv run ruff format --check src tests && (cd extensions && node --test)`. Known flaky: `tests/usblink/test_frames.py::test_two_megabyte_frame_is_fast[zeros-1.0]` (rerun alone).
- Tests that touched a moved module are updated (imports, patch targets), never deleted, unless the task says the behaviour moved elsewhere; then the test moves with it. Test count may only go up.
- No compatibility shims (no re-exports from old module paths); old modules are deleted when their content moves, and all imports are updated, tests included.
- Commits: English Conventional Commits (`refactor(platform): …`), `git add` with explicit paths, no `Co-Authored-By` / `Claude-Session` lines.
- Review per task: one combined review (spec compliance + quality). **Deep review** (separate reviewer that also re-runs the lock tests five times): A4 (session lock), C2 (privacy policy), B5 (file migration of secrets).

---

# Part A — Platform layer (#19)

Target layout:

```
src/zerknij/platform/
  __init__.py        Capability, Platform, current_platform()
  base.py            Capability (StrEnum), Platform (dataclass)
  paths.py           neutral base directories (dispatch by OS)
  processes.py       neutral process-group helpers (dispatch by OS)
  session_lock.py    SessionLock, SessionLockSink, SessionLockError
  media.py           MediaControl, MediaStatus, Track, MediaCommand, MediaError
  microphone.py      Microphone, MicrophoneError
  launcher.py        AppLauncher, LaunchError, ProcessCheckError
  terminal.py        Terminal, TerminalTabSpec
  service.py         ServiceInstaller, ServiceError
  stats.py           SystemStats, StatsReading (+ CpuTimes, MemoryInfo, DiskUsage, ProcSample, ProcKey)
  serial.py          SerialPorts, SerialPortHandle, PortCandidate, PortError, PortErrorKind
  notifications.py   NotificationMonitor, NotificationInput types, NotificationMonitorError
  linux/
    __init__.py      linux_platform(...)
    dbus.py          (was integrations/dbus_util.py)
    paths.py, processes.py, session_lock.py, media.py, microphone.py, launcher.py,
    terminal.py, service.py, stats.py, serial.py, notifications.py
```

Neutral modules (`platform/*.py`) hold Protocols, data types and errors only; they import nothing OS-specific. Linux implementations live in `platform/linux/`. Capability Protocols are what consumers (sources, actions, macros, doctor, usblink, CLI) depend on; consumers receive a capability object (constructor parameter or `Platform` attribute) instead of importing Linux modules.

`Platform` (frozen dataclass in `platform/base.py`):

| Field | Type |
|---|---|
| `name` | `str` (`"linux"`) |
| `session_lock` | `SessionLock \| None` |
| `media` | `MediaControl \| None` |
| `microphone` | `Microphone \| None` |
| `launcher` | `AppLauncher \| None` |
| `terminal` | `Terminal \| None` |
| `service` | `ServiceInstaller \| None` |
| `stats` | `SystemStats \| None` |
| `serial` | `SerialPorts \| None` |
| `notifications` | `NotificationMonitor \| None` |

Method `available() -> frozenset[Capability]` returns the capabilities whose field is not `None`. `Capability` values (StrEnum): `SessionLock`, `MediaControl`, `Microphone`, `AppLauncher`, `Terminal`, `ServiceInstaller`, `SystemStats`, `SerialPorts`, `NotificationMonitor` (the value is the human-readable name used in messages).

`current_platform() -> Platform`: `linux_platform()` when `sys.platform` starts with `"linux"`, otherwise `RuntimeError("Nieobsługiwana platforma: <sys.platform>")` (Windows comes in M2).

`linux_platform(*, uid: int | None = None, system_bus_address: str | None = None, session_bus_address: str | None = None, **overrides)`: builds every Linux capability; `uid`/bus addresses are the test seams that today are `SessionSource`/`MediaSource`/`DiscordSource` parameters (`None` = current user / default bus from the environment). `overrides` replace individual capability objects by field name (tests pass fakes or tuned instances, e.g. a session lock with `poll_s=0.2`).

### Task A1: Platform skeleton, `Check` in core, boundary test

**Files:**
- Create: `src/zerknij/platform/__init__.py`, `src/zerknij/platform/base.py`, `src/zerknij/platform/linux/__init__.py`, `src/zerknij/core/checks.py`
- Modify: `src/zerknij/doctor.py`, `src/zerknij/doctor_google.py`, `src/zerknij/doctor_desktop.py` (import `Check` from `zerknij.core.checks`), `src/zerknij/app.py`
- Create tests: `tests/platform/__init__.py`, `tests/platform/test_platform.py`, `tests/test_platform_boundary.py`
- Modify tests: `tests/test_app.py` (`make_daemon`)

**Requirements:**
- `Check` (`name: str`, `ok: bool`, `detail: str`, frozen dataclass) moves from `doctor.py` to `core/checks.py`; `doctor_google`/`doctor_desktop` import it from there, which removes the reason for the lazy imports in `doctor.run_checks` (make them normal top-level imports).
- `Platform`, `Capability`, `current_platform()` and `linux_platform()` as described above. In this task `linux_platform()` returns a `Platform(name="linux")` with all capability fields `None`; later tasks fill them.
- `Daemon.__init__` gets `platform: Platform | None = None` (default `current_platform()`), stored as `self.platform`. Nothing uses it yet. `make_daemon` passes `linux_platform(uid=UID, system_bus_address=private_bus, session_bus_address=private_bus)`.
- Rule for the rest of part A: the hand wiring in `app.py` treats a missing capability it needs as `StartupError("Brak <Capability> na tej platformie")`, unless a task says otherwise (A8: terminal). On Linux every capability is present, so nothing changes; plan 2 replaces this with module resolution.
- `tests/helpers/platform.py`: `fake_platform(**capabilities) -> Platform` (name `"test"`, only the given capabilities) for tests that need a platform without DBus or with a capability missing.
- `tests/test_platform_boundary.py` parses every `src/zerknij/**/*.py` outside `src/zerknij/platform/` with `ast` and reports violations:
  - imports of `dbus_fast`, `termios`, `fcntl`, `ctypes`, `pwd`, `grp`;
  - attribute uses `os.killpg`, `os.setsid`, `os.getuid`, `os.statvfs`, `os.sysconf`, `os.getpgid`;
  - string constants that start with `/proc`, `/sys/`, `/dev/tty` or equal one of `systemctl`, `systemd-run`, `pactl`, `pgrep`, `gnome-terminal`, `journalctl`.

  The test compares the violations with an explicit `ALLOWED` dict `{relative path: set of violation strings}` that lists today's offenders. Every later task in part A removes its entries; A13 asserts `ALLOWED == {}`. The test fails both on a new violation and on a stale `ALLOWED` entry (so the list can only shrink).

**Acceptance tests:**
- `test_platform.py`: `available()` of a `Platform` with two fields set returns exactly those two capabilities; `current_platform()` on Linux returns a platform named `linux`; with `sys.platform` monkeypatched to `"win32"` it raises `RuntimeError` mentioning the name; `linux_platform(media=fake)` puts `fake` into `media`.
- `test_platform_boundary.py`: passes with today's `ALLOWED`; a helper-level test feeds the checker a source snippet with `import termios` and `"/proc/stat"` and gets both violations.
- Existing doctor tests pass unchanged except imports of `Check`.

- [ ] Write the acceptance tests, see them fail
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): platform skeleton, Check in core, boundary test`

### Task A2: Paths and process groups

**Files:**
- Create: `src/zerknij/platform/paths.py`, `src/zerknij/platform/processes.py`, `src/zerknij/platform/linux/paths.py`, `src/zerknij/platform/linux/processes.py`
- Modify: `src/zerknij/paths.py`, `src/zerknij/service_unit.py` (`unit_path`), `src/zerknij/legacy.py` (`legacy_config_dir`, `legacy_state_dir`), `src/zerknij/integrations/git.py`, `src/zerknij/integrations/ccusage.py`, `src/zerknij/doctor_desktop.py`
- Tests: `tests/platform/test_paths.py`, `tests/platform/test_processes.py`; existing `tests/test_paths.py`, `tests/test_legacy.py`, `tests/integrations/test_git.py`, `tests/integrations/test_ccusage.py`

**Requirements:**
- `platform/paths.py` exposes `config_home() -> Path`, `state_home() -> Path`, `user_unit_dir() -> Path`, dispatching to `platform/linux/paths.py` on Linux (XDG: `XDG_CONFIG_HOME` or `~/.config`, `XDG_STATE_HOME` or `~/.local/state`, `<config_home>/systemd/user`).
- `zerknij/paths.py` keeps its public functions and the `ZERKNIJ_CONFIG_DIR`/`ZERKNIJ_STATE_DIR`/`CLAUDE_CONFIG_DIR` overrides, but takes base directories from `platform.paths`. `service_unit.unit_path()` and `legacy.legacy_*_dir()` use `platform.paths` instead of reading XDG variables themselves.
- `platform/processes.py` exposes `group_spawn_kwargs() -> dict[str, Any]` (keyword arguments for `asyncio.create_subprocess_exec` that start the child in its own process group; Linux: `{"start_new_session": True}`) and `kill_group(process: asyncio.subprocess.Process) -> None` (Linux: `os.killpg(pid, SIGKILL)`, ignoring `ProcessLookupError`, then `process.kill()` fallback exactly as the current `_kill_group` helpers do). The three `_kill_group` copies in `git.py`, `ccusage.py` and `doctor_desktop.py` are replaced by it.

**Acceptance tests:**
- `test_paths.py` (platform): with `XDG_CONFIG_HOME` set/unset, `config_home()` and `user_unit_dir()` give the expected paths; same for `state_home()`.
- `test_processes.py`: a child started with `group_spawn_kwargs()` that itself starts a grandchild (`sh -c 'sleep 30 & wait'`) is gone together with the grandchild after `kill_group` (check with `os.kill(pid, 0)` → `ProcessLookupError`, polling up to 2 s).
- Existing tests of paths, legacy, git (timeouts kill the group) and ccusage pass unchanged except imports.
- Boundary test: entries for `git.py`, `ccusage.py`, `doctor_desktop.py` (`os.killpg`), `paths.py`, `service_unit.py`, `legacy.py` removed from `ALLOWED` where they were caused by this code.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): base directories and process groups behind the platform`

### Task A3: DBus helpers into the Linux platform

**Files:**
- Move: `src/zerknij/integrations/dbus_util.py` → `src/zerknij/platform/linux/dbus.py` (content unchanged)
- Modify: every importer (src: `integrations/logind.py`, `gnome_screensaver.py`, `mpris.py`, `sources/session.py`, `sources/media.py`, `sources/discord.py`, `doctor.py`, `doctor_desktop.py`; tests: `tests/helpers/fake_dbus.py`, `tests/helpers/fake_mpris.py`, `tests/integrations/test_dbus_util.py` → `tests/platform/linux/test_dbus.py`, `tests/sources/test_session_dbus.py`, `tests/sources/test_media.py`, and any other importer found by `grep -rn dbus_util`)

**Requirements:** a pure move; the importers still live outside `platform/` until their capability task, so they keep importing `zerknij.platform.linux.dbus` for now (allowed: the boundary test checks `dbus_fast` imports, not imports of `zerknij.platform.linux`; A13 adds that rule).

**Acceptance tests:** the moved test file passes; full suite green; `grep -rn "dbus_util" src tests` is empty.

- [ ] Move, update imports, full check green
- [ ] Commit `refactor(platform): DBus helpers in the Linux platform`

### Task A4: SessionLock (deep review)

**Files:**
- Create: `src/zerknij/platform/session_lock.py`, `src/zerknij/platform/linux/session_lock.py`
- Delete: `src/zerknij/integrations/logind.py`, `src/zerknij/integrations/gnome_screensaver.py` (content moves to `platform/linux/session_lock.py`)
- Modify: `src/zerknij/sources/session.py`, `src/zerknij/sources/session_logic.py`, `src/zerknij/actions/session.py`, `src/zerknij/app.py`, `src/zerknij/doctor.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/sources/test_session_dbus.py`, `tests/sources/test_session_lock.py` (and any other session test), `tests/test_app.py` (`make_daemon`), `tests/test_doctor.py`; new `tests/platform/linux/test_session_lock.py` for the parts that are Linux-only

**Interface (`platform/session_lock.py`):**

```
class SessionLockSink(Protocol):
    def set_inputs(self, **changes: bool | None) -> None
        # keys: "session_locked", "screensaver_active", "sleeping", "shutting_down"
    def report_detection(self, backend: str, ok: bool) -> None

class SessionLock(Protocol):
    async def run(self, sink: SessionLockSink) -> None   # until cancelled; raises on fatal errors
    async def lock(self) -> None                         # raises SessionLockError
    async def diagnose(self) -> list[Check]              # doctor lines

class SessionLockError(Exception): message: str
```

**Requirements:**
- Split of today's `SessionSource`: everything that talks to DBus (connections to the system and session bus, `_subscribe`, `_watch_logind`, `_watch_gnome`, `_poll`, `_lose`/after-loss handling, `_read_manager_flags`, handlers `_on_system_message`/`_on_session_message`, `lock()` with its own connection, `uid` resolution) moves to `LinuxSessionLock` in `platform/linux/session_lock.py`, constructor `LinuxSessionLock(*, uid=None, system_bus_address=None, session_bus_address=None, poll_s=2.0, resolve_retry_s=5.0, call_timeout_s=2.0)`. The logind and GNOME ScreenSaver helpers become private functions of that module.
- `SessionSource(EventSource)` stays in `sources/session.py`, platform-neutral, constructor `SessionSource(clock: Clock, lock: SessionLock)`. It implements `SessionLockSink`, owns `SessionTracker`, `detection_status()`, `mark_logging_out()`, `lock()` (delegates to the capability) and today's `_apply` (publish, `session.changed` event, `request_refresh_all` on unlock).
- `SessionInputs` fields are renamed to neutral names: `logind_locked` → `session_locked`, `gnome_active` → `screensaver_active` (`sleeping`, `shutting_down`, `logged_out` unchanged). `compute_state` logic is unchanged. `after_loss` stays a pure function in `session_logic.py` and is used by the Linux implementation.
- Detection backend names stay `"logind"` and `"gnome"` (they reach `health.session_detection` and `doctor`; unchanged output).
- `Daemon` builds `SessionSource(self.clock, platform.session_lock)` when no `session_source` is injected; `platform.session_lock` is required (a `StartupError("Brak wykrywania blokady na tej platformie")` if it is `None`, because privacy depends on it).
- `doctor.check_logind`/`check_gnome` move into `LinuxSessionLock.diagnose()` (same check names, same details, same order); `doctor.run_checks` calls `platform.session_lock.diagnose()`. `run_checks` gets a `platform: Platform | None = None` parameter (default `current_platform()`).
- `linux_platform()` fills `session_lock` with `LinuxSessionLock(uid=…, system_bus_address=…, session_bus_address=…)`.

**Acceptance tests:**
- All existing session tests on the private `dbus-daemon` (lock, unlock, sleep, shutdown, logout, backend loss and recovery, stale reads, `detection_status`, `session.lock` action) pass with `SessionSource(clock, LinuxSessionLock(uid=UID, system_bus_address=bus, session_bus_address=bus, poll_s=…))`, assertions unchanged apart from renamed `SessionInputs` fields.
- New neutral test `tests/sources/test_session_source.py` with a fake `SessionLock` that drives the sink: `set_inputs(session_locked=True)` publishes `locked` and emits `session.changed`; unlocking calls `request_refresh_all`; `report_detection("x", False)` shows in `detection_status()`; `lock()` propagates `SessionLockError`.
- `make_daemon` passes the tuned lock via `linux_platform(session_lock=LinuxSessionLock(…, poll_s=0.2))`; all `test_app*` pass.
- Doctor tests for logind/gnome checks pass with identical expected lines.
- Boundary test: entries of `sources/session.py`, `doctor.py` (session part) removed.
- Reviewer runs `uv run pytest -q tests/sources/test_session_dbus.py tests/sources/test_session_lock.py tests/test_app.py -p no:randomly` five times; all green.

- [ ] Tests first (new neutral test red, moved tests red on imports)
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): session lock detection as a platform capability`

### Task A5: MediaControl

**Files:**
- Create: `src/zerknij/platform/media.py`, `src/zerknij/platform/linux/media.py`
- Delete: `src/zerknij/integrations/mpris.py` (moves to `platform/linux/media.py`)
- Modify: `src/zerknij/sources/media.py`, `src/zerknij/actions/media.py`, `src/zerknij/doctor_desktop.py` (`check_media`), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/sources/test_media.py`, `tests/integrations/test_mpris.py` → `tests/platform/linux/test_media.py`, `tests/helpers/fake_mpris.py`, `tests/test_doctor_desktop.py`, media app tests

**Interface (`platform/media.py`):**

```
MediaStatus = Literal[...]            # moved unchanged from mpris
@dataclass(frozen=True) class Track   # moved unchanged from mpris
MediaCommand = Literal["PlayPause", "Next", "Previous"]
MediaReading = tuple[MediaStatus, Track] | None   # None: player not running

class MediaControl(Protocol):
    async def watch(self, player: str, sink: Callable[[MediaReading], None]) -> None
        # connects, reports the current reading, then every change; until cancelled;
        # raises MediaError when the connection is lost
    async def command(self, player: str, command: MediaCommand) -> None   # raises MediaError
    async def player_running(self, player: str) -> bool                    # raises MediaError

class MediaError(Exception): message: str
```

**Requirements:** `MediaSource(config: MediaConfig, media: MediaControl)` keeps the topic logic (building `MediaData`, `unavailable_data`, retry after an error, error kinds and messages, `command()` raising `ActionError` with today's texts). Everything DBus/MPRIS (connections, `properties_changed_rule`, `is_player_change`, `read_player`, `call_player`, name-owner tracking, `parse_status`, `parse_metadata`) moves to `LinuxMediaControl(*, bus_address=None, call_timeout_s=2.0)`. `check_media` uses `media.player_running(config.media.player)` with today's check name and texts.

**Acceptance tests:** existing media source tests pass against `LinuxMediaControl(bus_address=private_bus)` with the fake MPRIS players (assertions unchanged); a new neutral `tests/sources/test_media_source.py` with a fake `MediaControl` covers: reading → `MediaData`, `None` → unavailable data, `MediaError` → topic error with today's message, `command` error → `ActionError`. Doctor media checks unchanged. Boundary entries for media removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): media control as a platform capability`

### Task A6: Microphone

**Files:**
- Create: `src/zerknij/platform/microphone.py`, `src/zerknij/platform/linux/microphone.py`
- Delete: `src/zerknij/integrations/pactl.py`
- Modify: `src/zerknij/sources/mic.py`, `src/zerknij/actions/mic.py`, `src/zerknij/doctor_desktop.py` (`check_mic`), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/integrations/test_pactl.py` → `tests/platform/linux/test_microphone.py`, `tests/sources/test_mic.py`, `tests/actions/test_mic_actions.py`, `tests/helpers/fake_pactl.py`, `tests/test_doctor_desktop.py`, `tests/conftest.py`

**Interface (`platform/microphone.py`):**

```
class Microphone(Protocol):
    async def default_source(self) -> str
    async def is_muted(self) -> bool
    async def set_muted(self, value: bool | Literal["toggle"]) -> None
    def changes(self) -> AbstractAsyncContextManager[AsyncIterator[None]]
        # yields once per relevant change (bursts coalesced); the iterator ends when the
        # underlying watcher exits, then MicrophoneError is raised from the context
class MicrophoneError(Exception): message: str; missing: bool   # (was PactlError)
```

**Requirements:** `MicSource(microphone: Microphone, *, check_interval_s=30.0)` keeps its logic; `LinuxMicrophone(*, pactl="pactl", timeout_s=5.0)` holds today's `pactl` code (`PACTL_ENV`, `is_relevant_event`, `PactlSubscription` become private details). Error texts unchanged. The `desktop_guard` in `conftest.py` keeps blocking a real `pactl`; `install_fake_pactl` in `tests/helpers/fake_pactl.py` now passes the fake program to `LinuxMicrophone(pactl=…)` (or patches the Linux module constant, whichever the implementation exposes); no test may patch a constant of a deleted module.

**Acceptance tests:** moved pactl tests pass; mic source and action tests pass with a fake `Microphone` or with `LinuxMicrophone` + fake pactl (behaviour identical: toggling, missing pactl message, subscription restart); `tests/test_desktop_guard.py` still proves that a real `pactl` cannot run from tests. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): microphone as a platform capability`

### Task A7: AppLauncher and process checks

**Files:**
- Create: `src/zerknij/platform/launcher.py`, `src/zerknij/platform/linux/launcher.py`
- Delete: `src/zerknij/integrations/launcher.py`, `src/zerknij/integrations/procs.py`
- Modify: `src/zerknij/integrations/chrome.py` (`ChromeOpener` takes an `AppLauncher`), `src/zerknij/actions/discord.py`, `src/zerknij/macros/steps.py` (launch executor), `src/zerknij/ui_launch.py`, `src/zerknij/cli.py` (`ui`), `src/zerknij/doctor_desktop.py` (`_service_path`, `_login_shell_problem`, `process_names`, `skip_if_running`), every `LaunchError`/`ProcessCheckError` importer (actions mail, chat, bitbucket, messengers, jira, meet; hubs/browser.py; macros/steps.py), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/integrations/test_launcher.py` → `tests/platform/linux/test_launcher.py`, `tests/integrations/test_procs.py` → `tests/platform/linux/test_launcher_procs.py`, tests that subclass `Launcher` (`test_chrome`, `test_opener_match`, `test_terminal_step`, `test_ui_launch`), `test_launch_steps`, `test_discord_actions`, `test_doctor_desktop`, `test_app*` that patch `daemon.launcher.launch`, `test_cli`

**Interface (`platform/launcher.py`):**

```
class AppLauncher(Protocol):
    async def launch(self, argv: Sequence[str], *, env: Mapping[str, str] | None = None,
                     login_shell: bool = False) -> None          # raises LaunchError, ValueError
    async def is_running(self, name: str) -> bool                # raises ProcessCheckError
    def process_names(self) -> set[str]                          # names of the user's processes
    async def service_path(self) -> str | None                   # PATH of the user service manager, None if unknown
    async def program_problem(self, program: str, path: str) -> str | None
        # None if a login shell with this PATH finds the program, else a Polish problem text
class LaunchError(Exception)        # moved unchanged
class ProcessCheckError(Exception)  # moved unchanged
```

**Requirements:** `LinuxLauncher(*, systemd_run="systemd-run", pgrep="pgrep", proc=Path("/proc"), systemctl="systemctl")` holds today's `Launcher`, `procs` and the doctor helpers (`_service_path`, `_login_shell_problem`, `_COMMAND_CHECK`, `LOGIN_SHELL_PREFIX`); constructor parameters replace today's patched module constants (`procs.PGREP`, `procs.PROC`, `doctor_desktop.SYSTEMCTL`, `doctor_desktop._COMMAND_CHECK`). Consumers receive the launcher: `Daemon` uses `platform.launcher` (required; `StartupError` if `None`) instead of `Launcher()`; `ChromeOpener(launcher, chrome_command)`, `register_discord_actions(registry, launcher, config)`, `launch_executor(launcher)`, `open_ui(config, token, launcher=…)`, `check_macro(..., launcher=…)` take `AppLauncher`. `self.launcher` stays a `Daemon` attribute (tests patch `daemon.launcher.launch`). Doctor output (texts, the "without systemctl the terminal PATH is used" caveat) unchanged.

**Acceptance tests:** moved launcher/procs tests pass with constructor parameters instead of monkeypatched constants; test doubles that subclass `Launcher` become small classes implementing `AppLauncher` (or subclass `LinuxLauncher`); `test_doctor_desktop` macro checks pass with a `LinuxLauncher(systemctl=<fake>)`; the `desktop_guard` still blocks real `systemd-run` and `pgrep`. Boundary entries for launcher/procs/doctor_desktop process code removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): app launcher and process checks as a platform capability`

### Task A8: Terminal

**Files:**
- Create: `src/zerknij/platform/terminal.py`, `src/zerknij/platform/linux/terminal.py`
- Delete: `src/zerknij/integrations/terminal.py`
- Modify: `src/zerknij/macros/steps.py` (`terminal_executor`, `_confirm_tabs`), `src/zerknij/doctor_desktop.py` (terminal program check), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/integrations/test_terminal.py` → `tests/platform/linux/test_terminal.py`, `tests/macros/test_terminal_step.py`, `tests/helpers/fake_proc.py`, `tests/test_doctor_desktop.py`

**Interface (`platform/terminal.py`):**

```
@dataclass(frozen=True) class TerminalTabSpec:   # the fields tab_argv uses from config.TerminalTab
    ...                                          # (title, cwd, command; exact set from today's tab_argv)
class Terminal(Protocol):
    program: str                                  # for the doctor PATH check ("gnome-terminal")
    async def open_tabs(self, tabs: Sequence[tuple[TerminalTabSpec, str]]) -> None   # (tab, marker); raises LaunchError
    def running_markers(self, prefix: str) -> set[str]                               # sync; callers use a thread
```

**Requirements:** `LinuxTerminal(launcher: AppLauncher, *, proc=Path("/proc"), uid=None)` holds today's `tab_argv`, `terminal_argv`, `running_markers` and the `ZERKNIJ_TAB` marker environment; `tab_marker()` (pure, builds the marker string) moves to `macros/steps.py`. `terminal_executor(terminal: Terminal)` converts `TerminalTab` config entries into `TerminalTabSpec`. `Daemon` uses `platform.terminal`; when it is `None`, the `terminal` step executor is not registered and a macro using it fails with today's "unknown step" behaviour (no change on Linux).

**Acceptance tests:** moved terminal tests pass with `proc=` parameters instead of `procs.PROC`; terminal step tests pass with `LinuxTerminal(recording_launcher, proc=fake_proc)`; doctor terminal-program check unchanged. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): terminal as a platform capability`

### Task A9: ServiceInstaller

**Files:**
- Create: `src/zerknij/platform/service.py`, `src/zerknij/platform/linux/service.py`
- Modify: `src/zerknij/service_unit.py` (keeps only the neutral `daemon_executable()`; or delete it if nothing neutral remains), `src/zerknij/legacy.py` (`legacy_unit_path`, `retire_legacy_unit`), `src/zerknij/cli.py` (`install-service`, `_run` legacy-unit check), `src/zerknij/doctor.py` (`check_service`), `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/test_service_unit.py` → `tests/platform/linux/test_service.py`, `tests/test_legacy.py`, `tests/test_cli.py`, `tests/test_doctor.py`

**Interface (`platform/service.py`):**

```
class ServiceInstaller(Protocol):
    def install(self, executable: Path) -> list[str]     # report lines; raises ServiceError
    def legacy_installed(self) -> bool                    # the pre-rename service exists
    def retire_legacy(self) -> list[str]                  # raises ServiceError (was LegacyError)
    async def diagnose(self) -> list[Check]               # doctor "usługa systemd" line(s)
class ServiceError(Exception): message: str
```

**Requirements:** `LinuxServiceInstaller(*, systemctl="systemctl")` holds the unit template, `render_unit`, the systemd unit path (via `platform.paths.user_unit_dir()`), `install_service`'s `systemctl --user daemon-reload/enable/restart`, the legacy unit retirement and `check_service` (same check name, details and hints). `cli install-service` prints the returned lines and maps `ServiceError` to exit code 1 exactly as today (including "Brak <exe>; uruchom najpierw `uv sync`"). The rename migration order in `install-service` and `_run` stays: retire legacy unit → migrate dirs/hooks → install. `legacy.py` keeps the directory and hook migration (neutral, via `zerknij.paths`) and loses the systemd parts.

**Acceptance tests:** moved service-unit tests and all legacy/CLI tests from the rename work pass with the fake `subprocess.run` / `systemctl` they use today (assertions unchanged, same command order); doctor service-check tests unchanged. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): service installation as a platform capability`

### Task A10: SystemStats

**Files:**
- Create: `src/zerknij/platform/stats.py`, `src/zerknij/platform/linux/stats.py`
- Delete: `src/zerknij/integrations/sysstats.py` (IO parts → Linux; pure math → `sources/system.py` or `platform/stats.py`)
- Modify: `src/zerknij/sources/system.py`, `src/zerknij/doctor_desktop.py` (`check_system_stats`), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/integrations/test_sysstats.py` → split into `tests/platform/linux/test_stats.py` (IO) and a neutral math test, `tests/sources/test_system.py`, `tests/helpers/fake_sysstats.py`, `tests/conftest.py` (`sysstats_guard`), `tests/test_doctor_desktop.py`

**Interface (`platform/stats.py`):**

```
CpuTimes, MemoryInfo, DiskUsage, ProcSample, ProcKey   # moved unchanged
@dataclass(frozen=True) class StatsReading:
    cpu: CpuTimes; memory: MemoryInfo; celsius: int | None
    net: dict[str, tuple[int, int]]; disk: DiskUsage | None
    processes: dict[ProcKey, ProcSample]
class SystemStats(Protocol):
    def read(self) -> StatsReading          # sync, called in a thread; raises StatsError
    def describe(self) -> str               # doctor detail ("temperatura CPU: …; sieć: …; dysk /: …")
class StatsError(Exception)                 # (was SysStatsError)
```

**Requirements:** `LinuxSystemStats(*, proc=Path("/proc"), sysfs=Path("/sys"), disk_path=Path("/"), page_size=None)` holds today's readers (sensor discovery once, as today). `SystemSource(stats: SystemStats, *, monotonic=time.monotonic)` keeps `cpu_percent`, `net_rates`, `top_cpu`, `top_memory` and history logic. The `sysstats_guard` autouse fixture now makes `linux_platform()` build `LinuxSystemStats` on the minimal fake tree (patch the Linux module's default roots or the factory), so no test can read the real `/proc` stats through the default platform.

**Acceptance tests:** IO tests pass against fake trees via constructor parameters; neutral math tests unchanged; `test_system` passes with a fake `SystemStats` returning scripted readings; doctor stats check detail unchanged; a guard test asserts that `linux_platform().stats` reads the fake tree inside tests. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): system stats as a platform capability`

### Task A11: SerialPorts

**Files:**
- Create: `src/zerknij/platform/serial.py`, `src/zerknij/platform/linux/serial.py`
- Delete: `src/zerknij/usblink/scan.py`, `src/zerknij/usblink/port.py` (content → `platform/linux/serial.py`; neutral types → `platform/serial.py`)
- Modify: `src/zerknij/usblink/link.py`, `src/zerknij/usblink/session.py`, `src/zerknij/usblink/transport.py`, `src/zerknij/doctor.py` (`check_modemmanager`, `modemmanager_active`, `_has_ignore_rule`, `UDEV_RULE_DIRS`, `PORT_PATTERN`), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/usblink/test_scan.py`, `tests/usblink/test_port.py` → `tests/platform/linux/test_serial*.py`, `tests/usblink/test_link.py`, `tests/usblink/test_session.py`, `tests/usblink/conftest.py`, `tests/usblink/test_guard.py`, `tests/helpers/serial.py`, `tests/conftest.py` (`serial_guard`, `modemmanager_guard`), `tests/test_doctor_display_usb.py`, `tests/usblink/test_app_usb.py`

**Interface (`platform/serial.py`):**

```
@dataclass(frozen=True) class PortCandidate   # moved unchanged (path, device_key)
PortErrorKind = Literal["permission", "busy", "gone", "io"]; class PortError(Exception)   # moved unchanged
class SerialPortHandle(Protocol):              # the SerialPort surface used by usblink today
    pending: int; written: int; end_mark: int; last_progress: float   (read-only properties / attribute)
    async def read(self) -> bytes
    def write(self, data: bytes) -> None
    async def drain_below(self, limit: int) -> None
    async def wait_written(self, mark: int) -> None
    def set_exclusive(self) -> None
    async def aclose(self, timeout: float) -> None
    def close(self) -> None
class SerialPorts(Protocol):
    def candidates(self) -> list[PortCandidate]          # boards with the display VID:PID
    async def open(self, path: Path) -> SerialPortHandle  # raises PortError
    def looks_like_port(self, path: str) -> bool          # replaces doctor PORT_PATTERN
    async def diagnose(self) -> list[Check]               # ModemManager / udev rule line
```

**Requirements:** `LinuxSerialPorts(*, sysfs_root=Path("/sys"), dev_root=Path("/dev"), rule_dirs=UDEV_RULE_DIRS, modemmanager_command=("systemctl", "is-active", "ModemManager"))` holds today's scan, `SerialPort`, termios/ioctl code, and the ModemManager/udev check (same name and texts; still only reported when `display_usb.enabled`). `UsbDisplayLink(hub, art, *, serial: SerialPorts, timing=…, clock=None)` replaces `sysfs_root`/`dev_root`. The `serial_guard` autouse fixture keeps its guarantee (no test opens a real `ttyACM*`/`ttyUSB*` or char major 166/188, and no test scans the real sysfs) by guarding `LinuxSerialPorts` defaults and its `open`; `tests/usblink/test_guard.py` keeps proving it. `modemmanager_guard` moves to the new constructor defaults.

**Acceptance tests:** all usblink tests (pty pairs, fake sysfs, link sessions, frames) pass with `LinuxSerialPorts(sysfs_root=…, dev_root=…)` or a fake `SerialPorts`; guard tests pass; doctor display-USB and ModemManager tests unchanged in expectations. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): serial ports as a platform capability`

### Task A12: NotificationMonitor

**Files:**
- Create: `src/zerknij/platform/notifications.py`, `src/zerknij/platform/linux/notifications.py`
- Modify: `src/zerknij/sources/discord.py`, `src/zerknij/sources/discord_logic.py`, `src/zerknij/doctor_desktop.py` (`check_discord`), `src/zerknij/app.py`, `src/zerknij/platform/linux/__init__.py`
- Tests: `tests/sources/test_discord.py`, `tests/sources/test_discord_logic.py`, `tests/helpers/fake_discord_app.py` (unchanged, Linux-only helper), `tests/test_doctor_desktop.py`; new `tests/platform/linux/test_notifications.py`

**Interface (`platform/notifications.py`):**

```
NotifyCall, NotifyReply, CloseCall, LauncherUpdate, NameAppeared, NameVanished   # moved from discord_logic (BusInput types), unchanged fields
NotificationInput = NotifyCall | NotifyReply | CloseCall | LauncherUpdate | NameAppeared | NameVanished
class NotificationMonitor(Protocol):
    async def watch(self, sink: Callable[[NotificationInput], None]) -> None
        # reports NameAppeared for connections that exist at start, then live inputs; until cancelled;
        # raises NotificationMonitorError on failure
    async def process_name(self, sender: str) -> str | None    # process name of a connection
    async def app_running(self, process_name: str) -> bool     # doctor
class NotificationMonitorError(Exception): message: str; kind: str
```

**Requirements:** `LinuxNotificationMonitor(*, bus_address=None, call_timeout_s=2.0, proc=Path("/proc"))` holds `BecomeMonitor`, `MONITOR_RULES`, `decode`, `_launcher_count`, `list_names`, `connection_pid`, `read_comm` (now with a real `proc` parameter, fixing today's def-time default). `discord_logic.py` becomes bus-free (no `dbus_fast` import): it keeps `DiscordState`, `parse_summary`, `DiscordData`, `DISCORD_COMM`, `APP_URI`. `DiscordSource(*, max_items: int, monitor: NotificationMonitor)` filters connections by `process_name(sender) == DISCORD_COMM` and maps `NotificationMonitorError` to today's `SourceFailure` (`monitor_failure`). `check_discord` uses `app_running(DISCORD_COMM)` with today's texts.

**Acceptance tests:** existing Discord tests that run `FakeDiscordApp` on the private bus pass through `LinuxNotificationMonitor(bus_address=private_bus)` (assertions unchanged); `test_discord_logic` passes without `dbus_fast` objects (decoding tests move to `tests/platform/linux/test_notifications.py`); a neutral test drives `DiscordSource` with a fake monitor. Boundary entries removed.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(platform): notification monitor as a platform capability`

### Task A13: Close the boundary, docs, merge part A

**Files:**
- Modify: `tests/test_platform_boundary.py`, `src/zerknij/app.py`, `tests/test_app.py`, root `CLAUDE.md` (architecture and "Tests and environment"), `daemon/CLAUDE.md` (project decisions)

**Requirements:**
- `ALLOWED` is empty and the test asserts it; add the rule "outside `src/zerknij/platform/`, only `platform/linux/__init__.py`'s `linux_platform` may be imported from `zerknij.platform.linux`" (consumers get capabilities through `Platform`), with `ALLOWED` for nothing.
- `Daemon` no longer takes `session_bus_address`; everything platform-specific comes from `platform`. `make_daemon` builds `linux_platform(uid=UID, system_bus_address=private_bus, session_bus_address=private_bus, session_lock=LinuxSessionLock(..., poll_s=0.2))`.
- `doctor.run_checks` and every doctor check get capabilities from the `platform` parameter.
- Docs: root `CLAUDE.md` architecture gets a "Platform" paragraph (capabilities, `platform/linux/`, the boundary test) and the "Tests and environment" bullet about guards names the new patch points; `daemon/CLAUDE.md` project decisions get "OS-specific code only in `platform/`; consumers depend on capability Protocols".

**Acceptance tests:** boundary test green with empty `ALLOWED`; full check green; `uv run zerknij schema | diff - protocol/schema.json` empty.

**Merge part A:**
- [ ] Final full check, then `git -C /home/pc30/Desktop/zerknij merge --ff-only feat/m1-platform`, push.
- [ ] On pc30 (main checkout): `systemctl --user stop zerknij.service && (cd daemon && uv sync) && systemctl --user start zerknij.service`, then `uv run zerknij doctor`: same result as before the merge (compare with a `doctor` output saved before stopping). Lock the screen once (Super+L) and check that `zerknij state session` reports `locked` and then `active` after unlocking.
- [ ] Remove the worktree; tick #18 and #19 in the GitHub project (Done).

---

# Part B — Config v2 and module-owned sections (#16)

Section ids and models (v2 layout from the spec):

| Section id | Model | Default enabled | Secrets model |
|---|---|---|---|
| `weather` | `WeatherConfig` (unchanged) | no | – |
| `atlassian` | `AtlassianSection(jira: JiraConfig \| None, bitbucket: BitbucketConfig \| None, dev_repo: Path \| None, branch: BranchConfig)` | no | `AtlassianSecrets(jira: AtlassianCredentials \| None, bitbucket: AtlassianCredentials \| None)` |
| `google` | `GoogleSection(accounts: dict[GoogleAccountName, GoogleAccountConfig], calendar: CalendarConfig \| None, chat: ChatConfig \| None, tasks: TasksConfig \| None)` | no | – |
| `claude` | `ClaudeConfig` | yes | – |
| `browser` | `BrowserConfig` | yes | – |
| `mail` | `MailConfig` | no | – |
| `media` | `MediaConfig` | yes | – |
| `discord` | `DiscordConfig` | no | – |
| `macros` | `MacrosSection(items: list[MacroConfig], board: MacroBoardConfig \| None, standup: StandupConfig \| None)` | yes | – |

Core keys stay at the top level: `version`, `api`, `privacy`, `logging`, `ui`, `display_usb`. `mic` and `system` have no configuration (no section in this plan). The `enabled: false` switch for default-enabled sections comes with the loader in plan 2, not here.

### Task B1: Section spec and v1 → v2 dict migration

**Files:**
- Create: `src/zerknij/core/model.py` (`Strict` base: `extra="forbid"`, `frozen=True`; `config.py`'s `_Strict` becomes an alias import of it), `src/zerknij/core/sections.py`, `src/zerknij/config_migration.py`
- Tests: `tests/core/test_sections.py`, `tests/test_config_migration.py`, `tests/fixtures/config_v1_full.yaml` (copy of today's `config.example.yaml`, v1, comments kept), `tests/fixtures/config_v1_minimal.yaml` (only `api` and `weather`)

**Interfaces:**

```
# core/sections.py
class SecretsModel(Strict):
    def mask_values(self) -> list[str]   # default: every SecretStr value inside the model, recursively
@dataclass(frozen=True)
class SectionSpec(Generic[C, S]):
    id: str                                   # [a-z][a-z0-9_]*
    model: type[C]                            # C bound to BaseModel
    default_enabled: bool = False
    secrets_model: type[S] | None = None      # S bound to SecretsModel
    required_secrets: Callable[[C], tuple[str, ...]] = <returns ()>
        # names of fields of the secrets model that must be present for this config section

# config_migration.py
CONFIG_VERSION = 2
def migrate_config_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]
def migrate_secrets_1_to_2(raw: Mapping[str, Any]) -> dict[str, Any]
def config_version(raw: Mapping[str, Any]) -> int        # 1 when "version" is missing; ConfigError for a non-int
```

**Requirements:**
- `migrate_config_1_to_2` follows the spec table: `jira`, `bitbucket`, `dev_repo`, `branch` → `atlassian.*` (the `atlassian` key is created when any of the four exists); `google.accounts`, `calendar`, `chat`, `tasks` → `google.{accounts,calendar,chat,tasks}` (created when any exists); `macros` → `macros.items`, `macro_board` → `macros.board`, `standup` → `macros.standup` (created when any exists); every other key is kept as is (unknown keys are left for validation to report); result starts with `version: 2`, then core keys, then the rest in v1 order. The input is not mutated.
- `migrate_secrets_1_to_2`: `jira`, `bitbucket` → `atlassian.{jira,bitbucket}`; adds `version: 2`; other keys kept.
- Pure functions on plain dicts (no pydantic), so they can run on raw YAML.

**Acceptance tests:**
- Full fixture: every v1 key lands at its v2 place with the same value (assert a handful of deep values: a Jira site, a Google account e-mail, the first macro id, `macro_board.favorites`, `standup` fields, `dev_repo` string with `~` kept unexpanded).
- Minimal fixture: result is `{"version": 2, "api": …, "weather": …}`; no empty `atlassian`/`google`/`macros` keys.
- Unknown v1 key `foo` stays at the top level.
- Secrets: `{jira: A, bitbucket: B}` → `{version: 2, atlassian: {jira: A, bitbucket: B}}`; `{}` → `{version: 2}`.
- `config_version({})` is 1, `{"version": 2}` is 2, `{"version": "x"}` raises `ConfigError`.
- `SectionSpec` with an invalid id raises `ValueError`; `SecretsModel.mask_values()` finds nested `SecretStr` values.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(config): section spec and v1 to v2 migration of raw config and secrets`

### Task B2: `Config` v2 with sections, in-memory migration on load

**Files:**
- Modify: `src/zerknij/config.py`
- Create: `tests/helpers/config.py`
- Tests: `tests/test_config_v2.py`; existing config tests (`tests/test_config*.py`)

**Interfaces (`config.py`):**

```
AtlassianSection, GoogleSection, MacrosSection           # models from the table above
WEATHER_SECTION, ATLASSIAN_SECTION, GOOGLE_SECTION, CLAUDE_SECTION, BROWSER_SECTION,
MAIL_SECTION, MEDIA_SECTION, DISCORD_SECTION, MACROS_SECTION: SectionSpec[...]
UNMIGRATED_SECTIONS: tuple[SectionSpec[Any, Any], ...]    # all nine; plan 2 moves them into modules one by one
def known_sections() -> tuple[SectionSpec[Any, Any], ...]  # UNMIGRATED_SECTIONS (+ module sections from plan 2)

class Config(Strict):                                      # arbitrary types allowed
    version: Literal[2] = 2
    api: ApiConfig; privacy: PrivacyConfig; logging: LoggingConfig; ui: UiConfig; display_usb: DisplayUsbConfig
    sections: dict[str, BaseModel] = {}                    # validated section models by id (internal; not a YAML key)
    def section(self, spec: SectionSpec[C, Any]) -> C | None
        # the model when present; spec.model() when absent and default_enabled; else None;
        # TypeError when the stored model is not an instance of spec.model (programming error)

def config_from_raw(raw: Mapping[str, Any], *, source: str,
                    sections: Sequence[SectionSpec[Any, Any]] | None = None) -> Config
    # source: path shown in errors; sections: the known sections (default known_sections());
    # tests with modules outside the registry pass their sections
def load_config(path: Path) -> Config                                    # signature unchanged
```

**Requirements:**
- `config_from_raw`: v1 input (no `version`) is migrated in memory with `migrate_config_1_to_2`; `version` other than 1/2 → `ConfigError(f"{source}: nieobsługiwana wersja konfiguracji {v} (obsługiwana: 2)")`. Core keys are validated by the `Config` fields; every other top-level key must be the id of a known section (else an error line `"<key>: nieznany klucz"`), and is validated with its section model. All errors are collected into one `ConfigError` in today's format (`"{source}: błędy konfiguracji:"` + `"  - <loc>: <msg>"`), with section errors located as `<id>.<field…>` (e.g. `atlassian.jira.site`).
- Cross-section validators move: `_check_google_accounts` → `GoogleSection` (error located under `google`), `_check_unique_macro_ids` and `_check_favorites_exist` → `MacrosSection` (favorites against `items` + `BUILTIN_MACRO_IDS`; locations `macros.items` / `macros.board.favorites`). The `dev_repo` `expanduser` validator moves into `AtlassianSection`. Messages keep their Polish wording with the new locations (e.g. `"calendar.account: konto work nie ma wpisu w google.accounts"` stays readable).
- `load_config` reads the file and calls `config_from_raw`; it never writes (file migration is B5).
- `tests/helpers/config.py`: `make_config(*, sections=None, **kwargs) -> Config` (`sections` passed through to `config_from_raw`) accepting v1-style keyword arguments (`api=`, `weather=`, `jira=`, `bitbucket=`, `dev_repo=`, `branch=`, `google=`, `calendar=`, `chat=`, `tasks=`, `claude=`, `browser=`, `mail=`, `media=`, `discord=`, `macros=`, `macro_board=`, `standup=`, `privacy=`, `logging=`, `ui=`, `display_usb=`) with model instances or plain values; it dumps models (`model_dump(mode="python")`), applies `migrate_config_1_to_2` and calls `config_from_raw(raw, source="test")`. Tests use it instead of constructing `Config(...)` with section keywords.

**Acceptance tests (`test_config_v2.py`):**
- v2 YAML with every section loads; `config.section(ATLASSIAN_SECTION).jira.site` etc. equal the input.
- The v1 full fixture and its migrated v2 form load to equal `Config` objects.
- Absent `claude` → `section(CLAUDE_SECTION)` is `ClaudeConfig()` (default enabled); absent `weather` → `None`.
- Unknown key `foo` → `ConfigError` containing `foo: nieznany klucz`; `version: 3` → error with "nieobsługiwana wersja"; a bad value in `atlassian.jira` is located as `atlassian.jira.<field>`.
- Google account check and macro favorites/unique-id checks fire with the new locations.
- Existing config tests pass; the ones that built `Config(...)` with v1 keywords use `make_config`.

Callers in `src/` still use the old attributes after this task only if they compile; the next task switches them. To keep each commit green, this task may temporarily keep read-only compatibility properties on `Config` (`jira`, `bitbucket`, `dev_repo`, `branch`, `google`, `calendar`, `chat`, `tasks`, `weather`, `claude`, `browser`, `mail`, `media`, `discord`, `macros`, `macro_board`, `standup`) that return the values from sections; B3 deletes them.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(config): config version 2 with sections owned by module ids`

### Task B3: Switch every consumer to sections

**Files:**
- Modify: `src/zerknij/app.py`, `doctor.py`, `doctor_google.py`, `doctor_desktop.py`, `google_login.py`, `ui_launch.py`, `cli.py`, `integrations/google_auth.py` (`topics_using`, `required_scopes`), `devtools/chat_recording.py`, `src/zerknij/config.py` (delete the compatibility properties), and any other `config.<section>` reader (`grep -rnE "config\.(weather|jira|bitbucket|dev_repo|branch|google|calendar|chat|tasks|claude|browser|mail|media|discord|macros|macro_board|standup)\b" src`)
- Tests: every test that read these attributes or passed v1 keywords to `make_daemon`; `tests/test_app.py` (`make_daemon` uses `make_config`)

**Requirements:** all reads go through `config.section(<SPEC>)` (or a local variable holding the section). `make_daemon(**sections)` keeps its v1-style keyword interface by delegating to `make_config`, so the ~27 test files that call it need no change beyond what their assertions read. Behaviour identical; `disabled_reason` texts unchanged in this task (`"Brak sekcji jira w config.yaml"` etc.; plan 2 changes them per module).

**Acceptance tests:** full check green; the grep above returns nothing; `Config` has no compatibility properties (a test asserts `not hasattr(Config, "jira")`).

- [ ] Switch consumers, delete compatibility properties
- [ ] Full check green
- [ ] Commit `refactor(config): read module sections through Config.section`

### Task B4: Secrets v2

**Files:**
- Modify: `src/zerknij/secrets.py`, `src/zerknij/config.py` (`ATLASSIAN_SECTION` gets `secrets_model=AtlassianSecrets`, `required_secrets`), `src/zerknij/app.py` (startup consistency check), `src/zerknij/doctor.py` (`check_secrets` detail for a missing file), `src/zerknij/cli.py` (masking), Jira/Bitbucket client construction sites
- Tests: `tests/test_secrets.py` (and other `test_secrets*`), `tests/test_doctor_secrets.py`, `tests/test_cli_secrets.py`, tests that construct `Secrets(jira=…, bitbucket=…)`

**Interfaces (`secrets.py`):**

```
class AtlassianSecrets(SecretsModel):
    jira: AtlassianCredentials | None = None
    bitbucket: AtlassianCredentials | None = None
    def mask_values(self) -> list[str]     # e-mail, token and Basic form of each credential (as today)
class Secrets(Strict):
    version: Literal[2] = 2
    sections: dict[str, SecretsModel] = {}
    def section(self, spec: SectionSpec[Any, S]) -> S | None
    def mask_values(self) -> list[str]     # all sections
def load_secrets(path: Path, config: Config) -> Secrets   # signature unchanged
```

**Requirements:**
- Required secrets: for every known section that is enabled in `config` and has a `secrets_model`, `required_secrets(section_config)` names the fields that must be present. Missing file with requirements → today's message with the new location (`"Brak pliku {path} z tokenami (wymaga go sekcja atlassian.jira w config.yaml; instrukcja w docs/setup.md)"`); missing section in the file → `"{path}: brak sekcji atlassian.jira (wymaga jej config.yaml)"`.
- v1 secrets (no `version`) are migrated in memory with `migrate_secrets_1_to_2`; `version` other than 1/2 → `SecretsError` with "nieobsługiwana wersja".
- All existing guarantees stay: mode 0600 required, error messages never contain file content (YAML line number only; validation location + message; unknown keys replaced by `(nieznany klucz)`; the set of known keys now includes section ids, `version` and the secrets models' field names).
- `Daemon` reads credentials with `secrets.section(ATLASSIAN_SECTION)`; its "missing secrets" `StartupError` texts use the new locations.
- Test helper: `make_secrets(**v1_kwargs) -> Secrets` in `tests/helpers/config.py` (same approach as `make_config`).

**Acceptance tests:** every existing secrets test passes with updated expected locations; a v1 secrets file and its v2 form give equal `Secrets`; masking returns the same values as before for the same credentials (assert the list against a hard-coded expected list built from a fixture); content-leak tests (token in a malformed line, token as an unknown key) still pass.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(secrets): secrets version 2 under module ids`

### Task B5: File migration on `run` and `doctor` (deep review)

**Files:**
- Modify: `src/zerknij/config_migration.py`, `src/zerknij/cli.py` (`_run`, `doctor` command)
- Tests: `tests/test_config_migration_files.py`, `tests/test_cli.py`

**Interface:**

```
def migrate_files(config_path: Path, secrets_path: Path) -> list[str]
    # rewrites v1 files to v2; returns report lines (Polish); raises ConfigError / SecretsError
```

**Requirements:**
- For each file that exists and has no `version` (v1): copy the original bytes to a backup next to it, `<name>.bak-v1` (if taken: `<name>.bak-v1.2`, `.3`, …; never overwrite), with the original mode for config and mode 0600 for secrets; then write the v2 YAML atomically (temporary file in the same directory created with the target mode, `fsync`, `os.replace`), mode equal to the original file's mode (secrets: 0600). YAML is written with `yaml.safe_dump(data, sort_keys=False, allow_unicode=True)`.
- Before writing, the migrated data must validate (`config_from_raw` / the secrets validator); a file that would not validate is not rewritten and the error is raised (the original and no backup stay; nothing half-done).
- Report lines: `"Konfiguracja przepisana do wersji 2: {path} (kopia: {backup}; komentarze zostały tylko w kopii)"`, `"Sekrety przepisane do wersji 2: {path} (kopia: {backup})"`. Nothing for v2 files or missing files.
- Secrets: no error message, report line or log contains file content (same rules as `load_secrets`).
- `cli._run`: after the rename migration and before `load_config`, call `migrate_files`; print lines to stderr; on `ConfigError`/`SecretsError` print the message and return 2. `cli doctor`: same call before `run_checks`, lines printed to stderr; on error print it and continue (the config check will show the problem).
- Rollback note for users goes into `docs/setup.md` in B6 (restore the backup when going back to older code).

**Acceptance tests (`test_config_migration_files.py`, all in `tmp_path`):**
- v1 config with comments → file rewritten, `config_from_raw(yaml.safe_load(new))` equals `load_config` of the original; backup bytes equal the original bytes; backup and new file modes equal the original mode (test with 0640).
- Existing `config.yaml.bak-v1` → backup goes to `config.yaml.bak-v1.2`, the old backup is unchanged.
- v2 config → file untouched (same bytes and mtime), no report.
- v1 config that would not validate (unknown key) → `ConfigError`, file and directory unchanged (no backup).
- Secrets v1 → rewritten with mode 0600, backup 0600, report line contains paths only; the token string never appears in any report line or exception text (also for an invalid secrets file containing the token in a malformed line).
- Write failure (directory made read-only after reading, or `os.replace` monkeypatched to raise) → error, original bytes unchanged.
- `test_cli.py`: `main(["run"])` with a v1 config in an isolated config dir migrates the file before the daemon starts (patch `run_daemon` to return immediately) and prints the report; a failing migration returns 2. `main(["doctor"])` migrates and prints the report.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(config): migrate config and secrets files to version 2 on run and doctor`

### Task B6: Example config, docs, merge part B

**Files:**
- Modify: `daemon/config.example.yaml` (rewritten by hand to v2, keeping all comments), `daemon/docs/setup.md` (every config snippet in v2 layout; a "Config version 2" note: automatic migration, backups, comments only in the backup, restoring the backup when going back to older code), root `CLAUDE.md` (config/secrets paragraph), `tests/test_config.py` or wherever the example config is tested

**Acceptance tests:** a test loads `config.example.yaml` and asserts it is version 2 (has `version: 2`) and that `migrate_config_1_to_2(tests/fixtures/config_v1_full.yaml)` and the example describe the same configuration apart from comments (compare the loaded `Config` objects). Full check green.

**Merge part B:**
- [ ] `git merge --ff-only feat/m1-config` in the main checkout, push.
- [ ] On pc30: stop the service, `uv sync`, start it. The service log (`journalctl --user -u zerknij -n 20`) shows the two migration lines; `~/.config/zerknij/config.yaml.bak-v1` and `secrets.yaml.bak-v1` exist (check with `ls -l`, do not read them); `zerknij doctor` shows the same result as before.
- [ ] Tell the user: the Latitude must run code from after this merge before its service restarts with a v2 config (older code cannot read v2); the backups restore v1 if needed. Tick #16 (Done).

---

# Part C — Module core (#15 groundwork)

### Task C1: Module contract types

**Files:**
- Create: `src/zerknij/core/modules.py`, `src/zerknij/modules/__init__.py`
- Tests: `tests/core/test_modules.py`

**Interfaces (`core/modules.py`):**

```
LockPolicy = Literal["visible", "counter", "hidden"]
@dataclass(frozen=True) class TopicSpec:
    name: str; model: type[BaseModel]; lock: LockPolicy = "hidden"
    count: Callable[[dict[str, Any]], int] | None = None    # required iff lock == "counter"
    volatile: bool = False
@dataclass(frozen=True) class EventSpec:
    kind: str; locked_fields: frozenset[str] = frozenset()
@dataclass(frozen=True) class ServiceKey(Generic[T]):
    name: str                                                 # e.g. "UrlOpener"
@dataclass(frozen=True) class CommandSpec:
    name: str; help: str
    configure: Callable[[argparse.ArgumentParser], None]
    run: Callable[[argparse.Namespace], int]
DoctorCheck = Callable[[], Awaitable[Sequence[Check]]]
@dataclass(frozen=True) class ModuleParts:
    sources: Sequence[PollingSource | EventSource] = ()
    services: Mapping[ServiceKey[Any], object] = {}
    routes: Sequence[web.RouteDef] = ()
    hubs: Sequence[ExtensionHub] = ()
    checks: Sequence[DoctorCheck] = ()
    on_start: Sequence[Callable[[], None]] = ()
    closers: Sequence[Callable[[], Awaitable[None] | None]] = ()   # run in reverse order on stop
@dataclass(frozen=True) class ModuleContext(Generic[C, S]):
    config: C; secrets: S | None; max_items: int
    clock: Clock; store: StateStore; events: EventBus; seen: SeenStore
    registry: ActionRegistry; supervisor: Supervisor; db: Database; platform: Platform
    http: Callable[[], httpx.AsyncClient]                      # tracked; closed by the daemon
    mask: Callable[[str], None]                                # adds a runtime secret to the log masker
    services: Mapping[ServiceKey[Any], object]                 # only the declared requires/optional_requires
    def service(self, key: ServiceKey[T]) -> T                 # KeyError for an undeclared or missing required key
    def optional_service(self, key: ServiceKey[T]) -> T | None
@dataclass(frozen=True) class Module(Generic[C, S]):
    id: str; name: str; section: SectionSpec[C, S]
    build: Callable[[ModuleContext[C, S]], ModuleParts]
    topics: tuple[TopicSpec, ...] = (); events: tuple[EventSpec, ...] = ()
    requires_platform: frozenset[Capability] = frozenset()
    optional_platform: frozenset[Capability] = frozenset()
    provides: tuple[ServiceKey[Any], ...] = (); requires: tuple[ServiceKey[Any], ...] = ()
    optional_requires: tuple[ServiceKey[Any], ...] = ()
    commands: tuple[CommandSpec, ...] = ()
    setup: None = None                                          # reserved for the settings panel (M2, #49)
class ModuleConfigError(Exception)                              # human-readable; becomes StartupError (exit 2)

# modules/__init__.py
BUILTIN_MODULES: tuple[Module[Any, Any], ...] = ()              # filled by plan 2
```

**Requirements:** no logger in `ModuleContext` (deliberate deviation from the spec: modules use `structlog.get_logger(__name__)` like the rest of the code). `Module.__post_init__` validates: `id == section.id`; unique topic names and event kinds; a counter topic has `count`, others do not; no key in both `provides` and `requires`/`optional_requires`; `requires_platform` and `optional_platform` disjoint. Violations raise `ValueError` with the module id (programming errors).

**Acceptance tests:** a valid sample module constructs; each validation rule raises `ValueError` naming the module; `ModuleContext.service` returns a declared service, raises `KeyError` for an undeclared key; `optional_service` returns `None` when absent.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(core): module contract types`

### Task C2: Topic catalog and privacy policy (deep review)

**Files:**
- Create: `src/zerknij/core_topics.py`, `src/zerknij/unmigrated.py`, `src/zerknij/catalog.py`
- Modify: `src/zerknij/core/privacy.py`, `src/zerknij/api/schema.py`, `src/zerknij/app.py`, `src/zerknij/api/clients.py` if it references the constants
- Tests: `tests/test_catalog.py`, `tests/core/test_privacy.py`, `tests/test_protocol_samples.py`, `tests/test_schema.py`

**Interfaces:**

```
# core/privacy.py
@dataclass(frozen=True) class PrivacyPolicy:
    visible: frozenset[str]
    counters: Mapping[str, Callable[[dict[str, Any]], int]]
    event_fields: Mapping[str, frozenset[str]]
class PrivacyGate:
    def __init__(self, *, show_counts: bool, policy: PrivacyPolicy) -> None   # behaviour unchanged

# core_topics.py
CORE_TOPICS: tuple[TopicSpec, ...]    # clock, session, health — all "visible"
CORE_EVENTS: tuple[EventSpec, ...]    # session.changed {state}, new_item {topic, count}

# unmigrated.py  (topics still wired by hand; plan 2 moves each into its module)
UNMIGRATED_TOPICS: tuple[TopicSpec, ...]
UNMIGRATED_EVENTS: tuple[EventSpec, ...]   # meeting.soon {starts_in_s}, macro.finished {id, ok}

# catalog.py
@dataclass(frozen=True) class TopicCatalog:
    topics: Mapping[str, TopicSpec]; events: Mapping[str, EventSpec]
    @classmethod
    def build(cls, *groups: Iterable[TopicSpec | EventSpec]) -> "TopicCatalog"   # ValueError on duplicates
    def models(self) -> dict[str, type[BaseModel]]
    def privacy(self) -> PrivacyPolicy
def full_catalog(modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES) -> TopicCatalog
    # CORE + UNMIGRATED + every module's topics/events (enabled or not)
```

**Requirements:**
- `UNMIGRATED_TOPICS` declares today's policies exactly: `weather` visible; counters `jira` (sum of `counts`), `bitbucket` (len `reviews`), `calendar` (len `events`), `chat` (`unread_total`), `tasks` (len `tasks`), `claude_sessions` (len `sessions`), `messengers` (sum of both `unread`, invalid → `ValueError`, as `_messengers_count`), `discord` (`unread`), `mail` (`unread_total`); hidden `claude_usage`, `media`, `mic`, `macros`, `system`; volatile `discord` and `system`. Models as in today's `TOPIC_MODELS`. The counter functions move here from `privacy.py` with their comments.
- `privacy.py` loses `VISIBLE_TOPICS`, `COUNTERS`, `EVENT_FIELDS_WHEN_LOCKED`; projection logic (including the `new_item` count default and scalar filtering) is unchanged.
- `api/schema.py`: `TOPIC_MODELS = full_catalog().models()`; `build_schema` unchanged otherwise → `protocol/schema.json` byte-identical.
- `Daemon` builds its catalog with `full_catalog(modules)` (the `modules` parameter arrives in C4; until then `full_catalog()`), and the gate with `catalog.privacy()`.

**Acceptance tests:**
- `test_privacy.py`: a pinned test asserts the full policy of `full_catalog()`: `visible == {"clock", "session", "weather", "health"}`, the exact set of counter topics, the exact event-field map; each counter function gives today's value on today's sample data (`protocol/samples`); every other existing gate test passes using `full_catalog().privacy()`.
- `test_catalog.py`: duplicates across groups raise `ValueError`; a module topic appears in `models()` and in the policy; a module topic without `lock` is hidden (fail-closed).
- `uv run zerknij schema | diff - protocol/schema.json` empty; `test_protocol_samples` passes.
- Deep review: the reviewer compares the old constants (from `git show main:daemon/src/zerknij/core/privacy.py`) with the pinned test line by line.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `refactor(core): topic catalog and privacy policy built from declarations`

### Task C3: Loader resolution

**Files:**
- Create: `src/zerknij/core/loader.py`
- Tests: `tests/core/test_loader.py`, `tests/helpers/sample_modules.py`

**Interfaces:**

```
@dataclass(frozen=True) class Disabled:
    module: Module[Any, Any]; reason: str; ok: bool     # ok=True: switched off by config; False: cannot run here
@dataclass(frozen=True) class Resolution:
    enabled: tuple[Module[Any, Any], ...]               # in build order
    disabled: tuple[Disabled, ...]
def resolve(modules: Sequence[Module[Any, Any]], config: Config, platform: Platform) -> Resolution
```

**Requirements:**
- A module is disabled when `config.section(module.section)` is `None` (reason `"Brak sekcji {id} w config.yaml"`, `ok=True`); when a capability from `requires_platform` is not in `platform.available()` (reason `"Wymaga {capability}, niedostępne na tej platformie"`, `ok=False`); when a required service has no enabled provider (`"Wymaga {service} z modułu {provider}, który jest wyłączony"` or `"Wymaga {service}, którego nie dostarcza żaden moduł"`, `ok=False`). Disabling cascades until nothing changes; the first reason found for a module is kept.
- Build order: topological by required and optional services among enabled modules; ties keep the input order. Two modules providing the same service, or a dependency cycle, raise `ValueError` naming the modules (programming errors).
- Pure: no IO, no building.

**Acceptance tests (`test_loader.py`, with small sample modules from `tests/helpers/sample_modules.py`):** each disable reason and `ok` flag; cascade (A requires a service of B, B lacks a capability → both disabled, A with the service reason); optional service from a disabled provider does not disable; order puts providers first and keeps input order otherwise; duplicate provider and cycle raise `ValueError`.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(core): module resolution by config, platform and services`

### Task C4: Daemon builds modules

**Files:**
- Modify: `src/zerknij/app.py`, `src/zerknij/core/loader.py` (add the build step)
- Tests: `tests/test_app_modules.py`, `tests/helpers/sample_modules.py`, `tests/test_app.py` (`make_daemon(modules=…)`)

**Interfaces:**

```
# core/loader.py
@dataclass(frozen=True) class BuiltModule:
    module: Module[Any, Any]; parts: ModuleParts
def build_modules(resolution: Resolution,
                  context: Callable[[Module[Any, Any], Mapping[ServiceKey[Any], object]], ModuleContext[Any, Any]]
                  ) -> tuple[BuiltModule, ...]
    # calls build in order, passes each module only its declared services, checks that parts.services
    # keys equal module.provides (ValueError otherwise), and that every source topic is declared in
    # module.topics with the same volatile flag (ValueError otherwise)

# app.py
class Daemon:
    def __init__(..., modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES, platform: Platform | None = None)
    resolution: Resolution
    built: tuple[BuiltModule, ...]
    def module(self, module_id: str) -> ModuleParts          # KeyError when not built (spec: daemon.module("google"))
```

**Requirements:**
- Order in `Daemon.__init__`: existing secrets/hub checks → core objects (db, store, events, seen, supervisor, registry, catalog with `full_catalog(modules)`, gate) → `resolve` → topics of disabled modules registered with `disabled_reason=reason` → `build_modules` → for each built module: sources added to the supervisor; declared topics without a source registered with their `volatile` flag (`store.register`); hubs added to `self.extensions` (name clash → `ValueError` as today); routes appended to the API routes; `on_start`/closers kept → then the existing hand wiring, unchanged.
- `ModuleContext` per module: its section from `config.section(module.section)` (never `None` for an enabled module), its secrets from `secrets.section(...)`, `max_items=config.api.max_items`, the daemon's core objects, `http=self.new_http_client`, `mask=logging_setup.masker.add`, its services.
- `ModuleConfigError` from `build` → the daemon closes the database and raises `StartupError(str(exc))` (`cli` already maps it to exit code 1 for `StartupError`; change `cli._run` so that a `StartupError` caused by `ModuleConfigError` returns 2: subclass `ModuleStartupError(StartupError)` in `app.py`, mapped to 2).
- `start()`: `store.restore()` → module `on_start` hooks in build order → existing steps. `stop()`: existing steps; after `supervisor.stop()` the module closers in reverse build order (each awaited if it returns an awaitable; an exception is logged with its class name and does not stop the rest), then `_release`.
- With `BUILTIN_MODULES == ()` nothing changes for the real daemon.
- `make_daemon(modules=…, **sections)` builds its config with `make_config(sections=known_sections() + tuple(m.section for m in modules if m.section not in known_sections()), …)`, so sample modules' sections are accepted; module section keyword arguments are passed by section id (e.g. `sample={…}`).

**Acceptance tests (`test_app_modules.py`, using `make_daemon(modules=[...])` with sample modules on the private bus):**
- An enabled sample module's polling source publishes its topic, its action works over the WebSocket API, its extra route answers with the token, its hub shows in `health.extensions`, its topic's lock policy applies (a `counter` topic shows `{count: N}` while locked).
- A sample module without its config section → its topic is `disabled` with `"Brak sekcji … w config.yaml"`.
- A module requiring a capability the platform lacks (platform built with that field `None`) → topic disabled with the platform reason; the daemon starts.
- Service passing: module B receives the object module A provided; a module that does not return its declared service → `ValueError` at construction.
- `ModuleConfigError` in build → `StartupError` subclass, database closed (path can be reopened and is not locked).
- `on_start` runs before the supervisor starts; closers run in reverse order on stop, also when one raises.
- All existing `test_app*` tests pass unchanged.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(core): the daemon builds modules from the registry`

### Task C5: Doctor and CLI from modules

**Files:**
- Modify: `src/zerknij/doctor.py`, `src/zerknij/cli.py`
- Tests: `tests/test_doctor_modules.py`, `tests/test_cli.py`

**Requirements:**
- `run_checks(*, discover_repos=False, platform=None, modules=BUILTIN_MODULES)`: after today's core checks (in today's order), if the config loaded: resolve modules; for each module in registry order: disabled with `ok=True` → `Check(f"moduł {id}", True, reason)`; disabled with `ok=False` → `Check(f"moduł {id}", False, reason)`; enabled → build it in doctor mode (in-memory `Database(None)`, a fresh store/events/registry/supervisor that is never started, the real HTTP factory) and run its checks, extending the list with their results; a check that raises becomes `Check(f"moduł {id}", False, f"błąd kontroli: {type(exc).__name__}")`. Afterwards close module resources (closers, HTTP clients, database). Then the remaining core checks in today's order: the serial diagnose (ModemManager line, only with `display_usb.enabled`), service, daemon API, extensions, USB display, repo discovery. Today's order is: config, token, secrets, lock detection, integration checks (weather … standup), ModemManager, service, daemon, extensions, USB, discovery; module checks take the place of the integration checks, so with the plan 2 registry order the output order stays the same. With no built-in modules the output is identical to today.
- `cli.build_parser()` adds each built-in module's `commands` as subcommands (`configure` fills the subparser, `run` handles it); a name clash with a core command or between modules raises `ValueError` when building the parser.

**Acceptance tests:** with sample modules passed via `modules=`: an enabled module's check lines appear after the core checks and before "usługa systemd"; disabled modules give one line each with the right `ok`; a raising check gives the error line; resources are closed (closer called). CLI: a sample module command is parsed and dispatched; clash raises `ValueError`. Existing doctor and CLI tests unchanged.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(core): doctor checks and CLI commands from modules`

### Task C6: Contract tests, docs, merge part C

**Files:**
- Create: `tests/test_module_contract.py`
- Modify: root `CLAUDE.md` (architecture: modules, catalog, loader; how a new topic is added now), `daemon/CLAUDE.md`

**Requirements (`test_module_contract.py`, over `BUILTIN_MODULES` plus the sample modules so the tests have something to check before plan 2):**
- every module passes `Module` validation and its `section.model()` / declared topic models are importable;
- no service cycles, no duplicate providers, every required service has a provider among the registered modules;
- `full_catalog()` has no duplicate topics (also with all modules);
- AST: files under `src/zerknij/modules/<id>/` import only `zerknij.core*`, `zerknij.platform` (neutral modules, not `zerknij.platform.linux`), `zerknij.contracts*` and their own package; never `zerknij.config` or another module's package (so `config.py` can import the module registry without a cycle in plan 2);
- the pinned privacy test from C2 stays the single source of truth for non-hidden topics.

Docs: root `CLAUDE.md` gets the module system in "Architecture" (contract in `core/modules.py`, `modules/` registry, `catalog.py`, `core/loader.py`, unmigrated topics in `unmigrated.py`/`config.UNMIGRATED_SECTIONS` until plan 2), and the "new topic" checklist is updated to the catalog/`TopicSpec` flow.

**Merge part C:**
- [ ] Full check green; `git merge --ff-only feat/m1-modules`, push.
- [ ] On pc30: stop service, `uv sync`, start; `zerknij doctor` identical to before; screen lock round trip as in A13.
- [ ] Tick nothing new in the project (#15 waits for plan 2); report to the user that plan 1 is done and plan 2 (moving integrations into modules) is next.
