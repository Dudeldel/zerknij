# Windows installer (M2) — design

Issues: #57 (epic), #58 (installer).

## Goal

Someone with the board and one `setup.exe` gets a fully working Zerknij on Windows 11 after configuring it in the settings panel, without a terminal, a checkout, ESP-IDF or Python of their own. Install, upgrade and uninstall work on a clean Windows machine (#58's done-when).

## Decisions (user, 2026-11-02)

1. Format: an Inno Setup `setup.exe`, installed per user without administrator rights.
2. Contents: everything a working setup needs: the Python runtime with the daemon and its packages, the Chrome/Edge extension, the Thunderbird add-on (XPI), the web display and the board firmware.
3. Firmware is flashed from a step in the panel's board wizard, only after the user clicks; never automatically.
4. Built on pc30 by one script; tested on the Latitude.
5. Unsigned for now; `docs/setup.md` explains the SmartScreen prompt ("Więcej informacji" → "Uruchom mimo to").
6. Uninstall always removes everything, user data included (config, secrets, tokens, state, logs).
7. The runtime is prepared on pc30 and the installer only copies files. This replaces the Windows daemon spec's "the installer will ship uv and the locked wheels" (decision 2 there): the same `uv.lock`, but resolved at build time, not on the user's machine.

## Build (pc30)

`tools/windows-installer/build.py` (run with `uv run` from `daemon/`) produces `dist/zerknij-setup-<version>.exe`:

1. **Clean tree.** Refuses to build from a dirty tree or untracked files under `daemon/src`, `display/` or `daemon/extensions`, so that the commit sha in the firmware and in `bundle.json` describes the build.
2. **Runtime.** Downloads a pinned python-build-standalone CPython 3.12 `x86_64-pc-windows-msvc` `install_only` archive (URL and SHA-256 pinned in the script; checked before use) into a build cache, unpacks it to `stage/runtime/`, and installs the daemon with its locked dependencies into it: `uv export --frozen --no-dev` to a requirements file, then `uv pip install --python-platform x86_64-pc-windows-msvc --python-version 3.12 --target stage/runtime/Lib/site-packages --only-binary :all: -r <requirements> .` (exact flags settled in the plan's first task). pywin32 must work without its post-install script (its `.pth` file); checked live.
3. **Web display.** Builds `display/build-web/index.html` (Emscripten, `-j8`) and copies it to `stage/share/ui/`.
4. **Firmware.** Builds `display/firmware` (ESP-IDF, `-j8`) and merges bootloader, partition table and app into one image with `esptool merge_bin` at offset `0x0`: `stage/share/firmware/zerknij-<sha>.bin`. The firmware version string is the same sha.
5. **Extensions.** Copies `extensions/chrome` to `stage/share/extensions/chrome/` and packs `stage/share/extensions/zerknij-thunderbird.xpi` the way `docs/setup.md` packs it.
6. **Manifest.** Writes `stage/bundle.json`: `{"version": "<pyproject version>+<sha>", "commit": "<sha>", "firmware": {"file": "share/firmware/zerknij-<sha>.bin", "version": "<sha>"}}`.
7. **Installer.** Compiles `tools/windows-installer/zerknij.iss` with Inno Setup 6 (`ISCC.exe`) under Wine, with the version passed as a define.

`build.py --check` validates an existing `stage/` (manifest fields, sha agreement, every listed file present) without building; the tests use it.

`esptool` is a dependency with the `sys_platform == 'win32'` marker, so it is in the runtime but not in the Linux venv.

## Layout on the user's machine

```
%LOCALAPPDATA%\Programs\Zerknij\
  runtime\pythonw.exe, python.exe, Lib\site-packages\…   Python + daemon + packages
  share\ui\index.html                                     web display
  share\extensions\chrome\                                extension, loaded unpacked
  share\extensions\zerknij-thunderbird.xpi
  share\firmware\zerknij-<sha>.bin
  bundle.json
```

Config and secrets stay in `%APPDATA%\zerknij\`, state and logs in `%LOCALAPPDATA%\zerknij\` (the Windows daemon spec's paths).

**Daemon side.** `paths.bundle()` returns the parsed `bundle.json` when it lies two levels above the running interpreter's `Lib` (i.e. next to `runtime\`), else `None` (a checkout). `extensions_dir()`, the XPI location used by the Thunderbird wizard, and the `ui.dir` written by `bundle-install` come from the bundle when there is one, from the checkout otherwise. A malformed `bundle.json` is a startup error with its path, not a silent fallback.

## Install, upgrade, uninstall

Inno handles files, shortcuts and the uninstaller; everything else is done by daemon commands so that it is testable:

- `zerknij bundle-install`: creates a minimal `config.yaml` if there is none (core keys only: `api` with defaults, `ui.dir` set to `share\ui`, `display_usb` enabled, no module sections); registers the autostart task with `runtime\pythonw.exe` (`ServiceInstaller.install`, which replaces an existing `Zerknij` task, e.g. one from a checkout) and starts it; waits up to 20 s until the daemon answers on its API. Exit code 0 on success; otherwise a Polish message on stderr naming the log file, exit code 1.
- `zerknij service-stop`: stops the autostart task (`ServiceInstaller.stop`, new) and waits up to 10 s for the daemon's process to exit. Exit code 0 when no daemon runs afterwards (also when none ran), 1 otherwise.
- `zerknij bundle-uninstall`: `service-stop`; removes the task (`ServiceInstaller.uninstall`, new); removes the Claude and Codex hooks if installed (the existing `claude-hooks uninstall` and `codex-hooks uninstall` logic). Best effort: each step's failure is reported, the rest still run, exit code 1 if any failed.

`ServiceInstaller` gains `stop()` and `uninstall()`; the Linux implementation stops and disables `zerknij.service` and removes its unit file, for parity of the Protocol (no new Linux CLI command).

**Install** (`zerknij.iss`: Polish UI, `PrivilegesRequired=lowest`, fixed `AppId`, `DefaultDirName={localappdata}\Programs\Zerknij`):
1. Copy the files.
2. Start menu: "Zerknij – ustawienia" (`runtime\pythonw.exe -X utf8 -m zerknij settings`) and "Zerknij – ekran" (`… -m zerknij ui`).
3. Run `runtime\python.exe -X utf8 -m zerknij bundle-install` hidden; on exit code 1 show its message and keep the files; running `setup.exe` again (after fixing the cause) re-runs it.
4. Finish page with "Otwórz ustawienia" checked.

**Upgrade** (a newer `setup.exe` with the same `AppId`): in `PrepareToInstall`, when an installation exists, run its `service-stop`; on failure abort with the message, nothing overwritten. Then the install steps; config and data are outside the program directory and stay.

**Uninstall:** run `bundle-uninstall`, then Inno removes the program directory and shortcuts, then deletes `%APPDATA%\zerknij` and `%LOCALAPPDATA%\zerknij`. The last page says the browser extension and the Thunderbird add-on must be removed in Chrome/Edge and Thunderbird by hand.

## Firmware step in the board wizard

The board wizard (`display_usb` in `settings/core_setup.py`) gets a step `firmware` before `board`, present only when `paths.bundle()` has a firmware image (a checkout flashes with `idf.py`, as today).

- **State shown:** "na płytce: `<version or brak odpowiedzi>`, w instalatorze: `<bundle version>`".
- **Passes** when `health.display_usb` reports a connected board with the bundle's version.
- **Otherwise** (different version, no answer, or a blank board) and when a port with `303a:1001` is present: a "Wgraj firmware" action. Without such a port: "Podłącz płytkę kablem USB" and a re-check.
- **Flashing:** the USB link releases the port (a new pause/resume on the link; its reconnect loop does not reopen the port while paused), the daemon runs `python.exe -X utf8 -m esptool --chip esp32s3 --port <COMn> --before default_reset --after hard_reset write_flash 0x0 <image>` as a child process (the platform's process-group helpers, no console window), parses its percentage lines into the step's progress, and resumes the link in every case. After a success the step waits up to 30 s for the board to report the bundle's version.
- **Failure:** the step fails with esptool's last error line and a hint ("Przytrzymaj BOOT, podłącz płytkę ponownie i spróbuj jeszcze raz"); the link is resumed.
- Actions are rejected while the session is locked, as all actions are.

## Error handling

- Build: every external tool (uv, emcmake/cmake, idf.py/esptool, ISCC under Wine) is checked before the first step; a failing step stops the build with its output; checksums are verified.
- `bundle-install` never overwrites an existing `config.yaml`.
- `service-stop` timing out aborts an upgrade before any file is replaced.
- `bundle-uninstall` is best effort so that a broken installation can still be removed.

## Testing

Automated (pc30, the local CI of `CLAUDE.md`):
- `paths.bundle()`: checkout, valid bundle, malformed `bundle.json`; resource paths in both layouts.
- `bundle-install`, `service-stop`, `bundle-uninstall` with a fake `ServiceInstaller` and temporary directories: minimal config created once and valid for `load_config`, existing config untouched, task installed, wait for the API (fake), failure messages; uninstall continues past a failing step.
- Linux `ServiceInstaller.stop`/`uninstall` against the `systemctl` fake; Windows ones (`windows_only`) against the fake Task Scheduler of W7.
- The firmware step with a fake esptool command and a fake link: passes on equal versions, offers the action otherwise, progress parsing, link resumed after success and failure, absent without a bundle.
- `build.py --check` on a fixture stage.

Live on the Latitude (with the user, about 45 minutes):
1. **Clean machine:** Windows Sandbox (enabled once as administrator). Install, panel opens, a module configured, upgrade from an older to a newer `setup.exe`, uninstall leaves no program directory, data directories, task or shortcuts.
2. **Real machine with the board:** back up `%APPDATA%\zerknij` first (uninstall deletes it). Install (the bundle's task replaces the checkout's `Zerknij` task), flash the firmware from the wizard, the board shows data, upgrade, uninstall, restore the backup and reinstall the checkout service if wanted.

Results go to `docs/verification.md` ("Windows installer").

## Order of work

1. Build spike: runtime with `--python-platform`, pywin32 without post-install, `ISCC` under Wine (checked on pc30, then the runtime started on the Latitude).
2. `paths.bundle()` and resource paths.
3. `ServiceInstaller.stop`/`uninstall`, `service-stop`, `bundle-install`, `bundle-uninstall`.
4. Link pause/resume and the firmware step.
5. `build.py` and `zerknij.iss`; `docs/setup.md` "Windows installer" section.
6. Live checks on the Latitude; fixes; merge.
