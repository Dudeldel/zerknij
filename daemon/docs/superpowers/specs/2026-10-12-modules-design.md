# Daemon modules and platform layer (M1) — design

Issues: #13 (epic), #14 (module contract), #15 (registry and loader), #16 (per-module config), #17 (guide), #18/#19 (platform layer), #20–#29 (migrating integrations).

## Goal

Turn the daemon into a modular monolith: each integration lives in one package with a manifest, so adding a service means adding a module, not editing the core. OS-specific code moves behind platform interfaces so that the daemon can later run on Windows (M2) and macOS (M6). Behaviour stays identical throughout M1.

Today one integration is spread over `integrations/`, `sources/`, `actions/`, `hubs/`, `config.py`, `secrets.py`, `doctor*.py`, `core/privacy.py`, `api/schema.py` and `app.py`, and `Daemon.__init__` wires everything by hand with hidden ordering constraints (macros after all actions, Meet after calendar and the Chrome hub).

## Decisions

1. Config: one top-level key per module id, plus `version`. A module is enabled when its section exists (or it is `default_enabled`).
2. Modules talk only through core contracts (topics, actions, events) and explicit services (`provides`/`requires`, interfaces in a shared `contracts` package). No imports between modules.
3. Setup wizard steps: the manifest only reserves a `setup` slot; its format is defined by the settings panel spec (#49, M2).
4. Platform support is derived from the platform capabilities a module requires, not from a static platform list.
5. Migration is incremental: the registry and the platform layer first, then modules one by one, each step merged on its own with identical behaviour.

## Core vs modules

**Core** (not a module): `StateStore`, `Supervisor`, `EventBus`, `ActionRegistry`, `PrivacyGate`, `ClientHub` and the API server, the database, the HTTP client factory, the clock, config and secrets loading, session lock detection (privacy depends on it, so it cannot be disabled; it uses the `SessionLock` capability), the `clock` and `health` topics, the USB display link and media art route, `/ui/`, `source.refresh`.

**Modules** (`zerknij/modules/<id>/`):

| id | Contents | Enabled |
|---|---|---|
| `weather` | Open-Meteo client, `weather` topic | section present |
| `atlassian` | Jira, Bitbucket, branch actions, `dev_repo` | section present |
| `google` | accounts, Calendar (+ reminders), Chat, Tasks, `meet.join`, `auth google` | section present |
| `claude` | usage (API + ccusage), sessions, `/hooks/claude`, `claude-hooks` CLI | default |
| `browser` | Chrome extension hub, URL opener, messengers, tab and Meet mechanics | default |
| `mail` | Thunderbird add-on hub, `mail` topic | section present |
| `media` | `media` topic and actions | default |
| `mic` | `mic` topic and actions | default |
| `system` | `system` topic | default |
| `discord` | `discord` topic, `discord.open` | section present |
| `macros` | engine, steps, standup, macro board, `macros` topic | default |

A `default_enabled` module runs without a section and is turned off with `enabled: false` in its section. Within an enabled module, optional subsections can leave individual topics disabled (e.g. `google` without `tasks`), registered with `disabled_reason` as today.

## Module contract

A module package exposes a `Module` object in its `__init__.py`:

- `id`, `name`
- `config`: pydantic model of its config section; `default_enabled: bool`
- `secrets`: pydantic model of its section in `secrets.yaml` (under the same id), or none
- `topics`: for each topic its name, data model, lock policy (`visible`, `counter` with the function that computes the count from the topic data, or `hidden`; default `hidden`) and whether it is volatile
- `events`: for each event kind the module emits, the fields kept while locked; an undeclared kind loses all its fields, as today. Kinds shared by several modules (`new_item`) are declared by the core.
- `requires_platform` / `optional_platform`: platform capabilities
- `provides` / `requires` / `optional_requires`: services (interfaces from `contracts/`)
- `commands`: CLI subcommands contributed by the module (e.g. `auth google`)
- `setup`: reserved for M2, unused in M1
- `build(ctx: ModuleContext) -> ModuleParts`

`ModuleContext` gives the module its config and secrets, `http()` (a tracked HTTP client), the clock, `store` (read access to topics), `events`, `registry`, `db` (for its own tables), `platform` (the capabilities it declared), the services it requires, `mask(value)` for runtime secrets (OAuth tokens), and a logger.

`ModuleParts` returns: sources (polling and event), services it provides, extra HTTP routes, doctor checks, and resources to close on stop. Actions are registered into `ctx.registry` during `build`.

Modules import only the core, `contracts/` and `platform` interfaces; a test enforces it on the AST.

## Services between modules

Only the services that today's dependencies need:

| Service (`contracts/`) | Provided by | Used by |
|---|---|---|
| `UrlOpener` (open a URL, optionally match an existing tab) | browser (extension with Chrome fallback) | atlassian, google (chat, meet), mail, macros |
| `BrowserTabs` (tab group, open tabs) | browser | macros (`browser.*` steps) |
| `MeetJoin` | browser | google (`meet.join`) |
| `JiraSearch` (JQL query, parsed issues) | atlassian | macros (standup) |
| `BranchInfo` (current branch and ticket in `dev_repo`) | atlassian | macros (branch macros, standup) |

`meet.join` belongs to `google` (it needs the calendar and the `work` account); `browser` provides only the joining mechanism. The macro `action` step keeps calling actions through the registry. Branch macros exist when `BranchInfo` is available (no longer by reading `registry.names()`), which removes the "macros after all actions" ordering. Macro step kinds are defined by `macros`; a step that needs a missing service or capability is reported by `doctor` for the macros that use it.

## Loader and lifecycle

- Built-in modules are listed explicitly in `zerknij/modules/__init__.py` (no directory scanning, no third-party plugins).
- `ModuleLoader.resolve(config, platform)` decides for each module, in order: disabled (no section and not `default_enabled`, or `enabled: false`); unsupported (a required capability is missing: "requires MediaControl, not available on this platform"); missing dependency (a required service has no enabled provider: "requires UrlOpener from module browser, which is disabled"). The rest is sorted topologically by services. A dependency cycle is a programming error caught by a test.
- Topics of modules that do not run are registered with `disabled_reason` carrying that reason.
- `build(ctx)` runs in topological order. An exception in `build` caused by config or secrets is a `StartupError` (exit code 2, not retried), as today.
- Start: `store.restore`, module start, API server, supervisor, USB link. Stop: the reverse, then module resources and HTTP clients.
- `PrivacyGate` assembles its visible topics, counters and locked event fields from the core and the manifests of all modules. The default is `hidden` (fail-closed). A test pins the full list of non-hidden topics and event fields, so every privacy change shows in the diff.
- `TOPIC_MODELS` is the core topics plus the topics of all modules, enabled or not; `protocol/schema.json` stays one file.

## Config and secrets (#16)

Version 2 layout (core sections stay at the top level):

```yaml
version: 2
api: …
privacy: …
logging: …
ui: …
display_usb: …
weather: {…}
atlassian: {jira: …, bitbucket: …, dev_repo: …, branch: …}
google: {accounts: …, calendar: …, chat: …, tasks: …}
claude: {…}
browser: {chrome_command: …, watch: …, unread_regex: …, meet: …}
mail: {…}
media: {…}
discord: {…}
macros: {items: […], board: {…}, standup: {…}}
```

`secrets.yaml` v2: `atlassian: {jira: …, bitbucket: …}`.

Migration from version 1 (a file without `version`):

| v1 | v2 |
|---|---|
| `weather` | `weather` |
| `jira`, `bitbucket`, `dev_repo`, `branch` | `atlassian.jira`, `.bitbucket`, `.dev_repo`, `.branch` |
| `google.accounts`, `calendar`, `chat`, `tasks` | `google.accounts`, `.calendar`, `.chat`, `.tasks` |
| `claude`, `browser`, `mail`, `media`, `discord` | same key |
| `macros`, `macro_board`, `standup` | `macros.items`, `macros.board`, `macros.standup` |
| secrets `jira`, `bitbucket` | secrets `atlassian.jira`, `atlassian.bitbucket` |

- The daemon (`run`) and `doctor` migrate on load: a copy `config.yaml.bak-v1` (and `secrets.yaml.bak-v1` with mode 0600) first, then an atomic write of the new file (same mode as the original). The message names the backup and says that YAML comments are kept only in the backup (pyyaml drops them).
- A failed migration (e.g. the write fails) stops the start with a message; the original stays untouched.
- Further versions are a chain of `migrate_N_to_N_plus_1` functions, each with a test on a sample file.
- `config.example.yaml` is rewritten in version 2.
- Cross-section validators move into the module that owns them (`_check_google_accounts` into `google`). Checks across modules (favourite macros that come from other modules) move to `doctor`.
- The `legacy.py` rename migration stays as it is.

## Platform layer (#19)

`zerknij/platform/`: `base.py` with capability interfaces (Protocols, async where the implementation uses DBus or subprocesses) and `linux/` with today's code moved behind them. `Platform.current()` picks the implementation by `sys.platform`; a capability the platform does not implement is `None`.

| Capability | Provides | Linux implementation today |
|---|---|---|
| `SessionLock` | lock state stream, `lock()`, detection status | logind `LockedHint` + GNOME ScreenSaver (`logind.py`, `gnome_screensaver.py`) |
| `MediaControl` | player, metadata, art URL, play/pause/next/previous, changes | MPRIS on DBus (`mpris.py`) |
| `Microphone` | mute state, set mute, changes | `pactl` |
| `AppLauncher` | launch a program that outlives the daemon, check a program in the service PATH, check whether a process runs | `systemd-run --scope`, `bash -lc`, `pgrep` / `/proc` (`launcher.py`, `procs.py`) |
| `Terminal` | open tabs with a marker, list open marked tabs | `gnome-terminal`, `ZERKNIJ_TAB` in `/proc` |
| `ServiceInstaller` | install autostart and the service, service state | `systemd --user` unit (`service_unit.py`, `legacy.py`) |
| `SystemStats` | CPU, memory, temperature, network, disk | `/proc`, hwmon, `statvfs` (`sysstats.py`) |
| `SerialPorts` | find the board by VID:PID, open a port exclusively | `/sys/class/tty`, `termios`, `TIOCEXCL` (`usblink/scan.py`, `port.py`) |
| `NotificationMonitor` | stream of notifications and app badge counts with the sender PID and process name | DBus `BecomeMonitor` + `/proc/<pid>/comm` |

- Logic stays outside the platform: the lock state machine (`session_logic`), Discord rules (`discord_logic`), parsers. The platform delivers raw events and operations only.
- XDG paths (`paths.py`) and POSIX process groups (`git`, `ccusage`, doctor probes) also go behind the platform (`paths`, `run_process`).
- No OS-specific import (`dbus_fast`, `termios`, `fcntl`, `/proc` and `/sys` paths, `systemctl`, `pactl`, `gnome-terminal`) outside `platform/`; a test enforces it on the AST.
- Test guards in `conftest.py` that patch module constants (`pactl.PACTL`, `procs.PGREP`, `sysstats.PROC`, `usblink.scan.SYSFS_ROOT`, …) are rewired to the Linux implementation's parameters. A `FakePlatform` with fake capabilities lets module tests run without DBus; the Linux implementation keeps its tests on the private `dbus-daemon` and existing fakes.

## Doctor and CLI

- Core checks stay in the core: config, token, secrets, lock detection, service, daemon API, USB display, ModemManager.
- Each module returns its checks from `build`, using the same context, so checks no longer construct clients by hand. `doctor` builds modules without starting sources and runs their checks in registry order; a module that does not run shows one line with its reason. The lazy imports between `doctor`, `doctor_google` and `doctor_desktop` go away.
- Module CLI commands (`auth google`, `claude-hooks install|uninstall`) come from manifests; core commands (`run`, `doctor`, `state`, `watch`, `action`, `schema`, `ui`, `install-service`) stay in `cli.py`.

## Database and secrets masking

- The `claude_sessions` table and its queries move from `core/db.py` into the `claude` module, which creates its tables through `ctx.db`. Schema versioning of the database is out of scope; tables keep `CREATE TABLE IF NOT EXISTS`.
- The core adds every value from a module's secrets to the log masker; runtime secrets (OAuth tokens) go through `ctx.mask()`.

## Order of work

Each step is merged on its own, with the full test suite and unchanged behaviour:

1. Module core: `Module`, `ModuleContext`, `ModuleParts`, loader, `contracts/`, privacy and `TOPIC_MODELS` assembled from manifests; `app.py` combines modules with the remaining hand wiring (#15).
2. Config v2 with migration, secrets under module ids (#16). All sections migrate at once, including modules not moved yet.
3. Platform layer with the Linux implementation (#19); existing sources use it before they move into modules.
4. Weather as the reference module (#21).
5. The other modules (#22–#29): `browser` before `mail`, `google` and `macros` (it provides `UrlOpener`); `atlassian` before `macros`; `media`, `mic`, `system`, `discord` and `claude` are independent and can go in parallel. The last step removes the remaining hand wiring from `app.py`.
6. Guide and module template (#17), validated by a sample module built only from them.

## Testing

- `make_daemon` builds the daemon through the loader. Tests that reach into `Daemon` attributes (`daemon.calendar`, `daemon.browser_hub`, …) move to the module (`daemon.module("google")`) or to topics and actions.
- Tests of sources and clients stay, with updated imports.
- New contract tests: every registered module has a valid manifest; no service cycles; every required service has a provider among the modules that can run; pinned list of `visible`/`counter` topics and locked event fields; no imports between modules; no OS-specific imports outside `platform/`; config migration v1 → v2 on the full `config.example.yaml` (v1) and on a config without optional sections.

## Error handling

- Config or secrets error of an enabled module: `StartupError` (exit code 2, not retried), as today.
- Module not running because of the platform or a missing service: the daemon starts, its topics carry `disabled_reason`, `doctor` shows the reason.
- Runtime errors of sources: handled by `Supervisor` as today.
- Failed config migration: the start stops with a message; the original file is untouched.
