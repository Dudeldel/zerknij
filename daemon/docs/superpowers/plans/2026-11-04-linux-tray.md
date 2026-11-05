# Linux tray icon — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On Ubuntu the tray icon of the Windows plan sits in the top bar's indicator area (StatusNotifierItem with a DBusMenu), with the same tooltip and menu, and "Zakończ" stops the daemon until the next login.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-04-linux-tray-design.md` (decisions 1–3, not reopened here), on top of the Windows tray (`plans/2026-11-03-windows-tray.md`, branch `feat/windows-tray`: module `tray`, `TrayIcon`, `DesktopShell`, quit marker, `ServiceInstaller.start()`, the shortcut start in `zerknij ui`/`settings`). New: a `LinuxTray` adapter on `dbus-fast` exporting `org.kde.StatusNotifierItem` and `com.canonical.dbusmenu`, PNG icons, the Linux login identity from `loginctl`, a doctor line for the tray host. The menu model moves from the Windows logic into a neutral module both adapters use.

**Tech Stack:** Python 3.12 (uv), dbus-fast (service interfaces, as `tests/helpers/fake_dbus.py`), `loginctl` (systemd), Pillow (dev only, icon script), pytest with a private `dbus-daemon`, mypy strict, ruff.

**How to read this plan:** as the Windows tray plan: no code; binding names, interfaces, requirements, named acceptance tests, files and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen texts in Polish, quoted exactly.

**Issues:** #59 (closed by the Windows plan's T8 after both plans are merged).

---

## Ground rules

- **Branches.** `feat/linux-tray` from `feat/windows-tray` (23e228a). Each task in `.worktrees/ltray-<task>` on `feat/linux-tray-<task>`, merged back into `feat/linux-tray` after its review. Fixes landing on `feat/windows-tray` from its live checks (T7) are merged into `feat/linux-tray`. `feat/linux-tray` is merged into `feat/windows-tray` before the Windows plan's T8, which then merges both into `main`. On pc30 never run `uv sync` in the main checkout.
- **Full check per task**, local, as in the Windows plan: ruff check, ruff format --check, `mypy src tools`, `pytest -q`, the CPython 3.12.3 run in a venv in the scratchpad, `(cd extensions && node --test)`.
- **Reviews.** One combined review per task; **deep review** for L2 (a DBus service the shell talks to: a wrong signature hides the icon or crashes the indicator) and L3 (a wrong login identity keeps the daemon down after a login).
- **Tests never reach the real session bus, the real logind or real programs.** The adapter's tests use a private `dbus-daemon`; `loginctl` joins the guarded programs of `tests/helpers/guards_linux.py`; `linux_platform()` gets an inert tray in tests through a patch point (L2).
- **Privacy** as in the Windows plan. The tray shows only what `health` shows.
- **Windows behaviour unchanged** except the moved menu model (L2) and the new `TrayIcon.host_problem()` (Windows: always `None`), which gives Windows `doctor` one ✔ line too.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines. No features beyond the spec.

## Notes on the spec

1. **The menu model is shared.** `MenuItem`, `menu_items(lines)`, the command ids, labels and `command_for` move from `platform/windows/tray_logic.py` to the neutral `platform/tray_menu.py`; the Windows logic keeps only what is Windows-specific (messages, `opens_menu`, the tooltip cut) and imports the rest. Code under `platform/linux/` never imports `platform/windows/`.
2. **The tray host check is a capability method.** `doctor` builds the module without the desktop shell and cannot see the daemon's icon; it asks the platform instead: `TrayIcon.host_problem()`. Its line is ✔ either way (spec part 3).
3. **Login identity from `loginctl`.** `current_login()` is synchronous and is also called on the event loop (`DesktopShell.quit_until_next_login`), so it runs `loginctl` (2 s timeout) instead of an async DBus call. The session's `TimestampMonotonic` stands for its start time.
4. **Icons by name.** `IconThemePath` is the module's `icons/` directory and `IconName` "zerknij-" plus the stem of `TrayState.icon` ("zerknij-ok", "zerknij-error"); the PNG files are 44 px renders in `icons/` named `zerknij-ok.png`, `zerknij-error.png` (GNOME scales). The prefix matters: the AppIndicator extension looks the name up in every icon theme before `IconThemePath`, and Humanity (inherited by Yaru) has an `error` icon (L2 review, 2026-11-04). If LL1 shows no icon or a generic one, fallback: `IconPixmap` from raw ARGB32 files the script also writes (`ok.argb32`, `error.argb32`, 22 and 44 px), recorded as a fix.
5. **Clicks.** `ItemIsMenu` is true, so the AppIndicator extension opens the menu on a left click; `Activate`, `SecondaryActivate`, `ContextMenu` and `Scroll` exist and do nothing.

## Task order

| Task | Runs on | Starts after | Parallel group |
|---|---|---|---|
| L1 PNG icons | pc30 | this plan's commit | G1 |
| L2 `LinuxTray` and the shared menu model (deep) | pc30 | this plan's commit | G1 |
| L3 Linux login identity (deep) | pc30 | this plan's commit | G1 |
| L4 Module: host check, goldens, docs | pc30 | L1, L2, L3 | — |
| L5 Live checks (user) | pc30 | L4 | — |
| L6 Merge into `feat/windows-tray` | pc30 | L5 | — |

Shared files: `tools/tray_icons.py` (L1 only), `platform/tray.py` and `platform/linux/__init__.py` (L2 only), `tests/helpers/guards_linux.py` (L2 and L3 add separate lines), `platform/login.py` (L3 only).

---

### Task L1: PNG icons

**Files:** Modify `daemon/tools/tray_icons.py`, `daemon/tests/tools/test_tray_icons.py`. Create `daemon/src/zerknij/modules/tray/icons/ok.png`, `error.png` (and update `LICENSES.md` there to name them).

**Requirements:**
- `PNG_SIZE = 44`; `write_png(font, color, target)` writes one 44 × 44 RGBA render (`render`, unchanged); `main` writes both `.ico` (unchanged bytes for the same font) and both `.png`.
- Generated with the main checkout's font (`--font /home/pc30/Desktop/zerknij/display/assets-src/Inter-SemiBold.ttf`, git-ignored there).

**Acceptance tests:** `test_committed_pngs_size_and_mode` (44 × 44, RGBA), `test_committed_png_colours` (same pixel rules as the `.ico` test), `test_main_writes_icons_and_pngs` (with a font from the test, skipped without it).

- [x] Tests first, red; implement, generate, full check green
- [x] Commit `feat(tray): PNG icons for Linux`

### Task L2: `LinuxTray` and the shared menu model (deep review)

**Files:**
- Create: `daemon/src/zerknij/platform/tray_menu.py`, `platform/linux/tray.py`; tests `tests/platform/test_tray_menu.py`, `tests/platform/linux/test_tray.py` (`linux_only`)
- Modify: `platform/tray.py` (`host_problem`), `platform/windows/tray_logic.py`, `platform/windows/tray.py` (imports; `host_problem` → `None`), `platform/linux/__init__.py` (`tray`), `tests/platform/windows/test_tray_logic.py` (moved tests), `tests/helpers/guards_linux.py` (patch point), tests pinning Linux platform fields

**Interfaces:**
- `platform/tray_menu.py`: `MenuItem`, `menu_items`, `command_for`, `MENU_OPEN_DISPLAY`/`MENU_OPEN_SETTINGS`/`MENU_QUIT`, the three labels: moved unchanged from `tray_logic.py` (same values).
- `TrayIcon.host_problem(self) -> Awaitable[str | None]` (`async def`): `None` when the icon has somewhere to go; else a Polish reason for `doctor`. Windows: `None`.
- `platform/linux/tray.py`: `LinuxTray(*, bus_address: str | None = None, pid: int | None = None)` implements `TrayIcon`; constants `ITEM_PATH = "/StatusNotifierItem"`, `MENU_PATH = "/MenuBar"`, `WATCHER_NAME = "org.kde.StatusNotifierWatcher"`, `WATCHER_PATH = "/StatusNotifierWatcher"`, `NO_WATCHER = "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)"`.

**Requirements:**
- `run(on_command)`: its own `MessageBus` connection (address `bus_address`, else the session bus from the environment); exports the item interface at `ITEM_PATH` and the menu at `MENU_PATH`; requests the name `org.kde.StatusNotifierItem-<pid>-1`; registers with the watcher when it has an owner (`RegisterStatusNotifierItem(<bus name>)`), and again whenever `NameOwnerChanged` gives the watcher a new owner; when there is none, logs `tray_no_watcher` once and waits. It holds until cancelled; on cancel it releases the name and disconnects (the icon goes). A failed connection or export, or the connection lost while running: `TrayError("Ikona w zasobniku: <exception class>")`.
- Item interface `org.kde.StatusNotifierItem` (properties read-only): `Category` "ApplicationStatus", `Id` "zerknij", `Title` "Zerknij", `Status` "Active", `IconName` (stem of `TrayState.icon`), `IconThemePath` (its directory), `ToolTip` `(sa(iiay)ss)` = ("", [], "Zerknij", tooltip), `ItemIsMenu` true, `Menu` (`o`, `MENU_PATH`); methods `Activate(ii)`, `SecondaryActivate(ii)`, `ContextMenu(ii)`, `Scroll(is)` do nothing; signals `NewIcon`, `NewToolTip`, `NewTitle`, `NewStatus(s)`.
- Menu interface `com.canonical.dbusmenu`: properties `Version` 3, `TextDirection` "ltr", `Status` "normal", `IconThemePath` []; `GetLayout(iias) → (u(ia{sv}av))` with root id 0 and children from `menu_items(lines)` (status lines `enabled: false`; separators `type: "separator"`; commands their menu ids as item ids, `label` with "_" doubled); `GetGroupProperties(aias) → a(ia{sv})`, `GetProperty(is) → v`, `Event(isvu)`, `EventGroup(a(isvu)) → ai`, `AboutToShow(i) → b` (false), `AboutToShowGroup(ai) → (aiai)`; signals `LayoutUpdated(ui)`, `ItemsPropertiesUpdated(a(ia{sv})a(ias))`. An `Event` "clicked" on a command id calls `on_command(command)` (on the loop; an exception is logged `tray_command_failed`, the menu stays). Status-line ids are not commands.
- `show(state)` before or during `run`: the latest state wins; during `run`, a changed icon emits `NewIcon`, a changed tooltip `NewToolTip`, changed lines a `LayoutUpdated` with the next revision. After cancel: no effect, no exception.
- `host_problem()`: a short connection to the session bus, `NameHasOwner(WATCHER_NAME)`; no owner → `NO_WATCHER`; the bus not reachable → `"brak szyny sesji DBus"`.
- `linux_platform()` builds `tray=LinuxTray(bus_address=session_bus_address)`, overridable by name. Patch point for tests (`guards_linux.py`, as `LinuxSystemStats`): the `LinuxTray` factory in `zerknij.platform.linux` is replaced by an inert fake (`tests/helpers/fake_tray.py`: `run` waits until cancelled, `show` records, `host_problem` → `None`), so `make_daemon` and `doctor` tests never connect.

**Acceptance tests:**
- `test_tray_menu.py`: the moved menu tests (ids, order, greyed lines, `command_for`).
- `tests/platform/linux/test_tray.py` (private bus, a fake watcher service in the test): `test_registers_with_watcher`, `test_item_properties`, `test_tooltip_property`, `test_menu_layout_without_lines`, `test_menu_layout_with_status_lines_disabled`, `test_click_event_calls_command`, `test_click_on_status_line_does_nothing`, `test_command_error_logged`, `test_show_emits_new_icon_and_tooltip`, `test_show_lines_emits_layout_updated_with_new_revision`, `test_show_before_run`, `test_no_watcher_then_watcher_appears_registers`, `test_watcher_restart_registers_again`, `test_cancel_releases_name`, `test_show_after_cancel_does_nothing`, `test_bus_unreachable_raises_tray_error`, `test_host_problem_with_and_without_watcher`, `test_underscore_label_doubled`, `test_linux_platform_has_tray`.

**Deep review probes:** every exported signature matches the published interfaces (introspect the exported objects on the private bus and compare with the StatusNotifierItem and dbusmenu specs); no handler raises into dbus-fast (a failing handler logs and replies with an error, never kills the connection); a cancel with a pending `GetLayout` stops promptly; 100 `show` calls with alternating states leave one connection and no growing state.

- [x] Tests first, red; implement, full check green
- [x] Commit `feat(platform): Linux tray icon over StatusNotifierItem`

### Task L3: Linux login identity (deep review)

**Files:** Create `daemon/src/zerknij/platform/linux/login.py`, `tests/platform/linux/test_login.py` (`linux_only`). Modify `platform/login.py` (Linux branch), `tests/helpers/guards_linux.py` (`loginctl` in the guarded programs), tests that assume `current_login()` is `None` on Linux.

**Interfaces:** `platform/linux/login.py`: `current_login(*, run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run, uid: int | None = None) -> str | None`.

**Requirements:**
- `loginctl show-user <uid> -p Display --value` gives the graphical session id (empty: `None`); `loginctl show-session <id> -p TimestampMonotonic --value` gives an integer; result `"<id>-<timestamp>"`. Each call with `timeout=2`, `check=False`, text output, `env` with `LC_ALL=C`.
- A missing `loginctl`, a non-zero exit, a timeout or a non-integer timestamp: logged `login_query_failed` (exception class or exit code only), `None`.
- `platform/login.py` dispatches Linux to it (still `None` on other systems besides Windows).

**Acceptance tests:** `test_login_from_display_session`, `test_no_display_session`, `test_loginctl_missing`, `test_loginctl_fails`, `test_timeout`, `test_bad_timestamp`, `test_guard_blocks_real_loginctl` (the guarded program exits 97).

**Deep review probes:** a quit and a later start in the same login give equal identities (same commands, same output); a new login gives a different one (another session id or timestamp); every failure gives `None`, so `run` starts the daemon (never a skip on failure); no path reaches the real `loginctl` in tests.

- [x] Tests first, red; implement, full check green
- [x] Commit `feat(platform): Linux login identity from logind`

### Task L4: Module host check, goldens, docs

**Files:** Modify `modules/tray/__init__.py` (and a `checks.py`), `modules/tray/i18n/{pl,en}.json`, tests in `tests/modules/tray/`, the doctor golden files, `daemon/docs/setup.md`, `daemon/docs/verification.md`, root `CLAUDE.md`, `daemon/CLAUDE.md`.

**Requirements:**
- `_build` without a desktop shell (doctor) returns `ModuleParts(checks=[host_check])`; with a shell as today plus the same check. The check (`tray.check_name` "zasobnik" / "tray host"): always ok; detail `tray.check.ok` ("ikona w obszarze powiadomień" / "icon in the notification area") when `host_problem()` is `None`, else `tray.check.problem` with the reason.
- Linux `doctor`: the "moduł tray: Wymaga TrayIcon, niedostępne na tej platformie" line becomes the module's normal enabled line and the new check line; goldens updated for those lines only.
- `docs/setup.md`: the tray section says the icon also appears on Ubuntu (AppIndicator extension, on by default on Ubuntu); "Zakończ" on Linux stops `zerknij.service` until the next login, `zerknij ui` or `zerknij settings` start it again. `docs/verification.md`: section "Linux: ikona w zasobniku" with an empty table for LL1–LL7. Root `CLAUDE.md`: `loginctl` among the guarded Linux programs, the tray patch point next to `LinuxSystemStats`. `daemon/CLAUDE.md`: the spec and plan line.

**Acceptance tests:** `test_check_without_problem`, `test_check_with_problem`, `test_build_without_shell_has_only_the_check`, the doctor goldens.

- [x] Tests first, red; implement, docs, full check green
- [x] Commit `feat(tray): tray icon on Linux (doctor line, docs)`

### Task L5: Live checks (user, pc30)

**Setup:** `uv sync` in the `feat/linux-tray` worktree, `uv run zerknij install-service` there (the service runs from the worktree until L6). Results in `docs/verification.md` "Linux: ikona w zasobniku" and in this plan's table.

| # | Check | Expected | Fallback |
|---|---|---|---|
| LL1 | After the install | the orange "Z" left of the input-source indicator; tooltip "Zerknij: ekran …" | no or generic icon: note 4's `IconPixmap` fallback |
| LL2 | A failing source (one that already fails, or weather with a bad URL in the panel, undone afterwards) | red icon, its menu line, the tooltip counts it | none |
| LL3 | "Otwórz ekran", "Otwórz ustawienia" | the display, the panel logged in | none |
| LL4 | "Zakończ", then `uv run zerknij settings` | the icon goes, `systemctl --user is-active zerknij` says inactive; then the service starts, the panel opens, the icon is back | none |
| LL5 | "Zakończ", sign out and in | the service and the icon are back | record `login_*` and `quit_marker_*` log lines, fix |
| LL6 | `gnome-extensions disable ubuntu-appindicators@ubuntu.com`, then `uv run zerknij doctor`, then `enable` | the icon goes; doctor ✔ "zasobnik: brak StatusNotifierWatcher …"; the icon is back after enable | not back: record, fix the re-registration |
| LL7 | The board connected | menu line "Ekran: podłączony (/dev/ttyACM0)" | none |

- [x] Run LL1–LL7 with the user; fixes as `fix(…): …`
- [x] Commit `docs(tray): Linux live check results (L5)`

### Task L6: Merge into `feat/windows-tray`

- [x] `feat/windows-tray` merged into `feat/linux-tray` if it moved; full check green; `feat/linux-tray` merged into `feat/windows-tray` (fast-forward when possible), push.
- [x] The service stays on the worktree until the Windows plan's T8, which merges into `main` and reinstalls the service from the main checkout; remove the `ltray-*` worktrees after that.

---

## Live check results

| # | Task | Result | Fallback used |
|---|---|---|---|
| LL1–LL5 | L5 | ✔ 2026-11-04, pc30 (Ubuntu 22.04, GNOME 42), the user clicked through, no details; LL4 also seen in the log (marker written, `zerknij settings` started the service and removed it) | none |
| LL6 | L5 | ✔ 2026-11-04: doctor "brak StatusNotifierWatcher …" with the extension off, the icon registered again after enable | none |
| LL7 | L5 | ✔ 2026-11-04: board on `/dev/ttyACM0` | none |
