# M2: Daemon on Windows — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The daemon runs on Windows 11 from a checkout with the same topics, actions, privacy and display link as on Linux, started by a Task Scheduler task at logon, verified on the Latitude with the board on USB.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-10-19-windows-daemon-design.md` (commit 1f4fb5c, decisions 1–8, not reopened here). Everything OS-specific goes into `src/zerknij/platform/windows/`, next to `platform/linux/`, behind the existing capability Protocols; `windows_platform()` builds the Windows `Platform`. Each Windows capability is a thin adapter over the Windows API plus pure logic that is tested on both systems. Neutral glue (paths, log file, clock, stopping, owner-only files, media art from bytes, the browser command, hook scripts) goes through neutral `zerknij.platform.*` modules that dispatch by OS, as `platform/paths.py` and `platform/processes.py` do today. A second CI workflow runs the suite on `windows-latest`; Linux-only tests are marked and skipped there, Windows-only tests are skipped on Linux.

**Tech Stack:** Python 3.12 (uv, python-build-standalone), pywin32, pywinrt (`winrt-*`), comtypes and pycaw, psutil, pyserial (all Windows-only), aiohttp, pydantic 2, pytest, mypy strict, ruff, GitHub Actions `windows-latest`.

**How to read this plan:** like the M1 and Codex plans: no code. Each task gives binding names and interfaces, requirements, named acceptance tests, the files, and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen and CLI texts in Polish, quoted exactly where this plan introduces them.

**Issues:** #34 (epic), #35 (spec), #36–#47. All are closed in W18.

---

## Ground rules

- **Branches and worktrees.** `feat/windows` from `main` after this plan's commit. Each task works in `.worktrees/windows-<task>` (e.g. `.worktrees/windows-w3`) on `feat/windows-<task>` branched from the current `feat/windows`, and is merged back into `feat/windows` after its review. Only W18 merges into `main`. On pc30 never run `uv sync` in the main checkout (the service runs from it). On the Latitude the checkout lives outside OneDrive-synced folders (W0), and worktrees are made the same way (`git worktree add .worktrees\windows-w6 -b feat/windows-w6 feat/windows`).
- **Where a task runs.** Each task is marked **pc30/Linux** (Claude Code on pc30; pure logic, fakes, CI) or **Latitude/Windows** (Claude Code on the Latitude's Windows 11, dual boot; the user is present for the live check at the start and the checklist at the end; the agent codes on its own in between). The Latitude's Ubuntu is not used in this plan.
- **Full check per task.** In `daemon/`: `uv run pytest -q`, `uv run mypy src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, plus `(cd extensions && node --test)` on Linux when extensions change. From W1 on, every task branch is pushed (`git push -u origin feat/windows-<task>`) and both workflows, `daemon` (Linux) and `daemon-windows`, must be green on its last commit (`gh run watch`). On pc30 the Windows half of the check is that CI job; on the Latitude the Linux half is the `daemon` job. On pc30 builds use `-j8` at most and nothing memory-hungry runs (minikube).
- **Reviews.** One combined review (spec compliance and quality) per task. **Deep review** for W3 (`PrivateFiles`), W5 and W8 (the serial link), and W6 (session lock detection): a separate reviewer reads every changed line and runs the probes the task lists. Reviewers read the task's diff and the files it names, not the whole tree. Mechanical work (W1's marker sweep, W18's bookkeeping) may run at effort medium.
- **No real programs, buses or ports in tests.** The Linux guards stay as they are. W1 adds the Windows guards (programs, home directories, COM ports); later tasks add theirs (lock, Task Scheduler, port listing). Windows adapters take their Windows API entry points as constructor parameters, and tests pass fakes. The only real things a Windows test may touch, each named in its task: files in `tmp_path` (ACLs), a hidden window of the test's own process, child processes of `sys.executable`, and the real `powershell.exe` running the generated hook script against a local test server (W14).
- **Privacy.** Never read `~/.config/zerknij*`, `~/.config/deskstation*`, `%APPDATA%\zerknij\` (config, secrets, `api_token`), the contents of `%USERPROFILE%\.claude\.credentials.json`, or `%USERPROFILE%\.codex\auth.json`. Live-check probes log only codes, names, sizes and timestamps, never track titles, notification text, hook bodies or tokens. The user edits `%APPDATA%\zerknij\config.yaml` themselves; the agent tells them what to set.
- **Linux behaviour unchanged.** Same topics, privacy projection, `protocol/schema.json` (byte for byte), samples, doctor and CLI texts, except the two texts listed in "Notes on the spec", item 19.
- **Live checks.** A Latitude task starts with its live checks: throwaway probe scripts in the session scratchpad, run with the task worktree's venv (`uv run python -I <script>`) or with `uv run --no-project --with <package> python -I <script>`. Results go into "Live check results" at the end of this plan, with the fallback chosen, committed as `docs(windows): live check results (W<n>)`. A fallback marked "ask" stops the task until the user decides.
- **Firmware** is not flashed in this plan. If `zerknij doctor` shows a board firmware version that is not an ancestor of `main` (`git merge-base --is-ancestor`), ask the user.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines. No features beyond the spec.

## Notes on the spec

Where the spec and the code differ, the plan follows the code; where the spec leaves a choice, the plan settles it here.

1. **`PrivateFiles` is a neutral module, not a `Platform` field.** Its callers (secrets, the API token, the state database, the config migration, CLI commands) run before a `Platform` exists, and no platform lacks it. It follows the `platform/paths.py` pattern: a `PrivateFiles` Protocol, a Linux and a Windows backend, and module functions that dispatch by OS.
2. **The `PrivateFiles` inventory is larger than the spec's four files.** Mode checks and `chmod`/`fchmod` also live in `secrets.py`, `api/auth.py`, `core/db.py`, `doctor.py`, `modules/google/{checks,login,auth,account}.py`, `modules/claude/checks.py` and `devtools/{chrome,chat}_recording.py` (W3 has the table). Some call sites do not restrict but keep a file's existing mode (the `settings.json` backup and rewrite, the `config.yaml` v1 rewrite) or require the exact `0700` of the hook script, so the interface also has `apply_mode` and `has_mode`. It also has `describe`, `required` and `fix_hint`, so the Linux messages stay byte for byte (`ma uprawnienia 644; wymagane 600 (chmod 600 …)`, `(0600, sekcje: …)`).
3. **`SystemClock.monotonic()` is Linux-only** (`time.clock_gettime(time.CLOCK_BOOTTIME)`). It moves behind `platform/clock.py`. Windows uses `time.monotonic()`, which on CPython 3.12 counts time in sleep; W6's live check confirms it.
4. **`run_daemon` uses `loop.add_signal_handler`, which no Windows event loop supports** ([asyncio platforms](https://docs.python.org/3.12/library/asyncio-platforms.html#windows)). It moves behind `platform.processes.install_stop_handlers`. On Windows, SIGINT and SIGBREAK stop a console run. Task Scheduler ends the task with a hard kill anyway (spec: "Stopping").
5. **`pythonw.exe` has no stdout or stderr**, so on Windows logging goes to the log file before anything else runs. Startup errors (config, secrets, token, `StartupError`) go to the log too; otherwise they would vanish.
6. **Task Scheduler exec actions have no environment variables.** UTF-8 mode is set with `-X utf8` on the action's command line, which is equivalent to `PYTHONUTF8=1` ([UTF-8 mode](https://docs.python.org/3.12/library/os.html#utf8-mode)).
7. **`service_unit.daemon_executable()` hardcodes `<prefix>/bin/zerknij`.** On Windows it is `<prefix>\Scripts\pythonw.exe`, and the task runs `-X utf8 -m zerknij run` (spec: `pythonw.exe -m zerknij run`).
8. **Runtime location.** When the daemon runs from a checkout, the venv is `daemon\.venv` and uv keeps its Python in its own directory. `%LOCALAPPDATA%\zerknij\` holds the state database and the logs (the spec's paths table).
9. **Order.** The `ServiceInstaller` (W7) comes after lock detection (W6): the daemon cannot start without a `SessionLock`, and the installer's checklist needs a running daemon. The pure logic and the serial bridge (W4, W5) move ahead to pc30, so that the Latitude tasks are thin adapters.
10. **Windows test guards.** Fake programs on `PATH` do not work for `.exe` programs: CreateProcess searches the system directories before `PATH` and appends only `.exe` ([CreateProcessW](https://learn.microsoft.com/en-us/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw)). The Windows guard therefore wraps `subprocess.Popen`, which asyncio's Windows subprocesses use too, and keeps the Linux contract (exit code 97, `zerknij-test-guard` on stderr). `Path.home()` on Windows reads `USERPROFILE`, not `HOME` ([expanduser](https://docs.python.org/3.12/library/os.path.html#os.path.expanduser)), so the guard sets `USERPROFILE` as well.
11. **Boundary rule.** Besides the spec's list, `serial` (pyserial's import name) and the standard `winreg`, `msvcrt` and `_winapi` are allowed only under `platform/windows/`, mirroring `termios` and `fcntl`. W3 forbids `os.chmod`, `os.fchmod`, `os.lchmod`, `stat.S_IMODE` and `.chmod(` outside `platform/`.
12. **Typing per OS.** A module for one OS starts with a top-level `assert sys.platform == "linux"` (or `"win32"`), so that mypy skips the rest of the file when checking for the other OS ([mypy platform checks](https://mypy.readthedocs.io/en/stable/common_issues.html#python-version-and-system-platform-checks)). Code that imports from such a module does so inside an `if sys.platform …:` block. Both behaviours were checked locally with the project's mypy (a function-level assert is not enough). The Windows adapters are therefore type-checked only by the Windows CI job. `mypy --platform win32 src` on today's `main` reports 51 errors: 34 in `platform/linux/` and 17 elsewhere (`core/clock.py`, `os.fchmod`, `O_NONBLOCK`/`O_CLOEXEC`/`O_NOFOLLOW`). W1 and W3 fix them.
13. **Cover art from bytes.** The art route fetches `art_url` over HTTP, while SMTC gives a thumbnail stream. Art the platform holds gets an opaque `art_url` `zerknij-art:<id>`, and `MediaControl.art(art_url)` returns its bytes. The display already refetches on any `art_url` change, and `schema.json` is unchanged.
14. **Browser command.** `browser.chrome_command` defaults to `["google-chrome"]`, which does not exist on Windows. It becomes optional, and when it is missing the command comes from `AppLauncher.browser_command()`: `["google-chrome"]` on Linux (unchanged), and Chrome or else Edge from App Paths on Windows.
15. **Lock window.** The spec's "hidden window" must be a hidden top-level window: message-only windows do not receive broadcasts such as `WM_POWERBROADCAST` ([message-only windows](https://learn.microsoft.com/en-us/windows/win32/winmsg/window-features#message-only-windows)). pywin32 has no `WTSSessionInfoEx` and no `LockWorkStation` (checked in the `types-pywin32` stubs), so these two calls use `ctypes` inside `platform/windows/`.
16. **"Thread dies → unknown".** With the existing `after_loss`, a lock that was reported stays `locked`, and an unlocked session becomes `unknown`. Both redact everything, as the spec requires.
17. **Line endings.** Git for Windows checks out with CRLF by default. A root `.gitattributes` (`* text=auto eol=lf`) keeps LF; all 734 text files in the repo are already LF, so nothing changes on Linux.
18. **Serial specifics.** Windows has no per-plug-in device key, so `device_key` is `COMn|serial|location`. A replug still resets probe state, because a scan that misses the device drops its state. Opening a port held by another program fails with "access denied", which maps to `busy`, not `permission`. The `doctor` text about the udev rule therefore never appears on Windows.
19. **Two Linux texts change.** The media doctor line used the fixed text "brak szyny sesji DBus" for any `MediaError`. It now shows the platform's `MediaError.message`, because on Windows the fixed text would be wrong. The `install-service` help text becomes "zainstaluj i uruchom usługę daemona".
20. **Hook scripts, ccusage.** Script content and command quoting depend on the OS, so they move to `platform/hook_script.py`. The Linux bytes stay unchanged. The Windows `claude.ccusage_command` default is `node` from `PATH` with the globally installed ccusage entry script, `src/cli.js` in ccusage 20.0.36 ([npm](https://www.npmjs.com/package/ccusage)). It lives in `platform.paths.ccusage_command()`, next to the Linux default moved there unchanged.
21. **Terminal.** With `wt.exe -w 0` (spec), tabs open in the most recently used Windows Terminal window, or in a new one when none is open, rather than always in a new window. The tab title is the last component of the tab's `cwd`.
22. **Launched apps.** Task Scheduler may run its task in a job object, so W12's live check verifies that launched apps survive the end of the task, with `CREATE_BREAKAWAY_FROM_JOB` as the fallback.
23. **CI.** `windows-latest` is Windows Server 2025 (same build family as Windows 11 24H2). The spec's "Windows 11 only" is verified on the Latitude.
24. **#46.** "Shown in doctor" happens when the Windows config has a `discord` section: the loader's existing reason "Wymaga NotificationMonitor, niedostępne na tej platformie".

## Sources checked

Package names, versions and wheels (all `cp312-win_amd64` or pure Python), resolved on 2026-10-19 in a scratch copy of `pyproject.toml`/`uv.lock`. `uv lock` succeeded, `uv pip compile --python-platform x86_64-pc-windows-msvc --only-binary :all:` succeeded, and the Linux resolution was unchanged except for the markers:

- pywin32 312 (https://pypi.org/project/pywin32/), types-pywin32 312.0.0.20261006 (https://pypi.org/project/types-pywin32/)
- winrt-runtime, winrt-Windows.Foundation, winrt-Windows.Media.Control, winrt-Windows.Storage.Streams 3.2.1 (https://pypi.org/project/winrt-Windows.Media.Control/; stubs ship with them: `GlobalSystemMediaTransportControlsSessionManager.request_async`, `get_sessions`, `add_sessions_changed`, `source_app_user_model_id`, `try_get_media_properties_async`, `thumbnail`, `get_playback_info`, `try_toggle_play_pause_async`, `try_skip_next_async`, `try_skip_previous_async`)
- comtypes 1.4.17 (https://pypi.org/project/comtypes/; reads `sys.coinit_flags` on first import; no `py.typed`), pycaw 20260927 (https://pypi.org/project/pycaw/; `AudioUtilities.GetMicrophone`, `callbacks.AudioEndpointVolumeCallback`, `callbacks.MMNotificationClient`; no `py.typed`)
- psutil 7.2.2 (https://pypi.org/project/psutil/), types-psutil 7.2.2.20260906
- pyserial 3.5 (https://pypi.org/project/pyserial/; `serial.tools.list_ports.comports`, `Serial.cancel_read`/`cancel_write` on Windows), types-pyserial 3.5.0.20260712

Windows APIs:
- WTS: https://learn.microsoft.com/en-us/windows/win32/api/wtsapi32/nf-wtsapi32-wtsregistersessionnotification, https://learn.microsoft.com/en-us/windows/win32/termserv/wm-wtssession-change, https://learn.microsoft.com/en-us/windows/win32/api/wtsapi32/ns-wtsapi32-wtsinfoex_level1_w
- https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-lockworkstation, https://learn.microsoft.com/en-us/windows/win32/power/wm-powerbroadcast
- SMTC: https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionmanager, https://learn.microsoft.com/en-us/uwp/api/windows.media.control.globalsystemmediatransportcontrolssessionplaybackstatus
- Core Audio: https://learn.microsoft.com/en-us/windows/win32/api/endpointvolume/nn-endpointvolume-iaudioendpointvolume, https://learn.microsoft.com/en-us/windows/win32/api/mmdeviceapi/nn-mmdeviceapi-immnotificationclient
- Task Scheduler: https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-restartinterval (minimum 1 minute), https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-restartcount, https://learn.microsoft.com/en-us/windows/win32/taskschd/tasksettings-executiontimelimit, https://learn.microsoft.com/en-us/windows/win32/taskschd/logontrigger, https://learn.microsoft.com/en-us/windows/win32/taskschd/taskfolder-registertaskdefinition
- Windows Terminal: https://learn.microsoft.com/en-us/windows/terminal/command-line-arguments (`-w 0` = most recently used window; `new-tab --title`, `-d`, `--suppressApplicationTitle`; `;` separates commands)
- https://learn.microsoft.com/en-us/windows/win32/shell/app-registration (App Paths), https://learn.microsoft.com/en-us/windows/win32/procthread/process-creation-flags
- https://learn.microsoft.com/en-us/windows/apps/develop/notifications/app-notifications/notification-listener (needs the User Notification Listener capability in an app manifest)

Python, tools and runners:
- https://docs.python.org/3.12/library/asyncio-platforms.html#windows (no `add_signal_handler`, no `create_unix_connection`, no `add_reader` on the Proactor loop)
- https://docs.python.org/3.12/library/os.html#utf8-mode, https://docs.python.org/3.12/library/time.html
- https://mypy.readthedocs.io/en/stable/common_issues.html#python-version-and-system-platform-checks
- https://docs.aiohttp.org/en/stable/client_reference.html#namedpipeconnector
- npm: ccusage 20.0.36 `bin: ./src/cli.js` (https://www.npmjs.com/package/ccusage), @openai/codex 0.163.0 `bin: bin/codex.js` with `@openai/codex-win32-x64` (https://www.npmjs.com/package/@openai/codex)
- https://github.com/actions/runner-images (`windows-latest`)

## Target layout

```
src/zerknij/platform/
  clock.py            boot_monotonic()                                       W1
  processes.py        + install_stop_handlers()                              W2
  paths.py            + uses_journal(), daemon_executable(), ccusage_command()   W2, W14
  private_files.py    PrivateFiles + module functions                        W3
  media.py            + LOCAL_ART_PREFIX, MediaControl.art()                 W4
  launcher.py         + AppLauncher.browser_command()                        W4
  hook_script.py      script_name(), forwarder_script(), hook_command(), required_programs()   W14
  linux/              + clock.py (W1), private_files.py (W3), hook_script.py (W14); every module asserts linux
  windows/
    __init__.py       windows_platform() (lazy; importable on any OS)        W1, W2
    factory.py        build(**overrides) -> Platform                         W2, filled by W6–W13
    paths.py, clock.py                                (pure)                 W1, W2
    processes.py                                                             W2
    private_files.py                                                         W3
    stats_logic.py (W4), stats.py (W9)
    media_logic.py (W4), media.py (W10)
    launcher_logic.py (W4), launcher.py (W12)
    serial_logic.py, serial_bridge.py (W5, pure), serial.py (W8)
    session_logic.py, session_lock.py (W6)
    service_logic.py, service.py (W7)
    microphone.py (W11)
    terminal_logic.py, terminal.py (W13)
    hook_script.py (W14)
```

Pure modules (`*_logic.py`, `serial_bridge.py`, `paths.py`, `clock.py`, `__init__.py`) import nothing Windows-only and are tested on both systems. The other modules start with `assert sys.platform == "win32"`. Windows adapters get names `Windows<Capability>`: `WindowsSessionLock`, `WindowsServiceInstaller`, `WindowsSerialPorts`, `WindowsSystemStats`, `WindowsMediaControl`, `WindowsMicrophone`, `WindowsLauncher`, `WindowsTerminal`, `WindowsPrivateFiles`.

## Task order

| Task | Runs on | Starts after | Parallel group |
|---|---|---|---|
| W0 Windows setup (user) | Latitude/Windows | this plan's commit | G0 with W1 |
| W1 Windows CI, markers, guards, dependencies | pc30/Linux | this plan's commit | G0 with W0 |
| W2 Paths, logs, clock, process groups, stopping | pc30/Linux | W1 | G1 |
| W3 `PrivateFiles` (deep) | pc30/Linux | W1 | G1 |
| W4 Pure logic: stats, media, launcher; neutral interfaces | pc30/Linux | W1 | G1 |
| W5 Serial bridge and board discovery (deep) | pc30/Linux | W1 | G1 |
| W6 Session lock detection #36 (deep) | Latitude/Windows | W0, W2, W3 | G2 |
| W7 Autostart with Task Scheduler #37 | Latitude/Windows | W6 | G3 |
| W8 USB display over COM #38, and #36 on the board (deep) | Latitude/Windows | W5, W6 | G3 |
| W9 System stats #39 | Latitude/Windows | W4, W6 | G3 |
| W10 Media and cover art #40 | Latitude/Windows | W4, W6 | G3 |
| W11 Microphone #41 | Latitude/Windows | W6 | G3 |
| W12 App launcher and URL opener #42 | Latitude/Windows | W4, W6 | G3 |
| W13 Windows Terminal tabs (#43) | Latitude/Windows | W12 | G4 |
| W14 Claude module #44 | Latitude/Windows | W8 | G4 |
| W15 Codex on Windows | Latitude/Windows | W14 and the Codex plan's F1 | G5 |
| W16 Extensions and macros end to end #45, #43; Windows docs | Latitude/Windows | W7–W14 | G5 |
| W17 Discord research #46 (user) | Latitude/Windows | W6 | any time after W6; listed last as in the spec |
| W18 Merge and verify | both | W16, W17 (and W15, see there) | — |

- In G1 and G3, tasks run in parallel worktrees. On the Latitude the user's live checks and checklists still run one task at a time.
- Shared files: `tests/helpers/platform_marks.py` (`WINDOWS_PENDING` entries), `src/zerknij/platform/windows/factory.py` (each capability adds its field) and `tests/helpers/guards_windows.py` (guard defaults). A task rebases onto `feat/windows` before it is merged; conflicts there are line additions.
- If the Codex plan has not merged when W16 is done, ask the user whether W18 waits for W15 or W15 follows after W18.

---

### Task W0: Windows setup on the Latitude (user)

**Runs on:** Latitude/Windows (the user).

**Requirements:** a working environment for the Latitude tasks, recorded in "Live check results (W0)" by the agent.

- [ ] Windows 11 up to date; note the build (`winver`), whether the account is local or a Microsoft account, and the result of `powercfg /a` (S3 sleep or Modern Standby).
- [ ] Settings → Accounts → Sign-in options → "If you've been away, when should Windows require you to sign in again?": note the value.
- [ ] Git for Windows with the installer defaults (Git Bash is needed by Claude Code), `git config --global user.name`/`user.email`.
- [ ] uv (`powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`), `uv --version`.
- [ ] Node.js LTS (`node -v`), then `npm install -g ccusage`.
- [ ] Claude Code, logged in; it will run the Latitude tasks.
- [ ] The repo outside OneDrive-synced folders: `git clone https://github.com/Dudeldel/zerknij.git C:\Users\<user>\src\zerknij`.
- [ ] Chrome (Edge is preinstalled), Spotify (note whether it is the installer or the Microsoft Store version), Thunderbird, Windows Terminal (`wt -v` opens it; preinstalled on Windows 11).
- [ ] The board on USB: Device Manager → "Ports (COM & LPT)" shows a "USB Serial Device (COMn)"; `Get-PnpDevice -Class Ports | Format-List FriendlyName,InstanceId` shows `VID_303A&PID_1001`. Note `n`.
- [ ] Codex CLI only when W15 comes (`npm install -g @openai/codex`, logged in).
- [ ] After W1 is merged into `feat/windows`: `git switch feat/windows`, `cd daemon`, `uv sync`, `uv run pytest -q` passes as on the Windows CI.
- [ ] The agent records the versions and notes under "Live check results (W0)" and commits `docs(windows): Latitude setup notes (W0)`.

### Task W1: Windows CI, dependency markers, typing per OS, test markers and guards

**Runs on:** pc30/Linux, with the Windows CI as the check. Effort medium for the marker sweep.

**Files:**
- Create: `.github/workflows/daemon-windows.yml`, `.gitattributes`, `daemon/src/zerknij/platform/clock.py`, `daemon/src/zerknij/platform/linux/clock.py`, `daemon/src/zerknij/platform/windows/__init__.py`, `daemon/src/zerknij/platform/windows/clock.py`, `daemon/tests/helpers/guards_linux.py`, `daemon/tests/helpers/guards_windows.py`, `daemon/tests/helpers/guard_program.py`, `daemon/tests/helpers/platform_marks.py`, `daemon/tests/test_platform_marks.py`, `daemon/tests/test_windows_guards.py`, `daemon/tests/platform/test_clock.py`
- Modify: `daemon/pyproject.toml`, `daemon/uv.lock`, `daemon/src/zerknij/platform/__init__.py`, every module in `daemon/src/zerknij/platform/linux/` (top-level assert), `daemon/src/zerknij/core/clock.py`, `daemon/src/zerknij/modules/google/auth.py`, `daemon/src/zerknij/devtools/chrome_recording.py`, `daemon/src/zerknij/devtools/chat_recording.py`, `daemon/src/zerknij/config_migration.py` and `daemon/src/zerknij/modules/claude/hooks.py` (pending markers only), `daemon/tests/conftest.py`, `daemon/tests/usblink/conftest.py`, `daemon/tests/test_platform_boundary.py`, `daemon/tests/core/test_clock_system.py`, the test files that get `linux_only`, root `CLAUDE.md` (Platform; Tests and environment)

**Interfaces:**
- **Dependencies** (`pyproject.toml`): `dbus-fast>=5.0; sys_platform == 'linux'`. Windows-only, each with `; sys_platform == 'win32'`: `pywin32>=311`, `winrt-runtime>=3.2`, `winrt-Windows.Foundation>=3.2`, `winrt-Windows.Media.Control>=3.2`, `winrt-Windows.Storage.Streams>=3.2`, `comtypes>=1.4`, `pycaw>=20240210`, `psutil>=7.0`, `pyserial>=3.5`. Dev group: `types-pywin32`, `types-psutil`, `types-pyserial` with the same marker. `uv lock` regenerated: the resolved versions are those in "Sources checked". No other task changes the lock, except W17 if its outcome needs a package (it does not in the expected outcome).
- **Typing:** `[[tool.mypy.overrides]] module = ["comtypes.*", "pycaw.*"]`, `ignore_missing_imports = true` (no `py.typed`). No `platform` key: each CI job checks its own OS.
- **Ruff:** `per-file-ignores` `"src/zerknij/platform/linux/*.py" = ["E402"]` and `"src/zerknij/platform/windows/*.py" = ["E402"]` (imports after the platform assert).
- **Platform asserts:** every module of `platform/linux/` has `assert sys.platform == "linux"` right after its docstring and `import sys`. `platform/__init__.py` imports `linux_platform` inside `if sys.platform.startswith("linux"):` in `current_platform()`; on any other system it raises `RuntimeError("Nieobsługiwana platforma: <sys.platform>")` as today (W2 adds Windows). Importing `zerknij.platform` imports nothing OS-specific.
- **`platform/clock.py`:** `boot_monotonic() -> float`, dispatching like `platform/paths.py`. Linux: `time.clock_gettime(time.CLOCK_BOOTTIME)`, moved from `core/clock.py`. Windows (`platform/windows/clock.py`, pure): `time.monotonic()`. `SystemClock.monotonic()` returns `boot_monotonic()`.
- **`platform/windows/__init__.py`:** a docstring only in W1 (W2 adds `windows_platform`); it must stay importable on Linux.
- **Portable open flags:** in `modules/google/auth.py` and the two devtools, `os.O_NONBLOCK`, `os.O_CLOEXEC` and `os.O_NOFOLLOW` become `getattr(os, "<name>", 0)` (absent on Windows, where file descriptors are non-inheritable by default). Linux behaviour is unchanged.
- **Pending typing markers:** the seven `os.fchmod` calls (2 in `config_migration.py`, 2 in `modules/claude/hooks.py` or, after the Codex plan's D1, `core/hook_files.py`, 3 in the devtools) get `# type: ignore[attr-defined, unused-ignore]  # windows-pending: W3`. W3 replaces those calls and removes the markers.
- **Test marks:** markers `linux_only` and `windows_only` registered in `[tool.pytest.ini_options] markers`. A **module-level** mark (`pytestmark = pytest.mark.linux_only`, or a list containing it) means the file is not even imported on the other system. An item-level mark means the item is skipped.
- **`tests/helpers/platform_marks.py`:** `module_marks(path: Path) -> frozenset[str]` reads the module-level `pytestmark` from the file's AST without importing it. `WINDOWS_PENDING: dict[str, str]` maps a test file path (relative to `daemon/tests`, POSIX form) to the task that ports the code it tests (`"W2"` … `"W17"`).
- **`tests/conftest.py`:**
  - `pytest_plugins` is `["tests.helpers.guards_linux"]` on Linux and `["tests.helpers.guards_windows"]` on Windows.
  - `pytest_ignore_collect`: on non-Linux it ignores files with the module-level `linux_only` mark; on non-Windows, files with `windows_only`; on Windows, the `WINDOWS_PENDING` files.
  - `pytest_collection_modifyitems` skips item-level marks with the reasons `Linux only`, `Windows only`.
  - Nested conftests (`tests/usblink/conftest.py`) import Linux-only helpers only inside an `if sys.platform == "linux":` block, so `tests/usblink/test_frames.py` runs on Windows.
- **`guards_linux.py`:** today's fixtures moved unchanged: `isolated_home`, `desktop_guard`, `serial_guard`, `modemmanager_guard`, `sysstats_guard`, and the `players` and `private_bus` fixtures.
- **`guards_windows.py`** (autouse):
  - `isolated_home`: `HOME` and `USERPROFILE` → `tmp_path/home`, `APPDATA` → `tmp_path/home/AppData/Roaming`, `LOCALAPPDATA` → `tmp_path/home/AppData/Local`, `CLAUDE_CONFIG_DIR` → `tmp_path/claude`; removes `ZERKNIJ_CONFIG_DIR`, `ZERKNIJ_STATE_DIR`, `XDG_CONFIG_HOME`, `XDG_STATE_HOME`.
  - `program_guard`: `subprocess.Popen` is wrapped. When the program (the first argv item, or `executable`; basename, case-insensitive, without `.exe`, `.cmd`, `.bat`, `.ps1`) is in `GUARDED_WINDOWS_PROGRAMS = ("wt", "schtasks", "powershell", "pwsh", "git")`, the wrapper runs `[sys.executable, tests/helpers/guard_program.py, <name>]` instead: `zerknij-test-guard: <name>` on stderr, exit code 97 (the Linux contract). Add `codex` when the Codex module exists (its D2 adds it on Linux).
  - `com_port_guard`: pyserial's `Serial.open` on a port matching `COM\d+` or `\\.\COM\d+` fails the test through `pytest.fail`, also at teardown when it happened in a thread or task (mirror of `serial_guard`). The fixture's value is the list of blocked ports.
- **Boundary test:**
  - `WINDOWS_MODULES`: any top-level module starting with `win32`, plus `pywintypes`, `pythoncom`, `winrt`, `comtypes`, `pycaw`, `psutil`, `serial`, `winreg`, `msvcrt`, `_winapi`. These may be imported only under `src/zerknij/platform/windows/`; the scan covers the whole source tree, including `platform/*.py` and `platform/linux/`.
  - Outside `platform/`, only `windows_platform` may be imported from `zerknij.platform.windows` (`WINDOWS_PUBLIC`, mirror of `LINUX_PUBLIC`), and nothing from its submodules.
  - `ALLOWED` stays empty.
- **`.github/workflows/daemon-windows.yml`:** name `daemon-windows`; `on: push, pull_request`; concurrency group `daemon-windows-${{ github.ref }}`; `runs-on: windows-latest`; working directory `daemon`. Steps: checkout v4, `astral-sh/setup-uv@v6` (cache on `daemon/uv.lock`), `uv sync --locked`, `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run mypy src`, `uv run pytest -q`. No dbus and no node. `.github/workflows/daemon.yml` is unchanged.
- **`.gitattributes`** (repo root): `* text=auto eol=lf`.

**Requirements:**
- Triage after the first Windows run. Every test file that fails on Windows gets one of three outcomes:
  - (a) the module-level `linux_only` mark, if it tests a Linux implementation, DBus, ptys, `/proc` or Linux file modes by nature;
  - (b) a `WINDOWS_PENDING` entry naming the task that ports the code under test (W2: paths, logs, clock, process groups, stopping; W3: file modes; W4–W17 as their tasks say);
  - (c) a fix in the test itself when the failure is in the test (e.g. a hard-coded `/` path).

  No product code changes beyond this task's list.
- The Linux job's results are unchanged: same tests, same pass count, plus the new tests.
- Root `CLAUDE.md`: the Platform paragraph names `platform/windows/` and the per-OS assert rule; "Tests and environment" names the markers, `WINDOWS_PENDING`, the Windows guards, and adds `%APPDATA%\zerknij\` to the paths never to read.

**Acceptance tests:**
- `tests/test_platform_marks.py` (both OS):
  - `test_module_marks_reads_single_and_list_forms`
  - `test_module_marks_ignores_item_marks`
  - `test_linux_dependent_files_are_marked`: every test file whose AST imports `dbus_fast`, `zerknij.platform.linux`, `tests.helpers.fake_dbus`, `fake_mpris`, `fake_pactl`, `fake_discord_app`, `fake_proc`, `fake_sysstats` or `tests.helpers.serial`, or has a test function taking `private_bus` or `players`, carries the module-level `linux_only`.
  - `test_windows_dependent_files_are_marked`: the same for `WINDOWS_MODULES` and Windows adapter modules with `windows_only`.
  - `test_pending_paths_exist`
  - `test_pending_names_a_task`
  - `test_windows_pending_markers_name_a_task`: every `windows-pending:` comment under `src/` names `W\d+`.
- `tests/test_windows_guards.py` (`windows_only`):
  - `test_git_from_asyncio_is_guarded` (exit 97, guard text)
  - `test_powershell_from_subprocess_run_is_guarded`
  - `test_com_port_open_fails_the_test` (as `usblink/test_guard.py` does)
  - `test_home_and_appdata_are_in_tmp_path`
- `tests/platform/test_clock.py`: `test_linux_uses_boottime` (`linux_only`, `time.clock_gettime` monkeypatched), `test_windows_uses_monotonic` (both OS; the Windows backend called directly). `tests/core/test_clock_system.py`: the existing `test_system_clock_monotonic_counts_suspend` keeps its body and gets the item-level `linux_only` (`time.CLOCK_BOOTTIME` does not exist on Windows); new `test_system_clock_uses_boot_monotonic` (both OS).
- `tests/test_platform_boundary.py`:
  - `test_checker_finds_windows_imports_outside_platform_windows`: snippets placed under `platform/`, `platform/linux/` and `modules/`.
  - `test_checker_allows_only_windows_platform_from_the_windows_package`
  - The existing tests unchanged.

- [ ] Tests first, red (on Linux)
- [ ] Implement; push; read the first `daemon-windows` run and triage its failures as required
- [ ] Full check green on pc30, both workflows green
- [ ] Commit `build(deps): Windows-only dependencies and per-OS typing` (pyproject, lock, asserts, clock, flags, pending markers)
- [ ] Commit `ci(windows): Windows workflow, platform marks and test guards`

### Task W2: Paths, logs, process groups and stopping on Windows; the Windows platform factory

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/paths.py` (pure), `daemon/src/zerknij/platform/windows/processes.py`, `daemon/src/zerknij/platform/windows/factory.py`; tests `daemon/tests/platform/windows/__init__.py`, `test_paths.py`, `test_processes.py`, `test_factory.py`
- Modify: `daemon/src/zerknij/platform/windows/__init__.py`, `platform/__init__.py`, `platform/paths.py`, `platform/linux/paths.py`, `platform/processes.py`, `platform/linux/processes.py`, `daemon/src/zerknij/paths.py`, `service_unit.py`, `logging_setup.py`, `app.py` (`run_daemon`), `cli.py` (`_run`, help text), `doctor.py` (log line); tests `tests/platform/test_platform.py`, `test_paths.py`, `test_processes.py`, `tests/test_paths.py`, `tests/test_logging.py`, `tests/test_service_unit.py`, `tests/test_cli.py`, `tests/test_doctor.py`; `tests/helpers/platform_marks.py` (drop W2 entries)

**Interfaces:**
- `platform/paths.py` gains:
  - `uses_journal() -> bool`: True on Linux (stdout goes to the journal), False on Windows.
  - `daemon_executable(prefix: Path) -> Path`: Linux `prefix/bin/zerknij`, Windows `prefix\Scripts\pythonw.exe`.
- The Windows backend (`platform/windows/paths.py`, pure, reads only `os.environ` and `Path.home()`):
  - `config_home()` is `APPDATA`, or `Path.home()/AppData/Roaming` when it is unset or empty;
  - `state_home()` is `LOCALAPPDATA`, or `Path.home()/AppData/Local`;
  - it has no `user_unit_dir()`: the neutral `user_unit_dir()` raises `RuntimeError("Nieobsługiwana platforma: win32")` there.
- `zerknij.paths.log_file() -> Path | None`: `None` when `platform.paths.uses_journal()`, otherwise `state_dir() / "logs" / "zerknij.log"` (so `ZERKNIJ_STATE_DIR` moves it for test instances).
- `service_unit.daemon_executable()` returns `platform.paths.daemon_executable(Path(sys.prefix))`.
- Windows `platform/windows/processes.py`:
  - `group_spawn_kwargs()` is `{"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}`.
  - `kill_group(process)` kills the process's descendants (psutil `children(recursive=True)`) and then the process, ignoring `NoSuchProcess` and `AccessDenied`. If the process still runs, `process.kill()` follows, as on Linux.
- `platform.processes.install_stop_handlers(loop: asyncio.AbstractEventLoop, stop: Callable[[], None]) -> None`. Linux: `loop.add_signal_handler` for SIGTERM and SIGINT (today's behaviour). Windows: `signal.signal` for SIGINT and SIGBREAK, calling `loop.call_soon_threadsafe(stop)`. `run_daemon` uses it.
- `logging_setup.configure_logging(level: str, *, log_file: Path | None = None) -> None`. With `None`, stdout as today. With a path:
  - the same processors, masking and JSON lines go to a size-rotated UTF-8 file (`LOG_MAX_BYTES = 5 * 1024 * 1024`, `LOG_BACKUPS = 3`);
  - the directory is created;
  - nothing goes to stdout;
  - reconfiguring replaces the previous handler (as `HANDLER_NAME` does today).
- `cli._run`: when `paths.log_file()` is not `None`, file logging at `INFO` is configured before anything is loaded. Startup errors (`ConfigError`, `SecretsError`, `TokenFileError`, `ModuleStartupError`, `StartupError`) are logged as `startup_failed` with `error=<message>`, as well as printed to stderr as today. After the config loads, the level comes from `config.logging.level`. Linux is unchanged.
- `windows_platform(**overrides: Any) -> Platform` in `platform/windows/__init__.py`. Inside an `if sys.platform == "win32":` block it delegates to `factory.build(**overrides)`; elsewhere it raises `RuntimeError("Nieobsługiwana platforma: <sys.platform>")`. `factory.build` mirrors `linux_platform`: `Platform(name="windows", …)`, defaults built only when not overridden, unknown overrides raise `TypeError`. In W2 every capability defaults to `None`; W6–W13 fill them. `current_platform()` returns `windows_platform()` on `win32`.
- `doctor`: on a platform without the journal, a line `logi` ✔ with the path of `paths.log_file()`, right after the service lines.
- `cli`: `install-service` help text "zainstaluj i uruchom usługę daemona".

**Acceptance tests:**
- `tests/platform/windows/test_paths.py` (both OS, environment monkeypatched):
  - `test_config_home_is_appdata`
  - `test_state_home_is_localappdata`
  - `test_missing_variables_fall_back_to_the_profile`
  - `test_daemon_executable_is_pythonw_in_scripts`
  - `test_windows_has_no_journal`
- `tests/platform/test_paths.py`: `test_linux_daemon_executable_is_bin_zerknij`, `test_linux_uses_journal`.
- `tests/test_paths.py`: `test_log_file_is_none_with_journal`, `test_log_file_under_state_dir_without_journal`.
- `tests/test_logging.py`: `test_log_file_gets_masked_json_lines`, `test_log_file_rotates_by_size`, `test_stdout_unchanged_without_log_file`, `test_reconfigure_replaces_the_file_handler`.
- `tests/test_cli.py`: `test_startup_error_reaches_the_log_file` (journal off through monkeypatch; a bad config gives exit 2 and a `startup_failed` line with the message).
- `tests/test_doctor.py`: `test_log_line_without_journal`, `test_no_log_line_with_journal`.
- `tests/platform/windows/test_processes.py` (`windows_only`): `test_group_spawn_uses_new_process_group`, `test_kill_group_kills_descendants` (a `sys.executable` parent that starts a sleeping `sys.executable` child; both gone afterwards).
- `tests/platform/test_processes.py`: `test_linux_stop_handlers_use_signal_handlers` (`linux_only`), `test_windows_sigint_calls_stop` (`windows_only`, `signal.raise_signal`).
- `tests/platform/windows/test_factory.py` (`windows_only`): `test_windows_platform_name`, `test_override_replaces_capability`, `test_unknown_override_rejected`.
- `tests/platform/test_platform.py`: `test_current_platform_on_windows` (`windows_only`); the rejection test uses `"darwin"`.

- [ ] Tests first, red
- [ ] Implement, full check green, both workflows green, W2 entries gone from `WINDOWS_PENDING`
- [ ] Commit `feat(platform): Windows paths, log file, process groups and stopping`

### Task W3: `PrivateFiles` (deep review)

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/src/zerknij/platform/private_files.py`, `platform/linux/private_files.py`, `platform/windows/private_files.py`; tests `daemon/tests/platform/test_private_files.py`, `daemon/tests/platform/windows/test_private_files.py`, `daemon/tests/test_private_files_windows.py`
- Modify: the call sites in the table below, `daemon/tests/test_platform_boundary.py`, the affected tests, `tests/helpers/platform_marks.py`

**Interfaces** (`platform/private_files.py`: the `PrivateFiles` Protocol, and module functions with the same names that dispatch to `LinuxPrivateFiles` or `WindowsPrivateFiles`):

| Method | Linux | Windows |
|---|---|---|
| `restrict(path: Path) -> None` | `chmod 0600` | DACL protected from inheritance, one ACE: the current user's SID, full control. `OSError` on failure. |
| `is_private(target: Path \| int) -> bool` (a path or an open fd) | `mode & 0o077 == 0` | DACL protected and every access-allowed ACE is for the current user's SID |
| `apply_mode(fd: int, mode: int) -> None` | `os.fchmod(fd, mode)` | `restrict` semantics on the fd's handle when `mode & 0o077 == 0`, otherwise nothing (the inherited ACL stays) |
| `has_mode(target: Path \| int, mode: int) -> bool` | exact `S_IMODE == mode` | `is_private(target)` when `mode & 0o077 == 0`, otherwise True |
| `describe(target: Path \| int, *, padded: bool = False) -> str` | octal mode, `f"{mode:o}"` (`f"{mode:04o}"` when padded) | "tylko dla właściciela (ACL)" or "z dostępem dla innych (ACL)" |
| `required() -> str` | `"600"` | "tylko dla właściciela" |
| `fix_hint(path: Path) -> str` | `chmod 600 <path>` | `icacls "<path>" /inheritance:r /grant:r "<DOMAIN\user>:F"` with the current user |

The Windows backend uses pywin32 `win32security` (`GetNamedSecurityInfo`/`GetSecurityInfo` on `msvcrt.get_osfhandle(fd)`, `SetNamedSecurityInfo`/`SetSecurityInfo` with `DACL_SECURITY_INFORMATION | PROTECTED_DACL_SECURITY_INFORMATION`, the current SID from the process token).

**Call sites** (after W1; where the Codex plan's D1 has moved code from `modules/claude/hooks.py` to `core/hook_files.py`, change it there):

| File | Today | After |
|---|---|---|
| `secrets.py` `load_secrets` | `S_IMODE`, `mode & 0o077`, mode in the message | `is_private`; message `f"{path} ma uprawnienia {describe(path)}; wymagane {required()} ({fix_hint(path)})"` |
| `api/auth.py` `read_api_token` | same | same pattern |
| `api/auth.py` `ensure_api_token` | `os.open(…, 0o600)` | plus `restrict(path)` before the token is written |
| `core/db.py` `_open_file` | `os.open(…, 0o600)` + `os.chmod(path, 0o600)` | `os.open` + `restrict(path)` |
| `ui_launch.py` `_write_private_atomic` | temp file `0o600` | plus `restrict(temp)` before writing |
| `config_migration.py` | `_secrets_rewrite` skips `mode & 0o077`; `_write_backup` and `_write_new` call `fchmod` | `is_private(path)`; `apply_mode`. The `config.yaml` mode is read with `os.stat` as before. `_sync_dir` unchanged (it fails quietly on Windows, where a directory cannot be opened with `os.open`). |
| `doctor.py` `check_secrets` | `({mode:04o}, sekcje: …)` | `describe(path, padded=True)` |
| `modules/claude/hooks.py` (or `core/hook_files.py`) | `_write_temp`, `_backup`: `fchmod(mode)`; `_save_script`: `mode == SCRIPT_MODE` | `apply_mode`; `has_mode(fd, SCRIPT_MODE)`; `_read` keeps the portable `os.fstat` mode |
| `modules/claude/checks.py` `_script_is_current` | `mode == hooks.SCRIPT_MODE` | `has_mode` |
| `modules/google/checks.py` | `mode != 0o600`, `plik klienta {path} ma uprawnienia {mode:o}: chmod 600 {path}` | `has_mode(path, 0o600)`; `plik klienta {path} ma uprawnienia {describe}: {fix_hint}` |
| `modules/google/login.py` | `mode != 0o600`, `…; wymagane 600: chmod 600 …` | `has_mode`; `{describe}`, `{required}`, `{fix_hint}` |
| `modules/google/auth.py` | `read_token_file`: fstat `& 0o077` → `GoogleTokenError("mode", mode=…)`; `write_token_file`: temp `0o600` | `is_private(fd)`; the error carries `describe(fd)`; `restrict(temp)` before writing |
| `modules/google/account.py` `_mode_failure` | `plik token-{name}.json ma uprawnienia {mode:o}, wymagane 600` | `is_private(path)`; same template with `describe` and `required` |
| `devtools/chrome_recording.py`, `devtools/chat_recording.py` | `path.chmod(mode)`, `os.fchmod` | `restrict` or `apply_mode` |

**Requirements:**
- On Linux every message, mode and file content is byte-identical. The existing tests pass unchanged; tests that assert Linux modes get `linux_only` where they cannot run on Windows.
- Secret content is never written into a file before `restrict` (or `apply_mode` with a private mode) has run on it. `mkdir(mode=0o700)` calls stay: they are portable, the mode is ignored on Windows, and the files inside are restricted.
- Boundary: `FORBIDDEN_OS_ATTRS` gains `chmod`, `fchmod`, `lchmod`. The checker also reports `stat.S_IMODE` and any `.chmod(` attribute call outside `platform/`. The W1 `windows-pending: W3` markers are gone.

**Acceptance tests:**
- `tests/platform/test_private_files.py` (`linux_only`):
  - `test_restrict_sets_0600`
  - `test_is_private_masks_group_and_other`
  - `test_apply_mode_is_exact`
  - `test_has_mode_is_exact`
  - `test_describe_octal_and_padded`
  - `test_fix_hint_is_chmod`
- `tests/platform/windows/test_private_files.py` (`windows_only`, real files in `tmp_path`):
  - `test_new_file_is_not_private` (inherited ACL)
  - `test_restrict_leaves_one_owner_ace_and_protected_dacl` (read back)
  - `test_is_private_on_fd`
  - `test_apply_mode_private_and_public`
  - `test_restricted_temp_survives_os_replace`
  - `test_fix_hint_names_the_current_user`
- `tests/test_private_files_windows.py` (`windows_only`):
  - `test_secrets_with_inherited_acl_rejected_with_icacls_hint`
  - `test_restricted_secrets_load`
  - `test_new_api_token_is_owner_only`
  - `test_token_with_inherited_acl_rejected`
  - `test_state_db_is_owner_only`
  - `test_ui_start_file_is_owner_only`
  - `test_google_token_write_is_owner_only`
- `tests/test_platform_boundary.py`: `test_checker_finds_chmod_and_imode` (`os.chmod`, `os.fchmod`, `stat.S_IMODE(…)`, `Path("x").chmod(0o600)` give four violations).

**Deep review probes:** run the affected Linux tests three times; grep the diff for any write of secret bytes before `restrict`; on the Windows CI run, read back the DACL of a restricted file in the test log (owner ACE only, protected); confirm `is_private` rejects ACEs for Everyone, Users, Authenticated Users, SYSTEM and Administrators.

- [ ] Tests first, red
- [ ] Implement, full check green, both workflows green, W3 entries gone from `WINDOWS_PENDING`
- [ ] Commit `feat(platform): PrivateFiles with owner-only ACLs on Windows`

### Task W4: Pure logic for stats, media and the launcher; neutral interfaces

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/stats_logic.py`, `media_logic.py`, `launcher_logic.py`; tests `daemon/tests/platform/windows/test_stats_logic.py`, `test_media_logic.py`, `test_launcher_logic.py`
- Modify: `platform/media.py`, `platform/linux/media.py`, `platform/launcher.py`, `platform/linux/launcher.py`, `api/media_art.py`, `app.py`, `modules/browser/config.py`, `modules/browser/__init__.py`, `ui_launch.py`, `modules/media/checks.py`, `modules/macros/checks.py`, `daemon/config.example.yaml`; tests `tests/api/test_media_art.py`, `tests/modules/browser/test_config.py`, `test_opener.py`, `tests/test_ui_launch.py`, `tests/modules/media/test_checks.py`, `tests/modules/macros/test_checks.py`

**Interfaces:**
- `platform/media.py`: `LOCAL_ART_PREFIX = "zerknij-art:"`. `Track.art_url` is an http(s) URL or `zerknij-art:<id>` for art the platform holds. `MediaControl.art(self, art_url: str) -> tuple[bytes, str]` returns the bytes and content type of platform-held art, and raises `MediaError`. The Linux implementation raises `MediaError("Okładka: brak")`.
- `api/media_art.py`: `MediaArt(http, current_url, *, local_art: Callable[[str], Awaitable[tuple[bytes, str]]] | None = None)`.
  - For an `art_url` starting with `LOCAL_ART_PREFIX`, the bytes come from `local_art`, with the same type and size checks (`ART_TYPES`, `ART_MAX_BYTES`) and the same per-URL cache.
  - A `MediaError` from `local_art` gives 502 with "Okładka: niedostępna"; without `local_art` it is 404 `NO_ART_MESSAGE`.
  - http(s) is unchanged. `app.py` passes `self.platform.media.art` when the platform has `media`.
- `platform/launcher.py`: `AppLauncher.browser_command(self) -> list[str] | None`, the browser for opening URLs (`None`: none found). Linux returns `["google-chrome"]`.
- `modules/browser/config.py`: `chrome_command: list[str] | None = None`; the validator for a given list is unchanged. The browser module and `ui_launch.open_ui` use `chrome_command or launcher.browser_command()`. When both are `None`: `ChromeOpener.open` raises `LaunchError("Nie znaleziono Chrome ani Edge (browser.chrome_command w config.yaml)")`, and `open_ui` raises `UiLaunchError` with the same text. `config.example.yaml`: the `chrome_command` line becomes a comment saying that the default is Chrome, and on Windows Chrome or else Edge.
- `modules/media/checks.py`: a `MediaError` gives `Check(name, False, exc.message)` (Notes, item 19).
- `modules/macros/checks.py`: `_candidates` compares `argv[0]`'s name without a `.exe` suffix (case-insensitive); `_GENERIC_PROGRAMS` gains `powershell`, `pwsh`, `cmd`.
- `stats_logic.py` (psutil-shaped inputs as plain values or named tuples, no psutil import):
  - `TICKS_PER_SECOND = 100`
  - `cpu_times(fields: Mapping[str, float]) -> CpuTimes`: total = all fields, busy = total − idle, in hundredths of a second, summed over all CPUs as psutil reports.
  - `memory(total, used, swap_total, swap_used) -> MemoryInfo`, with `percent_half_up`.
  - `disk(path, used, total) -> DiskUsage`
  - `network(counters: Mapping[str, tuple[int, int]], ignored_prefixes: Sequence[str]) -> dict[str, tuple[int, int]]`, as `(rx, tx)` like Linux, with `IGNORED_INTERFACE_PREFIXES = ("Loopback",)`; W9's live check may extend it.
  - `proc_key(pid: int, create_time: float) -> ProcKey`, as `(pid, int(create_time * 1000))`.
  - `proc_sample(name, user_s, system_s, rss) -> ProcSample` (name without `.exe`, ticks in hundredths).
  - `describe(interfaces, disk) -> str` with the Linux format: `temperatura CPU: brak czujnika; sieć: <…> (or "brak interfejsów fizycznych"); dysk <path>: <pct>% (or "brak danych")`.
- `media_logic.py`:
  - `status(playback_status: int) -> MediaStatus`: 4 Playing → `playing`, 5 Paused → `paused`, 0 Closed, 1 Opened, 2 Changing, 3 Stopped → `stopped`.
  - `matches_player(app_id: str, player: str) -> bool`, case-insensitive: equal, equal without `.exe`, or the part after `!` equal. So `Spotify.exe` and `SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify` match `spotify`.
  - `pick_session(app_ids: Sequence[str], player: str) -> int | None` returns the first match.
  - `track(title, artist, album, art_id: str | None) -> Track`: empty strings become `None`, and `art_url` is `f"{LOCAL_ART_PREFIX}{art_id}"` or `None`.
  - `art_id(data: bytes) -> str`: the first 16 hex characters of SHA-256.
  - `COMMAND_METHODS: dict[MediaCommand, str]`: `try_toggle_play_pause_async`, `try_skip_next_async`, `try_skip_previous_async`.
- `launcher_logic.py`:
  - `process_name(exe: str) -> str` strips `.exe`.
  - `same_process(name: str, candidate: str) -> bool` compares casefolded names, without `.exe`.
  - `pick_browser(chrome: str | None, edge: str | None) -> list[str] | None`
  - `merge_path(machine: str, user: str) -> str`: machine first, `;`-joined, empty parts dropped.
  - `needs_cmd(path: str) -> bool` for `.cmd`/`.bat`.
  - `cmd_safe(args: Sequence[str]) -> bool`: no `"&|<>^%!`, CR or LF.

**Requirements:** Linux behaviour unchanged, except the media doctor text (Notes, item 19); `schema.json` and samples unchanged.

**Acceptance tests:**
- `test_stats_logic.py`:
  - `test_cpu_ticks_sum_all_fields`
  - `test_busy_excludes_idle`
  - `test_memory_percent_half_up`
  - `test_loopback_interfaces_ignored`
  - `test_proc_key_distinguishes_reused_pid`
  - `test_proc_name_without_exe`
  - `test_describe_matches_linux_format`
- `test_media_logic.py`:
  - `test_status_mapping`
  - `test_matches_desktop_and_store_spotify`
  - `test_does_not_match_other_players`
  - `test_pick_first_matching_session`
  - `test_empty_fields_become_none`
  - `test_art_id_is_stable_and_short`
- `test_launcher_logic.py`:
  - `test_same_process_case_and_exe`
  - `test_pick_browser_prefers_chrome_then_edge`
  - `test_merge_path_order_and_empties`
  - `test_cmd_safe_rejects_metacharacters`
- `tests/api/test_media_art.py`:
  - `test_local_art_served_from_platform`
  - `test_local_art_type_and_size_checked`
  - `test_local_art_error_is_502_constant`
  - `test_local_art_without_provider_is_404`
  - `test_local_art_cached_per_url`
  - existing http tests unchanged
- `tests/modules/browser/test_opener.py` and `test_config.py`:
  - `test_missing_command_uses_platform_browser`
  - `test_no_browser_found_gives_constant_error`
  - `test_explicit_command_wins`
- `tests/test_ui_launch.py`: `test_ui_uses_platform_browser`, `test_ui_without_browser_fails_with_constant`.
- `tests/modules/media/test_checks.py`: `test_media_error_message_from_platform`.
- `tests/modules/macros/test_checks.py`: `test_candidates_ignore_exe_suffix`, `test_powershell_is_generic`.

- [ ] Tests first, red
- [ ] Implement, full check green, both workflows green
- [ ] Commit `feat(platform): pure Windows logic for stats, media and launcher; art and browser from the platform`

### Task W5: Serial bridge and board discovery (deep review)

**Runs on:** pc30/Linux. The bridge is pure Python (threads and asyncio) and is tested on both systems against a fake blocking port.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/serial_logic.py`, `daemon/src/zerknij/platform/windows/serial_bridge.py`; tests `daemon/tests/platform/windows/test_serial_logic.py`, `test_serial_bridge.py`, helper `daemon/tests/helpers/fake_blocking_port.py`

**Interfaces:**
- `serial_logic.py`:
  - `USB_VID = 0x303A`, `USB_PID = 0x1001`.
  - `PortInfo(device: str, vid: int | None, pid: int | None, serial_number: str | None, location: str | None)` (frozen; the subset of pyserial's `ListPortInfo`).
  - `board_candidates(ports: Iterable[PortInfo]) -> list[PortCandidate]`: VID:PID match, ordered by COM number, `path=Path(device)`, `device_key=f"{device}|{serial_number or ''}|{location or ''}"`.
  - `looks_like_port(path: str) -> bool`: `COM\d{1,3}`, case-insensitive.
  - `open_error(winerror: int | None) -> PortError`: 5 `ERROR_ACCESS_DENIED` → `busy`; 2 `ERROR_FILE_NOT_FOUND` and 1167 `ERROR_DEVICE_NOT_CONNECTED` → `gone`; others → `io`.
  - `io_error(winerror: int | None) -> PortError`: 2, 22, 31, 995, 1167 → `gone`; others → `io`.
  - `detail` is the constant error name (`"ERROR_ACCESS_DENIED"`, …) or `f"winerror {n}"`.
  - W8's live check confirms the codes.
- `serial_bridge.py`:
  - `BlockingPort` Protocol: `read(size: int) -> bytes` (blocks up to its own timeout, may return `b""`), `write(data: bytes) -> int`, `flush()`, `cancel_read()`, `cancel_write()`, `close()`. Errors are `OSError`-like with `winerror`, mapped through `io_error`.
  - `ThreadedSerialPort(port: BlockingPort, loop: asyncio.AbstractEventLoop)` implements `SerialPortHandle` exactly:
    - `write` appends to the buffer synchronously and wakes the writer thread;
    - `pending`, `written`, `end_mark` and `last_progress` keep their contract;
    - `read()` awaits data from the reader thread (one caller at a time);
    - `drain_below`, `wait_written`: futures resolved on the loop via `call_soon_threadsafe`;
    - `set_exclusive()` does nothing (COM ports are exclusive by nature);
    - `aclose(timeout)` waits for `written == end_mark` up to `timeout`, then closes;
    - `close()` discards the buffer, cancels read and write, closes, and joins both threads within 1 s;
    - after a failure, every waiter and the next call get the `PortError`.

**Requirements:** the privacy gate's rule "writes go into a buffer at once, without `await`" holds. No thread outlives `close()`. No exception escapes a thread unreported. Data is never logged.

**Acceptance tests:**
- `test_serial_logic.py`:
  - `test_candidates_filter_vid_pid_and_sort_by_com_number`
  - `test_device_key_from_device_serial_location`
  - `test_looks_like_port`
  - `test_open_error_mapping`
  - `test_io_error_mapping`
- `test_serial_bridge.py`:
  - `test_write_is_synchronous_and_pending_counts`
  - `test_written_and_end_mark_advance`
  - `test_drain_below_and_wait_written_resolve`
  - `test_read_returns_available_data`
  - `test_aclose_sends_pending_within_timeout`
  - `test_aclose_times_out_and_closes`
  - `test_close_discards_and_joins_threads`
  - `test_read_error_fails_waiters_with_port_error`
  - `test_write_error_maps_to_gone`
  - `test_last_progress_updates`

**Deep review probes:** run `test_serial_bridge.py` 20 times in a loop on Linux (races); check that no thread uses loop objects except through `call_soon_threadsafe`; compare each `SerialPortHandle` docstring in `platform/serial.py` with the bridge's behaviour.

- [ ] Tests first, red
- [ ] Implement, full check green, both workflows green
- [ ] Commit `feat(platform): threaded serial port bridge and board discovery for Windows`

### Task W6: Session lock detection (#36, deep review)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/session_logic.py` (pure), `daemon/src/zerknij/platform/windows/session_lock.py`; tests `daemon/tests/platform/windows/test_session_logic.py`, `test_session_lock.py`
- Modify: `platform/windows/factory.py` (`session_lock` default), `tests/helpers/guards_windows.py` (lock guard), root `CLAUDE.md` and `daemon/CLAUDE.md` (lock detection on Windows: WTS), `tests/helpers/platform_marks.py`

**Live check (first step, with the user; probe: a script that creates the hidden top-level window, registers `WTSRegisterSessionNotification(NOTIFY_FOR_THIS_SESSION)` and logs `msg`, `wParam`, `lParam` and timestamps to a scratch file):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LW1 | Win+L, unlock | `WTS_SESSION_LOCK` 0x7, `WTS_SESSION_UNLOCK` 0x8 within 1 s | ask |
| LW2 | Sleep and wake (S3 or Modern Standby per W0) | `PBT_APMSUSPEND` before sleep, `PBT_APMRESUMEAUTOMATIC`/`RESUMESUSPEND` after; `WTS_SESSION_LOCK` when sign-in after sleep is on | no PBT on Modern Standby: rely on the lock, and `docs/setup.md` requires sign-in after sleep ("Every time"); no lock either: ask |
| LW3 | Sign out | `WTS_SESSION_LOGOFF` 0x6 reaches the session's window before the process ends | `WM_ENDSESSION` (wParam TRUE, lParam `ENDSESSION_LOGOFF`) → `logged_out`, and without `ENDSESSION_LOGOFF` → `shutting_down` |
| LW4 | Switch user (Start → user) and fast user switching back | `WTS_SESSION_LOCK` before `WTS_CONSOLE_DISCONNECT` | no lock: `WTS_CONSOLE_DISCONNECT` → `session_locked=True` (only `UNLOCK` clears it) |
| LW5 | `WTSQuerySessionInformationW(WTSSessionInfoEx)` → `WTSINFOEX_LEVEL1_W.SessionFlags`, run while unlocked, and from a probe started 20 s after Win+L (scheduled in the console beforehand) | `WTS_SESSIONSTATE_UNLOCK` 1 and `WTS_SESSIONSTATE_LOCK` 0 respectively | unreliable: start as unknown (`session_locked=None`) until the first WTS event; ask the user first (the display stays redacted after every start) |
| LW6 | `LockWorkStation()` from a `pythonw.exe` process in the session | locks, followed by `WTS_SESSION_LOCK` | ask |
| LW7 | `time.get_clock_info("monotonic")`; `time.monotonic()` across a 60 s sleep | implementation `GetTickCount64()`, advances by about the sleep time | `boot_monotonic()` on Windows uses `QueryInterruptTime` via `ctypes` |
| LW8 | Probe window still receives events after 1 h idle and after resume | yes | ask |

**Interfaces:**
- `session_logic.py`:
  - Constants (values from the Microsoft docs): `WM_WTSSESSION_CHANGE = 0x02B1`, `WTS_CONSOLE_CONNECT = 0x1`, `WTS_CONSOLE_DISCONNECT = 0x2`, `WTS_SESSION_LOGOFF = 0x6`, `WTS_SESSION_LOCK = 0x7`, `WTS_SESSION_UNLOCK = 0x8`, `WM_POWERBROADCAST = 0x0218`, `PBT_APMSUSPEND = 0x4`, `PBT_APMRESUMESUSPEND = 0x7`, `PBT_APMRESUMEAUTOMATIC = 0x12`, `WM_QUERYENDSESSION = 0x0011`, `WM_ENDSESSION = 0x0016`, `ENDSESSION_LOGOFF = 0x80000000`, `WTS_SESSIONSTATE_LOCK = 0`, `WTS_SESSIONSTATE_UNLOCK = 1`, `BACKEND = "wts"`.
  - `inputs_for_message(msg: int, wparam: int, lparam: int) -> dict[str, bool] | None` gives the `SessionInputs` changes: LOCK → `session_locked=True`, UNLOCK → `session_locked=False`, LOGOFF → `logged_out=True`, `PBT_APMSUSPEND` → `sleeping=True`, `PBT_APMRESUME*` → `sleeping=False`, plus the fallbacks LW2–LW4 chose. Any other message gives `None`.
  - `initial_inputs(flags: int | None) -> dict[str, bool | None]` gives `session_locked` from `SessionFlags` (LOCK → True, UNLOCK → False, otherwise `None`).
- `session_lock.py`: `WindowsSessionLock(*, query_flags: Callable[[], int | None] = <WTSSessionInfoEx via ctypes>, lock_workstation: Callable[[], None] = <user32.LockWorkStation via ctypes>, stop_timeout_s: float = 1.0)`.
  - `run(sink)`:
    - On every (re)start it reports `report_detection("wts", False)` and applies `after_loss` to the reported lock, as Linux does.
    - It starts a message thread. The thread registers a window class, creates a hidden top-level window (not message-only), calls `WTSRegisterSessionNotification`, then queries the initial state and applies it before pumping messages, so that a change arriving during the query is applied after it. It then reports `report_detection("wts", True)` and pumps.
    - Every mapped message goes to the loop as `sink.set_inputs(**changes)` through `call_soon_threadsafe`. `WM_QUERYENDSESSION` returns TRUE.
    - Cancellation posts `WM_CLOSE`, unregisters, destroys the window and joins the thread within `stop_timeout_s`.
    - When the thread ends or raises: `report_detection("wts", False)`, `after_loss`, and `run` raises `SourceFailure(ErrorKind.INTERNAL, "Obserwacja sesji zakończyła się")` (the Linux constant); the supervisor restarts it.
  - `lock()`: `lock_workstation` in a thread; a failure raises `SessionLockError("Blokada ekranu: LockWorkStation (błąd <kod>)")`.
  - `diagnose()`: one line `blokada: WTS`: ✔ "sesja <id>, stan: odblokowana" or "sesja <id>, stan: zablokowana"; ✘ "stan sesji nieznany"; ✘ "nie można odczytać stanu sesji (<ExceptionClass>)".
- Windows guard: `WindowsSessionLock.__init__.__kwdefaults__` gets `lock_workstation` and `query_flags` fakes that fail the test, as the Linux serial defaults do.

**Requirements:** fail-closed everywhere (Notes, item 16); nothing from the session (user names, window titles) is logged; the doctor's "API daemona" line shows `wykrywanie blokady: wts=ok` through the existing code.

**Acceptance tests:**
- `test_session_logic.py` (both OS):
  - `test_lock_unlock`
  - `test_logoff_is_logged_out`
  - `test_suspend_and_resume`
  - `test_unrelated_messages_ignored`
  - `test_initial_flags_lock_unlock_unknown`
  - one test per fallback chosen in LW2–LW4
- `test_session_lock.py` (`windows_only`; the window is real, in the test's own process; `query_flags` and `lock_workstation` are fakes; messages are posted with `PostMessage` to the probe's own window):
  - `test_initial_state_reported_before_messages`
  - `test_posted_lock_reaches_sink`
  - `test_posted_power_suspend_reaches_sink`
  - `test_message_during_query_wins`
  - `test_cancel_stops_thread_within_timeout`
  - `test_thread_death_reports_unavailable_and_keeps_lock`
  - `test_lock_calls_lockworkstation_and_maps_failure`
  - `test_diagnose_lines`

**Checklist on the Latitude** (the user's `%APPDATA%\zerknij\config.yaml` with `display_usb.enabled: false` until W8; the daemon in a terminal with `uv run zerknij run` from the task worktree, `uv run zerknij watch session` in another):
1. Win+L → `locked` within 1 s (log timestamps); unlock → `active`.
2. Sleep and wake → `suspending` and/or `locked` before sleep; `locked` until sign-in; then `active`.
3. Sign out → the log ends with `logging_out` (or per LW3).
4. Switch user and back → `locked` while away; `active` after unlock.
5. `uv run zerknij action session.lock` → the screen locks; `locked` follows.
6. Daemon started while locked (started from a delayed command, then Win+L) → its first snapshot is `locked`.
7. `uv run zerknij doctor` → `blokada: WTS` ✔, "API daemona … wykrywanie blokady: wts=ok".

The board checks of #36 are in W8.

**Deep review probes:** run `test_session_logic.py` five times; check that `report_detection` and `after_loss` follow Linux exactly on start, loss and recovery; confirm no `set_inputs` call happens outside the loop thread.

- [ ] Live check LW1–LW8 with the user; record results; commit `docs(windows): live check results (W6)`
- [ ] Tests first, red
- [ ] Implement, full check green (Windows locally, Linux CI)
- [ ] Commit `feat(platform): session lock detection on Windows through WTS`
- [ ] Checklist on the Latitude; fixes committed as `fix(platform): …`

### Task W7: Autostart with Task Scheduler (#37)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/service_logic.py` (pure), `daemon/src/zerknij/platform/windows/service.py`; tests `daemon/tests/platform/windows/test_service_logic.py`, `test_service.py`
- Modify: `platform/windows/factory.py`, `tests/helpers/guards_windows.py` (Task Scheduler guard), `tests/helpers/platform_marks.py`

**Live check (first step; a probe task `ZerknijProbe` registered through pywin32 by a scratch script and deleted afterwards):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LS1 | Restart on failure: action `pythonw.exe -c "import sys; sys.exit(1)"` with RestartInterval `PT1M`, RestartCount 3; also an "End task" from Task Manager on a sleeping probe | 3 restarts a minute apart after a non-zero exit, then stop; History shows them | ask the user (e.g. a repetition trigger every minute with "ignore new instance", which retries without limit) |
| LS2 | Registering from a non-elevated terminal: logon trigger for the current user, `LogonType` interactive token, `RunLevel` LUA | succeeds | ask (the alternative, a Startup folder shortcut, loses the restart) |
| LS3 | `daemon\.venv\Scripts\pythonw.exe -X utf8 -c …` from the task: no console window, `sys.flags.utf8_mode == 1` | yes | ask |
| LS4 | Settings: `ExecutionTimeLimit` `PT0S` (no limit), `DisallowStartIfOnBatteries` and `StopIfGoingOnBatteries` false, `MultipleInstances` IgnoreNew: on battery the task starts and keeps running | yes | ask |
| LS5 | `Stop` then `Run` on an existing task restarts it; "End" terminates the process tree | yes | record (affects W12's LL2) |

**Interfaces:**
- `service_logic.py`:
  - `TASK_NAME = "Zerknij"` in the root folder.
  - `TaskSpec(executable: Path, arguments: str, working_dir: Path, user: str)` and `task_spec(executable: Path, user: str) -> TaskSpec`, with arguments `-X utf8 -m zerknij run` and `working_dir = executable.parent`.
  - Constants: `RESTART_INTERVAL = "PT1M"`, `RESTART_COUNT = 3`, `EXECUTION_TIME_LIMIT = "PT0S"`, `TASK_LOGON_INTERACTIVE_TOKEN = 3`, `TASK_RUNLEVEL_LUA = 0`, `TASK_INSTANCES_IGNORE_NEW = 2`, `TASK_CREATE_OR_UPDATE = 6`, `TASK_STATE` names (0 `nieznany`, 1 `wyłączone`, 2 `w kolejce`, 3 `gotowe`, 4 `działa`).
  - `check_detail(state: int | None, last_result: int) -> tuple[bool, str]`.
- `service.py`: `WindowsServiceInstaller(*, connect: Callable[[], Any] = <Dispatch("Schedule.Service") then Connect()>, user: Callable[[], str] = <DOMAIN\user of the process>)`.
  - `install(executable)`:
    - a missing executable raises `ServiceError` with the Linux text "Brak <executable>; uruchom najpierw `uv sync` w katalogu projektu";
    - it registers or updates the task per `TaskSpec` and the constants, stops a running instance and runs it;
    - it returns `["Zainstalowano zadanie Zerknij w Harmonogramie zadań i uruchomiono daemona"]`;
    - COM errors raise `ServiceError("Harmonogram zadań: błąd 0x<hresult:08x>")`.
  - `legacy_installed()` → False, `legacy_location()` → `""`, `retire_legacy()` → `[]`.
  - `diagnose()`: line `usługa (Harmonogram zadań)`:
    - ✔ "zadanie Zerknij: działa";
    - ✘ "zadanie Zerknij: <stan>, ostatni wynik 0x<wynik:08x>", with " (instalacja: zerknij install-service)" added when the task is `wyłączone`;
    - ✘ "brak zadania Zerknij (instalacja: zerknij install-service)";
    - ✘ "Harmonogram zadań niedostępny (0x<hresult:08x>)".
  - The log path is in the doctor's `logi` line (W2).
- Windows guard: `WindowsServiceInstaller.__init__.__kwdefaults__["connect"]` is replaced by a fake that fails the test.

**Acceptance tests:**
- `test_service_logic.py` (both OS):
  - `test_task_spec_runs_pythonw_with_utf8_mode`
  - `test_settings_constants`
  - `test_check_detail_running`
  - `test_check_detail_ready_with_result`
  - `test_check_detail_disabled_hint`
- `test_service.py` (`windows_only`, fake `Schedule.Service` object recording calls):
  - `test_install_registers_logon_task_with_settings`
  - `test_install_restarts_running_task`
  - `test_missing_executable`
  - `test_com_error_is_service_error_with_hresult`
  - `test_diagnose_running`
  - `test_diagnose_missing_task`
  - `test_diagnose_scheduler_unavailable`
  - `test_no_legacy_on_windows`

**Checklist on the Latitude** (#37: survives logoff/logon and reboot):
1. `uv run zerknij install-service` from the `feat/windows` checkout → report line; no console window; `doctor` shows `usługa (Harmonogram zadań)` ✔ and `logi` ✔.
2. Task Manager → End task on the daemon's `pythonw.exe` → restarted within about a minute (per LS1).
3. A broken config (the user sets an invalid `api.listen`) → three attempts, then stopped; `doctor` shows the last result `0x00000002`; config fixed and `install-service` again → running.
4. Sign out and in → running; reboot → running.
5. `Get-ScheduledTask Zerknij | Get-ScheduledTaskInfo` agrees with `doctor`.

- [ ] Live check LS1–LS5 with the user; record results; commit `docs(windows): live check results (W7)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): Task Scheduler service installer for Windows`
- [ ] Checklist on the Latitude; fixes committed

### Task W8: USB display over COM (#38), and #36 on the board (deep review)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/serial.py`; tests `daemon/tests/platform/windows/test_serial.py`
- Modify: `platform/windows/factory.py`, `tests/helpers/guards_windows.py` (`list_ports` default → empty), `platform/windows/serial_logic.py` (codes per LP3), `tests/helpers/platform_marks.py`

**Live check (first step; probes with pyserial from the worktree venv, daemon stopped):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LP1 | `list_ports.comports()`: the board's `device`, `vid` 0x303A, `pid` 0x1001, `serial_number`, `location`; the same COM number after a replug | as expected | `board_candidates` adapted to the fields present |
| LP2 | Opening with pyserial's defaults (DTR and RTS set in one `SetCommState`) and closing do not reset the board (no boot screen, uptime continues) | no reset | open with DTR and RTS set before `open()` to the state that leaves the board running; record it |
| LP3 | Error codes: port held by another program (a second probe), port of an unplugged board, unplug during read and during write | 5 → busy; 2 or 1167 → gone; read/write: 22, 31, 995 or 1167 → gone | table in `serial_logic.py` updated |
| LP4 | Throughput: 2 MiB written in 64 KiB chunks through the bridge; the board's pong stays in time (link log) | well within the link's limits | ask |

**Interfaces:** `WindowsSerialPorts(*, list_ports: Callable[[], list[Any]] = serial.tools.list_ports.comports, open_port: Callable[[str], BlockingPort] = <pyserial Serial per LP2, read timeout 0.1 s>)`.
- `candidates()` goes through `PortInfo` and `board_candidates`.
- `open(path)` opens in a thread and wraps the port in `ThreadedSerialPort`; errors map through `open_error`.
- `looks_like_port` comes from the logic module; `diagnose()` returns `[]` (no ModemManager or udev on Windows).

**Requirements:** the link (`usblink/`) is unchanged; the deep review checks that the privacy gate's synchronous `write` holds with the bridge; no board data in logs.

**Acceptance tests (`test_serial.py`, `windows_only`, fakes for `list_ports` and `open_port`):**
- `test_candidates_from_comports`
- `test_open_wraps_in_bridge`
- `test_open_access_denied_is_busy`
- `test_open_missing_is_gone`
- `test_diagnose_is_empty`
- `test_guard_blocks_real_comports_by_default`

**Checklist on the Latitude:**
1. `display_usb.enabled: true` (the user edits the config), service restarted → the board shows live data; `doctor` "ekran USB" ✔ with `COMn` and the firmware version (compared with `main`; unknown → ask).
2. Replug → reconnects within the scan interval.
3. Port held by another program (`uv run python -m serial.tools.miniterm COMn` started while the service is stopped, then the service started) → `doctor` shows the busy problem; closing miniterm → connects.
4. **#36 on the board:** Win+L → the board's content disappears immediately; unlock → content back. Sleep → gone before sleep (or with the lock); after wake still hidden until sign-in. Sign out → the board loses content immediately (lock screen or disconnected). Switch user → gone; switch back and unlock → back.
5. `schtasks /End /TN Zerknij` (or Ctrl+C on a console run) → the board shows disconnected within the link timeout; `schtasks /Run /TN Zerknij` → back.

**Deep review probes:** run the bridge tests 20 times on the Windows runner (CI rerun) and locally; read the adapter for any path where `write` awaits; check that `close()` on unplug does not hang the daemon's stop budget.

- [ ] Live check LP1–LP4 with the user; record results; commit `docs(windows): live check results (W8)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): ESP display over COM ports on Windows`
- [ ] Checklist on the Latitude (including #36 on the board); fixes committed

### Task W9: System stats (#39)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/stats.py`; tests `daemon/tests/platform/windows/test_stats.py`
- Modify: `platform/windows/factory.py`, `platform/windows/stats_logic.py` (interface prefixes per LT2), `tests/helpers/platform_marks.py`

**Live check (first step):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LT1 | Temperature without admin rights: `Get-CimInstance -Namespace root/wmi MSAcpi_ThermalZoneTemperature` from a non-elevated PowerShell; `psutil` has no `sensors_temperatures` on Windows | access denied or no data | temperature stays `null` (spec); record only |
| LT2 | `psutil.net_io_counters(pernic=True)` names on the Latitude (Wi-Fi, Ethernet, Bluetooth, vEthernet, Loopback …) | — | `IGNORED_INTERFACE_PREFIXES` extended with the virtual ones seen |
| LT3 | System drive (`SystemDrive`) and `psutil.disk_usage` | `C:\` | — |
| LT4 | Cost of one `read()` (processes included) every 2 s: the daemon's CPU in Task Manager | under 2 % | ask |

**Interfaces:** `WindowsSystemStats(*, psutil_module: Any = psutil, disk_path: Path = <SystemDrive>\)`.
- `read()` uses `cpu_times()`, `virtual_memory()`, `swap_memory()`, `disk_usage`, `net_io_counters(pernic=True)` and `process_iter(["pid", "name", "create_time", "cpu_times", "memory_info"])`, skipping `NoSuchProcess` and `AccessDenied`, converted through `stats_logic`.
- `celsius=None`, `sensor=None`. A CPU or memory failure raises `StatsError("statystyki: błąd psutil (<ExceptionClass>)")`; other parts are `None` or empty on error.
- `describe()` goes through `stats_logic.describe`.

**Requirements:** the Computer screen already handles `temperature: null` ("Brak czujnika temperatury"; `display/tests/test_scr_system.c`, `test_proto.c`); no display change. Process names never reach logs (as on Linux).

**Acceptance tests (`windows_only`, fake psutil module):**
- `test_read_maps_cpu_memory_disk_net`
- `test_processes_skip_access_denied`
- `test_temperature_is_none`
- `test_cpu_failure_is_stats_error`
- `test_describe_line`

**Checklist on the Latitude** (#39): the Computer screen shows CPU, memory, network and disk that agree with Task Manager, and the "Brak czujnika temperatury" card; the top processes are plausible; `doctor` "statystyki komputera" ✔.

- [ ] Live check LT1–LT4; record results; commit `docs(windows): live check results (W9)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): system stats on Windows through psutil`
- [ ] Checklist on the Latitude; fixes committed

### Task W10: Media and cover art (#40)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/media.py`; tests `daemon/tests/platform/windows/test_media.py`
- Modify: `platform/windows/factory.py`, `platform/windows/media_logic.py` (per LM1), `tests/helpers/platform_marks.py`

**Live check (first step; a probe printing only app ids, status codes, the content type and the size of the thumbnail):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LM1 | Spotify's `source_app_user_model_id` (installer or Store per W0); events on track change and play/pause | `Spotify.exe` or `SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify`; events within 1 s | `matches_player` extended to the recorded form |
| LM2 | Thumbnail: `open_read_async` content type and size | `image/jpeg` or `image/png`, under 2 MiB | another type: art missing (the route's 502), record |
| LM3 | `try_toggle_play_pause_async`, `try_skip_next_async`, `try_skip_previous_async` return True | yes | ask |
| LM4 | pywinrt and comtypes (pycaw) in one process: the media adapter on the loop thread, pycaw on its own thread (W11) | both work | ask |

**Interfaces:** `WindowsMediaControl(*, request_manager: Callable[[], Awaitable[Any]] = <GlobalSystemMediaTransportControlsSessionManager.request_async>)`.
- `watch(player, sink)`:
  - it gets the manager and subscribes to `sessions_changed`;
  - it picks the session with `pick_session` and subscribes to `media_properties_changed` and `playback_info_changed`; WinRT handlers run on pool threads and hop to the loop with `call_soon_threadsafe`;
  - on each change it reads the properties and playback info and the thumbnail bytes (cap `ART_READ_MAX = 2 * 1024 * 1024`), keeps the last `(art_id, bytes, content_type)`, and reports `(status, track)`, or `None` when no session matches;
  - failures raise `MediaError("SMTC: <ExceptionClass>")`.
- `command(player, command)` uses `COMMAND_METHODS`; False raises `MediaError("SMTC: odtwarzacz odrzucił polecenie")`.
- `player_running(player)`: whether any session matches.
- `art(art_url)`: the held bytes for the current id; otherwise `MediaError("Okładka: nieaktualna")`.

**Requirements:** titles, artists and albums are never logged or put into messages; events from other players (Chrome, Edge) never reach `sink`.

**Acceptance tests (`windows_only`, a fake manager and fake sessions with fake async operations):**
- `test_watch_reports_initial_and_changes`
- `test_other_players_ignored`
- `test_no_session_reports_none`
- `test_thumbnail_becomes_local_art`
- `test_art_returns_current_bytes_only`
- `test_commands_map_and_rejection`
- `test_handler_from_other_thread_reaches_loop`
- `test_player_running`

**Checklist on the Latitude** (#40):
1. Spotify plays → the Music screen shows title, artist and cover.
2. Play/pause, next and previous from the board work.
3. A track change shows within 1 s.
4. Spotify closed → "not running".
5. YouTube playing in Chrome is ignored.
6. Win+L → content hidden.

- [ ] Live check LM1–LM4; record results; commit `docs(windows): live check results (W10)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): media control and cover art on Windows through SMTC`
- [ ] Checklist on the Latitude; fixes committed

### Task W11: Microphone (#41)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/microphone.py`; tests `daemon/tests/platform/windows/test_microphone.py`
- Modify: `platform/windows/factory.py`, `tests/helpers/platform_marks.py`

**Live check (first step):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LMic1 | Default capture endpoint: friendly name, `GetMute`/`SetMute`; `AudioEndpointVolumeCallback` fires on mute from Windows Settings and from the keyboard's mic key; `MMNotificationClient.on_default_device_changed` fires when a headset is plugged | as expected | missing notification: ask |
| LMic2 | `sys.coinit_flags = 0` (MTA) before the first `import comtypes`, pycaw used from a dedicated thread | works with the media adapter running | ask |

**Interfaces:** `WindowsMicrophone(*, endpoint_factory: Callable[[], Any] = <pycaw default capture endpoint>)`.
- A dedicated COM thread owns the endpoint and serves requests from a queue; `sys.coinit_flags` is set to MTA in the module before comtypes is imported.
- `default_source()` returns the friendly name; `is_muted()`; `set_muted(value | "toggle")`.
- `changes()` registers the mute callback and the default-device client and yields once per burst (events within 50 ms coalesce). A default-device change re-acquires the endpoint and re-registers.
- Errors raise `MicrophoneError("Mikrofon: brak urządzenia")` or `MicrophoneError("Mikrofon: <ExceptionClass>")`.

**Acceptance tests (`windows_only`, a fake endpoint object; the thread is real):**
- `test_default_source_name`
- `test_mute_unmute_toggle`
- `test_changes_yield_once_per_burst`
- `test_default_device_change_reacquires`
- `test_no_device_error`
- `test_context_exit_unregisters`

**Checklist on the Latitude** (#41): the board's mic toggle mutes (Settings → Sound shows it); muting from Windows updates the board within 1 s; plugging a headset follows the new default device; `doctor` mic line ✔.

- [ ] Live check LMic1–LMic2; record results; commit `docs(windows): live check results (W11)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): microphone mute on Windows through Core Audio`
- [ ] Checklist on the Latitude; fixes committed

### Task W12: App launcher and URL opener (#42)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/launcher.py`; tests `daemon/tests/platform/windows/test_launcher.py`
- Modify: `platform/windows/factory.py`, `tests/helpers/platform_marks.py`

**Live check (first step):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LL1 | App Paths: `chrome.exe` under HKCU or HKLM `SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths`, `msedge.exe` | Chrome under HKLM | lookup order adapted |
| LL2 | A program started with `DETACHED_PROCESS \| CREATE_NEW_PROCESS_GROUP` from the daemon running as the task survives `schtasks /End /TN Zerknij` and a crash (Task Manager) | survives | add `CREATE_BREAKAWAY_FROM_JOB`; if the job forbids breakaway: ask |
| LL3 | `psutil` process names and usernames for the user's Spotify, KeePass, Chrome | `Spotify.exe` etc., username `DOMAIN\user` | — |

**Interfaces:** `WindowsLauncher(*, popen: Callable[..., Any] = subprocess.Popen, processes: Callable[..., Iterable[Any]] = psutil.process_iter, read_registry: Callable[[str, str], str | None] = <winreg App Paths reader>)`.
- `launch(argv, env, login_shell)`:
  - `argv[0]` is resolved with `shutil.which` (`PATH`, `PATHEXT`); not found raises `LaunchError("Nie znaleziono programu <name> w PATH")`.
  - A `.cmd`/`.bat` starts through `cmd.exe /c`, and only when `cmd_safe(args)`; otherwise `LaunchError("Program <name>: argument niedozwolony dla skryptu .cmd")`.
  - Flags per LL2; standard streams `DEVNULL`; `env` added to the daemon's environment; `login_shell` ignored (Windows has no login shell).
  - It waits `LAUNCH_CHECK_S = 0.5` for an early exit: a non-zero code raises `LaunchError("Program <name> zakończył się kodem <code> zaraz po uruchomieniu")` (the Linux text). The process is never killed afterwards.
- `is_running(name)`: the current user's processes compared with `same_process`; failures raise `ProcessCheckError("psutil: <ExceptionClass>")`.
- `process_names()`: the user's process names without `.exe`.
- `service_path()`: machine `Path`, then user `Path` from the registry, expanded, through `merge_path` (what a task started at logon gets).
- `program_problem(program, path)`: `shutil.which(program, path=path)` gives `None` → "<program>: nie ma w PATH".
- `browser_command()`: App Paths through `pick_browser`.

**Acceptance tests (`windows_only`):**
- `test_launch_detached_sys_executable_child_outlives_the_call` (a `sys.executable` child)
- `test_program_not_found`
- `test_early_exit_code`
- `test_cmd_file_through_cmd_and_metacharacters_refused` (a `.cmd` written to `tmp_path` that echoes; `cmd.exe` is the only real program here)
- `test_is_running_case_insensitive_without_exe` (fake process list)
- `test_process_names_of_current_user_only`
- `test_service_path_from_registry` (fake reader)
- `test_browser_command_chrome_then_edge`
- `test_program_problem`

**Checklist on the Latitude** (#42):
1. A macro `launch` step (Spotify by full path, `skip_if_running: spotify`) starts Spotify detached; a second run skips it; Spotify survives `schtasks /End /TN Zerknij`.
2. A Jira or Meet link from the board opens in Chrome.
3. `doctor` macro program checks pass.

- [ ] Live check LL1–LL3; record results; commit `docs(windows): live check results (W12)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): app launcher and browser lookup on Windows`
- [ ] Checklist on the Latitude; fixes committed

### Task W13: Windows Terminal tabs (#43, terminal step)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/windows/terminal_logic.py` (pure), `daemon/src/zerknij/platform/windows/terminal.py`; tests `daemon/tests/platform/windows/test_terminal_logic.py`, `test_terminal.py`
- Modify: `platform/windows/factory.py` (terminal through the launcher in use, as `linux_platform` does), `daemon/src/zerknij/platform/terminal.py` (docstring: on Windows the most recent window), `tests/helpers/platform_marks.py`

**Live check (first step; a test macro in the user's config):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LWT1 | `wt.exe -w 0 new-tab --title <t> -d <cwd> powershell -NoExit -Command "$env:ZERKNIJ_TAB='m/0/0'; <command>" ; new-tab …` launched through `WindowsLauncher`: does wt split at the `;` inside the `-Command` argument? Polish characters and double quotes in the command; does the title persist? | needs `\;` inside the argument; the title is replaced by PowerShell | `\;` escaping; `--suppressApplicationTitle` to keep the title; if quoting still breaks: `-EncodedCommand` (UTF-16LE base64) with `markers_in` decoding it |
| LWT2 | The tab's `powershell.exe`: its parent (`WindowsTerminal.exe` or `OpenConsole.exe`) and its `cmdline()` through psutil | the marker statement verbatim in the command line | marker parsing adapted; parent check dropped if the parent varies |
| LWT3 | `wt.exe` (App Execution Alias in `%LOCALAPPDATA%\Microsoft\WindowsApps`) found and started from the daemon running as the task | yes | ask |

**Interfaces:**
- `terminal_logic.py`:
  - `MARKER_VARIABLE = "ZERKNIJ_TAB"`.
  - `marker_statement(marker: str) -> str` gives `$env:ZERKNIJ_TAB='<marker>'`; the marker must match `[A-Za-z0-9_./-]+`, otherwise `ValueError`.
  - `tab_argv(tab: TerminalTabSpec, marker: str) -> list[str]` builds the `powershell -NoExit -Command "<marker statement>; <command>"` part (just the marker statement without a command).
  - `wt_argv(tabs: Sequence[tuple[TerminalTabSpec, str]]) -> list[str]` builds `wt.exe -w 0 new-tab --title <cwd name> -d <cwd> <tab argv>`, with the tabs joined by `;` tokens and escaping per LWT1; no tabs → `ValueError`.
  - `markers_in(cmdline: Sequence[str], prefix: str) -> str | None`.
- `terminal.py`: `WindowsTerminal(launcher: AppLauncher, *, processes: Callable[..., Iterable[Any]] = psutil.process_iter)`.
  - `program = "wt.exe"`.
  - `open_tabs` launches `wt_argv(tabs)` through the launcher.
  - `running_markers(prefix)` collects markers from the current user's `powershell.exe` processes (parent per LWT2); a failed search raises `OSError`.

**Acceptance tests:**
- `test_terminal_logic.py` (both OS):
  - `test_marker_statement_and_validation`
  - `test_tab_argv_with_and_without_command`
  - `test_wt_argv_order_titles_and_separators`
  - `test_semicolons_and_polish_characters_survive` (per LWT1)
  - `test_markers_in_finds_prefix_only`
- `test_terminal.py` (`windows_only`, fake launcher and fake process list):
  - `test_open_tabs_launches_wt_argv`
  - `test_running_markers_only_from_tab_shells`

**Checklist on the Latitude** (#43, terminal):
1. A macro with two tabs (one runs `git status`, one `Write-Output 'zażółć'`) opens both tabs in Windows Terminal.
2. Running it again opens nothing new.
3. After closing one tab, a rerun opens only that one.
4. `doctor` macro check finds `wt.exe`.

- [ ] Live check LWT1–LWT3; record results; commit `docs(windows): live check results (W13)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): Windows Terminal tabs for terminal macro steps`
- [ ] Checklist on the Latitude; fixes committed

### Task W14: Claude module on Windows (#44)

**Runs on:** Latitude/Windows.

**Files:**
- Create: `daemon/src/zerknij/platform/hook_script.py`, `platform/linux/hook_script.py`, `platform/windows/hook_script.py` (pure); tests `daemon/tests/platform/test_hook_script.py`, `daemon/tests/platform/windows/test_hook_script.py`
- Modify: `daemon/src/zerknij/paths.py` (`claude_hook_script`), `modules/claude/hooks.py` (delegation), `modules/claude/checks.py` (`curl` check through `required_programs`), `modules/claude/config.py` (`_default_ccusage_command`), `platform/paths.py`, `platform/linux/paths.py`, `platform/windows/paths.py` (`ccusage_command`), `tests/helpers/platform_marks.py`

**Live check (first step; the user's Claude Code on the Latitude; a probe hook registered in a scratch copy of the settings via `CLAUDE_CONFIG_DIR`):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LC1 | Which shell Claude Code on Windows uses for hook commands; `powershell -NoProfile -ExecutionPolicy Bypass -File "C:/…/claude-hook.ps1"` (forward slashes, double quotes) runs; a prompt with Polish characters reaches a local probe server byte for byte; latency of one hook | Git Bash or cmd, both accept the form; under 1 s | quoting adapted to the shell; over 1 s typical: ask |
| LC2 | `%USERPROFILE%\.claude\.credentials.json` exists after login (existence only) | yes | ask |
| LC3 | `node "$env:APPDATA\npm\node_modules\ccusage\src\cli.js" claude daily --json` works from `powershell -NoProfile` with the task's `PATH` | yes | the recorded entry path; or `npx.cmd ccusage` through the launcher rules |
| LC4 | `-ExecutionPolicy Bypass` works under the machine's policy (`Get-ExecutionPolicy -List`) | yes | ask |

**Interfaces:**
- `platform/hook_script.py` (dispatch like `platform/paths.py`):
  - `script_name(stem: str) -> str`: `<stem>.sh` on Linux, `<stem>.ps1` on Windows.
  - `forwarder_script(token_file: Path, url: str, *, braces_for: str | None = None) -> str`.
  - `hook_command(script: Path, *args: str) -> str`.
  - `required_programs() -> tuple[str, ...]`: `("curl",)` on Linux, `()` on Windows.
- Linux backend: today's `hook_script` text and `hook_command` (`shlex.quote`) moved byte for byte; with `braces_for` it prints `{}` when its first argument equals it (the Codex script).
- Windows backend (pure text building, tested on both):
  - The PowerShell script reads stdin as UTF-8 bytes and POSTs them unchanged to `url` with `Authorization: Bearer <token read from token_file>` and `Content-Type: application/json`, without a proxy and with a 1 s timeout.
  - It swallows every error, prints `{}` when `$args[0]` equals `braces_for`, and always exits 0.
  - The command is `powershell -NoProfile -ExecutionPolicy Bypass -File "<script, forward slashes>"` plus the arguments, as LC1 settles.
- `paths.claude_hook_script()` is `config_dir() / hook_script.script_name("claude-hook")`, so Linux stays `claude-hook.sh`.
- `claude/hooks.py` keeps its public names and signatures (`hook_script`, `hook_command`, …) and delegates.
- `platform.paths.ccusage_command() -> list[str]`: Linux is today's nvm pair moved unchanged from `claude/config.py`; Windows is `["node", "<APPDATA>\\npm\\node_modules\\ccusage\\src\\cli.js"]` per LC3. `ClaudeConfig.ccusage_command` defaults to it. The credentials path needs no change (`paths.claude_dir()` follows `Path.home()`).

**Acceptance tests:**
- `tests/platform/test_hook_script.py`:
  - `test_linux_script_bytes_unchanged` (equal to the expected text in the existing hooks tests)
  - `test_linux_command_unchanged`
  - `test_windows_script_text_shape` (both OS: token file, URL, no proxy, timeout, exit 0)
  - `test_windows_command_quoting_with_spaces`
- `tests/platform/windows/test_hook_script.py` (`windows_only`; the real `powershell.exe` runs the generated script against a local aiohttp server on `127.0.0.1:0`, the only real program here):
  - `test_script_posts_body_bytes_unchanged` (Polish characters)
  - `test_script_sends_token_header`
  - `test_script_exits_zero_when_daemon_down`
  - `test_script_prints_braces_only_for_named_event`
- `tests/platform/test_paths.py`: `test_ccusage_command_linux_unchanged`, `test_ccusage_command_windows` (both OS through the Windows backend).

**Checklist on the Latitude** (#44: the Agents screen shows Claude data from Windows):
1. `uv run zerknij claude-hooks install` → backup of `%USERPROFILE%\.claude\settings.json` and the entries.
2. A Claude Code session shows on the board; a permission prompt shows "needs input".
3. Limits and ccusage stats show on the Agents screen.
4. `doctor` claude lines ✔.

- [x] Live check LC1–LC4; record results; commit `docs(windows): live check results (W14)`
- [x] Tests first, red
- [x] Implement, full check green
- [x] Commit `feat(claude): hooks, credentials and ccusage on Windows`
- [x] Checklist on the Latitude; fixes committed

### Task W15: Codex on Windows

**Runs on:** Latitude/Windows. **Requires** the Codex plan (`2026-10-19-codex.md`) merged to `main` (its F1) and merged into `feat/windows`. It builds on its D1 (`core/hook_files.py`), D2 (`codex_command`), D4 (`watcher.py`) and D5 (`codex/hooks.py`).

**Files:**
- Modify: `modules/codex/hooks.py` (script, command and entry fields through `platform/hook_script.py`), `platform/hook_script.py` and its backends (`entry_fields`), `paths.py` (`codex_hook_script` through `script_name`), `modules/codex/watcher.py` and `__init__.py` or `checks.py` (per LX2), `tests/helpers/guards_windows.py` (`codex` guarded), tests in `tests/modules/codex/`, `tests/helpers/platform_marks.py`

**Live check (first step; the user's Codex on the Latitude):**

| # | Check | Expected (spec) | Fallback |
|---|---|---|---|
| LX1 | `hooks.json` entries with `command_windows`: does Codex on Windows run it; must `command` also be present, and what does Codex do with it on Windows? | `command_windows` runs | the PowerShell command goes into `command` |
| LX2 | Codex daemon on Windows: what replaces `<codex_home>/app-server-control/app-server-control.sock` (AF_UNIX file or named pipe), and does aiohttp's `NamedPipeConnector` speak WebSocket to it? | to be verified (spec) | named pipe that works: the watcher uses `NamedPipeConnector` on Windows; anything else: no watcher on Windows, hooks only (allowed by the Codex spec); doctor `codex: demon` ✔ "pominięto: na Windows tylko hooki" |
| LX3 | The `codex_command` that works under the task's `PATH`: the native `codex.exe` from `@openai/codex-win32-x64` or `node …\@openai\codex\bin\codex.js` | one of them | record; the user puts it in the config |
| LX4 | `codex app-server` over stdio from the daemon: `kill_group` leaves no `codex.exe` behind | yes | ask |

**Interfaces:**
- `platform/hook_script.py`: `entry_fields(command: str) -> dict[str, str]`, `{"command": command}` on Linux and, per LX1, `{"command_windows": command}` (plus `command`) on Windows. The Codex "is ours" check compares the field that this OS uses.
- `paths.codex_hook_script()` is `config_dir() / hook_script.script_name("codex-hook")`.
- The Codex script is `forwarder_script(…, braces_for="Stop")`.
- The watcher connector choice per LX2 goes into a neutral function in `platform/` (named in the live check results if it is needed), never a `sys.platform` branch in the module.

**Acceptance tests:**
- Codex tests unchanged on Linux.
- `windows_only`: `test_codex_install_writes_windows_entries`, `test_codex_is_ours_on_windows`, plus per LX2 either `test_watcher_over_named_pipe` (fake pipe server) or `test_watcher_skipped_on_windows_with_doctor_line`.
- The Unix-socket tests get `linux_only`.

**Checklist on the Latitude:** `uv run zerknij codex-hooks install` and trust in `/hooks`; a Codex session shows on the Agents screen; a question shows "needs input" (through the hooks, and the daemon socket if LX2 allowed it); `doctor` Codex lines.

- [x] Live check LX1–LX4; record results; commit `docs(windows): live check results (W15)`
- [x] Tests first, red
- [x] Implement, full check green
- [x] Commit `feat(codex): hooks and app-server on Windows`
- [x] Checklist on the Latitude; fixes committed

### Task W16: Extensions and macros end to end (#45, #43); Windows docs

**Runs on:** Latitude/Windows.

**Files:**
- Modify: `daemon/docs/setup.md` (a "Windows 11" section), `daemon/docs/verification.md` (a "Windows 11" section), `daemon/config.example.yaml` (commented Windows examples, if needed), root `CLAUDE.md`, `daemon/CLAUDE.md` (project decisions: Windows lock detection; tests on Windows), `tests/helpers/platform_marks.py`

**Requirements:**
- `docs/setup.md` "Windows 11", one section with the exact commands:
  - requirements (W0);
  - checkout outside OneDrive, `uv sync`;
  - config and secrets in `%APPDATA%\zerknij\`, state and logs in `%LOCALAPPDATA%\zerknij\`;
  - owner-only files and the `icacls` fix from `doctor`;
  - `uv run zerknij install-service`, the task's behaviour (restart after failure, bad config stops after 3 attempts), logs;
  - sign-in after sleep (per W6's LW2);
  - the board (COM port, no driver, the busy case);
  - media (Spotify), microphone, macros (PowerShell commands, `launch` with full paths, Windows Terminal), standup (`git` on `PATH`);
  - Claude (`claude-hooks install`, ccusage), Codex (per W15);
  - Chrome and Edge loading `extensions\chrome` unpacked;
  - Thunderbird: packing the XPI in PowerShell, where `*` is not expanded for native programs. The command is `uv run python -m zipfile -c ..\..\dist\zerknij-thunderbird.xpi (Get-ChildItem -Name)` run in `extensions\thunderbird`, after the same `git status --short --ignored` check.
  - Discord unavailable (per W17);
  - troubleshooting.
- `docs/verification.md` "Windows 11": the checklists of W6–W16 with their results on the Latitude.

**Checklist on the Latitude** (#45, #43):
1. Chrome and Edge with the extension: messenger counters, Meet join and the "Dołącz" flow as on Linux.
2. Thunderbird with the packed XPI: mail counters.
3. The Communication screen works.
4. Macros on the board: `launch`, `terminal`, `browser.tabs`, `session.lock` (an `action` step), `standup` (`git` on Windows, Polish author names correct); the macro board.
5. `doctor` without ✘ except modules the user left without a section.

- [ ] Checklist on the Latitude; fixes committed as `fix(…): …`
- [ ] Docs written, full check green
- [ ] Commit `docs: daemon on Windows setup and verification`

### Task W17: Discord research (#46, user)

**Runs on:** Latitude/Windows.

**Files:** `daemon/tests/platform/windows/test_factory.py` (Outcome A), `daemon/tests/core/test_loader.py` (if it lacks the case), this plan's results section

**Live check:**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LD1 | `uv run --no-project --with winrt-runtime --with winrt-Windows.UI.Notifications.Management --with winrt-Windows.UI.Notifications python -I probe.py`: `UserNotificationListener.current`, `get_access_status()`, `request_access_async()` from an unpackaged process | fails: no package identity or capability (Microsoft's docs require the capability in an app manifest) | — |

**Outcome A (expected):**
- `windows_platform()` keeps `notifications=None`.
- With a `discord` section, `doctor` shows `moduł discord` ✘ "Wymaga NotificationMonitor, niedostępne na tej platformie" (the loader's existing text); W16's setup section explains the limitation.
- Tests: `test_windows_platform_has_no_notification_monitor` (`windows_only`), and in `tests/core/test_loader.py` the reason for a fake platform without `NotificationMonitor`, if not already covered.

**Outcome B (works without packaging):** stop and ask the user; a monitor built on `UserNotificationListener` needs its own design (its inputs differ from the DBus ones).

- [x] Live check LD1 with the user; record results; commit `docs(windows): Discord research results (W17)`
- [x] Outcome A: tests and the docs line; full check green; commit `test(platform): no notification monitor on Windows`

### Task W18: Merge and verify

**Runs on:** pc30/Linux and Latitude/Windows (the user for the last steps).

- [ ] `tests/test_platform_marks.py::test_nothing_pending_on_windows`: `WINDOWS_PENDING == {}` and no `windows-pending:` marker under `src/`. Full check green on pc30; both workflows green on `feat/windows`.
- [ ] `feat/windows` up to date with `main`; then on `main`: `git merge --ff-only feat/windows` (rebase `feat/windows` first if `main` moved), `git push`; both workflows green on `main` (#47's done-when).
- [ ] pc30: in the main checkout `uv sync`, `uv run zerknij install-service`; `doctor` unchanged from before the merge.
- [ ] Latitude: in the main checkout `git switch main`, `git pull`, `uv sync`, `uv run zerknij install-service` (the task now runs from the main checkout); `doctor` without ✘ (except a configured `discord`); the board shows data.
- [ ] Close #35–#47, then #34, each with a comment pointing to this plan (`gh issue close <n> --comment …`). Set each item's Status to Done in the GitHub Project "Road to public" (user Dudeldel, project nr 2) with `gh api graphql` (`gh project` is unavailable):
  - read the project's id, its "Status" single-select field id and the "Done" option id;
  - read each issue's project item id (its `projectItems`);
  - run the `updateProjectV2ItemFieldValue` mutation.
- [ ] Tell the user what remains on each machine (nothing, if the steps above passed) and remove the merged worktrees (branches stay).

## Live check results

Appended by W0 and by each Latitude task (W6–W17): per check, the outcome and the fallback chosen.

### W0: setup notes

The plan's Latitude is not available. The Windows tasks run on a desktop PC (`DESKTOP-CVPD676`), the only machine; the pc30/Linux tasks W1–W5 ran there too, with the Linux half checked by the `daemon` CI job.

- Windows 11 Home 25H2, build 26200.9711 (the registry's `ProductName` still says "Windows 10 Home"); Microsoft account.
- `powercfg /a`: Standby (S3), Hibernate, Hybrid Sleep, Fast Startup; no Modern Standby (S0 Low Power Idle).
- Sign-in after sleep ("If you've been away…"): required; Windows locks the session before sleep (W6, LW2).
- Git for Windows 2.44.0, uv 0.13.4, Python 3.12.15 (uv-managed); checkout at `C:\Users\HARDPC\Desktop\zerknij`, not OneDrive-synced.
- Chrome and Thunderbird installed (App Paths), Edge preinstalled; Spotify is the Microsoft Store version (`SpotifyAB.SpotifyMusic_zpdnekdrzrea0`); Windows Terminal 1.24.12741.0.
- Missing: Node.js and ccusage (needed by W14), Codex CLI (W15), the board on USB (W8 and #36 on the board).

#### The Latitude (from 2026-10-31)

The Latitude 5420 (`DESKTOP-GQ2VCJ5`) joined on 2026-10-31 with the board; W8 and the later Latitude tasks run there, in the worktree `.worktrees/windows` (checked out with `core.autocrlf=false`).

- Windows 11 Enterprise 24H2, build 26100.9457 (the registry's `ProductName` says "Windows 10 Enterprise"); local account.
- `powercfg /a`: **Standby (S0 Low Power Idle) Network Connected**, i.e. Modern Standby, plus Hibernate and Fast Startup; no S3. W6's sleep checks (LW2, LW7) ran on S3, so sleep on this machine is checked again at the W8 checklist (#36 on the board).
- `HKCU\Control Panel\Desktop\DelayLockInterval` is 900, which is probably the "If you've been away…" setting at 15 minutes; to be confirmed by the user in Settings at the W8 checklist (a short sleep may then not require a sign-in).
- Git for Windows 2.52.0 (`git config --global` set to the repository's author), uv 0.13.6, Node.js 26.13.0 with `ccusage` (npm global), GitHub CLI logged in; installed on 2026-10-31.
- Chrome installed for the user alone (App Paths under HKCU, `%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe`), Edge under HKLM; Spotify is the desktop installer version (`%APPDATA%\Spotify\Spotify.exe`, SMTC app id `Spotify.exe`).
- Missing: Thunderbird (W16), Windows Terminal (no package, no `wt.exe` alias; W13's checklist), Codex CLI (W15).
- The board: `USB\VID_303A&PID_1001&MI_00`, `COM5`. Two more serial ports, `COM3` and `COM4`, belong to an Intel device `8087:0ACA` (the built-in WWAN modem).

### W6: session lock detection

Probe: a hidden top-level window (`WS_OVERLAPPED`, pywin32) registered with `WTSRegisterSessionNotification(NOTIFY_FOR_THIS_SESSION)`, run with the worktree venv's `pythonw.exe`, plus a poller of `WTSSessionInfoEx` every 5 s. Logs held only codes and timestamps.

| # | Outcome | Fallback |
|---|---|---|
| LW1 | Win+L: `WTS_SESSION_LOCK` 0x7 at the lock, `WTS_SESSION_UNLOCK` 0x8 at the unlock, `lParam` = session id. | none |
| LW2 | S3 sleep: `WTS_SESSION_LOCK`, then `PBT_APMSUSPEND` 86 ms later; on wake `PBT_APMRESUMESUSPEND` and `PBT_APMRESUMEAUTOMATIC` within 30 ms, `WTS_SESSION_UNLOCK` after sign-in. | none |
| LW3 | Run at checklist item 3. The `pythonw.exe` probe window got `WM_QUERYENDSESSION` (wParam 0, `lParam` `ENDSESSION_LOGOFF`) 6 s before Winlogon logged the logoff; neither `WM_ENDSESSION` nor `WTS_SESSION_LOGOFF` was logged before the process ended. The daemon run from a terminal ended without publishing `logging_out` (the terminal closes first). | `WM_QUERYENDSESSION` → `shutting_down=True` (reversible: `WM_ENDSESSION` FALSE clears it); `WM_ENDSESSION` TRUE → `logged_out` with `ENDSESSION_LOGOFF`, otherwise `shutting_down`; `WTS_SESSION_LOGOFF` → `logged_out`. The window procedure waits (bounded) until the loop has applied these changes before it returns. |
| LW4 | Not run: no second account on this machine. | `WTS_CONSOLE_DISCONNECT` → `session_locked=True` (fail-closed; only `UNLOCK` clears it). |
| LW5 | `SessionFlags` = 1 (`WTS_SESSIONSTATE_UNLOCK`) while unlocked, 0 (`WTS_SESSIONSTATE_LOCK`) while locked, including a query started 25 s after the lock and a listener started while already locked; the poller switched within one 5 s sample of each event. | none |
| LW6 | `LockWorkStation()` from `pythonw.exe` returned 1 and `WTS_SESSION_LOCK` followed 37 ms later. | none |
| LW7 | `time.get_clock_info("monotonic").implementation` is `GetTickCount64()`; across a 73.748 s S3 sleep (checklist item 2) `time.monotonic()` advanced 73.750 s. | none; `time.monotonic()` stays |
| LW8 | The probe window, started at 16:36, still received every event at 19:17–19:34, after two sleeps. | none |

### W7: autostart with Task Scheduler

Probe: a task `ZerknijProbe` in the root folder, registered by a scratch script through pywin32 (`Schedule.Service`) from a non-elevated shell and deleted afterwards; actions ran `daemon\.venv\Scripts\pythonw.exe -X utf8 <probe>`. The probes logged only start times, pids and codes. The Task Scheduler history log (`Microsoft-Windows-TaskScheduler/Operational`) is disabled on this machine and enabling it needs elevation, so the evidence is the probes' own start logs and `LastRunTime`, `LastTaskResult`, `State`.

| # | Outcome | Fallback |
|---|---|---|
| LS1 | **Not as expected: Task Scheduler does not restart a task whose process ended with a failure exit code.** With `RestartInterval` `PT1M` and `RestartCount` 3, the action `pythonw.exe -X utf8 fail_probe.py` (exit code 1) ran once and was not restarted in 7 minutes (`LastTaskResult` 1, `State` 3). The same with a 10 s delay before the exit, started by a one-shot time trigger instead of `Run`; with exit code 0xC0000005 (`LastTaskResult` -1); and for "End task" on a sleeping probe (`Stop-Process -Force` on its `pythonw.exe`: `LastTaskResult` -1, no restart in 2.5 min). The restart setting did work for a task that failed to start (action path to a missing exe: `LastTaskResult` 0x80070002, second attempt 61 s later). So the setting covers launch failures only. | ask the user (the plan's: a repetition trigger every minute with "ignore new instance", which retries without limit; the task keeps `MultipleInstances` IgnoreNew) |
| LS2 | Registered from a non-elevated shell (`net session` refused): logon trigger (type 9, `UserId` `DESKTOP-CVPD676\HARDPC`), `LogonType` 3 (interactive token), `RunLevel` 0 (LUA), `RegisterTaskDefinition(..., flags 6, user, None, 3, None)` succeeded. The principal's `UserId` reads back as `HARDPC` (without the domain). | none |
| LS3 | The task's action `pythonw.exe -X utf8 -c "..."` wrote `utf8=1 console=0 stdout=None`: UTF-8 mode on, no console window (`GetConsoleWindow()` 0), `sys.stdout` is `None` (as the plan's note 5 says). | none |
| LS4 | Settings read back as set: `ExecutionTimeLimit` `PT0S`, `DisallowStartIfOnBatteries` False, `StopIfGoingOnBatteries` False, `MultipleInstances` 2 (IgnoreNew; a `Run` while the task ran did not start a second instance). This is a desktop PC without a battery, so the on-battery behaviour is deferred to the final checklist. | deferred to the final checklist |
| LS5 | `Stop` on a running task ended its process (`LastTaskResult` 267014, 0x41306, `State` 3), a following `Run` started it again (`State` 4, new pid). **"End" ends only the task's process, not its tree**: a child `sys.executable` process started by the task survived `Stop` (checked by pid, then ended by hand). | record: the daemon's children (apps launched by W12, the serial bridge has none) are not ended with the task; affects W12's LL2 (a launched app survives the end of the task even without `CREATE_BREAKAWAY_FROM_JOB`) |
| LS1 fallback (user's decision 2026-10-26) | **Chosen: a repetition every minute with "ignore new instance" (unbounded retries), on two triggers: the logon trigger of the current user and a registration trigger (type 7).** A logon trigger's repetition starts only at the next logon, so right after `install-service` a crashed daemon would stay down until then; the registration trigger starts the repetition at install time. Both have `Repetition.Interval` `PT1M`, no `Duration`, `StopAtDurationEnd` False; `MultipleInstances` stays IgnoreNew; `RestartInterval`/`RestartCount` stay for launch failures. Probe task `ZerknijProbeRep` (root folder, non-elevated, both triggers, action `pythonw.exe -X utf8 rep_sleeper.py`), 2026-10-26: (a) registration started the action 1 s after `RegisterTaskDefinition`; (b) after both processes of the running instance were killed (`taskkill /F /T`) the action was started again 30 s later (the next tick) and kept running; (c) an action that exits with code 1 after 5 s was started on every tick: 5 starts in 250 s, one minute apart (`LastTaskResult` 1); (d) while an instance ran, the repetition started no second one (one start in 150 s, two ticks, and none in the next 70 s after the restart), and a `Run` on the running task raised nothing and started nothing. Consequences for the checklist: after End task the daemon is back within about a minute; a broken config is retried every minute (no "three attempts, then stopped"), and `doctor` shows the last result `0x00000002`. Probe task and processes deleted afterwards. | none |

Cleanup: `Get-ScheduledTask ZerknijProbe` fails (no task named `Zerknij*` exists) and no probe process is left (the only `pythonw.exe` processes running belong to the W6 probe of 22 October).

### W8: USB display over COM

Probes (session scratchpad, not committed) ran with the worktree venv on 2026-10-31 on the Latitude, pyserial 3.5, no daemon running, firmware `4d8c272` on the board (the same commit as `main`). They never replied to the board's `hello_device`, so the board kept retrying its handshake; they logged attempt numbers, codes and byte counts, no other board data. The board seeds its attempt number with `esp_random()` at boot and keeps it while it retries, so a new unrelated number means a reset.

| # | Outcome | Fallback |
|---|---|---|
| LP1 | `comports()`: `device` `COM5`, `vid` 0x303A, `pid` 0x1001, `serial_number` `DC:B4:D9:36:96:F4` (the chip's MAC), `location` `1-2:x.0`; `manufacturer` `Microsoft` (the inbox `usbser` driver), `description` the localized "USB serial device (COM5)". After two replugs: `COM5` again, the same serial and location. The modem's `COM4` reports `location` `1-2:x.2`, so `location` does not tell devices apart here; the VID:PID filter does. | none |
| LP2 | **Not as expected: pyserial's defaults reset the board at every close.** Opened with the defaults (DTR and RTS asserted) and closed plainly: a new attempt number at each of three reopenings. Opened with the defaults and closed after clearing RTS, then DTR: the same attempt number across three reopenings, as with DTR and RTS both cleared before `open()`, and with DTR set and RTS cleared before `open()`. So the open does not reset the board, the close does: `usbser` drops DTR before RTS, and RTS alone resets the ESP32-S3's USB Serial/JTAG (on Linux `cdc_acm` clears both lines in one control request). | open with DTR and RTS both cleared before `open()` (one `SetCommState`, no line is ever asserted, so the close has nothing to drop); the board sends its frames without DTR |
| LP3 | Open: the port held by another process → `SerialException` whose message ends in `PermissionError(13, '…', None, 5)` (5, `busy`); a missing `COM42` and a name `XYZ` → `FileNotFoundError(2, '…', None, 2)` (2, `gone`). Unplug during a read → `SerialException("ClearCommError failed (PermissionError(13, '…', None, 22))")` (22, `gone`), the board gone from `comports()` at once, `close()` fine. Unplug during 64 KiB writes (`write_timeout` 2 s) → `SerialTimeoutException('Write timeout')` with no code, `close()` fine. **pyserial keeps the Windows code only in the message** (`repr` of `ctypes.WinError()`; the text is localized, the code is the last number). | the adapter reads the code from the message (the last `, None, <n>)`), `None` when absent; codes in `serial_logic.py` unchanged. A write timeout is not an error code (the reader reports the unplug as 22); pyserial's `SerialTimeoutException` does not say how many bytes went out, which the adapter must account for (W5's carry: a short count, not an exception) |
| LP4 | Through the real adapter (`WindowsSerialPorts().open`, the threaded bridge, 64 KiB per write): handshake answered OK, then three unsolicited 2 MiB `art_reply` frames (unknown seq, so the board decoded and dropped them) with a ping every 0.5 s. Each frame took 3.6 s (0.56 MiB/s, the same as plain pyserial writes in LP3, so the board's USB full-speed link is the bound, not the bridge). Pong latency: idle 0–15 ms; under load 0.33–3.89 s, because a ping waits behind the frame in the outgoing queue; no ping lost, no port error. After `end` and `aclose` the board's next attempt number was the previous one plus one (no reset). | none needed for the link's limits (pong timeout 5 s, write stall 5 s: progress every 64 KiB); the margin at the 2 MiB maximum is about 1.1 s, real covers (W10: 110–180 KB) take about 0.3 s — reported to the user |
| LP4 (after the review fix 470a969, no write timeout) | The same probe again: 3.66–3.78 s per 2 MiB frame (0.53–0.55 MiB/s), pong idle 0–16 ms, under load 0.44–3.97 s, no ping lost, no port error. | none |

Checklist on the Latitude, 2026-10-31 (a separate daemon instance from the worktree, config in the session scratchpad with `display_usb.enabled: true` and `api.listen` 127.0.0.1:18765; the user's own config was not touched and the service is not installed yet):

| Item | Outcome |
|---|---|
| 1 | ✔ The board showed live data (clock, computer stats, microphone, per the user); `doctor`: "ekran USB: podłączony: COM5, firmware 4d8c272" (`4d8c272` is on `main`). |
| 2 | ✔ Replug: `usb_display_port_error kind=gone` at 17:32:03Z, connected again at 17:32:07Z. |
| 3 | ✔ Another process held `COM5` while the daemon started: `usb_display_port_error kind=busy`; connected 2 s after the port was released. |
| 4, Win+L | ✔ `locked` at 17:32:14Z, the board's content gone (per the user), `active` at 17:32:19Z after the unlock, content back. |
| 4, sleep | **Not as expected: the daemon did not notice Modern Standby.** Two sleeps (4 s, then the lid closed for about a minute, Kernel-Power 506/507) left no session change in the daemon's log; the board went dark about 5 s after the lid closed because the laptop cut the USB power, and came back with a new attempt number (a reset) after the wake. Windows asked for no sign-in after the wake (the "If you've been away…" value is unknown to the user; `DelayLockInterval` 900). A probe window (`ms_power_probe.py`, session scratchpad) registered with `RegisterSuspendResumeNotification` and `RegisterPowerSettingNotification` got, at the lid close: `LIDSWITCH_STATE_CHANGE` 0, `CONSOLE_DISPLAY_STATE` 0, then `PBT_APMSUSPEND` 0.2 s later; at the wake `PBT_APMRESUMEAUTOMATIC` and `PBT_APMRESUMESUSPEND`; the process was frozen in between (a 4–8 s gap in its heartbeat). The daemon's window, registered only for WTS, got none of them: on Modern Standby the power messages reach only windows registered with `RegisterSuspendResumeNotification` (S3 broadcasts them, W6's LW2). Fix: the session window registers too: eb1b54e. Without it the board would show content while the lid is closed whenever the USB port stays powered (a powered hub or dock), and for the seconds before the power cut. **After eb1b54e (verified 18:09–18:11Z):** lid closed → `active → suspending` in the same second as `PBT_APMSUSPEND`; lid opened 13 s later → `active` (Windows required no sign-in). Then Windows locked (`locked`, `suspending` 1 s later), 40 s of sleep, wake → `locked` until the sign-in, `active` at 18:10:46Z. After the 40 s sleep the link ended with `write_stall` (the board had no USB power) and reconnected 5 s later. ✔ |
| 4, sign-out and switch user | Deferred to the final session (the sign-out ends this Claude session). |
| 5 | Deferred to the final session (needs `install-service`). |

### W9: system stats

Probes (`.superpowers/sdd/2026-10-19-windows-daemon/w9-live/`, not committed) ran with the worktree venv (`uv run python -I`), psutil 7.2.2, on 2026-10-23. They logged only counts, interface names, sizes and timings; no process names.

| # | Outcome | Fallback |
|---|---|---|
| LT1 | Non-elevated `Get-CimInstance -Namespace root/wmi MSAcpi_ThermalZoneTemperature`: `CimException: Not supported`. `psutil` has no `sensors_temperatures` here (`hasattr` is `False`). | temperature stays `null` (spec); `celsius=None`, `sensor=None` |
| LT2 | `net_io_counters(pernic=True)` names: `Ethernet` (down), `Połączenie lokalne* 11` and `Połączenie lokalne* 12` (Wi-Fi Direct virtual adapters, named in the Windows language; both down, 0 bytes), `Wi-Fi 2` (the live link), `Loopback Pseudo-Interface 1`. No Bluetooth, vEthernet or WSL interface on this machine. | `IGNORED_INTERFACE_PREFIXES` is now `("Loopback", "Połączenie lokalne*", "Local Area Connection*")`; the last is the English name of the same adapters (not seen here). `vEthernet` and `Bluetooth` were not seen and are not added. |
| LT3 | `SystemDrive` is `C:`; `psutil.disk_usage("C:\\")` gave total 1 023 130 099 712, used 985 951 322 112, percent 96.4 (psutil rounds to one decimal). | none; default `disk_path` is `<SystemDrive>\` |
| LT4 | 60 `read()` calls, one every 2 s over 120 s, real processes included (259): 0.259 s each (max 0.287 s). The probe process used 15.2 s of CPU in 120 s, which is 12.6 % of one core and **1.05 % of the machine (12 logical CPUs, the Task Manager figure)**. | none: under 2 %. The cost is high for one core, though (see the W9 report). |
| carried: `cpu_times()` | Fields on Windows: `user`, `system`, `idle`, `interrupt`, `dpc`. Over 20 s (12 CPUs, 240 s of CPU time): `user + system + idle` = 240.03 s, wall time times CPU count = 240.00 s, and `interrupt + dpc` added another 1.24 s. So `interrupt` and `dpc` are part of `system` (kernel time) already. W4's `stats_logic.cpu_times` summed all five, counting that time twice: busy 4.20 % instead of 3.71 % at that load. | **bug fixed**: `cpu_times` leaves `interrupt` and `dpc` out of the total (`test_cpu_total_is_user_system_idle`) |
| carried: disk percent | The adapter computes `pct` half up from used over total: 985 951 322 112 / 1 023 130 099 712 = 96.37 % gives 96, as Explorer and `psutil` (96.4) show. Linux `df` uses a ceiling of used over used plus available, which would be 97 for the same disk; the two systems differ by at most 1 point where the fraction is not whole. | none; not a bug, the Linux code is unchanged |
| extra: pid 0 | `System Idle Process` (pid 0) reports `system` = 822 055 s, about the machine's idle time, so as a process it would always top the CPU list. The adapter skips pid 0. | none |

### W10: media and cover art

Probe (session scratchpad, not committed) ran with the worktree venv (`uv run python -I`), winrt 3.2.1 and pycaw, on 2026-10-26, with the Store Spotify running. It logged only app ids, playback status codes, the thumbnail's content type, size and first four bytes, thread names and timings; no titles, artists or albums.

| # | Outcome | Fallback |
|---|---|---|
| LM1 | One session, `source_app_user_model_id` `SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify` (the Store form `matches_player` already handles; it is also the current session). With a watcher subscribed to `sessions_changed`, `media_properties_changed` and `playback_info_changed`, commands from a second process gave: play/pause → `playback_info_changed` about 0.05 s later; next → `media_properties_changed` twice, about 1 s later (Spotify updates the metadata in two steps; no `playback_info_changed`, the status stayed playing); previous a few seconds into the track restarts it, no event (nothing changed); pause → `playback_info_changed` about 0.05 s later. Handlers run on WinRT pool threads (`Dummy-1`, `Dummy-2`), never on the loop thread. | none; `matches_player` unchanged. The adapter reads on every event, so the doubled event reads twice. |
| LM2 | `thumbnail.open_read_async()`: `image/png`, 180 649 and 111 789 bytes for two covers; `read_async` into a `Buffer` gave all bytes, starting with the PNG signature `89504e47`. | none |
| LM3 | `try_toggle_play_pause_async`, `try_skip_next_async`, `try_skip_previous_async` all returned `True`; status read 1 s later: 4 (playing) after play, 5 (paused) after the last pause. | none |
| LM4 | One process: WinRT (manager, sessions, thumbnail read) on the main thread's loop, pycaw on its own thread (`AudioUtilities.GetMicrophone()`, `IAudioEndpointVolume.GetMute()` → 0); WinRT kept working after pycaw. comtypes initialises COM on the importing thread at import time with `sys.coinit_flags` (default STA), so a later `CoInitializeEx(COINIT_MULTITHREADED)` on that thread fails with `RPC_E_CHANGED_MODE` (0x80010106). | none; for W11: set `sys.coinit_flags` before the first comtypes import, on the thread that imports it, and do not call `CoInitializeEx` again |

### W11: microphone

Probe (session scratchpad, not committed) ran with the worktree venv (`uv run python -I`), pycaw and comtypes, on 2026-10-26. It logged device names, mute flags, event kinds, thread names and times.

| # | Outcome | Fallback |
|---|---|---|
| LMic1 | Default capture endpoint (`AudioUtilities.GetMicrophone()`, eCapture/eMultimedia): `Mikrofon (SM100K)`, read through `AudioUtilities.CreateDevice(dev).FriendlyName`; `GetMute` 0. Five capture endpoints are active (SM100K, Logi C270, WO Mic, AudioRelay's virtual mic, Steam Streaming Microphone). `SetMute(1)` and `SetMute(0)` from a second process reached a registered `AudioEndpointVolumeCallback.on_notify` (mute 1, then 0) within milliseconds, on COM pool threads (`Dummy-1`, `Dummy-2`), not on the thread that registered it. Mute from `mmsys.cpl` and a default-device change from Settings (`MMNotificationClient.on_default_device_changed`) were not observed: in a 4-minute and a 10-minute listening window no event was logged, and the user's steps could not be confirmed inside them. The keyboard has no mic key. | deferred to the final checklist (mute from Windows and the default-device change); the plan's design is implemented as written |
| LMic2 | `sys.coinit_flags = 0` set before the first `import comtypes`; pycaw on its own thread reported apartment flags 0 and worked (name, mute, callback registration and unregistration) while WinRT's SMTC manager ran on the main thread's loop in the same process; SMTC sessions read fine before and after. | none |

### W12: app launcher

Probes (session scratchpad, not committed) ran with the worktree venv (`uv run python -I`) on 2026-10-26 on `DESKTOP-CVPD676`, user `HARDPC`. They logged names, codes, pids and times. The probe task `ZerknijProbeLaunch` (root folder, non-elevated, logon trigger, `pythonw.exe -X utf8 launcher_probe.py`) was run twice per scenario, then deleted; no probe process was left.

| # | Outcome | Fallback |
|---|---|---|
| LL1 | App Paths default value (`REG_SZ`, a full path): `chrome.exe` is under HKLM only, `C:\Program Files\Google\Chrome\Application\chrome.exe`; `msedge.exe` is under HKLM only, `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`. HKCU has neither. The 64-bit interpreter's default view, the explicit 64-bit view and the WOW6432Node (32-bit) view returned the same value for both, so no extra view is needed. | none; the lookup stays HKCU, then HKLM (the HKCU entry of an installation for the user alone wins), in the default view |
| LL2 | A child started with `DETACHED_PROCESS \| CREATE_NEW_PROCESS_GROUP` (`creationflags=0x208`, streams on `DEVNULL`) by the task's process survived both `schtasks /End /TN ZerknijProbeLaunch` (the task's process was gone within 1 s, the child kept logging its heartbeat for the next 5 s) and `Stop-Process -Force` on the task's process (the child kept logging). The task's process runs inside a job object with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE` and `JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK` (limit flags `0x3000`), but not `BREAKAWAY_OK`: descendants leave the job silently, so `CREATE_BREAKAWAY_FROM_JOB` is not needed (and would fail without `BREAKAWAY_OK`). Note: the `Popen` pid of a `sys.executable` child inside a venv is the venv launcher shim, the heartbeat came from its child interpreter (another pid); both outlived the task. | none |
| LL3 | `psutil.process_iter(["name", "username"])` gave `Spotify.exe` (and `SpotifyLauncher.exe`) and `chrome.exe`, with username `DESKTOP-CVPD676\HARDPC` (the form `DOMAIN\user`; the case of the name is the program's own). KeePass was not running. 254 of 384 processes have `username` `None` (psutil's value for access denied), among them 7 of 15 `Spotify.exe` and 36 of 63 `chrome.exe` (probably sandboxed child processes); the processes with the user's name include the main ones. | a `None` username is not the user's process and is skipped; the current user is `%USERNAME%` (the part after `\` of the process's username, compared without case) |

### W13: Windows Terminal tabs

Probes (throwaway scripts outside the repository) ran with the worktree venv (`uv run python -I`) on 2026-10-26 on `DESKTOP-CVPD676`, user `HARDPC`, Windows Terminal 1.24.12741.0, Windows PowerShell 5.1, without touching the user's config. They launched `wt.exe` through `WindowsLauncher().launch` and logged only the probe tabs' pids, process and parent names, command lines, the probe window's titles and the probe tabs' output files. `-w 0` itself was not exercised: every probe tab opened in a dedicated named window, `-w zerknij-probe`, so that the user's own Windows Terminal window got no tabs; the most-recently-used-window behaviour of `-w 0` is left to the checklist. The probe task `ZerknijProbeWt` (root folder, non-elevated, interactive principal, `pythonw.exe -X utf8 <probe>`, run on demand) was deleted afterwards; every probe `powershell.exe` was ended by pid and no probe process was left. `WM_CLOSE` did not close the probe window (several tabs: Windows Terminal asks to confirm), so it was left for the user to close.

| # | Outcome | Fallback |
|---|---|---|
| LWT1 | wt splits at a `;` inside an argument: with a bare `;` in the `-Command` argument the tab's shell got only `$env:ZERKNIJ_TAB='…'`, and the rest opened as another (failing) tab. `\;` keeps the `;`, also in `--title` and `-d` (a cwd named `kat;ś`), and `\\;` arrives as `\;`. Polish characters (`zażółć`, a cwd `kat ż`) survive. wt joins the shell's arguments again, putting quotes around those that contain a space without escaping quotes inside them: plain double quotes in the command broke it (the shell got the argument split at the inner quotes, nothing ran). Escaping them for the shell's own parse (MSVC rules: `\"`, backslashes before a quote doubled, trailing backslashes doubled because wt adds the closing quote) made `"…a b…"` and backslashes arrive unchanged; `-EncodedCommand` worked too but is not needed. The title: `--title` without `--suppressApplicationTitle` was still the window title 4 s after PowerShell 5.1 ran the command (PowerShell does not set one). Two tabs joined by a `;` token opened in order in one call. | `\;` for every `;` after `-w 0`, plus MSVC escaping of the shell's arguments before it; no `--suppressApplicationTitle` (a program run in the tab may still set its own title), no `-EncodedCommand` |
| LWT2 | The parent of every probe tab's `powershell.exe` was `WindowsTerminal.exe` (the one process that hosts all Windows Terminal windows); `OpenConsole.exe` never appeared. `psutil` `cmdline()` gave `['powershell', '-NoExit', '-Command', "$env:ZERKNIJ_TAB='<marker>'; <command>"]`, the marker statement verbatim at the start of the argument after `-Command` (with `\;` and `\"` already undone), and `"$env:ZERKNIJ_TAB='<marker>'"` alone for a tab without a command. | none: the parent must be `WindowsTerminal.exe`, and the marker is read from the start of the argument after `-Command` |
| LWT3 | From the probe task, `shutil.which("wt.exe")` found the App Execution Alias `C:\Users\HARDPC\AppData\Local\Microsoft\WindowsApps\wt.exe`, `WindowsLauncher().launch` returned without `LaunchError`, the tab's `powershell.exe` appeared with parent `WindowsTerminal.exe`, and the task's last result was `0x0`. | none |
| LWT4 | (added after review) The real `wt_argv` with `-w zerknij-probe` for one tab whose cwd was a temporary folder named `-foo`, then one named `-d` (an option's name): with `--title -foo -d <cwd>` and `--title -d -d <cwd>` as separate tokens, the window title was `-foo` and `-d`, the shell's `(Get-Location).Path` was the folder, and its command line equalled `tab_argv`. The `--title=<value>` form was therefore not needed. Both probe shells were ended by pid and the folders deleted. | none: `--title` and `-d` stay separate tokens |

### W14: Claude module

Probes (session scratchpad, not committed) on 2026-10-31 on the Latitude: Claude Code 2.1.316, Windows PowerShell 5.1, Git for Windows 2.52.0 (bash 5.2.37, its own `curl`), Node.js 26.13.0, ccusage from `npm install -g`. A local probe server on `127.0.0.1:<random>` logged per POST only the path, whether the `Authorization` header matched a probe token, the content type, the body's length and SHA-256, and whether it decoded as UTF-8 with the Polish probe phrase. LC1's hooks were in a scratch project's `.claude/settings.json` (the user's own settings were not touched), run by one `claude -p --model haiku` call.

| # | Outcome | Fallback |
|---|---|---|
| LC1 | **Claude Code on Windows runs hook commands in Git Bash** (a hook `echo shell=[$BASH_VERSION][%CMDCMDLINE%]…` wrote `[5.2.37(1)-release][%CMDCMDLINE%]`). The command `powershell -NoProfile -ExecutionPolicy Bypass -File "C:/…/probe.ps1"` (forward slashes, double quotes) ran under it for `UserPromptSubmit` and, with the argument `Stop`, for `Stop`: both POSTs arrived with the token and `application/json`, the prompt with "zażółć gęślą jaźń" intact, and Claude Code accepted the `{}` the `Stop` run printed. Run directly with a JSON body holding Polish characters, `✓`, quotes, `$` and a backtick, the script delivered it byte for byte (same SHA-256) and exited 0. One run takes about 650 ms (PowerShell's start; median 662 ms of 5 under `bash -c`). For comparison, today's Linux `sh` script with Git for Windows' `curl` took a median of 312 ms under `bash -c` (MSYS process start), but only with forward slashes in its path: `shlex.quote` of a Windows path with backslashes gave exit code 127 (bash does not run `'C:\…\x.sh'`). | none: under 1 s, the plan's PowerShell script stays (it does not depend on Git Bash, and W15's Codex may use another shell); the `sh` variant is the measured alternative if the hook latency matters |
| LC2 | `%USERPROFILE%\.claude\.credentials.json` exists (checked for existence only); `doctor` read the plan limits from it before W14. | none |
| LC3 | `node "%APPDATA%\npm\node_modules\ccusage\src\cli.js" claude daily --json --since <date>` with the machine and user `PATH` (Node's MSI puts `C:\Program Files\nodejs` into the machine `PATH`): exit 0, valid JSON with `daily`, about 1.6 s. `ccusage`'s `bin` is `./src/cli.js`; npm's `ccusage.cmd` and `ccusage.ps1` wrappers are not needed. | none: `["node", "<APPDATA>\npm\node_modules\ccusage\src\cli.js"]` |
| LC4 | `Get-ExecutionPolicy -List`: `MachinePolicy` and `UserPolicy` Undefined (no group policy), `CurrentUser` and `LocalMachine` Undefined; `-ExecutionPolicy Bypass -File` ran the script from a process without `PSExecutionPolicyPreference`. | none |

Checklist (#44) on 2026-10-31 and 2026-11-01, against a separate daemon instance (scratch config and state, `api.listen` 127.0.0.1:18765, the board on COM5, firmware `4d8c272`):

1. `claude-hooks install` with the instance's config wrote a backup of the user's `%USERPROFILE%\.claude\settings.json` and six hook entries running `powershell -NoProfile -ExecutionPolicy Bypass -File "<scratch>/claude-hook.ps1"`. At the user's request they stay installed until the service's own install (W18).
2. This Claude Code session showed in `claude_sessions` (project `windows`, `working`) and on the board's Agents screen, and a question to the user showed "needs input" there (the user confirmed both).
3. Limits and ccusage stats showed on the Agents screen (user). `claude_usage` was `ok` with both limit windows; the ccusage totals read 0 right after midnight on 1 November (new day and month).
4. `doctor`: ccusage ✔, hooks ✔ (6), USB ✔. Limits ✘ HTTP 429 only in `doctor`, which asks Anthropic itself: the running daemon had fetched the limits seconds before (on unlock), and the endpoint allows about one call a minute. The daemon's own fetches had no 429 in its log.

### W15: Codex

Probes (session scratchpad, not committed) on 2026-11-01 on the Latitude: codex-cli 0.166.0 from OpenAI's installer (`irm https://chatgpt.com/codex/install.ps1 | iex`): native `codex.exe` (with `codex-code-mode-host.exe` and `codex-exec-server.exe`) in `%LOCALAPPDATA%\Programs\OpenAI\Codex\bin`, which the installer adds to the user `PATH`; no npm package. The user logged in through the TUI; `auth.json` was checked for existence only. LX1's hooks ran in throwaway `CODEX_HOME` folders (not logged in, so the model call failed with 401 after the hooks) through `codex exec --dangerously-bypass-hook-trust` (approved by the user for these folders); `~/.codex` was not touched. The probe hook logged only its label, the event name, the stdin length and its ancestors' command lines.

| # | Outcome | Fallback |
|---|---|---|
| LX1 | **Codex on Windows runs a hook's command as `powershell.exe -NoProfile -Command <command>`** (Windows PowerShell 5.1, no `-ExecutionPolicy`; seen in the hook process's ancestors). So the command is PowerShell syntax: `& "C:/…/python.exe" …` and an unquoted path ran, a command starting with a double-quoted path failed (PowerShell takes it as a string). `hooks/list` (stdio app-server, untrusted) showed the parsed entries: with both `command` and `command_windows`, Windows uses `command_windows`; `command` alone is used too; **`command_windows` without `command` fails the whole file** ("missing field `command`"), dropping every hook in it, the user's own included. The machine's execution policy is effectively Restricted (LC4: every scope Undefined), so `& '<script>.ps1'` alone would not run. Two forms of our command, run as Codex runs them with the real forwarder script (`braces_for="Stop"`) in a folder with Polish letters and apostrophes against a local server: `powershell -NoProfile -ExecutionPolicy Bypass -File '<script>' Stop` (median 0.59 s of 5) and `& ([scriptblock]::Create([IO.File]::ReadAllText('<script>'))) Stop` (median 0.36 s, no second PowerShell); both delivered the body byte for byte with the token, printed `{}\n` for `Stop`, exit 0, empty stderr. | **Chosen:** only `command` (the same entry shape as Linux; `command_windows` would add nothing on a per-machine file) holding the scriptblock form with the path as a PowerShell single-quoted literal; it is a PowerShell command, unlike Claude Code's (Git Bash, W14), so `platform/hook_script.py` gets a second command builder for hosts that run hooks in the system's own shell |
| LX2 | The Codex daemon's socket on Windows is the same path, `%USERPROFILE%\.codex\app-server-control\app-server-control.sock` (`codex app-server daemon version`: "failed to connect to …\app-server-control.sock", WSA error 10050), i.e. an AF_UNIX socket, not a named pipe (no Codex pipe in `\.\pipe\`). With the user's TUI running (feature `daemon_auto_start` reported `true`) there was no daemon and no socket: the TUI ran its threads in its own process. Python 3.12 on Windows has no `socket.AF_UNIX`, and asyncio's Proactor loop has no Unix connections. | **Fallback taken:** no watcher on Windows, hooks only (allowed by the Codex spec); a neutral platform function says whether the daemon's socket can be used, and doctor's `codex: demon` is ✔ "pominięto" |
| LX3 | `codex_command` under the machine and user `PATH`: bare `codex` (the default) and the absolute `codex.exe` both work; one stdio exchange (`initialize`, `initialized`, `account/rateLimits/read`) took 0.64–0.83 s. The account has the weekly window only, as `primary` (`windowDurationMins` 10080), as on pc30. `initialize` reports `platformFamily`/`platformOs` `windows`. Notifications seen: `remoteControl/status/changed`, sometimes `account/updated`. | none: the default `codex` stays |
| LX4 | `codex app-server` over stdio with `group_spawn_kwargs` and `kill_group`: no descendant appeared during the exchange or within 6 s after it, with cwd `C:\` and with cwd a git checkout (on Linux it started `git` children); nothing was left after `kill_group`. | none; the W14 carry (a Job Object for a descendant orphaned before the kill) is not needed by Codex and stays a known gap (`test_timeout_kills_descendant_that_outlives_exited_child` linux_only) |

Checklist on 2026-11-01, against the separate daemon instance (the W14 one, now with `codex: {}`, started with Codex's `bin` on `PATH`; this session's shell predated the install, the service at logon gets the user `PATH`):

1. `codex-hooks install` with the instance's config created the user's `%USERPROFILE%\.codex\hooks.json` (there was none) with seven entries, `command` only, running the scratch `codex-hook.ps1` as a script block. At the user's request they stay installed until the service's own install (W18). The user accepted them in Codex's `/hooks` (a new `codex` window: one opened before the install lacked Codex on `PATH`).
2. A Codex session (cwd `C:\Users\Kuba`) showed in `codex_sessions` (project `Kuba`, then `done` after `Stop`, so Codex took the `{}`), and on the board's Agents screen with "needs input" during a permission prompt (user).
3. Codex limits showed on the Agents screen (user).
4. `doctor`: `codex: program` ✔ 0.166.0, `limity` ✔ (weekly only), `hooki` ✔ (7), `zaufanie hooków` ✔ "zaufane (7)" (so `hooks/list` with `cwds: ["\\"]`, `str(Path("/"))` on Windows, lists the user hooks, as a probe had shown), `demon` ✔ "pominięto: na tym systemie tylko hooki".

Found on the way: `codex-hooks install` piped in Git Bash failed after writing the hooks, on the `✘` in its trust note (a pipe gets cp1250 on Windows); fixed for every command in 926400d (`errors="backslashreplace"`, as doctor had).

### W17: Discord

Probe (session scratchpad, not committed) on 2026-11-01 on the Latitude, from `uv run --no-project --with winrt-runtime --with winrt-Windows.UI.Notifications.Management --with winrt-Windows.UI.Notifications --with winrt-Windows.Foundation[.Collections] --with winrt-Windows.ApplicationModel python -I probe.py`, an unpackaged process; it printed only statuses, counts and exception names. Discord is not installed on the Latitude.

| # | Outcome | Fallback |
|---|---|---|
| LD1 | **Differs from the expected outcome:** `UserNotificationListener.current` works, `get_access_status()` and `request_access_async()` return `Allowed` (the user's privacy setting for notification access), and `get_notifications_async(NotificationKinds.TOAST)` lists the notification centre's toasts (8, none from Discord). Subscribing to `NotificationChanged` fails (`OSError`, `WinError -2147023728`, element not found): live changes need package identity. So a monitor could poll the notification centre, which is Outcome B (a design of its own). Discord's toast format on Windows (title and text, versus the Linux summary `Sender (#channel, Server)` that `parse_summary` reads) could not be checked: no one was going to message the user then. | **User decision (2026-11-01):** defer; Outcome A for now (`notifications=None`, the `discord` module disabled with the loader's reason), a polling monitor tracked in a GitHub issue |

Later on 2026-11-01 (during the settings panel's S24): with the user's Codex TUI open, a Codex daemon was running after all (`%USERPROFILE%\.codex\packages\app-server-daemon\releases\0.166.0-x86_64-pc-windows-msvc\bin\codex.exe app-server …`, two processes), so Codex on Windows does start its daemon (`daemon_auto_start`), just not at the time of LX2. LX2's outcome stands: Python 3.12 on Windows has no `socket.AF_UNIX`, so the watcher stays off and the sessions come from hooks only.

Found during the settings panel's S24: the service (`pythonw.exe`, no console) started console programs (`codex app-server`, `node` for ccusage, `git`) with a new console window each, briefly visible. `group_spawn_kwargs()` on Windows adds `CREATE_NO_WINDOW` (on `feat/settings`).
