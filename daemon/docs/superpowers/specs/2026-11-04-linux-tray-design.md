# Linux tray icon — design

Issue: #59 (tray icon). Builds on the Windows tray (`2026-11-03-windows-tray-design.md` and its plan `plans/2026-11-03-windows-tray.md`, branch `feat/windows-tray`): the module `tray`, `TrayState`, the menu, the error rule (plan note 11), the `DesktopShell` service and the quit marker stay as they are; this spec adds the Linux side.

## Goal

On Ubuntu (GNOME with the AppIndicator extension, as Discord's icon) the same "Z" icon sits in the top bar's indicator area, with the same tooltip and menu as on Windows.

## Decisions (user, 2026-11-04)

1. The icon is a StatusNotifierItem with a DBusMenu, implemented on `dbus-fast` (already a Linux dependency); no GTK, no PyGObject, no new package.
2. "Zakończ" works as on Windows: the daemon stops until the next login and writes the quit marker; `zerknij ui` and `zerknij settings` with the marker present remove it, start the service and wait for the API (as the Windows Start menu shortcuts).
3. Live checks on pc30 (Ubuntu 22.04, GNOME 42); the Latitude's Ubuntu 24.04 (GNOME 46) optional.

## What the user sees

The same as on Windows (`2026-11-03-windows-tray-design.md`, "What the user sees"): the orange or red "Z", the tooltip, and the menu with the greyed-out status lines, "Otwórz ekran", "Otwórz ustawienia" and "Zakończ". A click on the icon opens the menu (the extension's behaviour for an item with a menu). The icon sits with the other indicators, left of the system's input-source indicator.

## Parts

1. **`platform/linux/tray.py`** (`assert sys.platform == "linux"`): `LinuxTray` implements `TrayIcon` (`platform/tray.py`, unchanged).
   - On its own connection to the session bus it exports `org.kde.StatusNotifierItem` (`Category` ApplicationStatus, `Id` "zerknij", `Title` "Zerknij", `Status` Active, `IconName`, `IconThemePath`, `ToolTip`, `ItemIsMenu` true, `Menu`) and `com.canonical.dbusmenu` (the layout from the same menu items as Windows: status lines disabled, separators, the three commands).
   - It registers with `org.kde.StatusNotifierWatcher` (`RegisterStatusNotifierItem`) under a well-known name `org.kde.StatusNotifierItem-<pid>-1`.
   - `show(state)` updates the properties and emits `NewIcon`, `NewToolTip` and the menu's `LayoutUpdated`.
   - A menu `Event` "clicked" on a command item hands the command to `on_command` on the event loop.
   - The watcher appearing later (`NameOwnerChanged` for `org.kde.StatusNotifierWatcher`, e.g. GNOME Shell restarted or the extension turned on) re-registers the item.
   - Cancelling `run` releases the name and closes the connection, so the icon goes.
2. **Icons.** The icon script (`tools/tray_icons.py`) also renders `ok.png` and `error.png` into the module's `icons/` directory (committed); `IconThemePath` is that directory, `IconName` "ok" or "error". `TrayState.icon` keeps naming the `.ico`; the Linux adapter uses the PNG with the same stem.
3. **No watcher** (GNOME without the AppIndicator extension): the adapter logs it and waits for the watcher; no error. `doctor` gains a line for the tray module: ✔ with the watcher present, ✔ "brak StatusNotifierWatcher (rozszerzenie AppIndicator wyłączone?)" without it.
4. **The login identity on Linux** (`platform/login.py`, today `None` on Linux): the user's graphical logind session (`Display` of the logind user) and that session's start timestamp, as `"<session id>-<timestamp>"`; `None` when there is no graphical session or logind cannot be asked.
5. **The platform.** `linux_platform()` builds `tray`, so the module `tray` is enabled on Linux by default (the ✔ "moduł tray: Wymaga TrayIcon, niedostępne na tej platformie" line goes).

## "Zakończ" on Linux

1. The daemon writes the quit marker with the Linux login identity and stops with exit code 0. The unit's `Restart=on-failure` does not restart it.
2. At the next login `graphical-session.target` starts the service again; `zerknij run` sees a marker of another login, removes it and starts (the Windows logic, unchanged).
3. `zerknij ui` and `zerknij settings` with the marker present: remove it, `systemctl --user start zerknij.service` (`ServiceInstaller.start()`), wait up to 20 s for the API, open the page (the Windows logic, unchanged).
4. `install-service` removes the marker before it starts the service (unchanged).

## Error handling

- The session bus not reachable, or the export failing: `run` raises `TrayError`, the module logs `tray_failed` and retries after 30 s (as on Windows).
- No watcher: not an error (above).

## Testing

- The adapter on a private `dbus-daemon` (`tests/helpers/fake_dbus.py`) with a fake watcher: registration, properties, the menu layout, `show` signals, a click event to a command, the watcher appearing later, cancel releasing the name.
- The login identity against a fake logind (the existing fake logind of the session tests, or a fake `loginctl` if the plan picks it).
- The icon script: both PNG files committed, their sizes and colours.
- `doctor` golden files: the tray lines.
- Live on pc30: the icon left of the input-source indicator; red with a failing source; the three menu items; "Zakończ", then `zerknij settings` brings it back; "Zakończ", sign out and in brings it back; GNOME Shell restart (X11 `Alt+F2 r`, or the extension off and on) brings the icon back.

## Order of work

After the Windows tray's T6 (`feat/windows-tray`), in parallel with its live checks: a plan, then the implementation on a branch from `feat/windows-tray`, merged together with it into `main`.
