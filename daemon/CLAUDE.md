# Zerknij: daemon

Background daemon (Ubuntu with GNOME on Wayland or X11, `systemd --user`) that collects data and performs actions for the desk station. Clients are the web display, the ESP32-S3 board over USB, the CLI and the browser/mail extensions. Commands, architecture and test environment: root `CLAUDE.md`. Installation and manual checks: `docs/setup.md`, `docs/verification.md`.

## Spec and plans

Written in Polish during development and kept as they are (`docs/superpowers/`); plans have no code, the user's decisions are in their "Decyzje użytkownika (…)" sections.

- Spec: `docs/superpowers/specs/2026-09-29-deskstation-daemon-design.md` (stages M1–M7 in §16).
- Stage plans in `docs/superpowers/plans/`: M1 core and lock (`2026-09-29-m1-rdzen-i-blokada.md`), M2 Atlassian, M3 Google, M6 Claude (`2026-10-01-*`), extension foundation, M4 Chrome, M5 Thunderbird (`2026-10-02-*`), M7 desktop (`2026-10-05-m7-pulpit.md`), computer stats (`2026-10-07-staty-komputera.md`), rename to zerknij (`2026-10-12-zerknij-rename.md`).
- Modules (road to public, M1): spec `specs/2026-10-12-modules-design.md`, plans `plans/2026-10-12-m1-platform-config-modules.md` (platform layer, config v2, module core), `plans/2026-10-12-m1-modules-migration.md` (integrations into modules), `plans/2026-10-12-m1-module-guide.md`.
- Codex module and Agents screen (M2): spec `specs/2026-10-19-codex-design.md`, plan `plans/2026-10-19-codex.md` (tasks P0, D0–D5, E1–E4, F1; live check results appended to the plan by D0).
- Daemon on Windows (M2): spec `specs/2026-10-19-windows-daemon-design.md`, plan `plans/2026-10-19-windows-daemon.md` (tasks W0–W18, each marked pc30/Linux or Latitude/Windows; live check results appended to the plan by the Latitude tasks).
- Settings panel (M2): spec `specs/2026-10-19-settings-panel-design.md`, plan `plans/2026-10-19-settings-panel.md` (tasks S1–S25; dependencies on the Codex and Windows plans and their merge rules in the plan; live check results appended to the plan).
- Display: web (`specs/2026-10-06-display-web-design.md`, `plans/2026-10-06-display-web.md`), ESP32-S3 over USB (`specs/2026-10-06-display-esp-design.md`, `plans/2026-10-06-display-esp.md`, link contract and "Uwagi wobec specu" in the plan), macro board (`specs/2026-10-06-macro-board-design.md`, `plans/2026-10-06-macro-board.md`), Discord (`specs/2026-10-07-discord-design.md`, `plans/2026-10-07-discord.md`).

## Project decisions

- Integrations are modules: one package per integration in `src/zerknij/modules/<id>/` (manifest `MODULE` in its `__init__.py`, registered in `BUILTIN_MODULES`), tests in `tests/modules/<id>/`; nothing is wired by hand in `app.py`. Adding one from the module template (`src/zerknij/modules/_template/`): `docs/modules.md`.
- OS-specific code only in `platform/`; consumers depend on capability Protocols and get them through `Platform` (`tests/test_platform_boundary.py`).
- Modules talk only through core contracts (topics, actions, events) and services (`provides`/`requires`); no imports between modules and none of `zerknij.config` (`tests/test_module_contract.py`). The lock policy lives in the topic and event declarations (`TopicSpec.lock`, `EventSpec.locked_fields`), and `tests/core/test_privacy.py` pins the lock policy of every topic and the locked event fields of the whole catalog.
- Screen lock detection matters most. Linux: logind `LockedHint` is the primary source, `org.gnome.ScreenSaver.ActiveChanged` the fallback. Windows: WTS session notifications (`WM_WTSSESSION_CHANGE`, with `WM_POWERBROADCAST`, `WM_QUERYENDSESSION` and `WM_ENDSESSION`; the window replies to the end-of-session messages only after the loop has applied them, at most 1 s) in a hidden top-level window on a message thread (also registered with `RegisterSuspendResumeNotification`: on Modern Standby the power messages reach only registered windows), the initial state from `WTSSessionInfoEx`; a console disconnect counts as a lock (`platform/windows/session_lock.py`, mapping in `session_logic.py`).
- Bitbucket through the REST API per repo, not through the Atlassian Rovo MCP (agent cost).
- `health` is visible while locked and passes every source's `error.message` unchanged. Every integration therefore builds error messages only from constants (service, HTTP status, exception class name), with a test that the response content is not in `error.message`.
- `ChromeOpener` accepts only http/https URLs with a host: Chrome flags such as `--renderer-cmd-prefix` run commands.
- Tests whose config reaches ccusage must set `claude.ccusage_command` to a fake; the default points at the real `~/.nvm/…/ccusage`.
- Tests that enable the `codex` section must point `codex.codex_command` at the fake (`fake_codex_command()` from `tests/helpers/fake_codex.py`, which replays the recordings in `tests/modules/codex/recordings/`). The conftest guards `codex` on `PATH` (exit code 97) and points `CODEX_HOME` at `tmp_path`.
- DBus tests run on a private `dbus-daemon` with its own config without service directories (`fake_dbus.BUS_CONFIG`). `--session` started real desktop services (gjs ScreenSaver, gvfsd); do not go back to it.
- Deliberate behaviours settled after the M1 reviews (spec §4.5, §7.1, §11; do not reopen): the DBus bus is retried only after the second one fails too, a non-empty WS buffer on lock (no disconnect), the action message after a lock, "Nieznany temat" for a disabled topic, `stale` after a restart, start retried every 3 s on exit code 1, ✘ in `doctor` without GNOME, weather after resume (rescued by the refresh on unlock). Config and secrets errors are not retried (`RestartPreventExitStatus=2` in the unit).
- Known flaky test: `tests/usblink/test_frames.py::test_two_megabyte_frame_is_fast[zeros-1.0]` passes on its own, takes about 2 s in the full suite.
