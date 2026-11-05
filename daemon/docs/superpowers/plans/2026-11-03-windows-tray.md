# M2: Windows tray icon — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** After login on Windows a tray icon shows whether the daemon works (the display's state, the failing sources), opens the web display and the settings panel, and quits the daemon until the next login.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-03-windows-tray-design.md` (decisions 1–6, not reopened here). A new platform capability `TrayIcon` (neutral Protocol, a pywin32 adapter on its own window thread, pure menu logic) is driven by a new module `tray`, which follows the `health` topic and turns it into the icon's state with a pure function. The module reaches the daemon through a new core service `DesktopShell` (open the display, open the panel, quit until the next login, source labels), the first service the core provides to modules. "Zakończ" writes a marker naming the current Windows login; `zerknij run` exits at once while the marker names the current login, and the Start menu shortcuts, the installer and `install-service` remove it.

**Tech Stack:** Python 3.12 (uv), pywin32 (`win32gui`, `win32con`, `win32api`), ctypes (`wtsapi32`), Pillow (dev only, the icon script), aiohttp, pydantic 2, pytest, mypy strict, ruff.

**How to read this plan:** like the installer plan: no code. Each task gives binding names and interfaces, requirements, named acceptance tests, the files, and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen texts (tray menu, tooltip) and CLI output in Polish, quoted exactly where this plan introduces them.

**Issues:** #59 (tray icon), sub-issue of #57 (epic). Both are closed in T8.

---

## Ground rules

- **Branches and worktrees.** `feat/windows-tray` from `main` after this plan's commit. Each task works in `.worktrees/tray-<task>` (e.g. `.worktrees/tray-t2`) on `feat/windows-tray-<task>` branched from the current `feat/windows-tray`, merged back after its review. Only T8 merges into `main`. On pc30 never run `uv sync` in the main checkout (the service runs from it).
- **Where a task runs.** **pc30/Linux** (Claude Code on pc30) or **Latitude/Windows** (Claude Code on the Latitude's Windows 11; the user is present where the task says so). Installers built on pc30 reach the Latitude through the test branch, as in the installer plan's I6 (binaries on a `test/` branch that is never merged).
- **Full check per task, local.** GitHub Actions are disabled. In `daemon/` on pc30: `uv run ruff check src tests tools`, `uv run ruff format --check src tests tools`, `uv run mypy src tools`, `uv run pytest -q`, the CPython 3.12.3 run (a venv outside the tree: `UV_PROJECT_ENVIRONMENT=<scratchpad>/venv-3123 uv sync --locked --python 3.12.3`, then the same variable with `uv run --python 3.12.3 pytest -q`), and `(cd extensions && node --test)`. `windows_only` tests are skipped on pc30; every task that adds them lists them, and T7 runs the Windows suite on the Latitude.
- **Reviews.** One combined review (spec compliance and quality) per task. **Deep review** for T2 (a window thread, a window procedure and shell calls: a hang there stops the daemon's shutdown) and T3 (a wrong marker match keeps the daemon from ever starting): the reviewer reads every changed line and runs the probes the task lists.
- **No real tray icons, tasks or browsers in tests.** A new autouse guard (T2) aborts a test that builds a `WindowsTray` with its default shell functions. The existing guards stay (Task Scheduler, launcher, session lock, serial ports). The WTS login query is never made for real in tests: `current_login` is a parameter where code calls it, and the guard (T3) aborts a test that reaches the real query.
- **Privacy.** Never read `~/.config/zerknij*`, `~/.config/deskstation*`, `%APPDATA%\zerknij\`, `%USERPROFILE%\.claude\.credentials.json` or `%USERPROFILE%\.codex\auth.json`. The tray shows only what `health` already shows to every client (it is `visible` while locked); logs name commands and exception classes, never tokens or codes.
- **Linux behaviour unchanged** except: `ServiceInstaller.start()` (new, used only when a quit marker exists, which Linux never writes), `doctor` gains one ✔ line for the disabled `tray` module (note 3), `protocol/schema.json` byte for byte (no topic is added).
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines. No features beyond the spec.

## Notes on the spec

Decided while planning (2026-11-04); the spec stays as committed, these notes rule where they differ.

1. **No supervisor source.** A source must publish a topic (`EventSource.topic`), and a `tray` topic would change the protocol (schema, samples, privacy pins, the display's parser) for nothing a client needs. The module runs a background task started by `ModuleParts.on_start` and cancelled by `on_stop`, with its own retry (30 s after a failure, logged), instead of "the supervisor retries the source".
2. **No "brak ikony w zasobniku" doctor check.** `doctor` runs in its own process and reads the daemon only through the API; telling whether the daemon's icon is present would need a new `health` field, i.e. a protocol change. The loader's own "moduł tray" line stays; a failure to add the icon is logged (`tray_failed`) and retried.
3. **Linux: ✔, not ✘.** The loader reports a module disabled by a missing capability with ✘ (`Disabled(ok=False)`), which would put a ✘ into every Linux `doctor`. New rule: a module whose section is not written in `config.yaml` (present only through `default_enabled`) and whose capability is missing is disabled with ✔ and the same reason; a section written explicitly keeps ✘. Today no default-enabled module lacks a capability on either system, so only `tray` on Linux changes.
4. **Error line labels.** `health.sources` is keyed by topic (`weather`, `chat`). A line names the owning module's `name` (Polish, as in `doctor`): "Pogoda: błąd"; when that module declares more than one topic, the topic follows in parentheses: "Google (chat): błąd". Core topics: "Sesja", "Zegar". Any other name: the topic itself. The core service gives the label (modules may not read the catalog).
5. **One core service.** Modules may not import `zerknij.config`, `ui_launch` or the catalog, and `ModuleContext` has neither the API token nor `request_stop`. `contracts/desktop.py` declares `DesktopShell` and `DESKTOP_SHELL`; the module takes it as `optional_requires`, and only the daemon passes it in (`build_modules(..., core_services=...)`). In `doctor` and the wizard the module gets `None` and builds nothing to run.
6. **Icons live in the module.** `src/zerknij/modules/tray/icons/ok.ico` and `error.ico`; `TrayState` carries the icon's path, so the platform adapter does not reach into a module package.
7. **Clicks.** The classic notify protocol (no `NIM_SETVERSION`): `WM_LBUTTONUP` and `WM_RBUTTONUP` in the callback's `lParam` open the menu.
8. **Shortcut start simplified.** `zerknij ui` and `zerknij settings` with a marker present remove it, start the service (a running daemon makes that a no-op) and wait for the API; they do not first probe the API.
9. **Starting the service.** `ServiceInstaller` gains `start()` (Windows: the task's `Run`; Linux: `systemctl --user start`), used by note 8.
10. **Pillow** joins the dev dependency group for the icon script and its test; it is not in the bundle (`uv export --no-dev`).
11. **What counts as an error.** A source that fails after it had data is `stale` (with its error), not `error`; a topic not read yet this run is `error` ("Jeszcze nie odczytano"); a topic restored from the previous run is `stale` ("Dane z poprzedniego uruchomienia"). So a line counts a source with `status: error` other than not-read-yet, and a `stale` one with an error other than restored.

## Target layout

```
daemon/
  tools/tray_icons.py               renders ok.ico and error.ico (Pillow, Inter SemiBold)
  src/zerknij/
    platform/base.py                + Capability.TrayIcon, Platform.tray
    platform/tray.py                TrayIcon Protocol, TrayState, TrayCommand, TrayError
    platform/login.py               current_login() (neutral dispatch)
    platform/service.py             + ServiceInstaller.start()
    platform/linux/service.py       + start()
    platform/windows/tray_logic.py  menu items, ids, tooltip cut, click messages (pure)
    platform/windows/tray.py        WindowsTray (window thread, Shell_NotifyIcon, menu)
    platform/windows/login_logic.py parse_login (pure)
    platform/windows/login.py       the WTS query
    platform/windows/service.py     + start()
    platform/windows/factory.py     + tray
    quit_marker.py                  read, write, remove the marker
    contracts/desktop.py            DesktopShell, DesktopError, DESKTOP_SHELL
    desktop_shell.py                DaemonDesktopShell, source_labels
    core/loader.py                  note 3, build_modules(core_services=)
    app.py                          builds the shell, passes it in
    cli.py, bundle_commands.py      run skip, ui/settings start, marker removal
    modules/tray/                   __init__, config, view, runner, icons/, i18n/
    modules/__init__.py             + tray in BUILTIN_MODULES
  tests/
    tools/test_tray_icons.py, platform/test_tray.py, platform/windows/test_tray_logic.py,
    platform/windows/test_tray.py, platform/windows/test_login*.py, test_quit_marker.py,
    test_desktop_shell.py, core/test_loader.py additions, modules/tray/*,
    test_cli*.py / test_bundle_commands.py additions, helpers/guards_windows.py
```

## Task order

| Task | Runs on | Starts after | Parallel group |
|---|---|---|---|
| T1 Icons | pc30/Linux | this plan's commit | G1 |
| T2 `TrayIcon` capability and the Windows adapter (deep) | pc30/Linux | this plan's commit | G1 |
| T3 Login identity, quit marker, `start()`, CLI (deep) | pc30/Linux | this plan's commit | G1 |
| T4 `DesktopShell` and the loader | pc30/Linux | T3 | G2 |
| T5 Module `tray` and docs | pc30/Linux | T1, T2, T4 | G3 |
| T6 Installer for the live checks | pc30/Linux | T5 | — |
| T7 Live checks (user) | Latitude/Windows | T6 | — |
| T8 Merge and close | pc30/Linux | T7 | — |

Shared files: `platform/base.py` (T2 only), `cli.py` and `bundle_commands.py` (T3 only), `app.py` and `core/loader.py` (T4 only), `pyproject.toml` and `uv.lock` (T1 only), `tests/helpers/guards_windows.py` (T2 and T3 add separate fixtures; conflicts are line additions).

---

### Task T1: Icons

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/tools/tray_icons.py`, `daemon/src/zerknij/modules/tray/icons/ok.ico`, `error.ico`, `LICENSES.md` (in the same directory), `daemon/tests/tools/test_tray_icons.py`
- Modify: `daemon/pyproject.toml` (`pillow` in `[dependency-groups] dev`), `daemon/uv.lock`

**Interfaces:**
- `tools/tray_icons.py`: `render(font: Path, color: tuple[int, int, int], size: int) -> PIL.Image.Image` (RGBA), `write_icon(font: Path, color: tuple[int, int, int], target: Path) -> None`, `main(argv: list[str] | None = None) -> int`; CLI `uv run python tools/tray_icons.py [--font PATH]` writes both files; default font `display/assets-src/Inter-SemiBold.ttf` (git-ignored, from Inter 4.1 `extras/ttf/`, as `display/assets-src/LICENSES.md` describes). A missing font: exit 1, `"Brak fontu <path>: Inter 4.1, extras/ttf/Inter-SemiBold.ttf (display/assets-src/LICENSES.md)"`.
- Constants: `SIZES = (16, 20, 24, 32)`, `OK_COLOR = (0xE0, 0x66, 0x2B)` (`DS_C_ACCENT`), `ERROR_COLOR = (0xD9, 0x3B, 0x3B)` (`DS_C_DANGER`), `SUPERSAMPLE = 4`.

**Requirements:**
- Each size is drawn on its own at `size * SUPERSAMPLE` (a filled circle touching the edges, a white "Z" centred on the glyph's ink box at about 70 % of the circle's height) and reduced with Lanczos, transparent outside the circle; the `.ico` holds exactly the four sizes (`append_images`, not one image scaled by the ICO writer).
- The two files are committed; the build and the daemon never run the script.
- `LICENSES.md`: the icons are renderings of Inter 4.1 SemiBold (rsms/inter), SIL Open Font License 1.1, colours from `display/src/ui/ds_theme.h`.

**Acceptance tests** (`tests/tools/test_tray_icons.py`, Pillow from the dev group):
- `test_committed_icons_hold_the_four_sizes` (both files, `ICO` format, sizes exactly 16, 20, 24, 32).
- `test_committed_icon_colours` (at each size the pixel left of centre on the middle row is the state's colour within ±8 per channel; some pixel near the centre is white; the corners are transparent).
- `test_render_uses_the_size` (a render with a font from the test, skipped when `display/assets-src/Inter-SemiBold.ttf` is missing: `render(...).size == (s, s)` for each size).
- `test_missing_font_message` (exit 1 and the message).

- [x] Tests first, red
- [x] Implement, generate the icons, full check green
- [x] Commit `feat(tray): icons for the tray`

### Task T2: `TrayIcon` capability and the Windows adapter (deep review)

**Runs on:** pc30/Linux (the adapter against fakes; its `windows_only` tests run in T7).

**Files:**
- Create: `daemon/src/zerknij/platform/tray.py`, `platform/windows/tray_logic.py`, `platform/windows/tray.py`; tests `daemon/tests/platform/test_tray.py`, `tests/platform/windows/test_tray_logic.py`, `tests/platform/windows/test_tray.py` (`windows_only`)
- Modify: `platform/base.py`, `platform/windows/factory.py`, `tests/helpers/guards_windows.py`, tests that pin the capability list or the Windows factory's fields

**Interfaces:**
- `platform/tray.py` (neutral):
  - `TrayCommand(StrEnum)`: `OPEN_DISPLAY = "open_display"`, `OPEN_SETTINGS = "open_settings"`, `QUIT = "quit"`.
  - `TrayState` (frozen dataclass): `icon: Path`, `tooltip: str`, `lines: tuple[str, ...]` (greyed-out status lines, in order).
  - `TrayError(Exception)` with `message: str`.
  - `class TrayIcon(Protocol)`: `async def run(self, on_command: Callable[[TrayCommand], None]) -> None` (adds the icon with the last state passed to `show`, keeps it until cancelled, removes it on the way out; `on_command` is called on the event loop; raises `TrayError` when the window thread fails); `def show(self, state: TrayState) -> None` (callable from the event loop at any time, before or during `run`; only the latest state counts).
- `platform/base.py`: `Capability.TrayIcon = "TrayIcon"`; `Platform.tray: TrayIcon | None = None`, in `CAPABILITY_FIELDS`. Linux leaves it `None`.
- `platform/windows/tray_logic.py` (pure, imported on both systems):
  - `CALLBACK_MESSAGE = 0x8001` (`WM_APP + 1`), `STATE_MESSAGE = 0x8002` (`WM_APP + 2`), `ICON_ID = 1`, `TOOLTIP_MAX = 127`.
  - Menu ids `MENU_OPEN_DISPLAY = 1001`, `MENU_OPEN_SETTINGS = 1002`, `MENU_QUIT = 1003`; labels `"Otwórz ekran"`, `"Otwórz ustawienia"`, `"Zakończ"`.
  - `MenuItem` (frozen dataclass): `kind: Literal["status", "separator", "command"]`, `label: str = ""`, `id: int = 0`.
  - `menu_items(lines: tuple[str, ...]) -> tuple[MenuItem, ...]`: each line as `status`, a separator when there are lines, the two open commands, a separator, `Zakończ`.
  - `command_for(menu_id: int) -> TrayCommand | None`; `opens_menu(lparam: int) -> bool` (`WM_LBUTTONUP` 0x0202, `WM_RBUTTONUP` 0x0205; any other value False).
  - `cut_tooltip(text: str) -> str`: at most `TOOLTIP_MAX` characters, a cut text ends with "…".
- `platform/windows/tray.py` (`assert sys.platform == "win32"`):
  - `TrayShell` (frozen dataclass of callables): `add(hwnd: int, icon: int, tip: str) -> bool`, `modify(hwnd: int, icon: int, tip: str) -> bool`, `delete(hwnd: int) -> None`, `load_icon(path: Path) -> int`, `show_menu(hwnd: int, items: tuple[MenuItem, ...]) -> int` (the chosen id, 0 for none). `WIN32_SHELL` is the pywin32 implementation: `Shell_NotifyIcon` with `NIF_MESSAGE | NIF_ICON | NIF_TIP` and `CALLBACK_MESSAGE`; `LoadImage(..., IMAGE_ICON, GetSystemMetrics(SM_CXSMICON), GetSystemMetrics(SM_CYSMICON), LR_LOADFROMFILE)`; the menu with `CreatePopupMenu`, `MF_GRAYED` status lines, `SetForegroundWindow` before and `PostMessage(WM_NULL)` after `TrackPopupMenu(... TPM_RETURNCMD | TPM_NONOTIFY ...)` at the cursor.
  - `WindowsTray(*, shell: TrayShell = WIN32_SHELL, stop_timeout_s: float = 1.0)` implements `TrayIcon`.

**Requirements:**
- `run` starts a thread `zerknij-tray` that registers its own window class (a fresh name per run, as `session_lock.py` does), creates a hidden top-level window (never shown; not message-only, which would miss the broadcast), registers `RegisterWindowMessage("TaskbarCreated")`, adds the icon, and runs the message loop. `platform/windows/session_lock.py` is not changed.
- `show` stores the state under a lock and posts `STATE_MESSAGE`; the thread then modifies the icon (or adds it when not added yet). Icons are loaded once per path and destroyed when the thread ends.
- `add` failing (no taskbar yet, e.g. right after login): the icon is marked absent and added on the next `TaskbarCreated`; the same message re-adds it after Explorer restarts.
- A click per `opens_menu` shows the menu; a chosen command goes to `on_command` on the event loop (`call_soon_threadsafe`); `on_command` raising is logged, never kills the thread.
- Cancelling `run` posts `WM_CLOSE`: the thread deletes the icon, destroys the window, quits its loop; `run` waits at most `stop_timeout_s` for the thread (a thread that does not stop is logged as `tray_stop_timeout` and left, as the session lock does). An exception on the thread ends `run` with `TrayError("Ikona w zasobniku: <exception class>")`.
- The Windows factory builds `tray` by default; overridable by name.
- Guard (`guards_windows.py`, autouse): `WindowsTray.__init__.__kwdefaults__["shell"]` is replaced by a shell whose every call fails the test (`pytest.fail("WindowsTray with the real shell")`), so a test passes its own fake.

**Acceptance tests:**
- `platform/test_tray.py`: `test_capability_and_field`, `test_linux_platform_has_no_tray` (`linux_only`).
- `platform/windows/test_tray_logic.py`: `test_menu_without_lines`, `test_menu_with_status_lines_greyed_first`, `test_command_for_each_id_and_unknown`, `test_opens_menu_on_left_and_right_button_up_only`, `test_tooltip_cut_to_127_with_ellipsis`, `test_tooltip_short_unchanged`.
- `platform/windows/test_tray.py` (`windows_only`, fake `TrayShell` recording calls): `test_run_adds_icon_with_last_state`, `test_show_before_run`, `test_show_modifies_icon`, `test_click_shows_menu_and_reports_command`, `test_menu_dismissed_reports_nothing`, `test_add_failure_retried_on_taskbar_created`, `test_taskbar_created_readds_icon`, `test_cancel_deletes_icon_and_stops_thread`, `test_command_handler_error_is_logged`, `test_thread_failure_raises_tray_error`, `test_guard_rejects_real_shell`, `test_factory_builds_tray`.

**Deep review probes:** cancel during a shown menu (the menu's modal loop) still stops within `stop_timeout_s` plus the menu's close; a `show` after cancel does nothing and does not raise; the window procedure never raises into Windows (every handler wrapped); no handle leaks across 100 `show` calls with two alternating paths.

- [x] Tests first, red
- [x] Implement, full check green
- [x] Commit `feat(platform): tray icon capability with a Windows adapter`

### Task T3: Login identity, quit marker, `start()`, CLI (deep review)

**Runs on:** pc30/Linux (Windows parts against fakes; `windows_only` tests run in T7).

**Files:**
- Create: `daemon/src/zerknij/platform/login.py`, `platform/windows/login_logic.py`, `platform/windows/login.py`, `daemon/src/zerknij/quit_marker.py`; tests `tests/platform/windows/test_login_logic.py`, `tests/platform/windows/test_login.py` (`windows_only`), `tests/test_quit_marker.py`
- Modify: `platform/service.py`, `platform/linux/service.py`, `platform/windows/service.py`, `daemon/src/zerknij/cli.py`, `daemon/src/zerknij/bundle_commands.py`, `tests/helpers/guards_windows.py`, `tests/helpers/fake_task_scheduler.py` (if `Run` is not recorded yet), tests of `cli`, `bundle_commands` and both services

**Interfaces:**
- `platform/windows/login_logic.py`: `LOGON_TIME_OFFSET = 168` (in `WTSINFOEXW`: `Level` at 0, the level-1 union from 8: `SessionId` 8, `SessionState` 12, `SessionFlags` 16, `WinStationName[33]` 20, `UserName[21]` 86, `DomainName[18]` 128, then `LogonTime` (LARGE_INTEGER) aligned to 168); `parse_login(raw: bytes) -> str | None`: `"<SessionId>-<LogonTime>"` for a level-1 reply with a non-zero logon time, else `None` (too short, another level, zero time).
- `platform/windows/login.py`: `query_session_info_ex() -> bytes` (`WTSQuerySessionInformationW(WTS_CURRENT_SERVER_HANDLE, WTS_CURRENT_SESSION, WTSSessionInfoEx)`, `WTSFreeMemory`; raises `OSError`); `current_login() -> str | None` (`parse_login` of the reply; an `OSError` is logged as `login_query_failed` and gives `None`).
- `platform/login.py` (neutral, dispatches by OS like `platform/clock.py`): `current_login() -> str | None`; Linux: always `None`.
- `quit_marker.py` (neutral): `QUIT_MARKER_FILE = "quit-session.json"`; `write(state_dir: Path, login: str) -> None` (atomic, `{"login": "<login>"}`); `read(state_dir: Path) -> str | None` (`None` when missing, unreadable, invalid JSON or no string `login`); `exists(state_dir: Path) -> bool`; `remove(state_dir: Path) -> None` (missing is fine; other `OSError` propagates).
- `ServiceInstaller.start() -> list[str]`: Linux `systemctl --user start zerknij.service` when the unit file exists → `["Uruchomiono zerknij.service"]`, else `[]`; Windows the registered task's `Run(None)` → `["Uruchomiono zadanie Zerknij"]`, no task → `[]`; COM error → `ServiceError("Harmonogram zadań: błąd 0x<hresult:08x>")` as in `install`; `systemctl` failing → `ServiceError` as `install` reports it.

**Requirements:**
- `zerknij run` (`cli._run`), right after the `paths.bundle()` check: `login = current_login()`; when `quit_marker.read(state_dir)` equals `login` (and `login` is not `None`): log `quit_marker_skip` and return 0 before the legacy checks, migrations and the config load. Otherwise, when the marker file exists: remove it (log `quit_marker_removed`; a failure to remove is logged and the start goes on).
- `zerknij ui` and `zerknij settings`: when `quit_marker.exists(state_dir)`: remove it, `service.start()` (no `ServiceInstaller` on the platform: skip), then `bundle_commands.wait_api_up(client_url, token_file, 20 s)`; not up → exit 1 with the message `bundle-install` gives on its timeout (`"Daemon nie odpowiada po 20 s; szczegóły w <log file>"`, one shared function); up → continue as today. Without a marker: unchanged.
- `bundle-install` and `install-service`: `quit_marker.remove(paths.state_dir())` before `service.install(...)`; a failure to remove → exit 1 with `"Nie można usunąć <path>: <reason>"` (an upgrade must not end in a daemon that refuses to start).
- `current_login` is passed in as a parameter (default: `platform.login.current_login`) wherever the CLI uses it, so tests give a fake. Guard (`guards_windows.py`, autouse): `platform.windows.login.query_session_info_ex` replaced by a function that fails the test.

**Acceptance tests:**
- `test_login_logic.py`: `test_parse_login_level1` (a buffer built with `struct` at the documented offsets), `test_parse_login_other_level`, `test_parse_login_short_buffer`, `test_parse_login_zero_time`, `test_offset_matches_the_layout` (the offset recomputed from `ctypes` structures of `WTSINFOEX_LEVEL1_W`).
- `test_login.py` (`windows_only`): `test_current_login_parses_the_query`, `test_query_error_gives_none`, `test_guard_blocks_real_query`.
- `test_quit_marker.py`: `test_write_read_roundtrip`, `test_read_missing`, `test_read_malformed_json`, `test_read_without_login`, `test_remove_missing_is_fine`, `test_write_is_atomic` (a crash between temp and replace leaves no partial file).
- CLI and commands (fakes for `current_login`, the service and the waits): `test_run_exits_0_when_marker_names_this_login` (nothing built: no config read), `test_run_removes_marker_of_another_login_and_starts`, `test_run_removes_malformed_marker_and_starts`, `test_run_without_login_removes_marker`, `test_ui_with_marker_starts_service_and_waits`, `test_ui_with_marker_timeout_message`, `test_settings_with_marker_starts_service_and_waits`, `test_ui_without_marker_unchanged`, `test_bundle_install_removes_marker_first`, `test_install_service_removes_marker_first`, `test_marker_remove_failure_stops_install`.
- Services: Linux `test_start_runs_systemctl_start`, `test_start_without_unit_is_noop`; Windows (`windows_only`) `test_start_runs_task`, `test_start_missing_task_is_noop`, `test_start_com_error`.

**Deep review probes:** no path makes `run` exit 0 without a marker that equals a non-`None` login; a marker from another login never survives a start; `install-service`, `bundle-install`, `ui` and `settings` each leave no marker behind on success; the marker file is written only by T4's quit path (grep).

- [x] Tests first, red
- [x] Implement, full check green
- [x] Commit `feat(cli): quit until the next login (marker, start, shortcuts)`

### Task T4: `DesktopShell` and the loader

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/src/zerknij/contracts/desktop.py`, `daemon/src/zerknij/desktop_shell.py`; tests `tests/test_desktop_shell.py`, additions in `tests/core/test_loader.py`, `tests/test_app.py`, `tests/test_doctor*.py` as needed
- Modify: `core/loader.py`, `app.py`, `actions/settings.py` (share one panel-opening function), `tests/test_module_contract.py` (if it requires a module provider for every service key: core keys listed in `contracts.CORE_SERVICES`)

**Interfaces:**
- `contracts/desktop.py`: `DesktopError(Exception)` with `message: str`; `class DesktopShell(Protocol)`: `async def open_display(self) -> None`, `async def open_settings(self) -> None` (both raise `DesktopError`), `def quit_until_next_login(self) -> None`, `def source_label(self, topic: str) -> str`; `DESKTOP_SHELL: ServiceKey[DesktopShell] = ServiceKey("DesktopShell")`; `CORE_SERVICES: tuple[ServiceKey[Any], ...] = (DESKTOP_SHELL,)`.
- `desktop_shell.py`: `source_labels(modules: Sequence[Module[Any, Any]]) -> dict[str, str]` (note 4: module topics → `name` or `name (topic)`; `session` → `"Sesja"`, `clock` → `"Zegar"`); `DaemonDesktopShell(*, config: Config, token: str, launcher: AppLauncher | None, codes: LoginCodes, request_stop: Callable[[], None], state_dir: Path, labels: Mapping[str, str], current_login: Callable[[], str | None] = platform.login.current_login)`.
- `core/loader.build_modules(resolution, context, *, into=None, core_services: Mapping[ServiceKey[Any], object] = {})`: the core services seed the services each module may receive (only the keys it declares).

**Requirements:**
- `open_display`: `ui_launch.open_ui(config, token, launcher=...)`; no launcher → `DesktopError("Brak AppLauncher na tej platformie")`; `UiLaunchError`/`LaunchError` → `DesktopError` with their message.
- `open_settings`: the same function the `settings.open` action uses (moved or shared in `actions/settings.py`, no second copy): `panel_available` check, a code from `codes.issue()`, `ui_launch.open_settings`; errors → `DesktopError`.
- `quit_until_next_login`: `login = current_login()`; with a login: `quit_marker.write(state_dir, login)` (an `OSError` is logged as `quit_marker_failed` and the stop goes on); log `quit_requested`; `request_stop()`.
- `source_label(topic)`: from `labels`, else the topic.
- `Daemon`: creates `login_codes` before building modules; builds a `DaemonDesktopShell` with the daemon's `request_stop` (the `_no_stop` fallback stays for daemons without one) and `source_labels(modules)`; passes `core_services={DESKTOP_SHELL: shell}` to `build_modules`. `doctor` and the wizard pass none.
- Loader (note 3): in `_static_reason`, a missing capability gives `Disabled(..., ok=True)` when the module's section is not written in the config (implicit through `default_enabled`), `ok=False` otherwise. `resolve` stays pure.
- `actions/settings.py` behaviour unchanged (its tests stay green as they are).

**Acceptance tests:**
- `test_desktop_shell.py`: `test_source_labels_module_names`, `test_source_labels_topic_in_parentheses_for_multi_topic_modules`, `test_source_labels_core_topics`, `test_source_label_unknown_topic`, `test_open_display_calls_open_ui`, `test_open_display_without_launcher`, `test_open_display_error_message`, `test_open_settings_issues_code_and_opens`, `test_open_settings_panel_unavailable`, `test_quit_writes_marker_and_stops`, `test_quit_without_login_stops_without_marker`, `test_quit_marker_write_failure_still_stops`.
- `core/test_loader.py`: `test_missing_capability_with_implicit_section_is_ok`, `test_missing_capability_with_explicit_section_is_not_ok`, `test_build_modules_passes_declared_core_services_only`.
- `test_app.py`: `test_daemon_provides_desktop_shell_to_modules_that_ask` (a test module with `optional_requires=(DESKTOP_SHELL,)` receives it; one without does not).

- [x] Tests first, red
- [x] Implement, full check green
- [x] Commit `feat(core): desktop shell service for modules`

### Task T5: Module `tray` and docs

**Runs on:** pc30/Linux.

**Files:**
- Create: `daemon/src/zerknij/modules/tray/__init__.py`, `config.py`, `view.py`, `runner.py`, `i18n/pl.json`, `i18n/en.json`; tests `tests/modules/tray/test_manifest.py`, `test_view.py`, `test_runner.py`
- Modify: `modules/__init__.py` (`BUILTIN_MODULES`, `tray` last), tests pinning the module order (`FINAL_ORDER`), the doctor golden files that list module lines, `daemon/docs/setup.md` ("Windows: instalator": the tray icon and "Zakończ"), `daemon/docs/verification.md` (new section "Windows: ikona w zasobniku", rows from T7), `daemon/docs/modules.md` only if it lists the modules, root `CLAUDE.md` (capability list: `TrayIcon`; the Windows guards: `WindowsTray`, the WTS login query), `daemon/CLAUDE.md` (the spec and plan line under "Spec and plans")

**Interfaces:**
- `MODULE`: `id="tray"`, `name="Ikona w zasobniku"`, `section=TRAY_SECTION` (`TrayConfig(Strict)` with no fields, `default_enabled=True`), `requires_platform=frozenset({Capability.TrayIcon})`, `optional_requires=(DESKTOP_SHELL,)`, no topics, events, commands or setup.
- `view.py`: `TrayIcons` (frozen dataclass: `ok: Path`, `error: Path`; `default_icons()` from `importlib.resources` of `zerknij.modules.tray.icons`); `errors_phrase(count: int) -> str` ("1 błąd", "2 błędy"…"4 błędy", "5 błędów", "12 błędów", "22 błędy"); `tray_state(health: Mapping[str, Any] | None, *, label: Callable[[str], str], icons: TrayIcons) -> TrayState`.
- `runner.py`: `RETRY_S = 30.0`; `TrayRunner(*, tray: TrayIcon, store: StateStore, shell: DesktopShell, icons: TrayIcons, retry_s: float = RETRY_S)` with `start() -> None` (creates the task) and `async stop() -> None` (cancels and awaits it).

**Requirements:**
- `tray_state` (health as its JSON form, `HealthData.model_dump(mode="json")`):
  - `None` (not published yet): icon ok, tooltip `"Zerknij: uruchamianie"`, no lines.
  - Display line from `display_usb`: `connected` → `"Ekran: podłączony (<port>)"`; `searching` → `"Ekran: niepodłączony"`; `disabled` → `"Ekran: wyłączony"`; `problem` `permission` → `"Ekran: brak dostępu do portu"`, `version` → `"Ekran: nieobsługiwana wersja firmware"` (each problem is an error).
  - One line per `sources` entry with `status == "error"`, in `health`'s order: `"<label(topic)>: błąd"`.
  - Tooltip: `"Zerknij: <phrase>"` with phrase `ekran podłączony` / `ekran niepodłączony` / `ekran wyłączony` / `problem z ekranem`, plus `", " + errors_phrase(n)` when `n > 0` (`n` counts the display problem too); icon `error` when `n > 0`.
- `_build`: with no `DesktopShell` (doctor, wizard) → empty `ModuleParts()`; otherwise a `TrayRunner` with `on_start=[runner.start]`, `on_stop=[runner.stop]`.
- The runner: shows the state for the current `health` at once, then on every store batch that holds `health` shows the new state when it differs from the last one shown; runs `tray.run(on_command)` alongside. Commands: `OPEN_DISPLAY` → `shell.open_display()`, `OPEN_SETTINGS` → `shell.open_settings()` (each in a task; `DesktopError` and any other exception logged as `tray_command_failed` with the command and the exception class, the menu unaffected), `QUIT` → `shell.quit_until_next_login()`. `TrayError` or any exception from the loop: logged `tray_failed` (exception class and `TrayError.message`), retried after `retry_s`; cancellation propagates.
- i18n: `tray.name` ("Ikona w zasobniku" / "Tray icon"); the module has no checks, so no `tray.check_name` unless the catalog tests require it of every module (then "tray").
- Linux `doctor`: one new line `✔ moduł tray: …` (note 3), the rest byte for byte; the golden files updated for that line only.
- `docs/setup.md`, Windows section: the icon appears after login; its menu; "Zakończ" stops Zerknij until the next login, and the Start menu shortcuts start it again.

**Acceptance tests:**
- `test_manifest.py`: the fields above; `test_disabled_on_linux_with_ok_reason` (`linux_only`: loader resolution with the Linux platform, `ok=True`).
- `test_view.py`: `test_before_health`, `test_connected_display_no_errors`, `test_searching_display`, `test_disabled_display`, `test_permission_problem_is_an_error`, `test_version_problem_is_an_error`, `test_error_lines_use_labels_in_order`, `test_tooltip_counts_and_plurals` (1, 2, 4, 5, 12, 22), `test_icon_paths`, `test_default_icons_exist`.
- `test_runner.py` (a fake `TrayIcon`, a real `StateStore`, a fake shell): `test_shows_current_health_at_start`, `test_updates_on_health_change_only_when_different`, `test_ignores_other_topics`, `test_open_commands_call_shell`, `test_command_error_logged_and_menu_stays`, `test_quit_calls_shell`, `test_tray_error_retried_after_delay`, `test_stop_cancels`, `test_build_without_shell_is_empty`.

- [x] Tests first, red
- [x] Implement, docs, full check green
- [x] Commit `feat(tray): tray icon module` (docs in the same commit or `docs(tray): …`)

### Task T6: Installer for the live checks

**Runs on:** pc30/Linux.

- [x] `feat/windows-tray` with `main` merged if `main` moved; full check green.
- [x] `uv run python tools/windows_installer/build.py` (Docker image rebuilt by the script: about a minute more, the image was removed on 2026-11-03); the installer `daemon/dist/zerknij-setup-0.1.0+<sha>.exe`, SHA-256 recorded.
- [x] Branch `test/windows-tray` from `feat/windows-tray` with `zerknij-test/` holding the installer and a `README.md` (the T7 steps, the SHA-256, the privacy rules, "never merge this branch"); push; tell the user what to do on the Latitude.

### Task T7: Live checks (user)

**Runs on:** Latitude/Windows. Part A in Windows Sandbox with the installer (sign-out is not possible there); part B on the Latitude itself from the checkout (`feat/windows-tray`, `uv sync`, `uv run zerknij install-service`; the user backs up `%APPDATA%\zerknij\` first), because it needs a real login.

**Setup:** the Windows suite on the Latitude checkout: `uv run pytest -q` green (T2's and T3's `windows_only` tests listed above included).

**Part A: Windows Sandbox (installer):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LT1 | Install, panel open | the "Z" icon in the tray (or its overflow) within 10 s of the task start; tooltip "Zerknij: ekran …" | no icon and `tray_failed` in the log: record the exception, fix, rebuild |
| LT2 | A failing source (weather with an unreachable URL saved in the panel) | the icon turns red within one weather poll; the menu has "Pogoda: błąd"; the tooltip counts it | none |
| LT3 | "Otwórz ekran", "Otwórz ustawienia" | the display opens in an app window; the panel opens logged in | none |
| LT4 | "Zakończ" | the icon disappears; `daemon_stopped` in the log; after 3 min no `pythonw.exe` left running and `quit_marker_skip` lines in the log, one per minute | the task restarts a full daemon: record what `run` logged, fix |
| LT5 | Start menu "Zerknij – ustawienia" after LT4 | the daemon starts, the panel opens, the icon is back | none |
| LT6 | `Stop-Process -Name explorer` (Explorer restarts by itself) | the icon is back within 5 s of the taskbar | not back: record the log lines around the restart, fix |
| LT7 | "Zakończ", then the installer run again (upgrade) | `bundle-install: 0`, the daemon runs, the icon is back | none |

**Part B: the Latitude (checkout):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LT8 | Sign out and in | the icon after login without user action | the icon only after Explorer is up: `TaskbarCreated` path, record the delay |
| LT9 | "Zakończ", sign out and in | the daemon and the icon are back after login | the marker matched the new login: record both values, fix `LOGON_TIME_OFFSET` |
| LT10 | Display scale 150 % (Settings → Ekran), then 100 % | the icon is sharp at both (the 24 px and 16 px images) | blurred: record; ask whether to add sizes |
| LT11 | The board connected (if the user wants): the menu line "Ekran: podłączony (COMn)" | as expected | skipped without the board |

- [x] Setup; record LT1–LT11 in "Live check results" and in `docs/verification.md` "Windows: ikona w zasobniku"; fixes as `fix(…): …` (rebuilt on pc30 per T6, copied again by the user)
- [x] Restore part B: the checkout back on the branch the Latitude used before, `install-service`, the backup by the user
- [x] Commit `docs(tray): live check results (T7)` on `test/windows-tray` (only `daemon/` files), push

### Task T8: Merge and close

**Runs on:** pc30/Linux.

- [x] T7's commits cherry-picked onto `feat/windows-tray` without `zerknij-test/`; `main` merged if it moved; full check green; `git merge --ff-only feat/windows-tray` on `main`, `git push`.
- [x] pc30: `uv sync` in the main checkout, `uv run zerknij install-service`; `doctor` unchanged except the one ✔ "moduł tray" line.
- [x] Close #59, then #57, each with a comment naming the merge commit and `docs/verification.md` "Windows: ikona w zasobniku" (`gh issue comment`, then `gh issue close`); set both to Done in the GitHub Project "Road to public" with `gh api graphql`. Check first that #57 has no other open sub-issue.
- [ ] Remove the merged worktrees; delete `test/windows-tray` (on origin too) after asking the user. (Worktrees removed 2026-11-05; the branch waits for the user.)

---

## Live check results

Filled by T7 (date, machine, result, fallback chosen).

| # | Task | Result | Fallback used |
|---|---|---|---|
| Setup | T7 | 2026-11-05, Latitude (`DESKTOP-GQ2VCJ5`), `feat/windows-tray` at d949df9: 4419 passed, 171 skipped, 1 failed: `test_a_fresh_thread_has_no_com` (from the installer's COM fix) found COM working on a new thread, because a live thread of an earlier test holds the multithreaded apartment (implicit MTA); passes on its own. The test now skips in that case (commit on `test/windows-tray`). | test fixed |
| LT1 | T7 | 2026-11-05, Windows Sandbox, installer `0.1.0+23e228a` (SHA-256 checked): "Z" icon right after the install (`tray_icon_added` 0.5 s after `daemon_started`), tooltip "Zerknij: ekran brak płytki" (user). | none |
| LT2 | T7 | 2026-11-05, Sandbox: `api.open-meteo.com` blocked in `hosts` (the weather URL is not configurable; geocoding still reachable): red icon and the menu line as expected (user). The Sandbox log read at 12:37Z did not show it yet; the user confirmed it afterwards. | none |
| LT3 | T7 | 2026-11-05: reported ✔ by the user ("Otwórz ekran", "Otwórz ustawienia"); not visible in the log (opening does not log). | none |
| LT4 | T7 | 2026-11-05: icon gone and the daemon stopped (user). The Sandbox log read at 12:37Z did not show it yet; the user confirmed it afterwards. | none |
| LT5–LT11 | T7 | 2026-11-05: reported ✔ by the user without details after the session (shortcut start, Explorer restart, upgrade, sign-out, quit and sign-in, scaling, board line). | none |
