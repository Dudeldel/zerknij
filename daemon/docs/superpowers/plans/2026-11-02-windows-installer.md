# M2: Windows installer — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One unsigned `setup.exe`, built on pc30, installs Zerknij per user on Windows 11 with everything a working setup needs (runtime, daemon, web display, Chrome/Edge extension, Thunderbird add-on, board firmware), registers the autostart task, opens the settings panel, flashes the board from the board wizard, upgrades in place and uninstalls without leftovers.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-02-windows-installer-design.md` (decisions 1–7, not reopened here). A build script on pc30 stages a python-build-standalone runtime with the locked packages installed into it, the web display, the merged firmware image and the extension directories, writes `bundle.json`, and compiles an Inno Setup script with Inno Setup under Wine in a Docker container. Inno only copies files and calls three new daemon commands (`bundle-install`, `service-stop`, `bundle-uninstall`), so the install logic is Python with tests. The daemon finds its resources through `paths.bundle()`; the board wizard gets three firmware steps that drive esptool as a child process while the USB link has released the port.

**Tech Stack:** Python 3.12 (uv, python-build-standalone), Inno Setup 6 (Wine in Docker), esptool 5, ESP-IDF v6.1, emsdk, pywin32, aiohttp, pydantic 2, pytest, mypy strict, ruff.

**How to read this plan:** like the Windows and settings panel plans: no code. Each task gives binding names and interfaces, requirements, named acceptance tests, the files, and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen, CLI and installer texts in Polish, quoted exactly where this plan introduces them.

**Issues:** #57 (epic), #58 (installer). Both are closed in I7.

---

## Ground rules

- **Branches and worktrees.** `feat/windows-installer` from `main` after this plan's commit. Each task works in `.worktrees/installer-<task>` (e.g. `.worktrees/installer-i3`) on `feat/windows-installer-<task>` branched from the current `feat/windows-installer`, merged back after its review. Only I7 merges into `main`. On pc30 never run `uv sync` in the main checkout (the service runs from it).
- **Where a task runs.** **pc30/Linux** (Claude Code on pc30) or **Latitude/Windows** (Claude Code on the Latitude's Windows 11; the user is present where the task says so). Artifacts built on pc30 reach the Latitude by hand (USB stick or network share, user decision 2026-11-02): a Latitude task starts with "the user puts `<files>` in `%USERPROFILE%\Downloads\zerknij-test\`".
- **Full check per task, local.** GitHub Actions are disabled (2026-10-27), so every check runs locally. In `daemon/` on pc30: `uv run ruff check src tests`, `uv run ruff format --check src tests`, `uv run mypy src` (from I5 on with `tools` added to all three), `uv run pytest -q`, and the CPython 3.12.3 run (`UV_PROJECT_ENVIRONMENT=.venv-3123 uv sync --locked --python 3.12.3`, then `UV_PROJECT_ENVIRONMENT=.venv-3123 uv run --python 3.12.3 pytest -q`). `windows_only` tests are skipped on pc30; they run in the Latitude checkout (`uv run pytest -q` there) in I1 and I6, and any task that adds `windows_only` tests lists them so I6 runs them. Builds on pc30 use `-j8` at most and nothing memory-hungry runs (minikube).
- **Reviews.** One combined review (spec compliance and quality) per task. **Deep review** for I3 (uninstall removes things; stopping decides whether an upgrade may overwrite files) and I4 (the link release and flashing): the reviewer reads every changed line and runs the probes the task lists. Reviewers read the task's diff and the files it names.
- **No real programs, ports or services in tests.** The existing guards stay (fake `systemctl`, Task Scheduler guard, serial port guards). esptool is never run for real in tests: a fake is a `sys.executable` script printing recorded lines. Docker, Wine, ESP-IDF and emsdk are never started by tests; build steps take their commands as parameters and tests pass fakes.
- **Privacy.** Never read `~/.config/zerknij*`, `~/.config/deskstation*`, `%APPDATA%\zerknij\`, `%USERPROFILE%\.claude\.credentials.json` or `%USERPROFILE%\.codex\auth.json`. On the Latitude the user makes the backup of `%APPDATA%\zerknij\` themselves. Probes log codes, names, sizes and times only.
- **Firmware.** Flashed only where a step says so and only after the user says yes at that moment. Before any flash compare the board's version (`zerknij doctor`, "ekran USB") with `main` (`git merge-base --is-ancestor`); an unknown version means newer work from elsewhere: ask.
- **Linux behaviour unchanged** except what this plan adds: `ServiceInstaller.stop`/`uninstall` (no new Linux CLI behaviour beyond the three commands, which refuse to run outside a bundle), the board wizard as today without a bundle, `protocol/schema.json` byte for byte.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines. No features beyond the spec.

## Notes on the spec

Decided while planning (2026-11-02); the spec stays as committed, these notes rule where they differ.

1. **Thunderbird add-on.** The bundle ships the add-on's directory (`share\extensions\thunderbird\`), not a prebuilt XPI: the mail wizard already packs the XPI from `extensions_dir() / "thunderbird"` into the state directory (`modules/mail/setup.py`, `xpi.py`), so a bundle and a checkout take the same path and the user still gets an XPI path to copy. `build.py` does not pack an XPI.
2. **Inno under Wine in Docker.** pc30 has Docker but no Wine (installing it needs `sudo`). `build.py` builds a local image from `daemon/tools/windows_installer/Dockerfile` (Debian slim pinned by digest, Wine, the official Inno Setup 6 installer checked by a pinned SHA-256) and runs `ISCC.exe` in it with the stage mounted.
3. **Tools location.** `daemon/tools/windows_installer/` (an importable name, so tests load `build.py`), not `tools/windows-installer/`. The output goes to `daemon/dist/` (git-ignored); the stage and caches to `daemon/build/windows-installer/` (git-ignored, added in I5).
4. **Where `bundle.json` is.** In `Path(sys.prefix).parent` (next to `runtime\`). A python-build-standalone runtime has no `pyvenv.cfg`; `sys.prefix` is the `runtime` directory.
5. **The daemon's executable.** `platform/windows/paths.daemon_executable(prefix)` returns `prefix\Scripts\pythonw.exe` when `prefix\pyvenv.cfg` exists (a checkout's venv), else `prefix\pythonw.exe` (the bundle). The restart helper and `runs_this_process()` (S24, LR4: the daemon's pid or its parent's) work unchanged: without the venv launcher `EnginePID` is the daemon's own pid.
6. **`bundle-install --report <file>`.** Inno cannot read a hidden process's stderr, so the command also writes its failure message (UTF-8) to the file given; Inno shows that text.
7. **"Stopped" means the API no longer answers.** `service-stop` and `bundle-uninstall` ask the service manager to stop, then wait until `api.client_url` refuses connections. This also catches a daemon started by hand, which would hold the runtime's files as well.
8. **Firmware step as three engine steps.** No wizard engine change: `firmware` (an info step whose values show both versions), `flash` (an action step "Wgraj firmware") and `flashing` (a wait step polling progress), then the existing `board` wait.
9. **Locked session.** Wizard calls are panel requests, not protocol actions; the flash step follows the panel's access rules like every wizard step and adds no lock rule. The spec's sentence about locked actions does not apply.
10. **Upgrade test.** Needs two installers from two commits of the branch: I5 builds one before and one after its last docs commit.
11. **`-s` on every interpreter run (after I6, E2).** The `._pth` file sets isolated mode but leaves the user site directory on, so the task, the restart helper, esptool, the Start menu shortcuts and the installer's own runs pass `-s`.
12. **Claude off in the minimal config (after I6, user decision 2026-11-03).** `bundle-install` writes `claude: {enabled: false}` next to the core keys (the spec says core keys only): the module is on by default and a fresh installation's `doctor` showed ✘ for Claude Code's hooks and ccusage. Its wizard turns it on. The browser module stays on (Google, Atlassian and mail require its URL opener); the disconnected extension's hint names the settings panel instead of `docs/setup.md`.

## Target layout

```
daemon/
  tools/windows_installer/
    build.py              stage + bundle.json + ISCC (CLI: build, --check)
    zerknij.iss           Inno Setup script (Polish, per user)
    Dockerfile            Wine + Inno Setup 6
  src/zerknij/
    paths.py              + Bundle, BundleFirmware, BundleError, bundle(), extensions_dir()
    bundle_commands.py    bundle-install, service-stop, bundle-uninstall (neutral)
    cli.py                + the three commands
    platform/service.py   + ServiceInstaller.stop(), uninstall()
    platform/linux/service.py, platform/windows/service.py (+ service_logic.py texts)
    platform/windows/paths.py   daemon_executable rule (note 5)
    usblink/link.py       + UsbDisplayLink.port_released()
    usblink/flash.py      esptool command, progress parser, FirmwareFlasher
    settings/core_setup.py  + board_setup(firmware), firmware steps
    settings/api.py, settings/wizard.py, app.py   wiring of the flasher
    i18n/pl.json, i18n/en.json   new core texts
  tests/
    test_paths_bundle.py, test_bundle_commands.py, tools/test_windows_installer_build.py
    usblink/test_link_release.py, usblink/test_flash.py, settings/test_board_firmware.py
    platform/{linux,windows}/test_service*.py additions
    fixtures/esptool/   recorded esptool output (I1)
```

## Task order

| Task | Runs on | Starts after | Parallel group |
|---|---|---|---|
| I0 Build spike: runtime, wheel contents, Inno in Docker | pc30/Linux | this plan's commit | G0 |
| I1 Spike on Windows: runtime, probe installer, esptool | Latitude/Windows | I0 | G1 |
| I2 `paths.bundle()` and resource paths | pc30/Linux | I0 | G1 with I1 |
| I3 Stop, uninstall and the three commands (deep) | pc30/Linux | I2 | G2 |
| I4 Link release, flasher and firmware steps (deep) | pc30/Linux | I1, I2 | G2 with I3 |
| I5 `build.py`, `zerknij.iss`, Dockerfile, docs | pc30/Linux | I3, I4 | G3 |
| I6 Live checks on the Latitude (user) | Latitude/Windows | I5 | — |
| I7 Merge and close | pc30/Linux | I6 | — |

Shared files: `src/zerknij/cli.py` (I3 only), `i18n/pl.json` and `en.json` (I3 and I4 add disjoint keys; conflicts are line additions), `pyproject.toml` and `uv.lock` (I4 adds esptool).

---

### Task I0: Build spike: runtime, wheel contents, Inno in Docker

**Runs on:** pc30/Linux. Throwaway scripts in the session scratchpad; nothing committed except the results.

**Live check:**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LB1 | `uv export --frozen --no-dev --no-emit-project` (with hashes) to a requirements file, then `uv pip install --python-platform x86_64-pc-windows-msvc --python-version 3.12 --target <dir> --only-binary :all: --require-hashes -r <file>`, with `esptool>=5,<6` added to a scratch copy of `pyproject.toml` and locked there | every package resolves to a `win_amd64` or `py3-none-any` wheel; list the packages with compiled parts | a pure-Python package without a wheel: allow building just that one (`--no-binary` exceptions named in `build.py`), record it; a compiled package without a Windows wheel: ask |
| LB2 | `uv build --wheel` of `daemon/`: the wheel's file list against `git ls-files src/zerknij` (all non-Python files: `settings_ui/**`, `i18n/*.json`, module catalogs, icons, `LICENSES.md`) | every tracked file is in the wheel | add the missing patterns to `[tool.hatch.build.targets.wheel]`, record |
| LB3 | python-build-standalone: the newest release with CPython 3.12 `x86_64-pc-windows-msvc` `install_only` (`.tar.gz`), its SHA-256 from the release's checksum file | archive unpacks to `python/` with `python.exe`, `pythonw.exe`, `Lib/`, `DLLs/`, no `pyvenv.cfg` | record the layout; `build.py` follows it |
| LB4 | A Docker image from a scratch `Dockerfile` (Debian slim, `wine` from Debian, the Inno Setup 6 installer from jrsoftware.org run with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` under Wine, headless): `ISCC.exe` compiles a probe script (per user, Polish, one file, one Start menu shortcut, `PrivilegesRequired=lowest`, `MinVersion=10.0.22000`) | a `probe-setup.exe` is produced; build time and image size recorded | Wine needs a display: add `xvfb-run`; still failing: ask (the user installs Wine on pc30, or ISCC runs on the Latitude) |

**Output for I1:** `runtime-probe.zip` (LB3's runtime with LB1's packages and LB2's wheel installed into `Lib\site-packages`) and `probe-setup.exe`, both in the scratchpad; the user copies them to the Latitude.

- [ ] Run LB1–LB4; record results in "Live check results" (pins: python-build-standalone release tag, file name, SHA-256; Inno Setup version, installer SHA-256; Debian image digest); commit `docs(installer): build spike results (I0)`
- [ ] Hand `runtime-probe.zip` and `probe-setup.exe` to the user

### Task I1: Spike on Windows: runtime, probe installer, esptool

**Runs on:** Latitude/Windows. The agent alone, except LW3's SmartScreen click and LW5's yes/no. The user puts I0's two files in `%USERPROFILE%\Downloads\zerknij-test\`, and `display/firmware`'s merged image of the board's current version if LW5 is wanted (I0 builds it on request with `esptool merge-bin`, from the `flasher_args.json` of a build at that version).

**Live check** (the runtime unpacked to `%USERPROFILE%\Downloads\zerknij-test\runtime`; a scratch `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR`, `api.listen: 127.0.0.1:18765`, `display_usb.enabled: false` except in LW4/LW5):

| # | Check | Expected | Fallback |
|---|---|---|---|
| LW1 | `runtime\python.exe -X utf8 -c "import zerknij.cli, win32api, win32com.client, pywintypes, pythoncom, winrt.windows.media.control, comtypes, pycaw, psutil, serial, esptool"` | imports work without pywin32's post-install script | copy `pywintypes312.dll` and `pythoncom312.dll` from `Lib\site-packages\pywin32_system32` next to `python.exe` in `build.py`; record |
| LW2 | `runtime\python.exe -X utf8 -m zerknij doctor` with the scratch config; then `runtime\pythonw.exe -X utf8 -m zerknij run` started from PowerShell, `zerknij state health` answers, process stopped | doctor runs; the daemon starts without a console window and answers | ask |
| LW3 | `probe-setup.exe`: SmartScreen prompt ("System Windows ochronił ten komputer", "Więcej informacji" → "Uruchom mimo to"), no UAC prompt, installs under `%LOCALAPPDATA%\Programs\`, shortcut works, appears in Settings → Aplikacje, uninstalls | as expected; exact SmartScreen texts recorded for `docs/setup.md` | ask |
| LW4 | The checkout's `Zerknij` task stopped (`schtasks /End /TN Zerknij`); `runtime\python.exe -m esptool --chip esp32s3 --port <COMn> chip-id`, then `read-flash 0x0 0x40000 <scratch file>`; task started again | the board answers; the `read-flash` progress lines saved as `daemon/tests/fixtures/esptool/read_flash.txt` | no answer: try `--before usb-reset`; still none: ask |
| LW5 | Only after the user says yes, with an image of the version already on the board: `write-flash 0x0 <image>` with `--before default-reset --after hard-reset` | the board restarts into the app without buttons, `doctor` shows the same version; the output saved as `daemon/tests/fixtures/esptool/write_flash.txt` (and `write_flash_failed.txt` from a run with the board unplugged mid-way, only if the user agrees) | the user says no: I4 writes the parser from esptool 5's format strings, and I6 records the real output and adjusts the parser |

- [x] Run LW1–LW5; record; commit the fixtures and `docs(installer): Windows spike results (I1)`
- [x] The Latitude checkout on `feat/windows-installer`: `uv run pytest -q` green (the `windows_only` baseline before I2–I4)

### Task I2: `paths.bundle()` and resource paths

**Runs on:** pc30/Linux.

**Files:**
- Modify: `daemon/src/zerknij/paths.py`, `daemon/src/zerknij/platform/windows/paths.py`, `daemon/src/zerknij/cli.py` (`_run` handles `BundleError`)
- Create: `daemon/tests/test_paths_bundle.py`; additions in `daemon/tests/platform/windows/test_paths.py` (`windows_only`)

**Interfaces:**
- `paths.BUNDLE_FILE = "bundle.json"`.
- `paths.BundleFirmware(file: Path, version: str)` (frozen dataclass; `file` absolute).
- `paths.Bundle(root: Path, version: str, commit: str, firmware: BundleFirmware | None)` with property `python: Path` = `root / "runtime" / "python.exe"`, `share: Path` = `root / "share"`.
- `paths.BundleError(Exception)` with `message: str`.
- `paths.bundle(prefix: Path | None = None) -> Bundle | None`: reads `<prefix or Path(sys.prefix)>.parent / "bundle.json"`; `None` when the file does not exist; cached per prefix (`functools.cache` on a private reader).
- `paths.extensions_dir()`: `bundle().share / "extensions"` with a bundle, the checkout's `daemon/extensions` otherwise (docstring updated).

**Requirements:**
- `bundle.json` schema (pydantic, strict, extra keys forbidden): `version` (str, non-empty), `commit` (str, 7–40 hex), `firmware` (optional object: `file` (relative POSIX path), `version` (str, 1–32 printable ASCII, as `usblink.link.safe_firmware` accepts)).
- `firmware.file` resolved against the root must stay inside the root (no `..`, not absolute) and exist; otherwise `BundleError`.
- Every failure (unreadable file, invalid JSON, schema error, bad path) raises `BundleError` with the message `"Uszkodzony plik <path>: <reason>"`, the reason from constants (`"nieczytelny"`, `"niepoprawny JSON"`, `"brak pola <name>"` / `"niepoprawne pole <name>"`, `"plik firmware poza katalogiem instalacji"`, `"brak pliku firmware <file>"`).
- `cli._run`: `BundleError` is reported like a `ConfigError` (message on stderr and in the log, exit code 2: a broken installation is not retried).
- Windows `daemon_executable(prefix)` per note 5.

**Acceptance tests:**
- `test_paths_bundle.py`: `test_no_bundle_in_a_checkout`, `test_bundle_read_with_firmware`, `test_bundle_without_firmware`, `test_invalid_json_names_the_file`, `test_missing_field`, `test_firmware_outside_root_rejected`, `test_missing_firmware_file`, `test_extensions_dir_from_bundle`, `test_extensions_dir_from_checkout`, `test_run_exits_2_on_broken_bundle`.
- `platform/windows/test_paths.py` (`windows_only`): `test_daemon_executable_in_a_venv`, `test_daemon_executable_in_a_bundle`.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(paths): resources from an installed bundle`

### Task I3: Stop, uninstall and the three commands (deep review)

**Runs on:** pc30/Linux (the Windows `ServiceInstaller` parts against the fake Task Scheduler; their tests are `windows_only` and run in I6).

**Files:**
- Modify: `daemon/src/zerknij/platform/service.py`, `platform/linux/service.py`, `platform/windows/service.py`, `platform/windows/service_logic.py`, `daemon/src/zerknij/cli.py`, `i18n/pl.json`, `i18n/en.json` (only if the commands' texts go through the catalog; CLI texts may stay literal Polish as in `cli.py` today)
- Create: `daemon/src/zerknij/bundle_commands.py`; tests `daemon/tests/test_bundle_commands.py`, additions in `tests/platform/linux/test_service.py` and `tests/platform/windows/test_service.py`, `test_service_logic.py`; the fake Task Scheduler (`tests/helpers/fake_task_scheduler.py`) gains `Stop` and `DeleteTask`

**Interfaces:**
- `ServiceInstaller.stop() -> list[str]`: stops the daemon the service manager runs; nothing to do (not installed, not running) returns `[]`; raises `ServiceError`.
- `ServiceInstaller.uninstall() -> list[str]`: stops and removes the service; not installed returns `[]`; raises `ServiceError`.
- Linux: `stop` = `systemctl --user stop zerknij.service` → `["Zatrzymano zerknij.service"]` (when the unit file exists, else `[]`); `uninstall` = `disable --now zerknij.service`, unlink the unit, `daemon-reload` → `["Usunięto <unit path> (usługa zatrzymana i wyłączona)"]`.
- Windows: `stop` = the registered task's `Stop(0)` when its state is running → `["Zatrzymano zadanie Zerknij"]`; `uninstall` = `stop`, then the root folder's `DeleteTask("Zerknij", 0)` → `["Usunięto zadanie Zerknij z Harmonogramu zadań"]`; no task → `[]`; COM errors → `ServiceError("Harmonogram zadań: błąd 0x<hresult:08x>")` as in `install`.
- `bundle_commands.py` (neutral, no OS-specific code; `tests/test_platform_boundary.py` stays green):
  - `minimal_config(ui_dir: Path) -> dict[str, object]` → `{"version": 2, "ui": {"dir": str(ui_dir)}, "display_usb": {"enabled": True}}`.
  - `async wait_api_gone(client_url: str, timeout_s: float) -> bool` and `async wait_api_up(client_url: str, token_file: Path, timeout_s: float) -> bool` (polls `GET /api/v1/state` with the token once the token file exists; every 0.5 s).
  - `bundle_install(*, bundle: Bundle, service: ServiceInstaller, executable: Path, wait_up=..., report: Path | None) -> int`.
  - `service_stop(*, service: ServiceInstaller, client_url: str, wait_gone=...) -> int`.
  - `bundle_uninstall(*, service: ServiceInstaller, client_url: str, wait_gone=..., run_command: Callable[[list[str]], int]) -> int`.
- CLI: `zerknij bundle-install [--report PATH]`, `zerknij service-stop`, `zerknij bundle-uninstall` (help texts: "przygotuj instalację z instalatora (config, autostart)", "zatrzymaj daemona uruchomionego przez usługę", "usuń autostart i hooki przed odinstalowaniem"). `bundle-install` and `bundle-uninstall` without a bundle: exit 1, "Ta komenda działa tylko w instalacji z instalatora". `service-stop` works in both layouts.

**Requirements:**
- `bundle-install`:
  1. When `paths.config_file()` does not exist: write `minimal_config(bundle.share / "ui")` with the same writer and file mode the settings panel uses for `config.yaml` (`config_files.dump_yaml`, `write_temp`, `os.replace`, `sync_dir`); the result loads with `load_config`. An existing config is never touched, valid or not.
  2. `service.install(executable)` (`service_unit.daemon_executable()`); report lines to stdout.
  3. `wait_api_up(…, 20 s)`; success: exit 0, and an existing `--report` file is deleted.
  4. Failure messages (stderr and `--report`, exit 1): the `ServiceError` message; `"Nie można zapisać <path>: <reason>"`; `"Daemon nie odpowiada po 20 s; szczegóły w <log file>"` (`paths.log_file()`).
- `service-stop`: `service.stop()`, then `wait_api_gone(…, 10 s)`; still answering → exit 1, `"Daemon dalej działa (może uruchomiony ręcznie); zamknij go i spróbuj ponownie"`. A `ServiceError` → its message, exit 1. Nothing running → exit 0.
- `bundle-uninstall`: each step runs even when an earlier one failed: (a) `service.uninstall()`; (b) `wait_api_gone(…, 10 s)`; (c) `run_command(["claude-hooks", "uninstall"])`; (d) `run_command(["codex-hooks", "uninstall"])`. `run_command` dispatches through the CLI parser (`cli.build_parser(modules=BUILTIN_MODULES)` and the module command's `run`), so core imports no module internals. Exit 1 if any step failed, each failure on stderr. A hooks command reporting "nothing installed" counts as success (check what both print and return today and pin it in a test).
- `client_url`: from the config when it loads, else the default `api` (`CommandContext.client_url` behaviour).

**Acceptance tests:**
- `test_bundle_commands.py` (fake `ServiceInstaller` recording calls, fake waits, `ZERKNIJ_CONFIG_DIR`/`ZERKNIJ_STATE_DIR` in `tmp_path`):
  - `test_install_writes_minimal_config_that_loads`, `test_install_keeps_existing_config`, `test_install_keeps_invalid_config`, `test_install_registers_service_with_executable`, `test_install_waits_for_api`, `test_install_timeout_message_names_log`, `test_install_service_error_to_report_file`, `test_install_success_removes_old_report`, `test_install_refused_without_bundle`;
  - `test_stop_waits_until_api_gone`, `test_stop_nothing_running`, `test_stop_fails_when_api_still_answers`, `test_stop_service_error`;
  - `test_uninstall_runs_every_step_in_order`, `test_uninstall_continues_after_failures`, `test_uninstall_hooks_not_installed_is_success`, `test_uninstall_refused_without_bundle`;
  - `test_wait_api_up_polls_until_ok` and `test_wait_api_gone_on_refused_connection` (against a local aiohttp test server).
- Linux: `test_stop_runs_systemctl_stop`, `test_stop_without_unit_is_noop`, `test_uninstall_disables_and_removes_unit`, `test_uninstall_without_unit_is_noop`.
- Windows (`windows_only`): `test_stop_running_task`, `test_stop_ready_task_is_noop`, `test_uninstall_deletes_task`, `test_uninstall_missing_task_is_noop`, `test_stop_com_error`.

**Deep review probes:** the uninstall order with every step failing; a config file that exists but is empty or invalid stays byte for byte; no path outside the config, state and service locations is written or removed; `service-stop` never returns 0 while the test server still answers.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(cli): bundle-install, service-stop and bundle-uninstall`

### Task I4: Link release, flasher and firmware steps (deep review)

**Runs on:** pc30/Linux.

**Files:**
- Modify: `daemon/src/zerknij/usblink/link.py`, `settings/core_setup.py`, `settings/api.py`, `settings/wizard.py`, `app.py`, `i18n/pl.json`, `i18n/en.json`, `pyproject.toml`, `uv.lock`, `tests/test_i18n_catalogs.py` (also the firmware variant of the board wizard)
- Create: `daemon/src/zerknij/usblink/flash.py`; tests `daemon/tests/usblink/test_link_release.py`, `daemon/tests/usblink/test_flash.py`, `daemon/tests/settings/test_board_firmware.py`; fixtures from I1 (`tests/fixtures/esptool/*.txt`)

**Interfaces:**
- `pyproject.toml`: `esptool>=5,<6; sys_platform == 'win32'`; `uv lock`.
- `UsbDisplayLink.port_released() -> AbstractAsyncContextManager[None]`: on enter, no new probes start (the scan loop skips while released), every open board port ends its sessions as `close` does and is closed within `server.STOP_MAX_S`, and enter returns once no port task is left; on exit scanning resumes at the next scan. Re-entering while released raises `RuntimeError`. Health while released: `state="searching"` (no schema change).
- `usblink/flash.py`:
  - `esptool_argv(python: Path, port: str, image: Path) -> list[str]` → `[python, "-X", "utf8", "-m", "esptool", "--chip", "esp32s3", "--port", port, "--before", "default-reset", "--after", "hard-reset", "write-flash", "0x0", image]` (hyphenated esptool 5 forms; adjusted to I1's record).
  - `parse_progress(line: str) -> int | None`: the percentage of a write progress line (fixture lines), `None` for any other line.
  - `FlashState = Literal["idle", "flashing", "failed", "done"]`.
  - `FirmwareFlasher(firmware: BundleFirmware, *, python: Path, link: UsbDisplayLink | None, spawn=asyncio.create_subprocess_exec)`: `state`, `progress: int` (0–100), `error: str | None`, `finished_at: float | None` (monotonic), `start(port: str) -> bool` (False while flashing), `async aclose()` (kills the child's group, waits for the task).
- `settings/core_setup.py`:
  - `board_setup(firmware: bool) -> SetupSpec`: without firmware exactly today's `BOARD_SETUP` (`udev`, `board`); with firmware `CheckStep("udev")`, `InfoStep("firmware", values=firmware_versions)`, `ActionStep("flash", start_flash, button="display_usb.setup.flash.button")`, `WaitStep("flashing", wait_flash, interval_s=1.0)`, `WaitStep("board", wait_board)`. `BOARD_SETUP = board_setup(False)` and `CORE_SETUPS` stay for existing users.
  - `core_setups(*, firmware: bool) -> dict[str, SetupSpec]`.
- Wiring: `WizardEnv.state` is called for core owners too (`settings/wizard.py`, `_context`); `Daemon` builds a `FirmwareFlasher` when `paths.bundle()` has firmware and `platform.serial` is present, returns it from `state("display_usb")`, passes `firmware=True` to `SettingsApi` (which uses `core_setups(firmware=…)`), and awaits `flasher.aclose()` in its stop alongside `_close_usb_link`.

**Requirements:**
- Flasher run: inside `link.port_released()` (or without a link when `display_usb` is off), spawn `esptool_argv(bundle.python, port, firmware.file)` with the platform's group spawn kwargs (`platform.processes.group_spawn_kwargs()`: no console window on Windows), stdout and stderr merged and read line by line (UTF-8, errors replaced); `progress` from `parse_progress`; exit 0 → `done`, `finished_at` set; non-zero or spawn `OSError` → `failed`, `error` = the last non-empty output line cut to 200 printable characters (or the `OSError` class name). The link is resumed in every case, also on cancellation. Logs: `firmware_flash_started` (port), `firmware_flash_done`, `firmware_flash_failed` (exit code only).
- The port: the board's `health.display_usb.port` when connected; else the single `SerialPorts.candidates()` entry; none → no flash; several → no flash.
- Step texts (core catalogs, `pl` here, `en` alongside):
  - `display_usb.setup.firmware.title` "Firmware płytki", `.body` "Instalator zawiera firmware dla tej wersji Zerknij. Jeśli wersja na płytce jest inna, wgraj go w następnym kroku.";
  - `firmware_versions`: one line `check_name.firmware` ("firmware"), ok when equal: "na płytce: {board}, w instalatorze: {bundle}", `{board}` "brak odpowiedzi" when no connected board reports a version;
  - `display_usb.setup.flash.title` "Wgrywanie firmware", `display_usb.setup.flash.button` "Wgraj firmware";
  - `start_flash`: equal → ok, "Firmware na płytce jest aktualny"; no port → not ok, "Podłącz płytkę kablem USB"; several → not ok, "Podłącz tylko jedną płytkę"; started (or already flashing) → ok, "Wgrywanie rozpoczęte";
  - `display_usb.setup.flashing.title` "Wgrywanie…"; `wait_flash`: flashing → not done, "Wgrywanie: {percent}%"; failed → not done, ✘ "{error}. Przytrzymaj BOOT, podłącz płytkę ponownie i spróbuj jeszcze raz (Wstecz)"; done and the board reports the bundle's version → done, "Firmware wgrany: {version}"; done and 30 s passed without it → not done, ✘ "Płytka nie zgłosiła nowej wersji; odłącz i podłącz ją ponownie"; idle and equal → done, "Firmware na płytce jest aktualny".
- Without a bundle the panel shows today's board wizard (`test_wizard_api.py` assertions on `BOARD_SETUP` stay green).

**Acceptance tests:**
- `test_link_release.py` (fake `SerialPorts` as in the existing link tests): `test_release_closes_open_port_and_ends_sessions`, `test_no_probe_while_released`, `test_scanning_resumes_after_release`, `test_health_searching_while_released`, `test_release_twice_raises`, `test_release_while_closing`.
- `test_flash.py`: `test_argv`, `test_parse_progress_on_recorded_lines`, `test_parse_progress_ignores_other_lines`, `test_flash_success_releases_and_resumes_link`, `test_flash_failure_keeps_last_line`, `test_flash_spawn_error`, `test_start_while_flashing_returns_false`, `test_aclose_kills_child`, `test_flash_without_link`. The fake esptool is a `sys.executable` script printing a fixture file and exiting with a given code.
- `test_board_firmware.py`: `test_no_firmware_steps_without_bundle`, `test_firmware_steps_with_bundle`, `test_versions_line_equal_and_different`, `test_versions_line_without_board`, `test_start_flash_current_does_not_flash`, `test_start_flash_no_port`, `test_start_flash_several_ports`, `test_start_flash_starts_flasher_on_board_port`, `test_wait_flash_progress`, `test_wait_flash_failed_line`, `test_wait_flash_done_when_board_reports_version`, `test_wait_flash_times_out_after_30_s` (fake clock), `test_core_owner_gets_flasher_state`.
- `test_i18n_catalogs.py` covers `board_setup(True)`.

**Deep review probes:** the link is resumed after success, failure, a spawn error and cancellation of the flash task; no probe or port open happens between enter and exit of `port_released`; a second `start` while flashing does not spawn; the progress parser on every line of every fixture; the daemon's stop with a flash running ends the child within the stop budget.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(usblink): flash the bundled firmware from the board wizard`

### Task I5: `build.py`, `zerknij.iss`, Dockerfile, docs

**Runs on:** pc30/Linux. Needs ESP-IDF v6.1 (`. ~/esp/esp-idf/export.sh`), emsdk (`. ~/emsdk/emsdk_env.sh`), Docker, uv.

**Files:**
- Create: `daemon/tools/windows_installer/build.py`, `zerknij.iss`, `Dockerfile`, `__init__.py`; tests `daemon/tests/tools/test_windows_installer_build.py`
- Modify: `daemon/.gitignore` (`build/`), `daemon/pyproject.toml` (mypy settings cover `tools`), `daemon/docs/setup.md` ("Windows: instalator" section)

**Interfaces:**
- `build.py` (run as `uv run python tools/windows_installer/build.py [--check]` from `daemon/`): pure functions take paths and command runners so tests pass fakes:
  - `check_clean_tree(repo: Path, run) -> str` → the short sha (`git rev-parse --short HEAD`), or `BuildError("Niezatwierdzone zmiany w <paths>; zbuduj z czystego drzewa")` when `git status --porcelain --untracked-files=all -- daemon display` lists anything.
  - `stage_runtime(…)`, `stage_ui(…)`, `stage_firmware(…)`, `stage_extensions(…)`, `write_manifest(…)`, `compile_installer(…)`, `check_stage(stage: Path) -> list[str]` (problems; empty when fine).
  - Pins as constants, from I0: `PBS_URL`, `PBS_SHA256`, `PYTHON_VERSION`, `INNO_IMAGE` (tag derived from the Dockerfile's SHA-256).
- `zerknij.iss`: `AppId={{951C9B36-8EA1-48C2-96D5-B768F7F70A27}` (fixed), `AppName=Zerknij`, `AppVersion={#AppVersion}`, `PrivilegesRequired=lowest`, `DefaultDirName={autopf}\Zerknij` (per user: `%LOCALAPPDATA%\Programs\Zerknij`), `DisableProgramGroupPage=yes`, `ArchitecturesAllowed=x64compatible`, `ArchitecturesInstallIn64BitMode=x64compatible`, `MinVersion=10.0.22000`, Polish only (`compiler:Languages\Polish.isl`), `OutputBaseFilename=zerknij-setup-{#AppVersion}`, `[UninstallDelete] filesandordirs {app}`.

**Requirements:**
- Steps of `build.py` (each prints one Polish progress line; any failure stops with the tool's output and exit 1; required tools checked first: `git`, `uv`, `docker`, `idf.py` with `IDF_PATH` set, `emcmake` with `EMSDK` set; a missing one names the command that provides it):
  1. Clean tree (above).
  2. Runtime: the python-build-standalone archive into `build/windows-installer/cache/` (download only when absent; SHA-256 checked every build), unpacked to `stage/runtime/`; the daemon wheel (`uv build --wheel --out-dir …`) and the exported requirements installed per LB1 into `stage/runtime/Lib/site-packages` (plus I1's LW1 fallback if it was needed); `__pycache__` directories removed from the stage.
  3. Web display: `emcmake cmake -B build-web -G Ninja -DDS_PLATFORM=web` (in `display/`), `cmake --build build-web -j8`, copy `build-web/index.html` to `stage/share/ui/`.
  4. Firmware: `idf.py -C display/firmware -B display/firmware/build set-target esp32s3` when the build dir has no `CMakeCache.txt`, else `reconfigure`; `cmake --build display/firmware/build -j8`; `project_version` from `build/project_description.json` must equal the short sha (else `BuildError`); `python -m esptool --chip esp32s3 merge-bin` with the offsets and flash settings of `flasher_args.json` into `stage/share/firmware/zerknij-<sha>.bin`.
  5. Extensions: `git ls-files` of `daemon/extensions/chrome` and `daemon/extensions/thunderbird` copied to `stage/share/extensions/{chrome,thunderbird}/` (tracked files only, note 1).
  6. `stage/bundle.json` (I2's schema): `version` = `<pyproject version>+<sha>`, `commit`, `firmware.file` = `share/firmware/zerknij-<sha>.bin`, `firmware.version` = the sha.
  7. `check_stage(stage)` must be empty.
  8. `docker build` of the Dockerfile (cached by tag), `docker run --rm` with the stage and the `.iss` mounted, `ISCC.exe /DAppVersion=<version> /DStage=<mounted stage> /O<mounted dist> zerknij.iss`; result `daemon/dist/zerknij-setup-<version>.exe`, printed with its size and SHA-256.
- `--check`: only step 7 on an existing stage.
- `zerknij.iss` behaviour:
  - `[Files]`: the stage, recursive. `[Icons]`: `{userprograms}\Zerknij – ustawienia` → `{app}\runtime\pythonw.exe`, parameters `-X utf8 -m zerknij settings`; `{userprograms}\Zerknij – ekran` → the same with `-m zerknij ui`.
  - `PrepareToInstall`: when `{app}\runtime\python.exe` exists (an upgrade), run it with `-X utf8 -m zerknij service-stop` hidden and wait; non-zero → return "Nie udało się zatrzymać daemona Zerknij. Zamknij go i uruchom instalator ponownie." (installation aborted, nothing overwritten).
  - `CurStepChanged(ssPostInstall)`: run `{app}\runtime\python.exe -X utf8 -m zerknij bundle-install --report {tmp}\bundle-install.txt` hidden, wait; non-zero → message box with the report file's text (or "Nie udało się uruchomić daemona Zerknij." when the file is missing); files stay.
  - `[Run]` postinstall, checked: "Otwórz ustawienia" → `{app}\runtime\pythonw.exe -X utf8 -m zerknij settings`, `nowait`.
  - Uninstall: `CurUninstallStepChanged(usUninstall)`: run `bundle-uninstall` hidden, wait, result ignored (logged by Inno); `usPostUninstall`: `DelTree` of `{userappdata}\zerknij` and `{localappdata}\zerknij`; unless silent, a message "Rozszerzenie w Chrome/Edge i dodatek w Thunderbirdzie usuń ręcznie w ustawieniach przeglądarki i Thunderbirda."
- `docs/setup.md`, section "Windows: instalator": building on pc30 (tools, the two environment scripts, the command, where the result is); installing (SmartScreen texts from LW3, no admin, what `bundle-install` sets up); first run in the panel (modules, the extension from `%LOCALAPPDATA%\Programs\Zerknij\share\extensions\chrome`, the add-on wizard, the board wizard with firmware); upgrade; uninstall (removes user data too; extensions by hand).
- Two installers for I6 (note 10): build once at the commit before the docs commit and once after it; both files and their SHA-256 handed to the user.

**Acceptance tests** (`test_windows_installer_build.py`, fakes for every command runner):
- `test_dirty_tree_refused`, `test_clean_tree_gives_short_sha`, `test_runtime_checksum_mismatch_stops`, `test_firmware_version_must_match_sha`, `test_merge_uses_flasher_args`, `test_extensions_copy_tracked_files_only`, `test_manifest_matches_bundle_schema` (round trip through `paths.bundle()` on the written stage), `test_check_stage_reports_missing_files`, `test_check_stage_reports_sha_mismatch`, `test_missing_tool_named`, `test_iscc_command_line`.
- `test_iss_pins`: the `.iss` text has the fixed `AppId`, `PrivilegesRequired=lowest`, `MinVersion=10.0.22000`, the Polish language file, `bundle-install --report`, `service-stop`, `bundle-uninstall` and both data directories in the uninstall step.

- [ ] Tests first, red
- [ ] Implement; full check green; a real build on pc30 succeeds; `build.py --check` on its stage is empty
- [ ] Commit `feat(installer): Windows installer build`
- [ ] Docs; commit `docs(installer): building and using the Windows installer`
- [ ] Build both installers (note 10); hand them to the user with their SHA-256

### Task I6: Live checks on the Latitude (user)

**Runs on:** Latitude/Windows, the user present (about 45 minutes plus setup). The user puts both installers in `%USERPROFILE%\Downloads\zerknij-test\`. Before part B the user copies `%APPDATA%\zerknij\` to a backup of their choice (the agent does not read it).

**Setup (user, once):** Windows Sandbox enabled as administrator (`Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All`, restart). The Latitude checkout on `feat/windows-installer`: `uv sync`, `uv run pytest -q` green (all `windows_only` tests of I2–I4).

**Part A, Windows Sandbox** (a clean Windows 11; the installers mapped read-only through a `.wsb` file in the scratchpad):
1. Older installer: SmartScreen → install without UAC; no console windows; the finish page opens the panel in the browser; the panel's login works; `%LOCALAPPDATA%\Programs\Zerknij`, `%APPDATA%\zerknij\config.yaml` (minimal), the task `Zerknij` running (`Get-ScheduledTask Zerknij`).
2. In the panel: the weather wizard (no account needed) saved → restart → the module runs.
3. Start menu: "Zerknij – ekran" opens the web display; "Zerknij – ustawienia" opens the panel.
4. Newer installer over it: no message about stopping; the config from step 2 kept; the daemon runs the new version (`bundle.json` version in `doctor`).
5. Uninstall from Settings → Aplikacje: the program directory, `%APPDATA%\zerknij`, `%LOCALAPPDATA%\zerknij`, the task and the shortcuts are gone; the message about extensions shown.

**Part B, the Latitude with the board:**
1. The checkout's service: note what runs (`doctor`); the older installer replaces the task (`bundle-install` re-registers `Zerknij` with the bundle's `pythonw.exe`); `doctor` "usługa (Harmonogram zadań)" ✔.
2. Board wizard: the firmware step shows both versions; "Wgraj firmware" only after the user's yes (versions compared per the ground rules); progress shown; "Firmware wgrany"; the board shows data.
3. Extension wizard with `share\extensions\chrome` loaded unpacked in Chrome or Edge; Thunderbird add-on wizard (XPI path) if the user wants.
4. Newer installer: the firmware step offers the newer version; flash after the user's yes.
5. Uninstall; then the user restores the backup and, if wanted, `uv run zerknij install-service` from the checkout.

**Live check** (recorded with results):

| # | Check | Expected | Fallback |
|---|---|---|---|
| LI1 | esptool output under the daemon (child of `pythonw.exe` with `CREATE_NO_WINDOW`): progress lines arrive as in I1's fixtures | as fixtures | adjust `parse_progress` and the fixtures; re-run the I4 tests |
| LI2 | Upgrade while the panel is open in the browser | the panel shows the restart and comes back | record; fix only if the panel stays broken |

**Extra checks from the I3–I5 reviews** (record each with the results):
- Installers to use: older `zerknij-setup-0.1.0+cf8ea9f.exe` (SHA-256 `05486bd9ca22c77ecb4781e99619a174bd84bc73329217edbee7223fa03ffbae`), newer `zerknij-setup-0.1.0+dd7f942.exe` (SHA-256 `5603d6d79a49d923cd8ae9c5c91f11f4174cc551681b7202fac38e6205d5dae9`).
- Isolated runtime: `runtime\python.exe -c "import sys,site,win32com.client;print(sys.flags.isolated, sys.flags.no_user_site, site.ENABLE_USER_SITE, sys.prefix, sys.path)"` gives `1 1 False <…\runtime>` with `Lib\site-packages` and the pywin32 directories on `sys.path`; `doctor` under the installed runtime reads `bundle.json`.
- After `service-stop`: `Get-ScheduledTask Zerknij` is disabled and not running; the next install (`bundle-install`) enables it again and the daemon runs.
- `service-stop` with nothing running: time it (a refused loopback connect takes about 2 s on Windows; it must exit 0 well within 10 s).
- Upgrade: no Restart Manager "close applications" page; whether the "Zatrzymywanie daemona Zerknij…" caption is visible (it may not be; harmless); Chrome's behaviour when `share\extensions\chrome` is recreated by the upgrade.
- If a `bundle-install` failure can be provoked (e.g. an invalid `api.listen` set by the user), the message box shows the Polish report text and "Otwórz ustawienia" is not offered.
- Uninstall: the task is gone even if stopping it failed; no task keeps trying to start a missing `pythonw.exe`.

- [x] Setup; full Windows suite green on the Latitude
- [x] Part A; record in `docs/verification.md` "Windows: instalator"
- [x] Part B; record; fixes as `fix(…): …` (rebuilt on pc30, copied again by the user)
- [x] Commit `docs(installer): live check results (I6)`

### Task I7: Merge and close

**Runs on:** pc30/Linux.

- [x] `feat/windows-installer` rebased on `main` if `main` moved; full check green on pc30; `git merge --ff-only feat/windows-installer` on `main`, `git push`.
- [x] pc30: `uv sync` in the main checkout, `uv run zerknij install-service`; `doctor` unchanged (only live numbers).
- [x] Close #58, then #57, each with a comment naming the merge commit and `docs/verification.md` "Windows: instalator" (`gh issue comment`, then `gh issue close`: gh 2.4 has no `--comment`); set both to Done in the GitHub Project "Road to public" (user `Dudeldel`, project 2) with `gh api graphql` (project id, the Status field id and the "Done" option id; each issue's item id; `updateProjectV2ItemFieldValue`).
- [x] Remove the merged worktrees on both machines (branches stay); tell the user what the Latitude needs (`git pull`, and the installed Zerknij or the checkout service, as they chose in I6).

---

## Live check results

Filled by I0, I1 and I6 (date, machine, result, fallback chosen).

| # | Task | Result | Fallback used |
|---|---|---|---|
| LB1 | I0 | 2026-11-02, pc30 (uv 0.11.14). Scratch copy of `pyproject.toml`/`uv.lock` with `esptool>=5,<6` added, `uv lock` resolved esptool 5.6.0 (new: click, cryptography, esp-pylib 1.2.0, intelhex 2.3.0, reedsolo 1.7.0, rich-click, rich, markdown-it-py, mdurl, pygments, cffi, pycparser, pyyaml, websockets 17.4 and others already locked). `uv export --frozen --no-dev --no-emit-project --format requirements-txt` gave 57 hashed requirement lines (the Linux-only `dbus-fast` is skipped by its marker); 56 distributions installed into the target in 0.4 s (66 MB). **Every package has a `win_amd64` or `py3-none-any` wheel, except esptool 5.6.0, which is sdist-only on PyPI** (`esptool-5.6.0.tar.gz`; pure Python, setuptools; `uv` built it into a `py3-none-any` wheel on Linux and the hash from the lock was verified). Compiled packages (`cp312-cp312-win_amd64` unless noted): aiohttp 3.14.3, cffi 2.1.1, charset-normalizer 3.5.2, cryptography 50.0.2 (`cp311-abi3`), frozenlist 1.8.0, multidict 6.9.1, propcache 0.5.4, psutil 7.2.2 (`cp37-abi3`), pydantic-core 2.46.5, pywin32 312, pyyaml 6.0.3, websockets 17.4, winrt-runtime / winrt-Windows.Foundation / .Foundation.Collections / .Media.Control / .Storage.Streams 3.2.1, yarl 1.25.1. Pure (`py3-none-any`, some tagged `py2-none-any`): the rest, including colorama, comtypes 1.4.17, intelhex 2.3.0, pyserial 3.5, pycaw 20260927, reedsolo 1.7.0, tzdata 2026.5, esptool 5.6.0. No `.so` in the target. `--target` also writes a `bin/` directory with POSIX shell stubs (`esptool`, `zerknij`, ...) that are useless on Windows: `build.py` removes `Lib\site-packages\bin` (and relies on `python -m ...` / its own launchers). `pywin32.pth` and `pywin32_system32/` are in place (LW1 checks them). | `esptool` is built from its sdist: `--no-binary esptool` next to `--only-binary :all:` (the full command: `uv pip install --python-platform x86_64-pc-windows-msvc --python-version 3.12 --target <dir> --only-binary :all: --no-binary esptool --require-hashes -r req.txt`); `build.py` names `esptool` as the only exception. Needs network for its build requirement (setuptools) at build time. |
| LB2 | I0 | 2026-11-02, pc30. `uv build --wheel` of `daemon/` -> `zerknij-0.1.0-py3-none-any.whl` (696,761 bytes). The wheel's 371 files (without `dist-info`) equal the 371 `git ls-files src/zerknij` exactly: none missing, none extra (non-Python files: 55 svg, 29 json, 28 js, 3 txt, 1 css, 1 html, 1 md; `settings_ui/**`, `i18n/*.json`, `LICENSES.md` included). `dist-info` has METADATA, WHEEL, entry_points.txt (`zerknij = zerknij.cli:main`), RECORD; no license file. Installed with `--no-deps` into the same target. | none needed (`[tool.hatch.build.targets.wheel]` unchanged) |
| LB3 | I0 | 2026-11-02, pc30. Newest python-build-standalone release: tag `20261026` (published 2026-10-26), CPython **3.12.16**. File `cpython-3.12.16+20261026-x86_64-pc-windows-msvc-install_only.tar.gz` (47,113,364 bytes), SHA-256 `590dfcbe3a34c07301e6332e13e2188b98655cd072b08afa45a7998dc4c22bc5` (matches the release's `SHA256SUMS`). Unpacks to `python/` with `python.exe`, `pythonw.exe`, `python312.dll`, `python3.dll`, `vcruntime140.dll`, `vcruntime140_1.dll`, `DLLs/` (`.pyd`, `libcrypto-3-x64.dll`, `libssl-3-x64.dll`, `libffi-8.dll`), `Lib/` (with `site-packages/` holding only pip 26.2.2), `Scripts/`, `include/`, `libs/`, `tcl/`, `LICENSE.txt`; **no `pyvenv.cfg`**. 152 MB unpacked, mostly `*.pdb` files (python*.pdb, one per `.pyd`). The `install_only_stripped` variant of the same release (`cpython-3.12.16+20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz`, 22,014,416 bytes, SHA-256 `1f2ab53880fc67ea323398c6388e05af28addc99a8e389209f08a51fdff4b149`) is the smaller choice if the pdb files should not ship. `runtime-probe.zip`: `runtime/` (renamed `python/`) + LB1's packages + the wheel in `runtime\Lib\site-packages`, 68,469,196 bytes zipped (209,864,279 unpacked, 8,188 files; site-packages 82 MB), SHA-256 `4141ce8105edaa9484fb8b9d7118fd2a0ca4365017c394759f5e3f75aee6adaf`. | none; `build.py` follows the layout above (strip `*.pdb` itself or pick `install_only_stripped`: decide in I5) |
| LB4 | I0 | 2026-11-02, pc30. Image `zerknij-iscc:probe` from `Dockerfile` (`debian:trixie-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4`; Debian wine 10.0~repack-6 + wine32 + xvfb; Inno Setup **6.7.4** from the link on jrsoftware.org (`https://github.com/jrsoftware/issrc/releases/download/is-6_7_4/innosetup-6.7.4.exe`, 10,604,576 bytes, SHA-256 `a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c`; no published checksum found, computed here) installed with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-` under `xvfb-run` into a `WINEARCH=win32` prefix at `/opt/wine`). Build 40 s (apt 36 s, with cached base layer), image 1.86 GB. `ISCC.exe probe.iss` compiled in 0.4 s (about 1 s wall in `docker run`) to `probe-setup.exe` (2,153,947 bytes, SHA-256 `727949bdacb99e01468ebd332c9bf26d10e87a82157ec8a2ab81ef68a24625b9`): per user, Polish, one file, one Start menu icon, `PrivilegesRequired=lowest`, `MinVersion=10.0.22000`. ISCC also runs with no display (no `xvfb-run`). Pitfalls for I5: the prefix is owned by root, so `docker run -u` fails (`wine: '/opt/wine' is not owned by you`): run as root and `chown` the output, or `chown` the prefix in the Dockerfile. Inno Setup 7.1.1 is current on jrsoftware.org; the plan says 6, so 6.7.4 is pinned. | `xvfb-run` was used for installing Inno in the image (not proven necessary); not needed for ISCC |
| LB5 | I0 | 2026-11-02, pc30. Merged flash image of `4d8c272` (the version on the board): scratch detached worktree of `4d8c272`, ESP-IDF v6.1 (needs a Python with venv first on `PATH`: `PATH=$HOME/esp/bin:$PATH`, otherwise `export.sh` picks the broken py3.10 env), `idf.py -C firmware -B firmware/build set-target esp32s3`, `cmake --build firmware/build -j8` (19 s, 1542 steps), `project_description.json` `project_version` = `4d8c272`. App `zerknij_display.bin` 0xdc510 bytes (78% of the 4 MB app partition free). `flasher_args.json`: `--flash-mode dio --flash-size 8MB --flash-freq 80m`, `0x0` bootloader, `0x8000` partition table, `0x10000` app. `python -m esptool --chip esp32s3 merge-bin -o zerknij-fw-4d8c272.bin --flash-mode dio --flash-size 8MB --flash-freq 80m 0x0 bootloader/bootloader.bin 0x8000 partition_table/partition-table.bin 0x10000 zerknij_display.bin` (IDF's esptool v5.4.0): 967,952 bytes (0xec510), SHA-256 `3511e917b925a6c7ad858ae662b55f0929f4e12a10a79bb2d461adf430e6283f`; `image-info` reads it back (ESP32-S3, 8MB, 80m, DIO). To flash: `write-flash 0x0 zerknij-fw-4d8c272.bin`. Scratch worktree removed; nothing flashed, no serial port opened. | none |
| LW1 | I1 | 2026-11-03, Latitude (Windows 11 Enterprise 26100). `runtime-probe.zip` (SHA-256 checked, as all five files from `test/windows-installer-i6`) unpacked to `Downloads\zerknij-test\runtime`; `runtime\python.exe -X utf8 -c "import zerknij.cli, win32api, win32com.client, pywintypes, pythoncom, winrt.windows.media.control, comtypes, pycaw, psutil, serial, esptool"` works (CPython 3.12.16, esptool 5.6.0, `sys.prefix` = the runtime directory) without pywin32's post-install script and without `pywintypes312.dll` next to `python.exe`. | none |
| LW2 | I1 | 2026-11-03, Latitude. Scratch `ZERKNIJ_CONFIG_DIR`/`ZERKNIJ_STATE_DIR`, `api.listen: 127.0.0.1:18765`, `display_usb.enabled: false`. `doctor` runs (exit 1 only for the expected missing API token and Claude hooks; WTS, media, mic, stats and Task Scheduler checks ✔). `runtime\pythonw.exe -X utf8 -m zerknij run` from PowerShell: no window (`MainWindowHandle` 0), `zerknij state health` answers `ok` about 6 s after the start (the first, cold start needed longer than that); stopped with `Stop-Process`. | none |
| LW3 | I1 | 2026-11-03, Latitude. `probe-setup.exe` given a `Zone.Identifier` stream (`ZoneId=3`, as after a download; files from git carry none). Started from PowerShell (`Start-Process`): no SmartScreen prompt. Double-clicked in Explorer: SmartScreen "System Windows ochronił ten komputer" / "Filtr Microsoft Defender SmartScreen uniemożliwił uruchomienie nierozpoznanej aplikacji. Uruchomienie tej aplikacji może spowodować zagrożenie komputera." / "Więcej informacji", then "Uruchom mimo to" (texts reported by the user). No UAC prompt (the manifest of the probe and of both I5 installers is `requestedExecutionLevel level="asInvoker"`). Installed to `%LOCALAPPDATA%\Programs\ZerknijProbe\`, uninstall entry under HKCU only ("Zerknij probe (wersja 0.0.1)"), Start menu shortcut in `%APPDATA%\Microsoft\Windows\Start Menu\Programs`. `unins000.exe /VERYSILENT` removed the directory, the entry and the shortcut. | none; `docs/setup.md`: SmartScreen shows when a downloaded file is opened from Explorer |
| LW4 | I1 | 2026-11-03, Latitude, board on COM5 (`303a:1001`, firmware `9215974` = `main` per `doctor`). The checkout's task disabled and ended (`Disable-ScheduledTask`, `schtasks /End`): `/End` ended the venv launcher, while the base `pythonw.exe` child running the daemon was still listed 3 s later (API already refusing) and was ended with `Stop-Process`; a bundle has no launcher. `esptool --chip esp32s3 --port COM5 chip-id` connects with the default reset, no buttons (ESP32-S3 QFN56 rev v0.2, 8 MB PSRAM, USB-Serial/JTAG; "has no chip ID", MAC instead). `read-flash 0x0 0x40000`: 3 s, 256 KiB at 1235 kbit/s; output saved as `tests/fixtures/esptool/read_flash.txt` (CRLF stored as LF, the file path shortened). The bytes read equal `zerknij-fw-9215974.bin` at 0x0–0x9000 and 0x10000–0x40000 (0x9000 on is NVS, written by the firmware). On Windows esptool draws its bar in ASCII (`=`, `>`) where the synthetic fixtures had `━╸`; `parse_progress` does not depend on it. | none |
| LW5 | I1 | 2026-11-03, Latitude (user's yes). `python.exe -X utf8 -m esptool --chip esp32s3 --port COM5 --before default-reset --after hard-reset write-flash 0x0 zerknij-fw-9215974.bin` (the I4 argv): 5 s, "Hash of data verified.", hard reset via RTS; the board came back by itself, `doctor` "ekran USB: podłączony: COM5, firmware 9215974" about 2 s after the task was started again. Output saved as `tests/fixtures/esptool/write_flash.txt` (replaces the synthetic one; 38 progress lines, two percentages differ from the synthetic ones, the test's list updated). `write_flash_failed.txt` stays synthetic (no unplug run). Windows suite on `test/windows-installer-i6`: 3 failures fixed (the `--report` file written with CRLF, `wait_api_gone` given 1 s while Windows refuses a loopback connect after about 2 s, a symlink test without the privilege), `mypy src tools` failed on `os.getuid` in `build.py` (fixed); then 4273 passed, 168 skipped. | none |
| I6-A | I6 | 2026-11-03, Latitude, Windows Sandbox (installers in a read-only mapped folder; checks through a script runner in a writable mapped folder). Install, Start menu shortcuts, upgrade and uninstall as expected (`docs/verification.md` "Windows: instalator", part A). The weather wizard's save asked for a manual restart: `WindowsServiceInstaller.runs_this_process()` runs on an `asyncio.to_thread` pool thread without COM, `Schedule.Service` fails with `CO_E_NOTINITIALIZED` (0x800401F0), the check returns False. On the Latitude's own daemon the same save restarted it, because other modules had initialised COM on that pool thread (S24's Windows walkthrough was skipped, so it went unnoticed). Fixed (`_ensure_com()` in `_connect()`); the fixed file copied into the Sandbox installation made a save restart the daemon by itself in 8 s. | fix committed on this branch; installers to rebuild |
| I6-B | I6 | 2026-11-03, Latitude with the board. The older installer replaced the checkout's task (run first by mistake instead of part A); board wizard flashed `cf8ea9f` over `9215974` in 7 s, the board reported the new version 2 s later; the newer installer upgraded in place and the wizard flashed `dd7f942`; uninstall removed everything including the Claude Code and Codex hooks. Restored afterwards: backup, `install-service` from `.worktrees\settings`, firmware `9215974`; hooks reinstalled by the user. | none |
| LI1 | I6 | 2026-11-03: the wizard showed the percentages under the daemon (`pythonw.exe` child, no window); fixtures from I1 LW4/LW5. | none |
| LI2 | I6 | 2026-11-03: after both upgrades the open panel was used right away (on the Latitude a save at once restarted the new daemon, 29 s from stop to start). Whether a tab recovers without a refresh was not watched. | none |
| I6-R1 | I6 | 2026-11-03, Latitude, installer `0.1.0+6684972`: the user reported the re-check (the `-s` argument after an upgrade, no user site, a fresh install's config and `doctor`, a wizard save restarting the daemon) as passed, without per-step results (`docs/verification.md` "Windows: instalator", re-check table). The optional flash of `6684972` was not reported. | none |


**I6 findings for pc30 (2026-11-03, Latitude).** Commits on `test/windows-installer-i6` to move to `feat/windows-installer` (cherry-pick, without `zerknij-test/`): `fix(cli): write the bundle-install report with LF on Windows too`, `test(installer): Windows connect refusal time and symlink privilege in the bundle tests`, `fix(installer): build.py type-checks on Windows`, `test(usblink): esptool output recorded on the board (I1)`, `fix(platform): join COM on the Task Scheduler's calling thread`, and the two docs commits. Open, in order of weight:

1. **User site in the runtime** (verification E2): the bundled `python.exe` has `sys.flags.isolated == 1` but `no_user_site == 0` and `site.ENABLE_USER_SITE` true, so a `%APPDATA%\Python\Python312\site-packages` would be added before the bundle's `Lib\site-packages` and its `.pth` files run. Needs a fix in `build.py` (the `._pth` alone cannot turn it off) and a rebuild.
2. **Rebuild both installers** after 1 and the COM fix; a short re-run of part A steps 1–2 (a save restarts the daemon) in the Sandbox.
3. `bundle-install` with a config that does not load reports only "Daemon nie odpowiada po 20 s" (E4); naming the config error would help.
4. Uninstall while a hand-started daemon holds the files leaves the program directory and `%LOCALAPPDATA%\zerknij` without an uninstall entry (E5).
5. The task's `Stop` (used by `service-stop`) ends the daemon without its shutdown: no `daemon_stopped`, the session briefly `unknown` (E3).
6. A fresh installation's `doctor` shows ✘ for Claude (limits, ccusage, hooks) and the Chrome extension without any such section, and points to `docs/setup.md`, which an installer user does not have.
7. `docs/setup.md`: SmartScreen appears when a downloaded installer is opened from Explorer (not when started from PowerShell); texts in LW3.

**Pins for `build.py` / I5 (I0, 2026-11-02):**

- Runtime: python-build-standalone release `20261026`, `cpython-3.12.16+20261026-x86_64-pc-windows-msvc-install_only.tar.gz`, SHA-256 `590dfcbe3a34c07301e6332e13e2188b98655cd072b08afa45a7998dc4c22bc5` (alternative `install_only_stripped`, SHA-256 `1f2ab53880fc67ea323398c6388e05af28addc99a8e389209f08a51fdff4b149`, 22 MB instead of 47 MB). Checksums from `https://github.com/astral-sh/python-build-standalone/releases/download/20261026/SHA256SUMS`.
- Packages: `uv export --locked --no-dev --no-emit-project` (hashes; `--locked` since the I5 review) then `uv pip install --python-platform x86_64-pc-windows-msvc --python-version 3.12 --target <runtime>/Lib/site-packages --only-binary :all: --no-binary esptool --require-hashes -r <file>`; the wheel of `daemon/` with `--no-deps` and the same flags; delete `Lib/site-packages/bin` afterwards.
- Inno Setup: 6.7.4, installer SHA-256 `a549929319f9120716677c685535ca4671e4b937b5fdc87e2585f32d8eb30e8c`; Docker base image `debian:trixie-slim@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4`.
- Scratch files of this task (not committed): `Dockerfile` `/tmp/claude-1000/-home-pc30-Desktop-zerknij/44a3182e-cba1-4422-bcf4-7c4041a0956f/scratchpad/i0/lb4/Dockerfile`, probe script `/tmp/claude-1000/-home-pc30-Desktop-zerknij/44a3182e-cba1-4422-bcf4-7c4041a0956f/scratchpad/i0/lb4/probe/probe.iss`, `runtime-probe.zip` `/tmp/claude-1000/-home-pc30-Desktop-zerknij/44a3182e-cba1-4422-bcf4-7c4041a0956f/scratchpad/i0/runtime-probe.zip`, `probe-setup.exe` `/tmp/claude-1000/-home-pc30-Desktop-zerknij/44a3182e-cba1-4422-bcf4-7c4041a0956f/scratchpad/i0/probe-setup.exe`, `zerknij-fw-4d8c272.bin` `/tmp/claude-1000/-home-pc30-Desktop-zerknij/44a3182e-cba1-4422-bcf4-7c4041a0956f/scratchpad/i0/zerknij-fw-4d8c272.bin`.

**I5 builds (2026-11-02, pc30):** `build.py` uses the `install_only_stripped` runtime (no `*.pdb`) with an isolated `python312._pth` (`python312.zip`, `DLLs`, `Lib`, `.`, `import site`), builds the firmware afresh in `build/windows-installer/firmware-build` with its own `sdkconfig` (the firmware's version is `git describe --always --tags --dirty`, as ESP-IDF computes it), and runs ESP-IDF with its own interpreter (`$IDF_PYTHON_ENV_PATH/bin/python`), because under `uv run` the daemon's virtualenv is first on `PATH`. The two installers for I6 come from two consecutive commits; the older one is `zerknij-setup-0.1.0+cf8ea9f.exe` (30,344,930 bytes, SHA-256 `05486bd9ca22c77ecb4781e99619a174bd84bc73329217edbee7223fa03ffbae`, 49 s with the Docker image and the downloads cached), the newer one is built at the commit that adds this paragraph.
