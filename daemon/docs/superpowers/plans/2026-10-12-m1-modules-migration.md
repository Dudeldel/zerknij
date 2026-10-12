# M1 plan 2/3: weather and the other integrations as modules — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every integration into its own module under `src/zerknij/modules/<id>/` (#21–#29), so that `app.py` composes the daemon from the module registry and imports no integration (#15, #20), with unchanged behaviour.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-10-12-modules-design.md`; builds on plan 1 (`2026-10-12-m1-platform-config-modules.md`), which must be merged first: platform capabilities (`zerknij.platform`), config v2 with `SectionSpec`/`Config.section`, module contract (`zerknij.core.modules`), catalog (`zerknij.catalog`), loader (`zerknij.core.loader`), `Daemon(modules=…)`, doctor and CLI from modules, and the transitional `zerknij.unmigrated` / `config.UNMIGRATED_SECTIONS`. Each task here moves one module from the hand wiring into the registry and removes its entries from the transitional lists; the last task deletes them.

**Tech Stack:** Python 3.12, uv, pydantic 2, aiohttp, dbus-fast (Linux platform only), pytest, mypy strict, ruff.

**How to read this plan:** like plan 1, no code: binding interfaces, requirements and acceptance tests; the implementer writes the code in TDD. User-facing texts stay in Polish; comments, docstrings and commits in English.

**Issues closed:** #21–#29 one per task (#27 covers three small modules), #20 (epic) and #15 after F1. #13 stays open until plan 3 (#17).

---

## Ground rules for every task

- Same rules as plan 1 ("Ground rules for every task"): worktree per task (`feat/m1-<module>`), never `uv sync` in the main checkout before merging, never read `~/.config/zerknij*`/`~/.config/deskstation*`, full check green at the end of each task, tests updated and moved but never dropped, no compatibility re-exports, English commits without attribution lines.
- **Each task is merged on its own** (fast-forward to `main`, push), then on pc30: `systemctl --user stop zerknij.service && (cd daemon && uv sync) && systemctl --user start zerknij.service`, `uv run zerknij doctor` compared with the output saved before the merge (differences only where the task says so), plus the task's smoke check.
- Review per task: one combined review. **Deep review** for E2 (contract extensions + `enabled: false`), E5 (browser: opener used by many actions), E8 (claude: database table and hooks), E12 (macros: engine lifecycle and stop budget), F1 (removal of the hand wiring).
- `protocol/schema.json` stays byte-identical in every task (`uv run zerknij schema | diff - protocol/schema.json`), and the pinned privacy test from plan 1 (C2) stays unchanged: a module declares exactly the policy its topics had in `unmigrated.py`.

## Module migration checklist (applies to every module task)

Each module task (E4–E12) does all of the following for its module; the task lists the module-specific content.

1. **Package** `src/zerknij/modules/<id>/` with `__init__.py` defining `MODULE: Module[...]` (manifest) and the module's code split by responsibility (`config.py`, `secrets.py` if any, `client*.py`, `source*.py`, `actions.py`, `checks.py`, …). Old files under `integrations/`, `sources/`, `actions/`, `hubs/` that belong to the module are moved here (`git mv` first, then edit) and deleted from the old place.
2. **Imports** (enforced by the contract test from plan 1 C6, extended in E1): module code imports only `zerknij.core*`, `zerknij.api*`, `zerknij.hubs` (framework: `base`, `protocol`), `zerknij.contracts*`, neutral `zerknij.platform*` (never `zerknij.platform.linux`), `zerknij.paths`, and its own package. Never `zerknij.config` or another module.
3. **Section**: the module's `SectionSpec` and config models move from `config.py` into the module (`config.py`), the spec is removed from `config.UNMIGRATED_SECTIONS` and `MODULE.section` points to it (`config.known_sections()` picks it up from `BUILTIN_MODULES`). Secrets models likewise.
4. **Topics and events**: removed from `unmigrated.UNMIGRATED_TOPICS`/`UNMIGRATED_EVENTS`, declared in `MODULE.topics`/`MODULE.events` with the same model, lock policy, counter function and volatility.
5. **Registry**: `MODULE` appended to `BUILTIN_MODULES` in `src/zerknij/modules/__init__.py`. Final registry order (also the doctor order, chosen to keep today's doctor output order): `weather`, `atlassian`, `google`, `claude`, `browser`, `mail`, `media`, `mic`, `system`, `discord`, `macros`. Tasks append in their own order; F1 asserts the final order.
6. **Hand wiring**: the module's block in `Daemon.__init__` (and `_add_google`, `stop()` special cases) is deleted; what the remaining hand wiring still needs from the module comes from `Daemon.services` (E2).
7. **Doctor**: the module's checks move from `doctor.py`/`doctor_google.py`/`doctor_desktop.py` into the module (`ModuleParts.checks`), with the same check names, details and order within the module.
8. **Disabled texts**: when the whole module does not run, the loader's reason is used (`"Brak sekcji <id> w config.yaml"`, `"Wyłączony w config.yaml (enabled: false)"`, platform/service reasons). When the module runs but an optional subsection is missing, the module reports the topic through `ModuleParts.disabled_topics` with `"Brak sekcji <id>.<subsection> w config.yaml"`. These texts change from today's (`"Brak sekcji jira w config.yaml"` → `"Brak sekcji atlassian.jira w config.yaml"`); tests assert the new texts.
9. **Tests** move to `tests/modules/<id>/` (same test names), with imports and patch targets updated; app-level tests for the module keep using `make_daemon` (which now goes through the registry). Each module gets `tests/modules/<id>/test_manifest.py`: manifest fields (section id, default enabled, topics with policies, events, capabilities, services, commands) asserted exactly.

---

# Part E — Preparation and the modules

### Task E1: Shared helpers into core, import rules

**Files:**
- Move: `integrations/http_client.py` → `core/http.py` (with `http_errors.py` merged in, or `core/http_errors.py` next to it); `sources/new_items.py` → `core/new_items.py`; `sources/preview.py` → `core/preview.py`; the generic timer helpers of `sources/reminders.py` that `hubs/browser.py` uses → `core/timers.py` (the `ReminderScheduler` stays for the google module); `integrations/git.py` → `core/git.py`; `integrations/chrome.is_web_url` (+ `INVALID_URL_MESSAGE`) → `core/urls.py`; `sources/clock.WEEKDAYS_SHORT_PL` → `core/clock.py`
- Modify: all importers (src and tests)
- Modify: `tests/test_module_contract.py`

**Requirements:**
- Pure moves of shared code that several future modules need; behaviour unchanged.
- The contract test's import rule for `src/zerknij/modules/**` becomes exactly the list in the checklist, item 2, and gains a transitive check: starting from each module's imports, following only `zerknij.*` imports through the allowed packages, `zerknij.config` must not be reachable (so `config.py` can import the registry without a cycle).
- `config.py` imports `BUILTIN_MODULES` from `zerknij.modules` at the top level (it was lazy or absent in plan 1) and `known_sections()` returns `UNMIGRATED_SECTIONS + tuple(m.section for m in BUILTIN_MODULES)`.

**Acceptance tests:** full check green; the contract test fails on a temporary sample file under `tests/` that imports `zerknij.config` through an allowed package (helper-level test of the checker); `grep -rn "integrations.http_client\|sources.new_items\|sources.preview\|integrations.git\b" src tests` empty.

- [ ] Tests first, red
- [ ] Move, full check green
- [ ] Commit `refactor(core): shared helpers for modules in core`

### Task E2: Contract extensions and `enabled: false` (deep review)

**Files:**
- Modify: `src/zerknij/core/modules.py`, `src/zerknij/core/loader.py`, `src/zerknij/config.py`, `src/zerknij/core/db.py`, `src/zerknij/app.py`, `src/zerknij/doctor.py`, `src/zerknij/cli.py`
- Tests: `tests/core/test_modules.py`, `tests/core/test_loader.py`, `tests/test_app_modules.py`, `tests/test_doctor_modules.py`, `tests/test_cli.py`, `tests/test_config_v2.py`

**Interface changes (additions to plan 1's contract):**

```
ModuleContext:   unmask: Callable[[str], None]                   # removes a runtime secret from the masker
ModuleParts:     disabled_topics: Mapping[str, str] = {}         # declared topic -> reason (optional subsection missing)
                 on_stop: Sequence[Callable[[], Awaitable[None]]] = ()
                     # awaited in parallel with the API server stop, before the supervisor stops
                     # (today's place of macros.close()); exceptions logged by class name
                 optional_checks: Mapping[str, DoctorCheck] = {}  # run only when doctor gets the named option
CommandSpec:     parent: str | None = None                       # e.g. "auth" -> `zerknij auth <name>`
Daemon:          services: Mapping[ServiceKey[Any], object]      # all services provided by built modules
Database:        connection: sqlite3.Connection (read-only property) # for module-owned tables
Config:          switched_off: frozenset[str]                    # section ids with `enabled: false`
```

**Requirements:**
- `enabled` key: in any module section (`config_from_raw`), `enabled` is taken out before the section model validates it; `enabled: false` puts the id into `Config.switched_off` and `Config.section()` returns `None` for it; `enabled: true` is a no-op; a non-boolean value is a config error at `<id>.enabled`. Works the same for default-enabled and section-enabled sections. The file migration from plan 1 is untouched.
- Loader: a module whose id is in `switched_off` is disabled with reason `"Wyłączony w config.yaml (enabled: false)"`, `ok=True`.
- Daemon: declared topics listed in `disabled_topics` are registered with that reason (and must not also have a source → `ValueError`); `on_stop` hooks run in `stop()` inside the existing `gather` with the server stop; `Daemon.services` is filled after `build_modules`. Hand-wired code may read it (E5 onwards).
- Doctor: `--discover-repos` runs every built module's `optional_checks["discover-repos"]` after the regular checks (the place of today's `check_repo_discovery`); the core `check_repo_discovery` stays until E6 moves it.
- CLI: commands with `parent` are added under that parent subparser, created on demand with the help text of today's `auth` group (`"logowanie do usług zewnętrznych"`); a clash still raises `ValueError`.
- `Database.connection` exposes the connection for module tables; `Database` keeps creating only core tables (`topics`, `seen`, `seen_seeded`) after E8 (until then also `claude_sessions`).

**Acceptance tests:** `enabled: false`/`true`/invalid in a v2 config; a sample module switched off gets the reason with `ok=True` in `resolve` and in doctor; `disabled_topics` registered with the reason; `on_stop` runs concurrently with the server stop (a sample hook that waits for an event set by a patched server stop does not deadlock) and before `supervisor.stop`; `services` contains a sample module's service; `optional_checks` run only with `--discover-repos`; `CommandSpec(parent="auth")` produces `zerknij auth <name>`; `Database.connection` works for a sample table on a file database and after reopen.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(core): contract extensions for module migration and enabled switch`

### Task E3: Contracts package

**Files:**
- Create: `src/zerknij/contracts/__init__.py`, `src/zerknij/contracts/browser.py`, `src/zerknij/contracts/atlassian.py`
- Modify: `src/zerknij/integrations/chrome.py` (the `UrlOpener` Protocol moves out), `src/zerknij/hubs/watch.py` (`TAB_GROUP_COLORS` moves out), `src/zerknij/sources/jira.py` (issue model moves out), their importers
- Tests: `tests/contracts/test_contracts.py`

**Interfaces:**

```
# contracts/browser.py
class UrlOpener(Protocol):                         # moved unchanged from integrations/chrome.py
    async def open(self, url: str, *, match: str | None = None) -> None
TAB_GROUP_COLORS                                   # moved unchanged from hubs/watch.py
class BrowserTabs(Protocol):                       # what the macro steps call on BrowserHub today
    async def tab_group(self, ...) -> ...          # exact signature of BrowserHub.tab_group as used by tab_group_executor
    async def open_tabs(self, ...) -> ...          # exact signature of BrowserHub.open_tabs as used by browser_tabs_executor
class MeetJoin(Protocol):                          # what actions/meet.py calls on BrowserHub today
    async def meet_join(self, ...) -> ...          # exact signature of BrowserHub.meet_join
URL_OPENER: ServiceKey[UrlOpener]; BROWSER_TABS: ServiceKey[BrowserTabs]; MEET_JOIN: ServiceKey[MeetJoin]
    # names "UrlOpener", "BrowserTabs", "MeetJoin"

# contracts/atlassian.py
JiraIssue                                          # the issue model returned by sources.jira.parse_issues (moved unchanged, same class name)
def quote_jql(value: str) -> str                   # moved unchanged
class JiraSearch(Protocol):
    available: bool                                # False when atlassian.jira is not configured
    site: str | None
    async def search(self, jql: str) -> list[JiraIssue]   # parsed like parse_issues(raw, site); raises SourceFailure
class BranchInfo(Protocol):
    pattern: re.Pattern[str]                       # branch.pattern from the atlassian section
    def ticket_from_branch(self, branch: str) -> str | None
    def branch_actions(self) -> frozenset[str]     # branch.* actions this module registered (e.g. {"branch.open_ticket"})
JIRA_SEARCH: ServiceKey[JiraSearch]; BRANCH_INFO: ServiceKey[BranchInfo]   # names "JiraSearch", "BranchInfo"
```

**Requirements:** the implementer copies the three browser signatures exactly from today's `BrowserHub` methods as called by `macros/steps.py` and `actions/meet.py`; moving `JiraIssue` must not change `protocol/schema.json` (same class name, same fields). Contracts import only `zerknij.core*` and the standard library/pydantic.

**Acceptance tests:** `BrowserHub` and `ExtensionUrlOpener` satisfy the Protocols (a typed assignment checked by mypy in a test module, plus `isinstance` checks are not used); schema byte-identical; full check green.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(contracts): service interfaces shared between modules`

### Task E4: Weather module, the reference (#21)

**Module-specific content:**
- Package `modules/weather/`: `config.py` (`WeatherConfig`, `WEATHER_SECTION`, not default enabled), `client.py` (was `integrations/openmeteo.py`), `source.py` (was `sources/weather.py`: `WeatherSource`, `WeatherData`, `parse_forecast`), `checks.py` (was `doctor.check_weather`), `__init__.py` (`MODULE`).
- Topic `weather`: visible, not volatile. No events, services or capabilities.
- Reference conventions that later modules follow: file names above, `MODULE` as the only public manifest name, `build(ctx)` short and declarative (create client with `ctx.http()`, source, checks; return `ModuleParts`).
- Doctor: the weather line stays where it is (registry order puts `weather` first among module checks; today it is the first check after lock detection).

**Acceptance tests:** moved weather tests pass from `tests/modules/weather/`; `test_manifest.py`; app tests with and without a weather section (`disabled` reason `"Brak sekcji weather w config.yaml"`, same as today); `weather: {enabled: false}` disables it with the new reason; doctor output identical.

**Smoke on pc30:** weather tile on the display shows the forecast; `zerknij state weather` is `ok`.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): weather as the reference module`; tick #21

### Task E5: Browser module (#25) (deep review)

**Module-specific content:**
- Package `modules/browser/`: `config.py` (`BrowserConfig`, `MeetConfig`, watch config, `BROWSER_SECTION`, default enabled), `hub.py` (was `hubs/browser.py`: `BrowserHub`, `ExtensionUrlOpener`), `watch.py` (was `hubs/watch.py` minus `TAB_GROUP_COLORS`), `opener.py` (`ChromeOpener`, was in `integrations/chrome.py`), `messengers.py` (was `sources/messengers.py` + `actions/messengers.py`), `__init__.py`.
- Provides `URL_OPENER` (the `ExtensionUrlOpener` with the `ChromeOpener` fallback), `BROWSER_TABS` and `MEET_JOIN` (the hub). Requires capability `AppLauncher` (fallback opener, Chrome start).
- Topic `messengers`: counter with the `_messengers_count` function, not volatile. Event `meet.autojoin_failed` declared without locked fields (as today: stripped while locked). Hub `chrome` returned in `ModuleParts.hubs`. Action `messengers.open`.
- Hand wiring still present (atlassian, google, claude, mail, discord, macros) takes the opener from `self.services[URL_OPENER]`, meet actions take `MEET_JOIN`, macro tab steps take `BROWSER_TABS`; `Daemon.browser_hub` and `Daemon.opener` attributes disappear; tests that used them go through `daemon.module("browser")` or the services.
- `cli ui` (core command) reads `chrome_command` from `config.section(BROWSER_SECTION)` importing `BROWSER_SECTION` from `zerknij.modules.browser` (core may import a module's public manifest names; the reverse is forbidden).
- Tests that monkeypatched `app.ChromeOpener` patch the module's opener factory or pass a recording `AppLauncher` through `fake_platform`/`linux_platform(launcher=…)`.

**Acceptance tests:** moved hub, watch, messengers, opener tests pass; `test_app_chrome*`, `test_app_mail`, `test_app_atlassian` (opening links through the extension and the fallback) pass; `browser: {enabled: false}` → browser disabled, and modules/hand wiring that require `URL_OPENER` report the service reason (test with weather-only config + browser off: daemon starts, `messengers` disabled with the reason); manifest test.

**Smoke on pc30:** open a Jira ticket from the display (goes through the extension), `zerknij doctor` shows the Chrome extension connected.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): browser module with the URL opener, tabs and Meet services`; tick #25

### Task E6: Atlassian module (#22)

**Module-specific content:**
- Package `modules/atlassian/`: `config.py` (`JiraConfig`, `BitbucketConfig`, `BranchConfig`, `AtlassianSection`, `ATLASSIAN_SECTION`), `secrets.py` (`AtlassianCredentials`, `AtlassianSecrets`; `zerknij/secrets.py` keeps only the generic loader), `client.py` (was `integrations/atlassian.py`), `jira.py` (client + source + actions), `bitbucket.py` (client + source + actions), `branch.py` (was `actions/branch.py`), `checks.py` (jira, dev_repo, bitbucket; repo discovery as `optional_checks["discover-repos"]`), `__init__.py`.
- Requires `URL_OPENER`. Provides `JIRA_SEARCH` (`available=False` and `site=None` without `atlassian.jira`) and `BRANCH_INFO` (`branch_actions()` contains `"branch.open_ticket"` when Jira is configured, `"branch.open_pr"` when Bitbucket is configured — exactly the actions registered).
- Topics `jira` and `bitbucket`: counters (functions from `unmigrated.py`), each in `disabled_topics` with `"Brak sekcji atlassian.jira w config.yaml"` / `"Brak sekcji atlassian.bitbucket w config.yaml"` when its subsection is missing.
- Credentials for a configured part missing → `ModuleConfigError` (the daemon's own check from `app.py` moves here; text with the new location).
- `actions/jira.py`'s `supervisor.refresh("jira")` uses `ctx.supervisor`.
- The hand-wired standup and branch macros take `JIRA_SEARCH`/`BRANCH_INFO` from `self.services` (until E12); `Daemon.jira_client`/`bitbucket_client` attributes disappear.

**Acceptance tests:** moved Jira, Bitbucket, branch, atlassian-client tests pass; `test_app_atlassian` and standup/branch-macro app tests pass; doctor Jira/dev_repo/Bitbucket lines identical, `--discover-repos` identical; manifest test; jira-only and bitbucket-only configs give the right disabled topic and `branch_actions()`.

**Smoke on pc30:** Jira and Bitbucket tiles have data; "Ticket z gałęzi" macro opens the ticket of the current branch.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): Atlassian module with Jira search and branch info services`; tick #22

### Task E7: Google module (#23)

**Module-specific content:**
- Package `modules/google/`: `config.py` (`GoogleSection`, `GoogleAccountConfig`, `GoogleAccountName`, `CalendarConfig`, `ChatConfig`, `TasksConfig`, `GOOGLE_SECTION`), `account.py`/`auth.py`/`http.py` (were `integrations/google_account.py`, `google_auth.py`, `google_http.py`), `calendar.py` (client, source, `ReminderScheduler`), `chat.py`, `tasks.py` (client, source, actions), `meet.py` (was `actions/meet.py`), `login.py` (was `google_login.py`), `checks.py` (was `doctor_google.py`), `__init__.py`.
- Requires `URL_OPENER`; optional `MEET_JOIN` (`meet.join` registered only with `MEET_JOIN`, a `calendar` subsection and a `work` account, as today).
- Topics `calendar`, `chat`, `tasks`: counters; missing subsections in `disabled_topics` (`"Brak sekcji google.calendar w config.yaml"` …). Event `meeting.soon` with locked field `starts_in_s`.
- Command `CommandSpec(name="google", parent="auth", …)`: `zerknij auth google --account {work,private}` unchanged (choices from `GoogleAccountName`).
- Closers: the calendar source's `close()` (today a special case in `Daemon.stop`).
- Runtime token masking through `ctx.mask`/`ctx.unmask` (today direct `masker` calls in `google_account.py`).
- `devtools/chat_recording.py` imports from the module (devtools are not modules; allowed).

**Acceptance tests:** moved Google tests (account, auth, http, calendar, reminders, chat, tasks, meet, login, doctor_google) pass; `test_app` Google tests pass; `zerknij auth google --account work` parses and dispatches to the module; doctor Google lines identical; manifest test.

**Smoke on pc30:** calendar, chat and tasks tiles have data; joining a Meet from the "Dziś" list works; `zerknij doctor` Google lines ✔.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): Google module`; tick #23

### Task E8: Claude module (#24) (deep review)

**Module-specific content:**
- Package `modules/claude/`: `config.py` (`ClaudeConfig` with `_default_ccusage_command`, `CLAUDE_SECTION`, default enabled), `usage.py` (was `integrations/anthropic_usage.py`, `ccusage.py`, `claude_credentials.py`, `sources/claude_usage.py`), `sessions.py` + `sessions_logic.py` (were `sources/claude_sessions*.py`), `store.py` (the `claude_sessions` table: schema, upsert, delete, load — moved out of `core/db.py`, using `ctx.db.connection`), `hooks.py` (was `claude_hooks.py`: settings install/uninstall, hook script) and `routes.py` (was `api/hooks.py`: `POST /hooks/claude`), `checks.py` (claude usage, ccusage, claude hooks), `__init__.py`.
- Topics `claude_usage` (hidden), `claude_sessions` (counter). Events `claude.finished`, `claude.needs_input` declared without locked fields.
- Route `POST /hooks/claude` in `ModuleParts.routes`. Command `claude-hooks` (`install|uninstall`, same output). `legacy.migrate_hooks` imports the hook helpers from `zerknij.modules.claude.hooks`.
- The table is created by the module (`CREATE TABLE IF NOT EXISTS`, same columns and name) at build time; existing databases keep their data; `core/db.py` no longer mentions `claude_sessions`.

**Acceptance tests:** moved usage, ccusage, credentials, sessions, hooks, hook-route tests pass; a test opens a state database created by the pre-migration schema (fixture built with the old `CREATE TABLE` statement and one row) and the module loads the row; doctor Claude lines identical; `zerknij claude-hooks install` behaves as before (existing tests); rename-migration tests (`test_legacy.py`) pass; manifest test.

**Smoke on pc30:** Claude screen shows usage and sessions; a Claude Code prompt in a terminal shows up as a session (hook reaches the daemon).

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): Claude module with its own sessions table`; tick #24

### Task E9: Mail module (#26)

**Module-specific content:**
- Package `modules/mail/`: `config.py` (`MailConfig`, `MailAccountConfig`, `WebmailUrlConfig`, `MAIL_SECTION`), `hub.py` (was `hubs/mail.py`), `source.py` (was `sources/mail.py`), `actions.py` (was `actions/mail.py`), `__init__.py`.
- Requires `URL_OPENER`. Topic `mail`: counter. Hub `thunderbird` in `ModuleParts.hubs`. `Daemon.mail_hub` attribute disappears.

**Acceptance tests:** moved mail tests pass; `test_app_mail` passes; extension health shows `thunderbird` only with the module enabled (as today); manifest test.

**Smoke on pc30:** `zerknij doctor` shows the Thunderbird add-on connected; mail tile has the unread count.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): mail module`; tick #26

### Task E10: Media, microphone and system stats modules (#27)

**Module-specific content (three modules, one commit each):**
- `modules/media/`: `config.py` (`MediaConfig`, `MEDIA_SECTION`, default enabled), `source.py` (was `sources/media.py`), `actions.py`, `checks.py` (`check_media`). Requires `MediaControl`. Topic `media` hidden. The core media-art route keeps reading the `media` topic (unchanged).
- `modules/mic/`: `config.py` (`MicConfig` with no fields, `MIC_SECTION`, default enabled), `source.py`, `actions.py`, `checks.py` (`check_mic`). Requires `Microphone`. Topic `mic` hidden.
- `modules/system/`: `config.py` (`SystemConfig` with no fields, `SYSTEM_SECTION`, default enabled), `source.py`, `checks.py` (`check_system_stats`). Requires `SystemStats`. Topic `system` hidden, volatile.
- `Daemon.media`/`Daemon.mic` attributes disappear (tests use `daemon.module(...)`).

**Acceptance tests:** moved tests pass for all three; `test_app_media`, mic and system app tests pass; `mic: {enabled: false}` disables only the mic topic; a platform without `SystemStats` (`fake_platform`) disables `system` with the platform reason and the daemon starts; doctor lines identical; manifest tests.

**Smoke on pc30:** music tile follows Spotify, play/pause from the display works; mic mute toggles; "Komputer" screen updates.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commits `feat(modules): media module`, `feat(modules): microphone module`, `feat(modules): system stats module`; tick #27

### Task E11: Discord module (#28)

**Module-specific content:**
- `modules/discord/`: `config.py` (`DiscordConfig`, `DISCORD_SECTION`), `source.py` (was `sources/discord.py`), `logic.py` (was `sources/discord_logic.py`), `actions.py` (`discord.open`), `checks.py` (`check_discord`), `__init__.py`.
- Requires `NotificationMonitor` and `AppLauncher`. Topic `discord`: counter, volatile.
- Deliberate change: `discord.open` exists only when the module runs (today it is registered even without a `discord` section). The display calls it only from a Discord row, which exists only with Discord data, so nothing visible changes; a test asserts the action is unknown without the section.

**Acceptance tests:** moved Discord tests (with `FakeDiscordApp` on the private bus) pass; `test_app_discord` passes; doctor Discord line identical; manifest test.

**Smoke on pc30:** a Discord message shows up in the "Czaty" tile; tapping the Discord row opens Discord.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): Discord module`; tick #28

### Task E12: Macros module (#29) (deep review)

**Module-specific content:**
- `modules/macros/`: `config.py` (`MacrosSection`, `MacroConfig`, step models and `STEP_KINDS`, `MacroBoardConfig`, `StandupConfig`, `BUILTIN_MACRO_IDS`, `MACROS_SECTION`, default enabled), `look.py`, `model.py`, `engine.py`, `steps.py`, `standup.py` (were `macros/*`), `actions.py` (`macro.run`), `checks.py` (`check_macro` per macro, favourites, standup), `__init__.py`.
- Optional services `BROWSER_TABS`, `BRANCH_INFO`, `JIRA_SEARCH`; optional capabilities `AppLauncher`, `Terminal`. Step executors exist only for available services/capabilities; a macro step whose executor is missing fails at run time with `ActionError("Krok <kind> niedostępny na tej platformie")` and doctor reports the macro (`"<kind>: niedostępny"`). On Linux with all modules nothing changes.
- Branch macros: created from `BRANCH_INFO.branch_actions()` ∩ `BRANCH_MACRO_LABELS` (replaces reading `registry.names()`), so the macros module no longer has to be built after all actions.
- Standup: `JIRA_SEARCH` (when `available` is False → today's `NO_JIRA_WARNING` text), `BRANCH_INFO.pattern`/`ticket_from_branch`, `core/git.py`, `core/clock.WEEKDAYS_SHORT_PL`.
- Topic `macros` hidden (registered by the module as a declared topic without a source; published by the engine). Event `macro.finished` with locked fields `id`, `ok`.
- Lifecycle: `on_start` = `engine.start()` (today in `Daemon.start`), `on_stop` = `engine.close()` (today in the `gather` of `Daemon.stop`, in parallel with the server stop — the stop budget stays as in spec §11).
- Session check for steps: `is_active(ctx.store.get("session"))` (today `Daemon._session_active`).
- `protocol/samples/macro_icons.json` checks and the display contract tests keep passing with `look.py` in its new place.

**Acceptance tests:** moved macro tests (engine, steps, launch steps, terminal step, standup, git standup, look, model) pass; `test_app_m7`/`test_app_macros` pass; a test with `fake_platform` without `Terminal` shows the "niedostępny" behaviour; stop-budget test: `Daemon.stop` with a long-running macro finishes within today's budget (existing test, unchanged); doctor macro lines identical; manifest test.

**Smoke on pc30:** run "Start dnia" from the macro board; run "Zablokuj" (screen locks); standup macro shows yesterday's pushes.

- [ ] Tests first, red
- [ ] Implement, full check green, merge, smoke
- [ ] Commit `feat(modules): macros module`; tick #29

---

# Part F — Finish

### Task F1: Remove the hand wiring (deep review)

**Files:**
- Delete: `src/zerknij/unmigrated.py`; `config.UNMIGRATED_SECTIONS`; empty packages left behind (`integrations/`, and in `sources/`/`actions/`/`hubs/` everything except core: `sources/clock.py`, `sources/session.py`, `sources/session_logic.py`, `sources/health.py`, `actions/session.py`, `actions/refresh.py`, `hubs/base.py`, `hubs/protocol.py`)
- Modify: `src/zerknij/app.py`, `src/zerknij/catalog.py`, `src/zerknij/config.py`, `tests/test_module_contract.py`, root `CLAUDE.md`, `daemon/CLAUDE.md`

**Requirements:**
- `app.py` imports no module internals and nothing from `integrations`, module `sources`/`actions`/`hubs` (only `zerknij.modules.BUILTIN_MODULES`, core, api, platform). `Daemon.__init__` = core objects + loader + modules + core sources/actions (session, clock, health, refresh) + API/USB.
- `full_catalog()` = core + modules; `known_sections()` = module sections.
- Contract test additions: `app.py` import rule above (AST); `BUILTIN_MODULES` ids in the final order from the checklist; every topic in `protocol/schema.json` is declared by exactly one module or the core; `unmigrated` no longer importable.
- Docs: root `CLAUDE.md` architecture rewritten for the module system ("A topic is declared by a module…", the new-topic checklist goes through the module manifest); `daemon/CLAUDE.md` lists `modules/` as the place for integrations.

**Acceptance tests:** full check green; schema byte-identical; pinned privacy test unchanged; doctor output on pc30 identical to the one saved before plan 2 except the documented disabled texts.

**Merge and rollout:**
- [ ] Merge, push; on pc30 restart and full smoke (all smoke checks of E4–E12 in one pass); `zerknij doctor` compared with the pre-plan-2 output.
- [ ] Tick #15 and #20 (Done). Tell the user plan 2 is done and that the Latitude needs `git pull`, `uv sync` and a service restart (its config migrates automatically if it is still v1).
