# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**Zerknij**: a desk station, i.e. a background daemon plus a display (web, and a Waveshare ESP32-S3-Touch-LCD-7 over USB).

- `daemon/`: Python daemon (uv), instructions in `daemon/CLAUDE.md`, spec and plans in `daemon/docs/superpowers/`.
- `display/`: C display on LVGL (host, web, ESP firmware), instructions in `display/CLAUDE.md`.
- Machine-specific or personal notes go to `CLAUDE.local.md` next to a `CLAUDE.md` (git-ignored, loaded by Claude Code automatically).

## Commands

Daemon, in `daemon/` (Python 3.12 via uv; tests need `dbus-daemon`):

```
uv sync
uv run pytest -q                                   # about 3.4k tests
uv run pytest tests/core/test_store.py::test_registered_topic_starts_as_error -q
uv run mypy src                                    # strict mode
uv run ruff check src tests
uv run ruff format --check src tests
(cd extensions && node --test)                     # JS of the Chrome and Thunderbird extensions
uv run zerknij schema > protocol/schema.json       # after changing protocol models
```

Display, in `display/` (web, ESP firmware and snapshot baselines: `display/CLAUDE.md`):

```
cmake -B build-host -G Ninja -DDS_PLATFORM=host
cmake --build build-host -j8
ctest --test-dir build-host --output-on-failure
ctest --test-dir build-host -R '^test_proto$' --output-on-failure   # a single test
```

## Architecture

Daemon (`daemon/src/zerknij/`), assembled in `app.py` (class `Daemon`):

- A topic is declared by a module (`TopicSpec` in its manifest) or by the core (`core_topics.py`: `session`, `clock`, `health`), and is a pydantic model published by a source: `PollingSource` (`poll()`, `interval()`) or `EventSource` (`run(ctx)`). Every integration is a module in `modules/<id>/` (its config section, clients, sources, actions, hubs, routes, doctor checks); `sources/` and `actions/` hold only the core ones (session, clock, health; `session.*`, `source.refresh`). `Supervisor` isolates failures and retries with a delay that depends on `ErrorKind`.
- `StateStore` holds the full state of every topic, and the last good one also in SQLite (`stale` after a restart); a `volatile` topic (`system`, `discord`) lives only in memory. A topic without a source is `disabled` (`Daemon._add_modules`), with the loader's reason for a disabled module or the module's `ModuleParts.disabled_topics` (e.g. a missing subsection).
- Config and secrets (`config.py`, `secrets.py`) are version 2: core keys (`api`, `privacy`, `logging`, `ui`, `display_usb`) at the top level, every other key a section owned by a module id (`known_sections()`, read with `config.section(SPEC)`). `run` and `doctor` rewrite v1 files to v2 (`config_migration.py`, original kept as `*.bak-v1[.N]`), other commands migrate v1 in memory only.
- Modules (`core/modules.py`): a `Module` declares its config section (`SectionSpec`), topics (`TopicSpec`), events (`EventSpec`), platform capabilities, services it `provides`/`requires` (`ServiceKey`), CLI commands and its settings panel wizard (`setup`: a `SetupSpec` of steps from `core/setup.py` with async handlers, run by `settings/wizard.py`; core keys' wizards in `settings/core_setup.py`); its `build(ModuleContext)` returns `ModuleParts` (sources, services, routes, hubs, doctor checks and `optional_checks`, `disabled_topics`, `on_start`, `on_stop`, `closers`, and `setup_state` for its wizard's handlers); `Daemon.services` holds every built module's services. The registry is `BUILTIN_MODULES` (`modules/__init__.py`); its order is the doctor order and the order of module topics in `hello` and snapshots (each module's topics in manifest order, built or disabled). `Daemon` builds only the core objects, the core sources and actions, the API and USB; the rest comes from the modules. `core/loader.py`: `resolve()` splits modules into enabled (in service order) and disabled with a reason (no section, `enabled: false` in it, missing capability, missing service), `build_modules()` builds them; `Daemon`, `doctor.run_checks` and `cli.build_parser` take `modules=` (default `BUILTIN_MODULES`). Files under `modules/<id>/` import only `zerknij.core*`, `zerknij.api*`, the hub framework (`hubs/base.py`, `hubs/protocol.py`), `zerknij.contracts*` (service keys and Protocols shared between modules), neutral `zerknij.platform`, `zerknij.paths` and their own package, never `zerknij.config` or another module; `app.py` imports no module internals, and other code outside `modules/` imports from a module only its package's `__all__` (`MODULE`, section, public names), except the pinned `legacy.py` → `claude.hooks` and `devtools/chat_recording.py` → google (`tests/test_module_contract.py`). Adding an integration step by step, from the module template: `daemon/docs/modules.md`.
- The topic catalog (`catalog.py`, `full_catalog()`) merges the topics and events of the core (`core_topics.py`) and of every registered module, enabled or not; a name declared twice is an error. It gives `TOPIC_MODELS` and the lock policy.
- Texts for the settings panel are flat JSON catalogs per language (`pl`, `en`; `ui.language`): the core's in `src/zerknij/i18n/`, a module's in `modules/<id>/i18n/` (found through `Module.package`), keys prefixed by the module id or a core prefix, rendered from a `Message(code, params)` by `core/i18n.py` with one placeholder grammar shared with the panel's JS (`tests/fixtures/i18n_vectors.json`); the CLI is not translated.
- Everything sent to clients goes through `PrivacyGate` (`core/privacy.py`) at send time, with the `PrivacyPolicy` from `full_catalog().privacy()`. Outside an `active` session (lock, suspend, logout, `unknown`): a topic with `TopicSpec.lock="visible"` passes in full; any other topic is sent as `status: "redacted"` with `data: null`, except a `lock="counter"` topic with `privacy.show_counts` on, which gets `data: {count: N}` from its `count` function (fail-closed: an exception or invalid count gives `data: null`); `lock` defaults to `"hidden"`. Events keep only the scalar fields listed in their `EventSpec.locked_fields` (none for an undeclared event; `new_item` always carries `count` (1 when missing or invalid)). Actions are rejected as `locked`.
- `ClientHub` (`api/clients.py`) runs the protocol (hello, snapshot, topic, event, action) over a `ClientTransport`: WebSocket `/api/v1/ws` (web display, `zerknij watch`) or USB (`usblink/`: board `303a:1001` on `ttyACM*`, COBS frames with CRC-32). Actions live in `ActionRegistry`, registered by the modules' `build` and by the core (`actions/`); macros in `modules/macros/`.
- The aiohttp server (default `127.0.0.1:8765`, token on every endpoint but the settings panel's) also has `/api/v1/state` and `/api/v1/actions/{name}` (CLI), `/ext/{chrome,thunderbird}` for the extensions (hubs of the browser and mail modules on the framework in `hubs/`; JS in `extensions/` without a build step, `extensions/common/daemon_link.js` copied byte for byte into `extensions/*/lib/`), `POST /hooks/claude` (Claude Code hooks, claude module), `POST /hooks/codex` (Codex CLI hooks, codex module), `/ui/` (the built web display from `ui.dir` in the config) and the settings panel (`settings/`): `/settings/` (static files from `settings_ui/` with vendored Preact and htm, behind a CSP) and `/api/v1/settings/*` skip the token; `SettingsGuard` (`settings/access.py`) requires `Host` and any `Origin` to be `127.0.0.1:<port>` and a session cookie (API calls also the per-tab `X-Zerknij-Session` value, handed over in the login page's URL fragment and kept in `sessionStorage`), which `GET /settings/login?code=` gives for a one-time code from `POST /api/v1/settings/code` (the one settings endpoint with the token, used by `zerknij settings`); `GET /settings/oauth/callback` (a wizard's OAuth step) has no cookie and is authorized by its single-use OAuth `state`, bound to the panel session that started it.

Platform: OS-specific code lives only in `platform/`. Neutral modules there hold capability Protocols (`SessionLock`, `MediaControl`, `Microphone`, `AppLauncher`, `Terminal`, `ServiceInstaller`, `SystemStats`, `SerialPorts`, `NotificationMonitor`) with their data types and errors; the Linux implementations are in `platform/linux/`, and `linux_platform()` builds them into a `Platform` (`current_platform()` picks it by `sys.platform`; overrides by field name for tests). Consumers (modules through `ModuleContext.platform`, core sources, doctor, usblink, CLI) get capabilities from `Platform`; a missing one (`None`) disables the modules that require it (`requires_platform`), and is a `StartupError` for the core (lock detection, serial ports with `display_usb`) or a ✘ in `doctor`. `tests/test_platform_boundary.py` fails on OS-specific imports, `os` calls, paths and commands outside `platform/`, and on any import from `zerknij.platform.linux` other than `linux_platform`.

The daemon ↔ display contract is `daemon/protocol/`:

- `schema.json` is generated from the message models and `TOPIC_MODELS` (`api/schema.py`); `tests/test_schema.py` fails when it is out of date.
- `samples/*.json` are written by hand. Daemon tests (`tests/test_protocol_samples.py`) check them against the models and against the `PrivacyGate` projection (the file count is in the test too), and the display's C tests read them via `DS_PROTOCOL_DIR` (default `../daemon/protocol`).
- `samples/usb/frames.json` holds the USB link frame bytes checked on both sides (`usblink/frames.py`, `display/src/link/ds_link_frame.c`); `macro_icons.json` holds the macro icon and color names (`modules/macros/look.py` and the display).
- A new topic or a change to its fields goes through: the model (in the owning module's package `modules/<id>/`), its `TopicSpec` in the module manifest's `topics` (`MODULE` in `modules/<id>/__init__.py`, asserted in `tests/modules/<id>/test_manifest.py`; core topics in `core_topics.py`) with the lock decision (`lock`: `visible`, `counter` with `count`, or the default `hidden`, which leaves only `status: "redacted"` while locked) and, for events, `EventSpec.locked_fields`; the pinned policy in `tests/core/test_privacy.py` (every topic is in one of its pinned sets, plus locked event fields); regenerating `schema.json`; samples; the C parser (`display/src/model/ds_topics.*`, `ds_proto.c`) and the display (`display/src/ui/scr_*.c`).

Display: the same sources (`display/cmake/ds_sources.cmake`) build host (tests with ASan, UBSan and pixel-exact snapshots), web (Emscripten, a single `build-web/index.html`) and ESP-IDF firmware (`display/firmware/`). Only `src/platform/` (host, web) and `firmware/main/` (ESP) depend on the platform. Networking goes through `src/platform/ds_net.h`: web is a WebSocket with the token in the URL, firmware is `src/link/ds_net_usb.c` (USB link, no token), tests use a fake.

## Tests and environment

- Autouse fixtures in `daemon/tests/conftest.py`: `HOME`, `CLAUDE_CONFIG_DIR` and `CODEX_HOME` in `tmp_path`, fakes for `systemd-run`, `systemctl`, `gnome-terminal`, `pactl`, `pgrep` and `codex` in `PATH` (exit code 97, `zerknij-test-guard` on stderr), the DBus session bus on a non-existent socket, and opening a real `ttyACM*`/`ttyUSB*` aborts the test. A test that needs such a program provides a fake. `linux_platform()` (also in `make_daemon`) gets its test defaults through two patch points: `LinuxSerialPorts.__init__.__kwdefaults__` (empty sysfs and `/dev` trees, no udev rules, no ModemManager query) and the `LinuxSystemStats` factory in `zerknij.platform.linux` (a minimal `/proc` and `/sys` tree). DBus only on a private `dbus-daemon` (`tests/helpers/fake_dbus.py`), the daemon via `make_daemon` from `tests/test_app.py`, time from `tests/helpers/clock.py`.
- The user service (`zerknij install-service`) runs `daemon/.venv/bin/zerknij run` of this checkout, with the package installed as editable: changes in `daemon/src/` and `uv sync` reach the service on its next start (also after a crash, `Restart=on-failure`).
- `uv run zerknij doctor`, `state [topic]` and `watch [topics]` read from the running service, and `zerknij action` performs real actions (e.g. `session.lock` locks the screen). To experiment with the daemon use a separate instance: `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR` in a temporary directory, a different `api.listen` (e.g. `127.0.0.1:18765`), never the service's config.
- Do not read `~/.config/zerknij*` or `~/.config/deskstation*` (secrets, `api_token`; `deskstation` is the location from before the rename).
- Firmware is flashed with the service stopped (the daemon holds the USB port exclusively). Before flashing, compare the firmware version from `zerknij doctor` with `main` (`git merge-base --is-ancestor`). An unknown version usually means newer work from elsewhere (another machine or branch), so ask the user.

## Conventions

- Comments, docstrings, documentation and commit messages in English; identifiers in English.
- On-screen texts (display, CLI output) stay in Polish for now; they will become translatable later.
- Commit messages in Conventional Commits style (`feat(…): …`), `git add` with explicit paths.
- Commits pushed to origin carry no Claude attribution lines (no `Co-Authored-By`, no `Claude-Session`).
