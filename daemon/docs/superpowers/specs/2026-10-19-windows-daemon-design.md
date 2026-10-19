# Daemon on Windows (M2) — design

Issues: #34 (epic), #35 (this spec), #36–#47 (lock detection, autostart, USB display, system stats, media, microphone, launcher and browser opener, macros, Claude module, extensions, Discord, CI).

## Goal

The daemon runs on Windows 11 with full parity with Linux (plus Codex, which has its own spec: `2026-10-19-codex-design.md`), built on the platform layer from M1. This spec covers the daemon run from a checkout (`uv run zerknij install-service`, as on Linux today). The Windows installer (#57/#58) and the tray icon (#59) get their own specs.

## Decisions (user, 2026-10-19)

1. Supported: Windows 11 only.
2. Runtime: uv with a python-build-standalone 3.12, using the same `uv.lock` as Linux. The installer will ship uv and the locked wheels.
3. Autostart: a Task Scheduler task at the user's logon, with restart after failure.
4. Secrets: the same files as on Linux, protected by an owner-only ACL.
5. Windows APIs through ready-made packages (pywin32, pywinrt, comtypes/pycaw, psutil, pyserial), installed only on Windows.
6. Lock detection: WTS session notifications only, with the initial state from one query at startup.
7. Macro terminal tabs: PowerShell in Windows Terminal.
8. Verification: Windows 11 on the Latitude (dual boot), with the board on USB.

## How the daemon lives on Windows

- **Runtime.**
  - `%LOCALAPPDATA%\zerknij\` holds the uv-managed Python and the venv.
  - Windows-only dependencies carry the `sys_platform == 'win32'` marker in `pyproject.toml`, and Linux-only ones (`dbus-fast`) get `sys_platform == 'linux'`.
- **Process.** `pythonw.exe -m zerknij run`, in the user's session, with no console window. A single instance (the API port already enforces it).
- **Paths** (`platform/windows/paths.py`):

  | What | Where |
  |---|---|
  | config and secrets | `%APPDATA%\zerknij\` |
  | state database and logs | `%LOCALAPPDATA%\zerknij\` |
  | Claude | `%USERPROFILE%\.claude` |
  | Codex | `%USERPROFILE%\.codex` (or `CODEX_HOME`) |
- **Logs.** There is no journald, so logs go as JSON to `%LOCALAPPDATA%\zerknij\logs\zerknij.log`, with size-based rotation. `doctor` prints the path.
- **Autostart (#37).**
  - `zerknij install-service` creates a Task Scheduler task through `ServiceInstaller` (pywin32). It triggers at this user's logon, runs with the least privileges, and its working environment includes `PYTHONUTF8=1`.
  - After a failure it restarts every minute, at most 3 times. Task Scheduler cannot exempt one exit code the way `RestartPreventExitStatus=2` does, so a bad config costs 3 attempts and then stops. `doctor` shows the task's state and last result.
- **Private files.** A new capability, `PrivateFiles`, replaces the mode checks and `chmod`/`fchmod` calls outside `platform/`:
  - `restrict(path)`: `0600` on Linux; on Windows, an owner-only ACL without inheritance;
  - `is_private(path)`: used by startup checks and `doctor`.

  Today these calls live in `config_migration.py`, `ui_launch.py`, `modules/claude/hooks.py` and `modules/google/checks.py`; the plan inventories them all. On Linux the behaviour stays identical.
- **Stopping.** Task Scheduler terminates the process. The state database (SQLite WAL) is a cache and tolerates it.
- **Encoding.** UTF-8 mode is forced (`PYTHONUTF8=1`), so Polish characters in paths and in subprocess output (`git`, `ccusage`) decode correctly.

## Capabilities on Windows (`platform/windows/`)

| Capability | Windows implementation | Issue |
|---|---|---|
| `SessionLock` | A thread with a hidden window and a message loop: `WTSRegisterSessionNotification` (lock, unlock, logoff) and `WM_POWERBROADCAST` (suspend, resume). Initial state from one `WTSQuerySessionInformation` at startup. `lock()` is `LockWorkStation()`. If the thread dies, the session state becomes `unknown` (fail-closed: everything is redacted) until it recovers. | #36 |
| `MediaControl` | SMTC through pywinrt (`GlobalSystemMediaTransportControlsSessionManager`). The player is matched by `SourceAppUserModelId` (Spotify). Track and status changes come as events; cover art comes from `Thumbnail` as bytes and goes into the existing art route. | #40 |
| `Microphone` | Core Audio through pycaw/comtypes: the default capture endpoint, `GetMute`/`SetMute`, change notifications through `IAudioEndpointVolumeCallback`, and default-device changes. | #41 |
| `AppLauncher` | Processes start detached (`DETACHED_PROCESS`, new process group). `is_running` and `process_names` through psutil. `skip_if_running` compares names case-insensitively, without `.exe`. | #42 |
| URL opener | `ChromeOpener` finds Chrome, or else Edge, through the registry (`App Paths`). URL validation is unchanged: only http/https with a host. | #42 |
| `Terminal` | `wt.exe -w 0 new-tab --title <name> powershell -NoExit -Command "<marker>; <command>"`. The marker (as with `ZERKNIJ_TAB` on Linux) sits in the PowerShell command line, and `running_markers` reads it from process command lines through psutil. | #43 |
| `ServiceInstaller` | The Task Scheduler task above. | #37 |
| `SystemStats` | psutil: CPU, memory, system disk, network. Temperature is `null`, because Windows has no reliable reading without admin rights; the plan checks that the Computer screen handles it. | #39 |
| `SerialPorts` | The board is found by `303a:1001` through `serial.tools.list_ports` (pyserial). Reads and writes run in a thread bridged to asyncio, behind the existing `SerialPortHandle`. COM ports are exclusive by nature, so there is no ModemManager or udev check. | #38 |
| `PrivateFiles` (new) | ACL, as above. | — |
| `NotificationMonitor` | No DBus. The plan starts with research (#46), e.g. `UserNotificationListener`, which needs package identity. If it is not feasible, the capability is `None`: the Discord module is disabled with its reason in `doctor`, which meets #46's done-when. | #46 |

## Modules on Windows

- **Claude (#44).**
  - Credentials come from `%USERPROFILE%\.claude\.credentials.json`, and `ccusage` runs through `node`/`npx` from `PATH`.
  - The hook script is `claude-hook.ps1` (PowerShell, `Invoke-RestMethod`) instead of `claude-hook.sh`. It is registered in `settings.json` as `powershell -NoProfile -ExecutionPolicy Bypass -File …`.
- **Codex.**
  - The same PowerShell script, as `command_windows` in `hooks.json`.
  - `codex app-server` over stdio works unchanged.
  - The Codex daemon socket on Windows is to be verified; without it only the hooks feed sessions, which the Codex spec allows.
- **Extensions (#45).** They connect to `127.0.0.1` as today, so the JS is unchanged. Chrome and Edge load the same extension directory, and Thunderbird is unchanged.
- **Macros and standup (#43).**
  - `git.exe` comes from `PATH`. On Windows, "its own process group" means a new process group.
  - The session lock step uses `SessionLock.lock()`.
  - Macro commands in the Windows config are PowerShell commands.

## Testing and CI

- **Adapters and logic.**
  - Every Windows implementation is split into a thin adapter over the Windows API and pure logic. Examples of the logic: mapping WTS events to session inputs, parsing the tab marker from a command line, matching a media session to a player.
  - The logic is tested on both systems against fake adapters. Adapter tests run only on Windows (`skipif(sys.platform != "win32")`).
- **Platform boundary.** `tests/test_platform_boundary.py` gets the mirror rule: `win32*`, `pywintypes`, `winrt`, `comtypes`, `pycaw` and `psutil` may be imported only under `platform/windows/`, and nothing outside `platform/` imports `zerknij.platform.windows` other than its platform factory.
- **Test suite on Windows (#47).**
  - The current autouse guards in `conftest.py` are Linux-specific: fake programs as shell scripts and `dbus-daemon`.
  - Tests of the Linux implementations and of DBus get a `linux_only` marker.
  - Windows gets matching guards:
    - fake `wt.exe`, `schtasks`, `powershell` and `git` on `PATH`;
    - `HOME`, `APPDATA` and `LOCALAPPDATA` in `tmp_path`;
    - opening a real COM port aborts the test.
  - A `windows-latest` GitHub Actions workflow runs pytest, mypy and ruff. The Linux workflow is unchanged. Done when it is green on `main`.
- **Manual verification** on the Latitude's Windows 11:
  - Every capability task ends with a checklist on that machine.
  - For lock detection (#36): Win+L, sleep, sign-out and switch user, each checked on the board, where content must disappear immediately.

## Order of work

1. **Windows setup on the Latitude, done by the user.** Claude Code, Git for Windows, uv, the repo checkout, Chrome, Spotify, the board on USB. Plus the Windows CI workflow with the `linux_only` markers and Windows guards.
2. **The foundation.** Paths, logs, `PrivateFiles`, and the Task Scheduler `ServiceInstaller`.
3. **Session lock detection.** Without it the daemon cannot start.
4. **The remaining capabilities.** Serial, stats, media, microphone, launcher and opener, terminal; independent ones in parallel.
5. **Modules.** Claude and Codex hooks on Windows; extensions and macros checked end to end.
6. **Discord research (#46).** Implement it, or document the limitation.
