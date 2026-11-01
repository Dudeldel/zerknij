# M2: Settings panel — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A clickable settings panel served by the daemon replaces editing YAML by hand: every module configurable, every connection set up step by step, in Polish and English, on Linux and Windows (#48–#56).

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-10-19-settings-panel-design.md` (commit 4402279, the user's decisions 1–11, not reopened here). Texts move into flat JSON catalogs (core and per module) rendered by one placeholder grammar in Python and in JS. Doctor checks and validation errors become codes with parameters; `zerknij doctor` and the CLI config errors stay byte-identical, pinned by golden outputs recorded first. A core package `src/zerknij/settings/` adds the panel's access (one-time code, signed cookie), its API (schema, config, validate, save, status, wizard steps, OAuth callback) and serves the static panel from `src/zerknij/settings_ui/` (ES modules, Preact and htm vendored, no build step). A save validates, writes both YAML files atomically with backups and restarts the daemon through `ServiceInstaller.restart()`. Wizards are declarative `SetupSpec` steps in each module's manifest with Python handlers in `modules/<id>/setup.py`; the ESP board wizard belongs to the core.

**Tech Stack:** Python 3.12, uv, pydantic 2.13, aiohttp 3.14, PyYAML 6, httpx + respx, google-auth-oauthlib, pytest, mypy strict, ruff; Preact 10.29.8 and htm 3.1.1 (vendored ES modules), Node `node --test` (Node 20 on pc30, 22 in CI); fontTools 4.61.1 for the icon generator.

**How to read this plan:** like the M1, Codex and Windows plans: no code. Each task gives binding names and interfaces, requirements, named acceptance tests, the files, and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English. CLI output stays Polish literals (as today); panel texts live in the catalogs, Polish in `pl.json`, English in `en.json`. Where this plan introduces a panel key it gives both texts; for field labels and help, check texts and wizard bodies the implementer writes the English text next to the Polish one.

**Issues:** #49 (spec) and #50–#56 are closed with #48 (epic) in S25.

---

## Ground rules

- **Branches and worktrees.** `feat/settings` from `main` after this plan's commit. Each task works in `.worktrees/settings-s<n>` (e.g. `.worktrees/settings-s9`) on `feat/settings-s<n>` branched from the current `feat/settings`, and is merged back into `feat/settings` after its review. Only S25 merges into `main`. Never `uv sync` in the main checkout before S25: the service runs that checkout.
- **Full check green at the end of every task**, in `daemon/`, with `-j8` at most for anything that builds (minikube runs on pc30):
  - `uv run pytest -q`, `uv run mypy src`, `uv run ruff check src tests`, `uv run ruff format --check src tests`;
  - `(cd extensions && node --test)`;
  - from S9 on, the panel's JS tests: `(cd tests/settings_ui && node --test)`.
  - No task changes `protocol/`; if one does by mistake, the display check from `display/CLAUDE.md` runs too.
- **Reviews.** One combined review (spec compliance and quality) per task. **Deep review** (a separate reviewer reads every changed line and runs the probes the task lists) for: S2–S6 (the doctor migration against the golden outputs), S9 (login code, cookie, Origin and Host), S11 (write-only secrets and the atomic save), S15 and S17 (OAuth). Reviewers read the task's diff and the files it names, not the whole tree; mechanical work (S22, S25's bookkeeping) may run at effort medium.
- **No real programs, buses or ports in tests.** The conftest guards stay (`HOME`, fake `systemctl` and others with exit code 97, DBus on a missing socket, `ttyACM*`/`ttyUSB*` abort). Tests use `respx`, `FakeClock`, `fake_platform`, the new `FakeServiceInstaller` (S8) and fake programs written into `tmp_path`. The only real network calls are the live checks, made by hand in the steps that say so.
- **Privacy.** Never read `~/.config/zerknij*` or `~/.config/deskstation*`. Live checks and walkthroughs use a separate instance: `ZERKNIJ_CONFIG_DIR` and `ZERKNIJ_STATE_DIR` in a temporary directory, `api.listen: 127.0.0.1:18765`; the user types tokens and secrets there, the agent never reads them. Probe scripts print only HTTP statuses, key names, sizes and booleans.
- **Live checks** come first in the task that needs them, each with its fallback; results go into "Live check results" at the end of this plan, committed as `docs(settings): live check results (S<n>)`. A fallback marked "ask" stops the task until the user decides.
- **Manual walkthroughs.** Every wizard task (S16–S21, S23) ends with a walkthrough by the user on pc30 on the separate instance, started from the task worktree with `uv run zerknij run` (the instance is not the service, so a save answers "Zapisano. Uruchom daemona ponownie": the user stops and starts the instance by hand, which also exercises the wizard's resume). Fixes found there are committed in the task before its merge.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines (no `Co-Authored-By`, no `Claude-Session`). No features beyond the spec; where this plan settles something the spec leaves open, it says so in "Notes on the spec".

## Notes on the spec

Items 1–14 are places where the spec differs from the code (the plan follows the code); items 15–27 settle what the spec leaves open.

1. **Shapes the built-in sections need beyond the spec's list.** A dump of every section's JSON Schema shows: optional fields `X | None` of most shapes (`atlassian.jira`, `google.calendar`, `ui.dir`, `macros.board`, …); a mapping with fixed keys, `google.accounts: dict[Literal["work", "private"], GoogleAccountConfig]`; a constant or another shape, `google.tasks.lists: Literal["all"] | list[str]` and `mail.accounts[].webmail: Literal["gmail"] | WebmailUrlConfig`. The generator supports these three (`optional`, `fixed_key_map`, `constant_or`), the contract test accepts them and the guide lists them. Changing the models instead would change existing YAML files.
2. **The macro steps' tagged union** uses a callable `Discriminator` (`_step_tag` in `modules/macros/config.py`), so pydantic's JSON Schema has a `oneOf` without a mapping. The schema export annotates the tags (`x-zerknij-tags`). Two step fields fit no generic shape: `launch.env` (`dict[str, str]`) and `action.params` (`dict[str, Any]`); the macro editor gives them a key/value editor and the form of the chosen action's parameter model (`ActionRegistry.params_model`). `macros` is the spec's one exception from the contract test anyway.
3. **Standup and favourites** are not sections: they are `macros.standup` (`StandupConfig`) and `macros.board.favorites` inside the `macros` section; `FAVORITES_MAX` (3) is in `modules/macros/look.py`. The "Makra" page edits them as parts of `macros`.
4. **`Check.name` is on-screen text too** ("pogoda", "moduł weather", "makro startup"). It becomes a catalog key like `code`, with `name_params` for names with a variable part. The spec's other fields are kept as named.
5. **Runtime messages inside checks** stay Polish parameters: `SourceFailure.message` (also the `health` topic's error text), platform error messages (`MicrophoneError.message`, `AppLauncher.program_problem`, `SystemStats.describe`), `HooksError` and config/secrets errors are passed through the code `check.message` (`{message}` in both languages). Translating them would change the protocol's `health` texts and the Windows plan's platform interfaces; the spec asks for the checks' own texts.
6. **Hints in the CLI.** `zerknij doctor` prints the hint after the detail separated by one space. A check whose fix text is joined differently today keeps it in the main text, so the output stays byte-identical.
7. **Origin on GET.** Browsers send no `Origin` header on same-origin GET requests (Fetch standard), so the rule is: `POST`/`PUT` to `/api/v1/settings/*` require `Origin: http://127.0.0.1:<port>`; any request that carries `Origin` must match it; every request needs the cookie and `Host: 127.0.0.1:<port>`. GET is protected by the `SameSite=Strict` cookie and the Host check (DNS rebinding).
8. **The OAuth callback gets no cookie.** Google redirects the browser to the daemon from another site, so a `SameSite=Strict` cookie is not sent. The callback is authorized by the OAuth `state` (single use, 10 min), stores the outcome for the panel session that started it, and answers a page that navigates back to the panel (a same-site navigation, which carries the cookie).
9. **"The API token never reaches the browser"** describes access: the panel authenticates with the cookie and never stores the token. The extension wizards' "Pokaż token" button (spec, #54) is the one deliberate exception: a step handler returns the token on an explicit click, the panel shows it once and keeps it nowhere.
10. **Mail accounts.** `MailConfig.accounts` has `min_length=1`, so the mail module cannot run before accounts are chosen, while the spec's wizard chooses them from what the running Thunderbird add-on reports (the hub exists only while the module runs). The plan lets `accounts` be empty (the `mail` topic then has no accounts and count 0), and the mail wizard saves once to start the module before waiting for the add-on (Q1 confirms this with the user). `label` and `webmail` are required per account, so a `form` step follows the choice.
11. **Wizards that must enable their module.** Codex, Discord and mail are not enabled by default, so their wizards end with a `save` (the spec lists none for Codex and Discord); Codex also starts with a `form` for `codex_command`, because the check runs that command and the service's `PATH` lacks nvm's `node` (Codex plan, note 4). The Thunderbird add-on steps are part of the mail wizard: both belong to the `mail` module, which has one `setup` slot.
12. **Google: features before consent.** The consent scopes come from the topics that use the account (`required_scopes` in `modules/google/auth.py`), so the wizard chooses features before the `oauth` step. The client JSON is a file (`google/client-<account>.json`, mode 600), not a `secrets.yaml` entry; the token goes to `google/token-<account>.json` as with `zerknij auth google`.
13. **Weather search.** The search query is not a config field, so "location search" and "choose" are one `choose` step with a search box (`ChooseStep.search`).
14. **Secrets models have non-secret fields** (`atlassian.jira.email`, `atlassian.bitbucket.email` next to `api_token`). Only `SecretStr` fields are write-only; the others are shown and edited as ordinary fields.
15. **Restart interface.** `ServiceInstaller.restart()` returns who stops the daemon (`"manager"` on Linux; `"self"` where the daemon must exit by itself), and `ServiceInstaller.runs_this_process()` tells whether the daemon is the service (needed for "Zapisano. Uruchom daemona ponownie"). The Windows plan has no restart mechanism yet (W7 only installs the task); S24 adds one: a detached helper waits for the daemon's clean exit (code 0, not a failure) and runs the task again.
16. **`zerknij settings` and the code.** The code goes through a 0600 start page in the state directory, like `zerknij ui`, not through the browser's argv (visible to other local users during the code's 60 s). The browser is the one `zerknij ui` uses (`browser.chrome_command`, on Windows the Windows plan's `AppLauncher.browser_command()`), in a normal window.
17. **127.0.0.1 only.** The panel works when `api.listen` is `127.0.0.1:<port>` or `0.0.0.0:<port>`; otherwise `zerknij settings` says it needs one of them. `api.listen` and `api.allow_lan` are read-only in the panel: changing them would cut the panel off its daemon.
18. **Core keys** (`api`, `privacy`, `logging`, `ui`, `display_usb`) get a "Rdzeń" card with the generic form (apart from item 17), so no setting needs hand-editing.
19. **Hand edits while the panel is open.** `GET /api/v1/settings/config` returns a revision of both files; a save with an older revision is refused (`409 config_changed`) and the panel reloads, so a hand edit is never overwritten silently.
20. **Defaults.** Fields with `default_factory` (machine-specific, e.g. `claude.ccusage_command`) get their default in the exported schema by calling the factory. "Turning on creates the section with its defaults" writes `<id>: {}`.
21. **The ESP board wizard** belongs to the core key `display_usb`, not to a module, so the core has its own `SetupSpec` registry (`settings/core_setup.py`).
22. **In-daemon status** leaves out the doctor lines that query the daemon's own API (`API daemona`, `rozszerzenie …`, `ekran USB` from `health`); the rest are the doctor's lines.
23. **`LICENSES.md`** for the vendored libraries and the generated icons is `src/zerknij/settings_ui/LICENSES.md`.
24. **Preact 10.29.8** (latest 10.x, 2026-08-01) rather than 11.0.x (11.0.0 on 2026-09-30, 11.0.1 on 2026-10-08): mature and the pairing htm 3.1.1 targets.
25. **Enum value labels** are optional catalog keys (`<field key>.value.<value>`); without one the panel shows the value. The spec requires labels for fields only.
26. **Deleting a macro** also removes it from `macros.board.favorites`; otherwise the save fails validation ("nieznane makro").
27. **Wizard secrets** typed in a run travel with each step request and live only in page memory; `sessionStorage` keeps the step and the non-secret draft.

## Questions for the user

- **Q1 (before S20):** may `mail.accounts` be empty, so that the mail wizard can start the module before choosing accounts (note 10)? Default if confirmed: yes. If not: the mail wizard starts with a `form` for one account typed by hand, saves, then offers the add-on's other accounts.
- **Q2 (at S25, only if the Codex plan's F1 is not on `main` yet):** does S25 wait for S19, or does S19 follow after S25 (then #53 and #48 stay open until S19)?

Answers and decisions during implementation (2026-10-21):

- **Q1:** yes, `mail.accounts` may be empty.
- **Q2:** moot: the Codex plan was on `main` before this plan started, so S19 does not wait for anything.
- **L1c:** `StartLimitIntervalSec=0` in `[Unit]` of the unit template (S8; see "Live check results").
- **Login answers a page, not a 303 (S9).** After the cross-site chain from the `file://` start page, Chrome does not send the fresh `SameSite=Strict` cookie on a redirect to `/settings/`. A successful login answers 200 with the cookie and a page with `<meta http-equiv="refresh">` to `/settings/` (a same-site navigation, which carries the cookie). Checked in headless Chrome 154 both ways.
- **Session secret outside the cookie (S10).** Browsers send the cookie to every port on 127.0.0.1, so another local listener could obtain it. The login page's refresh carries a second value in the URL fragment (`/settings/#s=<HMAC of the session id>`); the panel moves it into `sessionStorage` (isolated per origin, so per port), drops it from the URL and sends it as `X-Zerknij-Session` with every `/api/v1/settings/*` request; the guard checks it against the cookie's session id. A cookie alone opens only the static files.
- **Module check keys:** `<id>.check_name` (several names: `<id>.check_name.<x>`), `<id>.check.<x>`, `<id>.hint.<x>` (S4–S6).
- **Codex checks** were converted in S5 (the module landed after this plan was written).

## Target layout

```
daemon/src/zerknij/
  core/i18n.py            Language, Message, Texts (renderer)                         S1
  i18n/{__init__.py,pl.json,en.json}   core catalogs and load_texts()                 S1
  modules/<pkg>/i18n/{pl,en}.json      module catalogs                                S1, S3–S7, S13, S16–S21
  core/checks.py          Check with codes, render_check, check_to_json              S3, S14
  core/model.py           custom_error, FieldError, field_errors                     S7
  core/setup.py           SetupSpec, steps, SetupContext, outcomes                   S15
  config_files.py         YAML dump and atomic write helpers (from config_migration)  S11
  settings/
    access.py             LoginCodes, SessionCookies, SettingsGuard                  S9
    static.py             serving settings_ui/ with CSP                              S9
    schema_export.py      SettingsJsonSchema, section_schema, secret_paths           S10
    shapes.py             Shape, unsupported_paths (contract)                        S10
    files.py              RawFiles, read_raw_files, revision                         S10
    api.py                schema/config/validate/save/status/setup handlers          S10, S11, S14, S15
    save.py               SettingsWriter, SecretChange                               S11
    restart.py            Restarter                                                  S11
    status.py             StatusBoard                                                S14
    wizard.py             WizardEngine, PendingOAuth                                 S15
    core_setup.py         CORE_SETUPS (display_usb)                                  S15, S21
  settings_ui/
    index.html app.js style.css package.json LICENSES.md                            S9, S13
    vendor/  preact.module.js hooks.module.js htm.module.js LICENSE-*.txt           S9
    lib/     i18n.js form_model.js draft.js errors.js wizard_machine.js macro_ops.js macro_look.js
    ui/      shell, modules page, section form, fields, restart, status card, wizard, macros page
    icons/   <name>.svg ×53                                                          S22
  modules/<id>/setup.py   wizard handlers                                            S16–S21
daemon/tests/settings/ (Python), daemon/tests/settings_ui/ (node --test), daemon/tests/golden/doctor/
display/tools/gen_macro_icon_svgs.py                                                 S22
```

## Task order

| Task | Starts after | Parallel group |
|---|---|---|
| S1 i18n foundation | this plan's commit | G1 |
| S2 Doctor golden outputs (deep) | this plan's commit | G1 |
| S8 `ServiceInstaller.restart()` on Linux (live L1) | this plan's commit | G1 |
| S3 Check codes: core (deep) | S1, S2 | G2 |
| S7 Validator error codes | S1 | G2 |
| S9 Panel access and serving (deep) | S1 | G2 |
| S4 Check codes: platform and small modules (deep) | S3 | G3 |
| S5 Check codes: Claude and Google (deep) | S3 | G3 |
| S6 Check codes: Atlassian and macros (deep) | S3 | G3 |
| S10 Settings read API and the shapes contract | S7, S9 | G3 |
| S22 Macro icon SVGs | S9 | G3 |
| S11 Save and restart (deep) | S8, S10 | G4 |
| S12 Form logic in JS | S10 | G4 |
| S13 Panel pages, switches, forms, field texts | S11, S12 | G5 |
| S14 Module status | S4, S5, S6, S13 | G6 |
| S15 Wizard format and engine (deep) | S13 | G6 |
| S23 Macro editor | S13, S22 | G6 |
| S16 Weather and Atlassian wizards (live LW1, LA1, LA2) | S15 | G7 |
| S17 Google wizard, #56 (live LG1–LG3, deep) | S15 | G7 |
| S18 Claude wizard | S15 | G7 |
| S20 Discord and mail wizards (Q1) | S15 | G7 |
| S19 Codex wizard | S15 and the Codex plan's F1 on `main` | G7 or later |
| S21 Extensions and board wizards | S20 | G8 |
| S24 Windows reconciliation (live LR1–LR4) | see "Dependencies between the plans" | conditional |
| S25 Merge and verify | S14, S16–S18, S20, S21, S23 (S19 per Q2; S24 only in case A) | — |

- Shared files: the catalogs (`src/zerknij/i18n/*.json`, `modules/<pkg>/i18n/*.json`) are canonical JSON with sorted keys (S1 enforces it), so parallel tasks conflict only on neighbouring added keys; the later task rebases and keeps both. `settings/api.py` grows in S10, S11, S14, S15 (sequential). `settings_ui/app.js` grows in S13, S14, S15, S23; S14, S15 and S23 rebase onto each other in merge order S14, S15, S23.
- Within G3, S4–S6 touch disjoint modules; S4 adds the platform lines to the core catalog, S5 and S6 only module catalogs.

## Dependencies between the plans

Everything except S19 and S24 goes ahead on `main` without the Codex and Windows plans.

| This plan | Waits for | Why |
|---|---|---|
| S19 Codex wizard | Codex plan F1 on `main` (D2 module and checks, D5 `codex-hooks` and the trust check) | its handlers call the `codex` module's check and hook functions |
| S24 Windows reconciliation | Windows plan W3 (`PrivateFiles`), W7 (`WindowsServiceInstaller`), W8 (`WindowsSerialPorts`), W12 (breakaway result LL2), and this plan's S11 and S21 | Windows implementations of the interfaces this plan adds |

Interfaces aligned with the other plans:

- **`core/hook_files.py` (Codex D1).** The Claude and Codex wizards call the modules' own `install` functions (`modules/claude/hooks.py`, `modules/codex/hooks.py`), whose signatures D1 and D5 fix; nothing here imports `core/hook_files.py`.
- **`PrivateFiles` (Windows W3).** Every private file this plan writes goes through a helper W3's call-site table already converts: the cookie key through `api/auth.py` (`ensure_secret_file`, the body of today's `ensure_api_token`), the start page through `ui_launch._write_private_atomic`, the Google client file through the private write of `modules/google/auth.py` (`write_token_file`'s), and the config, secrets and `.bak-panel` writes through `config_files.py`, which S11 extracts from `config_migration.py` (W3's `config_migration.py` row applies to it). Until W3 is on `main` these helpers keep today's `chmod`/`fchmod`.
- **`ServiceInstaller.restart()`, `runs_this_process()` (S8), `SerialPorts.access_rule()` (S21).** New Protocol methods; `WindowsServiceInstaller` and `WindowsSerialPorts` implement them in S24.
- **Check codes (S3–S6) and validator codes (S7).** The Codex plan (D2–D5) and the Windows plan (W5–W14) add `Check(name, ok, detail)` lines and `raise ValueError` validators.
- **Browser command (Windows W4).** `zerknij settings` and `zerknij ui` share one browser-command resolution, so W4 changes both.

Merge rules (whichever lands on `main` second converts):

- **Case A: the other plan is on `main` before S25.** When `main` is merged into `feat/settings`, the incoming `Check(name, ok, detail)` lines and `ValueError` validators are converted in that merge (golden lines recorded from the incoming code first, unchanged after), with catalog entries in both languages, `package=__name__` in the incoming manifests and their labels and help. For the Windows plan this conversion plus the Windows interfaces is S24, done before S25.
- **Case B: this plan is on `main` first.** Merging `main` into `feat/codex` (before Codex F1) or into `feat/windows` (before W18) must do the same conversion in the same step: for Codex as the first part of S19 on `feat/codex`; for Windows as S24 on `feat/windows`. Do not merge `main` into `feat/windows` after S8, S11 or S21 without S24's code part in the same step (mypy on Windows fails on the missing Protocol methods). In case B, S25 does not wait for S24.

---

### Task S1: i18n foundation

**Files:**
- Create: `src/zerknij/core/i18n.py`, `src/zerknij/i18n/__init__.py`, `src/zerknij/i18n/pl.json`, `src/zerknij/i18n/en.json`, `src/zerknij/modules/<pkg>/i18n/pl.json` and `en.json` for the 11 built-in modules and `_template`; `tests/core/test_i18n.py`, `tests/test_i18n_catalogs.py`, `tests/fixtures/i18n_vectors.json`
- Modify: `src/zerknij/core/modules.py` (`Module.package`), every `src/zerknij/modules/<pkg>/__init__.py` (`package=__name__`), `src/zerknij/config.py` (`UiConfig.language`), `config.example.yaml` (a commented `language` line under `ui`), `tests/test_module_contract.py`, `tests/test_config_ui.py`, `docs/modules.md` (new section "Texts and translations"; §2's copy includes `i18n/`; checklist), `tests/test_module_guide.py`, root `CLAUDE.md` (one line on catalogs)

**Interfaces:**
- `core/i18n.py`: `Language = Literal["pl", "en"]`, `LANGUAGES`, `DEFAULT_LANGUAGE = "pl"`; `Param = str | int | Message | Sequence[str | Message]`; `Message(code: str, params: Mapping[str, Param] = {})` (frozen) with `to_json()` (`{"code", "params"}`, nested messages too); `Texts(language, entries)` with `has(key)`, `text(key)`, `render(message) -> str`; `TextsError`.
- Placeholder grammar (binding for Python and JS): `{name}`; a list parameter joined with `, `, or with the separator after a bar: `{name|; }`; `{{` and `}}` are literal braces; nested `Message` parameters render recursively in the same language. Floats, dates and octal modes are formatted by the caller into `str`. A missing key renders as the key and logs `i18n_missing_key` once per key; a missing parameter raises `TextsError`.
- `zerknij.i18n`: `load_texts(language: Language, modules: Sequence[Module[Any, Any]] = BUILTIN_MODULES) -> Texts` (cached per language and module tuple), `core_catalog(language)`, `module_catalog(module, language)` (from `importlib.resources.files(module.package) / "i18n"`).
- `Module.package: str` (the module's import name; the manifests pass `__name__`; the template's is `zerknij.modules._template` with id `example`).
- `UiConfig.language: Language = "pl"` (the core key `ui.language`).

**Requirements:**
- Catalogs are flat `{key: text}` JSON, canonical: sorted keys, 2-space indent, `ensure_ascii=False`, trailing newline.
- Module keys start with `<module id>.`; core keys start with one of `panel.`, `wizard.`, `error.`, `core.`, `check.`, `check_name.`, `disabled.`, `display_usb.`. A module key outside its prefix, a core key with a module prefix, or a duplicate is a `TextsError` at load.
- Each module catalog starts with `<id>.name` (in `pl` equal to `Module.name`; English written by the implementer).
- The CLI is not translated: nothing here changes CLI output.

**Acceptance tests:**
- `tests/core/test_i18n.py`: `test_vectors` (every case in `tests/fixtures/i18n_vectors.json`: code, params, catalog, expected text), `test_list_param_default_and_custom_separator`, `test_nested_message`, `test_escaped_braces`, `test_missing_key_renders_key_and_logs_once`, `test_missing_param_raises`, `test_message_to_json_nested`.
- `tests/test_i18n_catalogs.py`: `test_languages_have_the_same_keys` (core and each module), `test_catalog_files_are_canonical`, `test_module_keys_carry_the_module_prefix`, `test_core_keys_use_core_prefixes`, `test_module_name_matches_manifest`, `test_template_has_catalogs`.
- `tests/test_module_contract.py::test_module_package_is_its_import_name` (built-ins and the template).
- `tests/test_config_ui.py`: `test_language_defaults_to_pl`, `test_language_rejects_other_values`; the `config.example.yaml` tests stay green.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(i18n): text catalogs for the core and the modules`

### Task S2: Doctor golden outputs (deep review)

Test-only: records today's `zerknij doctor` rendering from fixtures before anything changes, and turns every existing check assertion into a rendered-line assertion with the same text.

**Files:**
- Create: `tests/helpers/doctor_lines.py`, `tests/test_doctor_golden.py`, `tests/golden/doctor/<scenario>.txt`
- Modify (assertion form only, expected texts unchanged): `tests/test_doctor.py`, `tests/test_doctor_modules.py`, `tests/test_doctor_secrets.py`, `tests/test_doctor_display_usb.py`, `tests/test_doctor_extensions.py`, `tests/modules/*/test_checks*.py` (weather, mic, media, system, discord, claude, google, macros, `_template`), `tests/modules/atlassian/test_checks_jira.py`, `test_checks_dev_repo.py`, `test_checks_bitbucket.py`, `test_discover_repos.py`, `tests/modules/macros/test_terminal_step.py`, `tests/platform/linux/test_session_lock.py`, `test_service.py`, `test_serial_modemmanager.py`, `test_notifications.py`, `tests/usblink/test_guard.py`, `tests/test_desktop_guard.py`, `tests/modules/browser/test_app_switched_off.py` (today 264 references to `Check(` or `.detail` in 26 files)

**Interfaces:**
- `doctor_lines.line(check) -> str`: exactly what `print_checks` prints for one check (`✔`/`✘`, name, `: `, detail); `lines(checks) -> list[str]`. S3 switches its body to the catalog renderer; the tests that call it do not change.
- `ZERKNIJ_UPDATE_GOLDEN=1` makes `tests/test_doctor_golden.py` rewrite the golden files; otherwise it compares.

**Requirements:**
- Scenarios, one golden file each: `no_config`, `config_error`, `defaults_only` (config with core keys only; default-enabled modules on fakes), `all_ok` (every built-in module configured and passing: respx for HTTP, fake programs, `fake_platform` capabilities, a local aiohttp server on `127.0.0.1:0` answering `/api/v1/state` with `health` carrying extensions and `display_usb`), `all_failing` (each module's main failure), `disabled_reasons` (no section, `enabled: false`, missing capability, missing service, provider switched off), `secrets_error` (wrong mode: modules needing secrets skipped), `build_error` (a `ModuleConfigError` and an unexpected exception in `build`), `discover_repos`.
- Built only from fixtures in `tmp_path` (`ZERKNIJ_CONFIG_DIR`, `ZERKNIJ_STATE_DIR`, `HOME`, `CLAUDE_CONFIG_DIR`), the `fixed_clock` fixture, never the user's files. Temporary paths in the output are replaced by `<tmp>` before comparing.
- Coverage proof: `uv run --with coverage==7.16.2 coverage run -m pytest` over the doctor and check tests, then `coverage report -m` for `src/zerknij/doctor.py`, `src/zerknij/core/loader.py`, `src/zerknij/modules/*/checks.py`, `src/zerknij/platform/linux/{session_lock,serial,service}.py`. Every line that builds a `Check` or a detail string is covered; an uncovered one gets a unit test with its expected line. The summary goes into the review.
- No file under `src/` changes.

**Acceptance tests:** the nine scenarios pass against their goldens; `git diff --stat` touches `tests/` only; the converted tests pass unchanged in meaning (same texts, same `ok`).

**Deep review probes:** run the goldens three times and with `TZ=UTC LANG=C`; confirm no golden holds a machine path, user name or real address; spot-check ten converted assertions against the old text.

- [ ] Write the helper, scenarios and goldens; convert the assertions
- [ ] Coverage proof; fill the gaps with unit tests
- [ ] Full check green
- [ ] Commit `test(doctor): golden outputs of zerknij doctor`

### Task S3: Check codes in the core (deep review)

**Files:**
- Modify: `src/zerknij/core/checks.py`, `src/zerknij/doctor.py`, `src/zerknij/core/loader.py`, `src/zerknij/app.py` (topic disabled reason text), `src/zerknij/i18n/pl.json`, `en.json`, every remaining `Check(name, ok, detail)` call in `src/` (rewritten to `Check.plain`), `tests/helpers/doctor_lines.py`, `tests/core/test_loader.py`, tests reading `Disabled.reason`
- Create: `tests/core/test_checks.py`, `tests/test_check_codes.py`

**Interfaces:**
- `Check(name: str, ok: bool, code: str, params: Mapping[str, Param] = {}, hint_code: str | None = None, hint_params: Mapping[str, Param] = {}, name_params: Mapping[str, Param] = {})`: `name` and `code` are catalog keys.
- `Check.plain(name, ok, detail)`: transitional, for lines not migrated yet (`check_name.plain` = `{name}`, `check.plain` = `{detail}`); removed in S6.
- `CheckLine(name, ok, detail, hint)`; `render_check(check, texts) -> CheckLine`.
- `doctor.print_checks(checks, texts: Texts | None = None) -> int` (default: `load_texts("pl")`); the line is `<mark> <name>: <detail>` plus ` <hint>` when there is one.
- `core/loader.py`: `Disabled(module, reason: Message, ok)`; `SWITCHED_OFF_REASON = Message("disabled.switched_off")`; codes `disabled.no_section` `{section}`, `disabled.no_capability` `{capability}`, `disabled.service_off` `{service, provider}`, `disabled.no_service` `{service}`; `missing_service_reason(...) -> Message`.
- Core check codes under `check.` and names under `check_name.`, among them `check.message` (`{message}`, the runtime-message passthrough of note 5) and `check_name.module` (`moduł {id}`); the doctor's skip and failure texts (`pominięto: błąd secrets.yaml`, `pominięto: błąd modułu {id}`, `błąd budowy: {error}`, `błąd kontroli: {error}`, the discovery skip) get codes too.

**Requirements:**
- `doctor.py` core lines (config, token, secrets, missing lock detection, API, extensions, USB from `health`, missing service capability, module skip and failure lines) and the loader's reasons use codes; every other `Check(...)` in `src/` becomes `Check.plain(...)` mechanically.
- The topics' `disabled` reason stays the Polish text (`texts("pl")`), so the protocol, its samples and `schema.json` do not change.
- Goldens and every expected line in the tests unchanged.

**Acceptance tests:**
- `tests/core/test_checks.py`: `test_render_detail_and_name_params`, `test_hint_joins_with_one_space`, `test_plain_renders_its_text`.
- `tests/test_check_codes.py`: `test_every_literal_check_code_has_both_texts` (AST over `src/`: string literals passed as `name`, `code`, `hint_code` to `Check(...)` and as the code of `Message(...)` exist in `pl` and `en`, in the catalog of the module the file belongs to or the core's), `test_codes_are_literals` (no f-string or variable code outside `Check.plain`).
- `tests/core/test_loader.py`: reasons as messages, rendered `pl` equal to today's texts.
- Goldens, `tests/test_protocol_samples.py`, `tests/test_schema.py` unchanged and green.

**Deep review probes:** `git diff` of `tests/golden/` is empty; grep the diff of `tests/` for changed string literals (none expected beyond imports and helper calls); render every core code in `en` once and read it.

- [ ] Tests first, red
- [ ] Implement, full check green, goldens unchanged
- [ ] Commit `feat(doctor): check results as codes with parameters`

### Task S4: Check codes for the platform lines and the small modules (deep review)

**Files:**
- Modify: `src/zerknij/platform/linux/session_lock.py` (9 lines), `platform/linux/serial.py` (3), `platform/linux/service.py` (3), `modules/weather/checks.py` (2), `modules/mic/checks.py` (3), `modules/media/checks.py` (4), `modules/system/checks.py` (3), `modules/discord/checks.py` (4), `modules/_template/checks.py` (2); the core catalogs (platform lines under `check.`) and those modules' catalogs; their tests only where an import changes; `docs/modules.md` §9 (checks with codes, the hint rule, the catalog keys), `tests/test_module_guide.py`

**Requirements:** every listed line uses a code; platform error messages pass as `check.message` (note 5); `yes`/`no` and similar words are nested messages, not literals in parameters; goldens and expected lines unchanged; the guide's §9 and the template show the coded form.

**Acceptance tests:** goldens; the existing check tests; `tests/test_check_codes.py`; `tests/test_module_guide.py`.

**Deep review probes:** as S3.

- [ ] Implement, full check green, goldens unchanged
- [ ] Commit `feat(doctor): codes for platform and small module checks`

### Task S5: Check codes for Claude and Google (deep review)

**Files:** Modify `src/zerknij/modules/claude/checks.py` (9 lines), `modules/google/checks.py` (10), their catalogs; tests only where an import changes.

**Requirements:** as S4. Formatted numbers (token counts with spaces, percentages, reset times) are formatted by the check into `str` parameters exactly as today; `HOOKS_HINT` becomes the hint where it follows with one space.

**Acceptance tests / probes:** as S4.

- [ ] Implement, full check green, goldens unchanged
- [ ] Commit `feat(doctor): codes for Claude and Google checks`

### Task S6: Check codes for Atlassian and macros; drop `Check.plain` (deep review)

**Files:** Modify `src/zerknij/modules/atlassian/checks.py` (22 lines; `DISCOVERY_NAME` becomes a key), `modules/macros/checks.py` (5 lines plus the report's problems, notes and caveats), `src/zerknij/core/checks.py` (remove `Check.plain`), the catalogs (remove `check.plain`, `check_name.plain`), `tests/test_check_codes.py`.

**Requirements:** the macro report keeps lists of `Message`s joined with `; ` (`{problems|; }`); `program_problem` texts pass as `check.message`; `Check.plain` and its keys are gone; goldens and expected lines unchanged.

**Acceptance tests:** as S4, plus `tests/test_check_codes.py::test_no_plain_checks_left`.

**Deep review probes:** as S3; render the `all_failing` scenario in `en` and read it.

- [ ] Implement, full check green, goldens unchanged
- [ ] Commit `feat(doctor): codes for Atlassian and macro checks`

### Task S7: Validator error codes

**Files:**
- Modify: `src/zerknij/core/model.py`, `src/zerknij/config.py`, `src/zerknij/secrets.py`; validators in `config.py` (3 `raise ValueError`), `modules/atlassian/config.py` (8), `modules/atlassian/secrets.py` (2), `modules/browser/config.py` (3), `modules/browser/watch.py` (1, `check_pattern`), `modules/claude/config.py` (1), `modules/discord/config.py` (1), `modules/google/config.py` (4, plus 1 `value_error`), `modules/mail/config.py` (4), `modules/media/config.py` (1), `modules/macros/config.py` (25, plus 1 `value_error` and the step discriminator's `invalid_step`), `modules/_template/config.py` (1); the core and module catalogs; `docs/modules.md` §3 (validation with codes), `tests/test_module_guide.py`
- Create: `tests/test_validation_codes.py`

**Interfaces:**
- `core/model.py`: `custom_error(code: str, message: str, **params: str | int) -> PydanticCustomError` (type = the code; `message` = today's Polish CLI text with `{param}` placeholders); `FieldError(path: tuple[str | int, ...], code: str, params: Mapping[str, str | int | float], message: str)` with `to_json()` (`{path, code, params}`); `field_errors(exc: ValidationError, prefix=()) -> list[FieldError]` (no input values; `params` from `ctx`, JSON-able; `message` as the CLI prints it). `value_error` is deleted once unused; `located_error` stays.
- `config.py`: `validate_config_raw(raw, *, sections=None) -> tuple[Config | None, list[FieldError]]` (codes `core.error.unknown_key`, `core.error.config_version`, the switch's `bool_type`/`bool_parsing`); `config_from_raw` builds today's `ConfigError` text from it.
- `secrets.py`: `validate_secrets_raw(raw, *, specs=None) -> tuple[Secrets | None, list[FieldError]]`, `missing_secrets(config, secrets) -> list[FieldError]` (code `core.error.secret_required`, path `(section, field)`); `secrets_from_raw` and `load_secrets` keep their messages.
- Codes: module codes `<id>.error.<name>`, core codes `core.error.<name>`, pydantic's own types unchanged with texts under `error.<type>`.

**Requirements:**
- All 54 `raise ValueError` sites in validators, both `value_error(...)` uses and the discriminator's error raise coded errors (57 codes in total).
- CLI config and secrets error output byte-identical; existing config tests unchanged.
- The `pl` text of each custom code renders exactly pydantic's `msg` for the same parameters; secrets-model validators never put the value into parameters.

**Acceptance tests (`tests/test_validation_codes.py`):**
- `test_custom_codes` (table: one invalid input per custom code; the error's type is the code and `render(pl)` equals its `msg`);
- `test_every_custom_code_has_both_texts`;
- `test_no_value_error_in_validators` (AST over `config.py`, `modules/*/config.py`, `modules/*/secrets.py`, `modules/browser/watch.py`);
- `test_reachable_pydantic_codes_have_texts` (invalid values generated from each field's schema: wrong type, out of bounds, too short or long, missing required, unknown key, wrong literal, wrong tag; every resulting type has `error.<type>` in both languages);
- `test_secrets_errors_never_carry_values`;
- `test_validate_config_raw_matches_config_from_raw` (same errors, same order).

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(config): validation errors as codes with parameters`

### Task S8: Restart through the service manager on Linux

**Live check (first step, on pc30; the agent tells the user before it starts anything, and never touches `zerknij.service`):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| L1a | A throwaway transient unit (`systemd-run --user --unit=zerknij-restart-probe` running a scratch `python -I` script) calls `systemctl --user --no-block restart zerknij-restart-probe.service` from inside itself, once (a marker file) | `systemctl` returns at once; the unit stops and starts with a new `MainPID` | `systemd-run --user --no-block --collect systemctl --user restart <unit>` (the call runs outside the unit's cgroup) |
| L1b | `systemctl --user show --property=MainPID --value <unit>` inside the unit equals the script's own PID | equal | `InvocationID` comparison (`INVOCATION_ID` in the environment against `--property=InvocationID`) |
| L1c | Five self-restarts within 10 s | no `start-limit-hit` | ask (option: `StartLimitIntervalSec=0` in the unit template) |

Afterwards `systemctl --user stop` and `reset-failed` on the probe; results into "Live check results".

**Files:**
- Modify: `src/zerknij/platform/service.py`, `src/zerknij/platform/linux/service.py`, `tests/platform/linux/test_service.py`
- Create: `tests/helpers/service.py`

**Interfaces:**
- `platform/service.py`: `RestartBy = Literal["manager", "self"]`; `ServiceInstaller.runs_this_process() -> bool` (False when unknown) and `ServiceInstaller.restart() -> RestartBy` (raises `ServiceError`).
- Linux: `runs_this_process` compares the unit's `MainPID` (per L1b) with the current PID, with `SYSTEMCTL_TIMEOUT_S`; `restart` runs `systemctl --user --no-block restart zerknij.service` (per L1a) and returns `"manager"`; failures raise `ServiceError` with the texts `_systemctl_user` uses today.
- `tests/helpers/service.py`: `FakeServiceInstaller(*, runs: bool = True, restart_by: RestartBy = "manager", error: ServiceError | None = None)` recording `restart()` calls, with the other Protocol methods inert.

**Acceptance tests (`tests/platform/linux/test_service.py`, a fake `systemctl` script in `tmp_path`):** `test_runs_this_process_compares_main_pid`, `test_runs_this_process_false_on_error_or_timeout`, `test_restart_is_a_no_block_restart_of_the_unit`, `test_restart_failure_is_service_error`; `tests/test_platform_boundary.py` green.

- [ ] Live check L1 with the user's go-ahead; record; commit `docs(settings): live check results (S8)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(platform): restart the daemon through its service manager`

### Task S9: Panel access and serving (deep review)

**Files:**
- Create: `src/zerknij/settings/__init__.py`, `settings/access.py`, `settings/static.py`; `src/zerknij/settings_ui/index.html`, `app.js`, `style.css`, `package.json` (`{"private": true, "type": "module"}`), `lib/i18n.js`, `vendor/preact.module.js`, `vendor/hooks.module.js`, `vendor/htm.module.js`, `vendor/LICENSE-preact.txt`, `vendor/LICENSE-htm.txt`, `LICENSES.md`; `tests/settings/__init__.py`, `test_access.py`, `test_static.py`, `test_vendor.py`, `tests/test_cli_settings.py`; `tests/settings_ui/package.json` (`"type": "module"`), `tests/settings_ui/i18n.test.js`
- Modify: `src/zerknij/api/auth.py`, `api/server.py`, `app.py`, `cli.py`, `ui_launch.py`, `.github/workflows/daemon.yml` (a "Settings panel tests" step: `node --test` in `daemon/tests/settings_ui`), `docs/setup.md` (a "Settings panel" section; files table rows for `settings-cookie.key` and `settings-start.html`), root `CLAUDE.md` (server bullet: `/settings/`, `/api/v1/settings/*`)

**Interfaces:**
- `api/auth.py`: `ensure_secret_file(path, *, new_value: Callable[[], str], min_length: int) -> str` (today's create-or-read of `ensure_api_token`, mode 0600, same messages); `ensure_api_token` delegates to it. The token middleware leaves `/settings/*` and `/api/v1/settings/*` to the settings guard, except `POST /api/v1/settings/code`, which keeps the API token.
- `settings/access.py`: `CODE_TTL_S = 60`, `MAX_CODES = 8` (oldest dropped), `SESSION_TTL_S = 12 * 3600`, `KEY_FILE_NAME = "settings-cookie.key"` (state directory, through `ensure_secret_file`), `cookie_name(port) -> str` (`zerknij_settings_<port>`, so instances on other ports do not clash); `LoginCodes(clock)`: `issue() -> str` (32 random bytes, URL-safe), `redeem(code) -> bool` (single use, by `clock.monotonic()`); `SessionCookies(key, clock)`: `issue() -> str` (`<session id>.<expiry>.<HMAC-SHA256>`), `verify(value) -> str | None` (session id; constant-time compare); `SettingsGuard`: host, origin and session checks against `127.0.0.1:<the request's local port>`.
- Routes: `POST /api/v1/settings/code` → `{code, expires_in: 60}`, or 409 `panel_unavailable` when `api.listen` is not on `127.0.0.1` or `0.0.0.0`; `GET /settings/login?code=` → `Set-Cookie` (`HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age=43200`) and 303 to `/settings/`, or 403 page; `/settings/` and `/settings/{path}` with the cookie; `/settings/oauth/callback` left to S15. Without a valid cookie: 401 page for `/settings/*`, 401 JSON `{"ok": false, "error": {"code": "unauthorized", …}}` for the API; 403 `bad_host` or `bad_origin` per note 7.
- `settings/static.py`: `settings_ui_dir()` (`importlib.resources`); a manifest of served files built at start (`.html`, `.js`, `.css`, `.svg`; `package.json`, `LICENSES.md` and the licence texts are not served); headers on every panel response: `Content-Security-Policy: default-src 'none'; script-src 'self' 'sha256-<import map>'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `Cross-Origin-Opener-Policy: same-origin`. The import map in `index.html` (`preact` → `./vendor/preact.module.js`, `preact/hooks` → `./vendor/hooks.module.js`) is the only inline script; its hash is computed at start.
- CLI `zerknij settings` (help "otwórz panel ustawień w przeglądarce"): reads the token and the config, asks for a code, then `ui_launch.open_settings(config, code, *, launcher)` writes `settings-start.html` (`SETTINGS_START_FILE`, 0600, state directory, through `_write_private_atomic`) redirecting to `http://127.0.0.1:<port>/settings/login?code=…`, and launches the browser command `zerknij ui` uses with the file URL. Output "Otwieram panel ustawień w przeglądarce"; errors as `zerknij ui` and the other daemon commands ("Daemon nie odpowiada: …", the HTTP rejection text, "Panel ustawień wymaga api.listen na 127.0.0.1 albo 0.0.0.0").
- `lib/i18n.js`: `render(texts, code, params)` with the S1 grammar.

**Vendoring (exact files, verbatim, no edits):**

| Package | Tarball | npm `integrity` (sha512) | File in tarball → panel | sha256 of the file |
|---|---|---|---|---|
| preact 10.29.8 (MIT) | `https://registry.npmjs.org/preact/-/preact-10.29.8.tgz` (sha256 `b18cb0a457f3d43c7bb30391a74ade7d13e03bc6e77915e061c70c0fe1123299`) | `sha512-ej2aVZ+vZ8WO7tvlQWRM9N63A0KzF9q4mWJfDUHgYaIofWY9hu74QdnQrjoPMmZi2/nZ5gN0bJCQF49xQqx09Q==` | `package/dist/preact.module.js` → `vendor/preact.module.js` | `c30e721ebfdc6e2ad4c18c14d2dfb82667829c8aec27de1207774e3fc16858a8` |
| | | | `package/hooks/dist/hooks.module.js` → `vendor/hooks.module.js` | `a6ee626f2d01570592dd569a792e3f050154aa02890eead8c223fa3ed5aa3d5a` |
| | | | `package/LICENSE` → `vendor/LICENSE-preact.txt` | `1fe6958409c8c257a70c587a18b6f7f412b179b456630790d30b2ec9a8e4b7d4` |
| htm 3.1.1 (Apache-2.0) | `https://registry.npmjs.org/htm/-/htm-3.1.1.tgz` (sha256 `2425b9bee11409177bcabc7f32e319926fc6690c1701c0b257c88bdff2d5ba90`) | `sha512-983Vyg8NwUE7JkZ6NmOqpCZ+sh1bKv2iYTlUkzlWmA5JD2acKoxd4KVxbMmxX/85mtfdnDmTFoNKcg5DGAvxNQ==` | `package/dist/htm.module.js` → `vendor/htm.module.js` | `ab33dd3f38059b9be4d5f5350128eefb2356639c4e0bbe9d9e8b3ba75847e9e4` |
| | | | `package/LICENSE` → `vendor/LICENSE-htm.txt` | `740725f7252e750af735d0028cc534970772f513331e9f68150fede8fb3ce00f` |

Download into a fresh scratch directory, verify the tarball's sha512 against the table, extract with `tar` only, verify each file's sha256, copy. `LICENSES.md` has a table (name, version, licence, tarball URL, integrity, files) and points to the licence texts in `vendor/`. The panel binds htm to Preact's `h` itself (`htm/preact` is not vendored).

**Panel texts introduced here (core catalog):**

| Key | pl | en |
|---|---|---|
| `panel.title` | Zerknij: ustawienia | Zerknij: settings |
| `panel.session_missing` | Sesja panelu wygasła albo nie istnieje. Uruchom `zerknij settings`. | The panel session has expired or does not exist. Run `zerknij settings`. |
| `panel.code_invalid` | Kod logowania jest nieważny albo został już użyty. Uruchom `zerknij settings` ponownie. | The login code is invalid or already used. Run `zerknij settings` again. |

**Acceptance tests:**
- `tests/settings/test_access.py`: `test_code_requires_api_token`, `test_code_is_single_use`, `test_code_expires_after_60_s` (FakeClock), `test_parallel_redeem_succeeds_once`, `test_login_sets_cookie_with_flags`, `test_login_redirects_to_settings`, `test_invalid_code_page`, `test_cookie_survives_restart` (a second daemon on the same state directory accepts it), `test_cookie_expires_after_12_h`, `test_tampered_cookie_rejected`, `test_cookie_of_another_port_rejected`, `test_api_requires_cookie`, `test_api_token_alone_is_rejected`, `test_post_without_origin_rejected`, `test_wrong_origin_rejected`, `test_get_without_origin_allowed`, `test_wrong_host_rejected` (`localhost:<port>`, `evil.example:<port>`), `test_api_token_never_in_settings_responses`, `test_key_file_is_0600`, `test_panel_unavailable_on_other_listen`.
- `tests/settings/test_static.py`: `test_index_served_with_csp_and_headers`, `test_import_map_hash_in_csp`, `test_traversal_and_unknown_paths_404` (`..`, `%2e%2e`, absolute), `test_unserved_files_404`, `test_static_requires_cookie`.
- `tests/settings/test_vendor.py`: `test_vendored_files_match_recorded_checksums`, `test_vendored_imports_resolve_through_the_import_map`.
- `tests/test_cli_settings.py`: `test_writes_private_start_page_and_launches_browser` (recording launcher as in `tests/test_ui_launch.py`), `test_code_not_in_argv`, `test_daemon_down_message`, `test_other_listen_message`.
- `tests/settings_ui/i18n.test.js`: every case of `tests/fixtures/i18n_vectors.json`.

**Deep review probes:** forge and replay cookies (expired, other key, other port); two redeems of one code at the same time; Host `localhost:<port>` and a rebinding host; `Origin: null`; traversal encodings; grep every settings response and header for the API token; read the CSP header and load the page in Chrome with an injected inline script (blocked).

- [ ] Tests first, red
- [ ] Vendor and verify the checksums
- [ ] Implement, full check green (including the JS step)
- [ ] Commit `feat(settings): panel login, session cookie and static serving`

### Task S10: Settings read API and the shapes contract

**Files:**
- Create: `src/zerknij/settings/schema_export.py`, `settings/shapes.py`, `settings/files.py`, `settings/api.py`; `tests/settings/test_schema.py`, `test_shapes_contract.py`, `test_config_read.py`, `test_validate.py`; `tests/settings_ui/fixtures/schema.json` (generated)
- Modify: `src/zerknij/core/actions.py` (`params_model`), `src/zerknij/modules/macros/look.py` and `modules/macros/__init__.py` (`MACRO_LOOK` in `__all__`), `app.py` (instance id; wiring), `modules/_template/config.py` (docstring listing the shapes), `docs/modules.md` §3 (the shapes list), `tests/test_module_guide.py`

**Interfaces:**
- `GET /api/v1/settings/schema` → `{instance, language, languages, texts, restart: "service" | "manual", core: {schema, readonly: ["api.listen", "api.allow_lan"], setup}, sections: [{id, name, default_enabled, state: "on" | "off" | "absent", runs, reason, required, schema, secrets_schema, secret_fields, editor: "form" | "macros", setup}], actions: [{name, params_schema}], macro_look: {icons, colors, favorites_max, id_pattern, builtin_ids, step_kinds}}`. Sections in `BUILTIN_MODULES` order; `instance` is random per daemon process; `restart` from `runs_this_process()`, computed once; `runs`/`reason` from the loader; `setup` is `null` until S15.
- `schema_export.py`: `SettingsJsonSchema` (pydantic `GenerateJsonSchema`; tagged unions get `x-zerknij-tags` and each variant `x-zerknij-tag`; `SecretStr` fields `x-zerknij-secret: true`; every field with a default has `default`, factories called and made JSON-able), `section_schema(model) -> dict`, `secret_paths(model) -> list[str]`.
- `shapes.py`: `Shape` (`string`, `path`, `integer`, `number`, `boolean`, `enum`, `string_list`, `number_list`, `object_list`, `object`, `secret`, `optional`, `fixed_key_map`, `constant_or`, `tagged_union_list`), `unsupported_paths(schema) -> list[str]`.
- `files.py`: `RawFiles(config: dict, secrets: dict, revision: str)`, `read_raw_files(config_path, secrets_path) -> RawFiles`, `revision(config_bytes, secrets_bytes) -> str` (sha256 of both, length-prefixed), `SettingsFileError(code, params)` (`core.error.config_unreadable`, `core.error.secrets_unreadable`).
- `GET /api/v1/settings/config` → `{revision, config: <raw config.yaml>, secrets: {<id>: {values: <non-secret fields>, secret_fields: {<path>: "set" | "unset"}}}}`, or `{error: {code, params}}` when a file cannot be read.
- `POST /api/v1/settings/validate` body `{config, secret_changes: [{section, path, op: "set" | "remove", value?}]}` → `{ok, errors: [{path, code, params}]}`; secrets errors under `["secrets", <id>, …]`.
- `ActionRegistry.params_model(name) -> type[BaseModel]`; `MACRO_LOOK: MacroLook(icons, colors, favorites_max, id_pattern, builtin_ids, step_kinds)` from `look.py` and `config.py`.

**Requirements:** no response ever holds a `SecretStr` value; validation errors from S7's `validate_config_raw`, `validate_secrets_raw` and `missing_secrets` on the raw files with the changes applied in memory.

**Acceptance tests:**
- `test_schema.py`: `test_sections_in_registry_order_with_state`, `test_defaults_from_factories_are_exported`, `test_tagged_union_is_annotated`, `test_secret_fields_listed`, `test_texts_follow_the_language`, `test_actions_with_params_schemas`, `test_macro_look_matches_the_macros_module`, `test_core_readonly_keys`, `test_instance_changes_per_daemon`.
- `test_shapes_contract.py`: `test_every_builtin_section_renders_from_shapes` (all but `macros`, whose `standup` and `board` parts are checked), `test_core_keys_render`, `test_secrets_models_render`, `test_template_renders`, `test_action_params_render`, `test_unsupported_shape_is_reported` (a sample model with `dict[str, int]`), `test_schema_fixture_is_current` (`ZERKNIJ_UPDATE_FIXTURES=1` rewrites `tests/settings_ui/fixtures/schema.json`).
- `test_config_read.py`: `test_raw_values_as_in_the_file`, `test_secret_values_never_returned` (marker `SEKRET` in `secrets.yaml`), `test_non_secret_secrets_fields_returned`, `test_revision_changes_with_either_file`, `test_broken_yaml_reported_with_code`.
- `test_validate.py`: `test_errors_with_paths_and_codes`, `test_custom_validator_code_and_params`, `test_secret_required_error`, `test_secret_change_values_not_echoed`.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings): schema, config and validation endpoints`

### Task S11: Save and restart (deep review)

**Files:**
- Create: `src/zerknij/config_files.py`, `src/zerknij/settings/save.py`, `settings/restart.py`; `tests/test_config_files.py`, `tests/settings/test_save.py`, `test_restart.py`
- Modify: `src/zerknij/config_migration.py` (imports the moved helpers; behaviour and messages unchanged), `settings/api.py` (PUT), `app.py` (`Daemon(request_stop=…)`, set by `run_daemon` to its stop event), `docs/setup.md` (files table: `config.yaml.bak-panel`, `secrets.yaml.bak-panel`; a note that a panel save drops comments, as decision 4 says)

**Interfaces:**
- `config_files.py` (moved from `config_migration.py`): `YamlDumper` (today's `_Dumper`), `dump_yaml(data) -> bytes`, `write_temp(directory, name, data, mode) -> Path`, `sync_dir(directory)`.
- `settings/save.py`: `BACKUP_SUFFIX = ".bak-panel"`; `SecretChange(section, path: tuple[str, ...], op: Literal["set", "remove"], value: str | None)`; `apply_secret_changes(raw_secrets, changes) -> dict` (`remove` also drops mappings left empty); `SettingsWriter(config_path, secrets_path)` with `save(raw_config, secret_changes, revision) -> Saved | Rejected | Conflict` (`Saved(changed: bool)`, `Rejected(errors: list[FieldError])`).
- `PUT /api/v1/settings/config` body `{revision, config, secret_changes}` → `{ok: true, restart: "restarting" | "manual" | "none"}`, 409 `config_changed`, 400 `{ok: false, errors}`, 500 `write_failed` with a constant message.
- `settings/restart.py`: `RESTART_DELAY_S = 0.5`; `Restarter(service: ServiceInstaller | None, *, runs_as_service: bool, request_stop: Callable[[], None])` with `mode() -> Literal["service", "manual"]` and `schedule()` (after the delay `service.restart()`; `"self"` → `request_stop()`; `ServiceError` logged with its message).

**Requirements (the save path):**
- Under one lock: re-read both files, check the revision, apply secret changes (an empty value is never sent: "unchanged"), validate config and secrets (`missing_secrets` too), dump both with a read-back check.
- Identical bytes: `Saved(False)`, nothing written, `restart: "none"`.
- Otherwise write `config.yaml.bak-panel` and, when `secrets.yaml` exists, `secrets.yaml.bak-panel` (the current bytes, 0600, overwritten each time through a temporary file and `os.replace`, never following a link). Then replace `config.yaml` (its existing mode kept) and `secrets.yaml` (0600; created only when it has content). If the secrets replace fails, `config.yaml` is restored from its backup. Then `sync_dir`.
- A symlinked `config.yaml` or `secrets.yaml` is refused (`core.error.symlink`), as the v1 migration does.
- Switched-off sections keep their other keys unvalidated; `version: 2` stays first.
- The restart is scheduled only after the response is sent.

**Acceptance tests:**
- `test_save.py`: `test_writes_both_files_atomically_with_backups`, `test_backups_overwritten_and_0600`, `test_config_mode_kept_secrets_0600`, `test_empty_secret_means_unchanged`, `test_remove_deletes_secret_and_empty_parents`, `test_no_change_writes_nothing`, `test_invalid_config_writes_nothing`, `test_missing_required_secret_rejected`, `test_revision_conflict`, `test_symlinked_file_refused`, `test_failure_at_each_write_step_leaves_files_consistent` (injected `OSError` at the backup, the temp files and each replace), `test_secret_marker_never_in_responses_or_logs`, `test_concurrent_saves_are_serialized`, `test_switched_off_section_kept`.
- `test_restart.py` (`FakeServiceInstaller`): `test_restart_scheduled_after_the_response`, `test_manual_when_not_the_service`, `test_manual_without_the_capability`, `test_self_restart_requests_stop`, `test_service_error_logged`, `test_no_restart_when_unchanged`.
- `tests/test_config_files.py` and the existing `tests/test_config_migration_files.py` green.

**Deep review probes:** read every write path for a secret byte before the mode is set; run the failure-injection test with each step; `ls -l` the files after a save in a scratch config dir; grep logs and responses for the marker.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings): save config and secrets atomically and restart`

### Task S12: Form logic in JS

**Files:**
- Create: `src/zerknij/settings_ui/lib/form_model.js`, `lib/draft.js`, `lib/errors.js`; `tests/settings_ui/form_model.test.js`, `draft.test.js`, `errors.test.js`

**Interfaces (pure ES modules, no DOM, no Preact imports):**
- `form_model.js`: `describeSection(schema, {secretFields, keyPrefix}) -> FormNode`; node kinds equal to `shapes.py`'s `Shape` names plus `unsupported`; each node has `path`, `labelKey`, `helpKey`, `default`, `required` and its kind's fields (bounds, enum values, item node, children, keys, the constant, variants by tag). Label keys: `<prefix>.field.<path>.label` and `.help`, where the path is the dotted field names, list items add nothing, union variants add their tag and fixed-key map entries add nothing (`google.field.accounts.email.label`, `macros.field.items.steps.launch.argv.label`); core keys use `core.field.<key>.<field>`.
- `draft.js`: `getAt`, `setAt`, `unsetAt`, `listMove`, `listInsert`, `listRemove` (all return new objects); `toggleModule(config, id, on, {defaultEnabled, hasWizard, required}) -> {config, open: "none" | "wizard" | "form"}` (off writes `enabled: false`; on drops `enabled`; on without a section writes `{}`, unless a wizard or required fields open the wizard or the form on an unsaved draft).
- `errors.js`: `mapErrors(errors, nodes) -> {byField, section}` (a list index maps to the list's row; an unknown path goes to the nearest known ancestor or the section; `secrets` paths map to the secret fields).

**Acceptance tests:** `form_model.test.js`: no `unsupported` node for any section in `tests/settings_ui/fixtures/schema.json` except `macros` items; one test per kind; the label-key rule; defaults and secret flags. `draft.test.js`: immutability; the five switch cases. `errors.test.js`: field, row, unknown key, secrets path.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings-ui): form description, drafts and error mapping`

### Task S13: Panel pages, switches, forms and field texts

**Files:**
- Create: `src/zerknij/settings_ui/ui/shell.js`, `ui/api.js`, `ui/modules_page.js`, `ui/section_form.js`, `ui/fields.js`, `ui/restart.js`, `ui/core_page.js`; `tests/settings/test_panel_smoke.py`
- Modify: `settings_ui/app.js`, `style.css`; every catalog (labels and help for the 98 fields of the 11 modules' sections and secrets models, the template's, and the 8 core fields including `ui.language`); `tests/test_i18n_catalogs.py`

**Requirements:**
- Hash routes `#/modules`, `#/module/<id>`, `#/core`. Module list in registry order: name, switch (S12's rules), state.
- Section form from `describeSection`, with labels, help and defaults as placeholders. Secret fields show "ustawiony"/"nieustawiony"; an empty input means unchanged; "Usuń" sends `remove`.
- `api.listen` and `api.allow_lan` read-only with a note.
- Validation on change (debounced) through `POST validate`, errors next to their fields (`error.<type>` or the custom code).
- Save → `PUT config`. `restarting` → overlay "Uruchamianie ponowne…", poll `GET schema` every 1 s until `instance` changes, then reload; after 60 s `panel.restart_timeout`. `manual` → "Zapisano. Uruchom daemona ponownie". `none` → "Bez zmian". 409 → reload with `panel.config_changed`.
- Language switch (pl/en) writes `ui.language` and saves.
- No inline scripts or styles (CSP); native form controls with labels.

**Panel texts introduced here:**

| Key | pl | en |
|---|---|---|
| `panel.modules` / `panel.core` / `panel.macros` | Moduły / Rdzeń / Makra | Modules / Core / Macros |
| `panel.enabled` / `panel.disabled` | Włączony / Wyłączony | Enabled / Disabled |
| `panel.save` / `panel.saving` | Zapisz / Zapisywanie… | Save / Saving… |
| `panel.restarting` | Uruchamianie ponowne… | Restarting… |
| `panel.saved_manual` | Zapisano. Uruchom daemona ponownie | Saved. Restart the daemon |
| `panel.saved_unchanged` | Bez zmian | No changes |
| `panel.restart_timeout` | Daemon nie odpowiedział w ciągu 60 s. Sprawdź `zerknij doctor`. | The daemon did not answer within 60 s. Check `zerknij doctor`. |
| `panel.config_changed` | Pliki konfiguracji zmieniły się poza panelem; wczytano je ponownie. | The config files changed outside the panel; they have been reloaded. |
| `panel.secret_set` / `panel.secret_unset` | ustawiony / nieustawiony | set / not set |
| `panel.secret_keep` | Pozostaw puste, aby nie zmieniać | Leave empty to keep it |
| `panel.secret_remove` | Usuń | Remove |
| `panel.readonly_listen` | Adres zmienisz w config.yaml; zmiana tutaj odcięłaby panel. | Change the address in config.yaml; changing it here would cut the panel off. |
| `panel.language` | Język | Language |

**Acceptance tests:** `tests/test_i18n_catalogs.py::test_every_field_has_label_and_help` (both languages; all section and secrets fields, union variants by tag, the template); `tests/settings/test_panel_smoke.py`: `test_every_panel_import_is_served` (every relative import in the panel's JS resolves to a served file or the import map), `test_no_inline_script_or_style`.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings-ui): module list, switches and section forms`

### Task S14: Module status

**Files:**
- Create: `src/zerknij/settings/status.py`, `settings_ui/ui/status_card.js`; `tests/settings/test_status.py`
- Modify: `settings/api.py`, `src/zerknij/doctor.py` (`run_module_checks` public; core line functions reused), `core/checks.py` (`check_to_json`), `settings_ui/ui/modules_page.js`, core catalog

**Interfaces:**
- `STATUS_TIMEOUT_S = 30`; `StatusBoard(…)` with `last: StatusReport | None` and `async refresh() -> StatusReport` (one run at a time; a second call awaits the running one).
- `StatusReport(checked_at, core: list[Check], modules: dict[str, ModuleStatus])`; `ModuleStatus(enabled, reason: Message | None, checks: list[Check])`.
- Core lines: `check_config`, `check_token`, `check_secrets`, `session_lock.diagnose()`, `serial.diagnose()` when `display_usb.enabled`, `service.diagnose()` (note 22).
- Module lines: each built module's `parts.checks`, modules in parallel, each module's checks in order, a module limited to `STATUS_TIMEOUT_S` (then one line `check.timeout`).
- `GET /api/v1/settings/status` → the last report or `{checked_at: null}`; `POST` runs and returns it. `check_to_json(check)` → `{name, name_params, ok, code, params, hint_code, hint_params}` with nested messages as `{code, params}`.

**Requirements:** each module card shows enabled or the disable reason, every check as ✔/✘ with its hint, the time of the last check, "Sprawdź teraz" and the wizard button (active from S15); a "Rdzeń" card shows the core lines.

**Panel texts:** `panel.check_now` "Sprawdź teraz" / "Check now"; `panel.checked_at` "Sprawdzono {time}" / "Checked at {time}"; `panel.never_checked` "Jeszcze nie sprawdzono" / "Not checked yet"; `panel.wizard` "Kreator" / "Setup"; `check.timeout` "brak wyniku w {seconds} s" / "no result within {seconds} s".

**Acceptance tests:** `test_get_before_the_first_run`, `test_post_runs_and_keeps_the_result_with_time`, `test_parallel_posts_share_one_run`, `test_disabled_module_reason_code`, `test_hanging_check_times_out`, `test_raising_check_gives_the_error_line`, `test_no_request_to_the_own_api`, `test_status_json_shape`.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings): module status cards`

### Task S15: Wizard format and engine (deep review)

**Files:**
- Create: `src/zerknij/core/setup.py`, `src/zerknij/settings/wizard.py`, `settings/core_setup.py` (`CORE_SETUPS: dict[str, SetupSpec]`, empty until S21), `settings_ui/lib/wizard_machine.js`, `settings_ui/ui/wizard.js`; `tests/core/test_setup.py`, `tests/settings/test_wizard_api.py`, `tests/settings/test_oauth.py`, `tests/settings_ui/wizard_machine.test.js`
- Modify: `src/zerknij/core/modules.py` (`Module.setup: SetupSpec | None`, `ModuleParts.setup_state: object | None`), `settings/api.py`, `settings/access.py` (callback without cookie), `tests/helpers/sample_modules.py` (a sample wizard with one step of each kind), `docs/modules.md` §10 (the format, handlers, texts; replaces "must stay `None`"; checklist), `tests/test_module_guide.py`, `tests/test_i18n_catalogs.py`, root `CLAUDE.md` (the `setup` slot)

**Interfaces (`core/setup.py`):**
- `SetupSpec(steps: tuple[Step, ...])`; every step has a `key` (`[a-z][a-z0-9_]*`, unique in the wizard). Texts: `<owner>.setup.<key>.title` (required) and `.body` (optional), input and option labels under the step's prefix.
- `InfoStep(key, links: tuple[Link, ...] = (), values: InfoValues | None = None)`; `Link(label_key, url)`.
- `FormStep(key, fields: tuple[str, ...] = (), secret_fields: tuple[str, ...] = (), inputs: tuple[Input, ...] = (), submit: StepHandler | None = None)`; `Input(key, kind: Literal["text", "textarea", "select"], options: tuple[str, ...] = (), upload: bool = False)`.
- `CheckStep(key, handler)`, `ActionStep(key, handler)`.
- `ChooseStep(key, options: OptionsHandler, field: str | None = None, multiple: bool = False, search: bool = False, apply: StepHandler | None = None)` (exactly one of `field` and `apply`); `Option(label: Message | str, value: JSON, selected: bool = False)`.
- `OAuthStep(key, start: OAuthStart, finish: OAuthFinish)`; `OAuthBegin(url, pending: object)`.
- `SaveStep(key)`.
- `WaitStep(key, handler, interval_s: float = 2.0)`.
- Handler types: `StepHandler = (SetupContext) -> Awaitable[StepOutcome]`; `InfoValues` → `tuple[CopyValue, ...]`; `OptionsHandler` → `tuple[Option, ...]`; `WaitHandler` → `WaitOutcome`; `OAuthStart = (SetupContext, redirect_uri, state) -> Awaitable[OAuthBegin]`; `OAuthFinish = (SetupContext, pending, query: Mapping[str, str]) -> Awaitable[StepOutcome]`.
- `StepOutcome(ok: bool, lines: tuple[Check, ...] = (), draft: Mapping[str, JSON] = {}, values: tuple[CopyValue, ...] = ())`: `draft` maps dotted paths to new values, `None` deletes. `CopyValue(label: Message, value: str, secret: bool = False)`. `WaitOutcome(done: bool, line: Check | None = None)`.
- `SetupContext` (frozen): `owner`, `draft` (raw section), `draft_secrets` (raw secrets typed in this run), `inputs` (form inputs, `query`, `chosen`, `started_at`), `secrets` (saved secrets model or `None`), `state` (the running module's `ModuleParts.setup_state` or `None`), `http`, `platform`, `services` (`Daemon.services`), `store`, `clock`, `client_url`, `language`.

**Interfaces (`settings/wizard.py`):** `SETUP_HANDLER_TIMEOUT_S = 30`, `WAIT_POLL_TIMEOUT_S = 10`, `OAUTH_TTL_S = 600`, `MAX_PENDING_OAUTH = 4` (per session); `WizardEngine` serving `POST /api/v1/settings/setup/<owner>/<step>` with body `{op, draft, draft_secrets, inputs}`. Ops by kind: `values` (info), `submit` (form with a handler), `run` (check, action), `options`/`apply` (choose), `start`/`result` (oauth), `poll` (wait), `save` (save). `PendingOAuth(state, session, owner, step, pending, context, created)`; `GET /settings/oauth/callback`.

**Requirements:**
- Owners are module ids with a `setup` and the keys of `CORE_SETUPS`; unknown owner or step → 404; a wrong op → 400. `system`, `mic`, `media` (form only) and `macros` (its editor, S23) get no wizard, as the spec says.
- A handler exception → `ok: false` with one line `check.setup_failed` `{error}` (class name), logged by class name only; timeouts as above.
- `save` merges `draft` into the raw config at the owner's section and turns `draft_secrets` into secret changes, then S11's save path; the response is the PUT's.
- `oauth`: the engine makes `state` (32 random bytes), `redirect_uri = http://127.0.0.1:<port>/settings/oauth/callback`, calls `start`, keeps the pending entry and returns `{url}`; the panel navigates the tab there. The callback needs no cookie: it removes the entry by `state` (unknown or expired → a 400 page), runs `finish` (an `error` parameter → `ok: false` with `check.oauth_denied`), stores the outcome for the session that started it, and answers a page without scripts that refreshes to `/settings/#/setup/<owner>` (`<meta http-equiv="refresh">`) and links there. `result` returns `{status: "pending" | "done", outcome}` only to that session.
- The wizard JSON in `GET schema` lists each step's kind, key and static fields, never handlers. The panel opens a wizard from the switch (S12's rule) and from the card's "Kreator" button; the button is hidden when the module is disabled for a missing capability.
- `wizard_machine.js`: `start(wizard, draft)`, `next(state, outcome)`, `back(state)`, `persist(state) -> string` (no `draft_secrets`), `restore(text, wizard)` (resumes after a `save` at the following step, at the `oauth` step after the callback), `stepForField(wizard, path)` (a save error goes back to the form step with that field), `canAdvance(state)`.
- `sessionStorage` holds only the persisted state (note 27).

**Panel texts:**

| Key | pl | en |
|---|---|---|
| `wizard.next` / `wizard.back` / `wizard.finish` | Dalej / Wstecz / Zakończ | Next / Back / Finish |
| `wizard.copy` / `wizard.copied` | Kopiuj / Skopiowano | Copy / Copied |
| `wizard.run` | Sprawdź | Check |
| `wizard.search` | Szukaj | Search |
| `wizard.waiting` | Czekam… | Waiting… |
| `wizard.authorize` | Zaloguj i zezwól | Sign in and allow |
| `wizard.oauth_expired` | Logowanie wygasło; wróć do panelu i spróbuj ponownie. | The sign-in has expired; go back to the panel and try again. |
| `wizard.back_to_panel` | Wróć do panelu | Back to the panel |
| `check.setup_failed` | błąd kroku: {error} | step failed: {error} |
| `check.oauth_denied` | odmówiono zgody | consent was denied |

**Acceptance tests:**
- `tests/core/test_setup.py`: `test_step_keys_unique_and_valid`, `test_choose_needs_field_or_apply`, `test_wizard_json_has_no_handlers`.
- `tests/settings/test_wizard_api.py` (sample wizard): each op, `test_save_merges_draft_and_restarts`, `test_save_validation_errors_carry_paths`, `test_draft_secrets_never_echoed`, `test_handler_exception_gives_a_constant_line`, `test_handler_timeout`, `test_unknown_owner_or_step_404`, `test_requires_cookie_and_origin`.
- `tests/settings/test_oauth.py`: `test_start_returns_url_with_state_and_redirect_uri`, `test_callback_without_cookie_uses_state`, `test_state_single_use_and_expiry`, `test_unknown_state_page`, `test_error_parameter_gives_denied`, `test_result_only_for_the_starting_session`, `test_callback_page_has_no_script_and_refreshes`, `test_pending_entries_capped`.
- `tests/settings_ui/wizard_machine.test.js`: transitions per kind, resume after a save, resume at the OAuth step, no secrets in the persisted state, error path to its form step.
- `tests/test_i18n_catalogs.py::test_every_wizard_step_has_texts`.

**Deep review probes:** forged, replayed and expired `state`; another session reading the result; the pending table under a flood of `start`; logs and responses for the authorization code and tokens.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Commit `feat(settings): setup wizards from module manifests`

### Task S16: Weather and Atlassian wizards (#53, #52)

**Live checks (first step):**

| # | Who | Check | Expected | Fallback |
|---|---|---|---|---|
| LW1 | agent | One request each to `https://geocoding-api.open-meteo.com/v1/search?name=Warszawa&count=10&language=pl&format=json` and with `language=en`: HTTP status, keys of `results[0]` | 200 without an API key; `name`, `latitude`, `longitude`, `country`, `admin1` | a `form` step with `latitude` and `longitude` instead of the search |
| LA1 | user | A Jira API token with scopes (candidates `read:jira-work`, `read:jira-user`, `write:jira-work`) and a classic token; the agent's probe (in the scratchpad, reading `ZERKNIJ_PROBE_SITE`, `ZERKNIJ_PROBE_EMAIL`, `ZERKNIJ_PROBE_TOKEN` from the user's environment, printing statuses only) calls `https://<site>/_edge/tenant_info` (cloud id), then `GET /rest/api/3/status`, `POST /rest/api/3/search/jql`, `GET /rest/api/3/issue/<key>/transitions` through `https://api.atlassian.com/ex/jira/<cloud id>` (scoped) and through the site (classic) | the minimal scope set; the scoped base needs the cloud id | the wizard recommends the classic token (site URL, no `api_base`) |
| LA2 | user | A Bitbucket API token with scopes (candidates `read:user:bitbucket`, `read:repository:bitbucket`, `read:pullrequest:bitbucket`); the probe calls `GET /2.0/user`, `GET /2.0/repositories/<workspace>`, `GET /2.0/repositories/<workspace>/<repo>/pullrequests` | the minimal scope set | ask |

**Files:**
- Create: `src/zerknij/modules/weather/geocoding.py`, `modules/weather/setup.py`, `modules/atlassian/setup.py`; `tests/modules/weather/test_geocoding.py`, `test_setup.py`, `tests/modules/atlassian/test_setup.py`
- Modify: `modules/weather/__init__.py`, `modules/atlassian/__init__.py` (`setup=`), both modules' catalogs and `test_manifest.py`, `docs/setup.md` (the wizard as the first way; the scopes from LA1 and LA2)

**Interfaces:**
- `geocoding.py`: `GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"`, `Place(name, admin1, country, latitude, longitude)`, `GeocodingClient(http).search(name, *, language, count=10) -> list[Place]`; errors through `check_response`, `json_body`, `transport_failure` (service "Open-Meteo").
- Weather wizard: `ChooseStep("place", search=True, apply=…)` (options "Warszawa, Mazowieckie, Polska (52.23, 21.01)"; a query shorter than 2 characters makes no request; `apply` sets `latitude` and `longitude`), `SaveStep("save")`.
- Atlassian wizard:
  1. `FormStep("jira", fields=("jira.site",), secret_fields=("jira.email", "jira.api_token"))`;
  2. `CheckStep("jira_check")` (`JiraClient.status_names()` with the draft credentials, or the saved ones when none were typed; fills `jira.api_base` per LA1: decided by the user without a probe, the gateway base from `tenant_info` first, the site on 401/403, see "Live check results");
  3. `ChooseStep("statuses", multiple=True, field="jira.statuses")`;
  4. `FormStep("bitbucket", fields=("bitbucket.workspace",), secret_fields=("bitbucket.email", "bitbucket.api_token"))`;
  5. `CheckStep("bitbucket_check")` (`BitbucketClient.user_uuid()` and `workspace_repos()`);
  6. `ChooseStep("repos", multiple=True, field="bitbucket.repos")`;
  7. `SaveStep("save")`.
- Existing values are preselected.

**Acceptance tests:** respx: search results and the label format, short query, constant-only errors with `SEKRET` in responses; Atlassian: statuses and repos as options, preselection, `api_base` filled for a scoped token per LA1, errors constant-only, draft secrets used and never returned; manifests with `setup`.

**Manual walkthrough (user, separate instance):** weather search "Warszawa", save, restart by hand, the wizard resumes at its end, `weather` topic ok; Atlassian with real tokens: statuses and repos chosen, saved, status card ✔.

- [ ] Live checks LW1, LA1, LA2; record; commit `docs(settings): live check results (S16)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): weather and Atlassian wizards`

### Task S17: Google wizard with the user's own OAuth client (#52, #56; deep review)

**Live checks (first step, user; a scratch GCP project, the separate instance, the S15 engine with a probe that logs only whether the token response has `refresh_token_expires_in` and its value):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LG1 | Consent screen External, publishing status "Testing", then "In production" (unverified): run the OAuth step once in each | Testing: `refresh_token_expires_in` about 604800 (7 days); In production: absent | if present in production too: ask (the wizard then warns about a weekly re-consent) |
| LG2 | The "Desktop app" client accepts `http://127.0.0.1:18765/settings/oauth/callback` (port and path) | accepted | redirect URI `http://127.0.0.1:<port>/`, with the callback answering `GET /` when it carries `state` and `code` |
| LG3 | What the user sees: the unverified-app screen ("Advanced" → continue), and whether reading Chat spaces needs the Chat API "Configuration" page filled | recorded for the info texts | — |

**Files:**
- Create: `src/zerknij/modules/google/setup.py`; `tests/modules/google/test_setup.py`
- Modify: `modules/google/auth.py` (`parse_client_json`, `write_client_file`), `modules/google/login.py` (`check_consent` shared with `auth google`; CLI output unchanged), `modules/google/__init__.py`, catalogs, `test_manifest.py`, `docs/setup.md` (the wizard; "In production" per LG1)

**Interfaces:**
- `auth.py`: `parse_client_json(text) -> ClientInfo` (an `installed` client with `client_id`, `client_secret`, loopback redirect; a `web` client or missing fields → `google.error.client_json`), `write_client_file(path, data: bytes)` (the private write `write_token_file` uses).
- `login.py`: `check_consent(credentials, scopes, expected_email) -> ConsentResult` (refresh token present, every scope granted, email equal; the problems `auth_google` reports today).
- Wizard:
  1. `InfoStep("project")`, `InfoStep("apis")` (links to enable the Calendar, Chat and Tasks APIs), `InfoStep("chat_app")` (only if LG3 says so), `InfoStep("consent")` (External, "In production", unverified, for the owner's own use), `InfoStep("client")` (Desktop app, download the JSON);
  2. `FormStep("account", inputs=(account select work/private, email text, client_json textarea with upload), submit=…)` (validates the JSON, writes `paths.google_client_file(account)` with mode 600, sets `accounts.<account>.email`);
  3. `ChooseStep("features", multiple=True, apply=…)` (calendar, chat, tasks; on → `<feature>: {…, account: <account>}`; off where it used this account → removed);
  4. `OAuthStep("consent")` (`Flow.from_client_secrets_file(client file, scopes=required_scopes(draft, account), redirect_uri=…, autogenerate_code_verifier=True)`, `authorization_url(access_type="offline", prompt="consent", login_hint=email, state=state)`; `finish`: `fetch_token(code=…)` in a thread, `check_consent`, `write_token_file`);
  5. `SaveStep("save")`.

**Acceptance tests:** client JSON cases; file mode 600; scopes from the chosen features; consent problems (no refresh token, missing scopes, other email, denied); the token file written; tokens and the client secret never in logs, responses or messages (`SEKRET` marker); `tests/modules/google/test_login.py` output unchanged.

**Deep review probes:** the code and tokens in logs; the client file's mode; a replayed callback; a consent for another email.

**Manual walkthrough (user, separate instance, real Google account):** the info steps, client JSON upload, features, consent in the browser and back to the panel logged in, save, restart by hand, status card ✔ for the account and topics.

- [ ] Live checks LG1–LG3; record; commit `docs(settings): live check results (S17)`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): Google wizard with the user's own OAuth client`

### Task S18: Claude wizard (#53)

**Files:**
- Create: `src/zerknij/modules/claude/setup.py`; `tests/modules/claude/test_setup.py`
- Modify: `modules/claude/__init__.py` (`setup=`, `setup_state=` the sessions source), `modules/claude/sessions.py` (`ClaudeSessionsSource.last_hook_at`), catalogs, `test_manifest.py`, `test_sessions.py`, `docs/setup.md`

**Interfaces:**
1. `CheckStep("check")`: lines from `check_claude_usage` and `check_ccusage` with the draft config; a ✘ line's hint points at the `claude` form.
2. `ActionStep("hooks")`: as `zerknij claude-hooks install` (`hooks.install(paths.claude_settings_file(), paths.claude_hook_script(), token_file=paths.api_token_file(), url=hooks.hook_url(ctx.client_url), now=ctx.clock.now())`); lines for added events or "already installed", the backup path, a `HooksError` text.
3. `WaitStep("first_event")`: done when `last_hook_at` is at or after `inputs.started_at`.

**Acceptance tests:** check lines ✔/✘ with fakes (`claude.ccusage_command` pointing at a fake, as the project rule says); hooks installed into a `tmp_path` settings file; `last_hook_at` set by a hook POST; the wait.

**Manual walkthrough (user, separate instance, the real `~/.claude`):** check, install (the instance's own hook script, next to the service's), a prompt in Claude Code completes the wait; afterwards the user removes the instance's entries with `uv run zerknij claude-hooks uninstall` in the instance's environment.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): Claude wizard`

### Task S19: Codex wizard (#53; after the Codex plan's F1)

**Conversion first (merge rules):** the Codex module's checks (`codex: program`, `codex: limity`, `codex: hooki`, `codex: zaufanie hooków`, `codex: demon`) and its `codex_command` validator get codes, the manifest `package=__name__`, catalogs with labels and help; goldens for those lines recorded from the incoming code first and unchanged after.

**Files:**
- Create: `src/zerknij/modules/codex/setup.py`; `tests/modules/codex/test_setup.py`
- Modify: `modules/codex/__init__.py`, `checks.py`, `config.py`, catalogs, `test_manifest.py`, `test_checks.py`, `docs/setup.md`

**Interfaces:**
1. `FormStep("command", fields=("codex_command",))`.
2. `CheckStep("check")`: the `codex: program` and `codex: limity` lines with the draft config.
3. `ActionStep("hooks")`: D5's `hooks.install(...)`; lines as `codex-hooks install` prints, including both trust lines.
4. `InfoStep("trust")`: body `codex.setup.trust.body` = "wpisz /hooks w Codexie i zaakceptuj" / "type /hooks in Codex and accept".
5. `WaitStep("trusted")`: done when the `codex: zaufanie hooków` line is ✔.
6. `SaveStep("save")`.

**Acceptance tests:** with `tests/helpers/fake_codex.py` scenarios (`success`, `hooks_untrusted`, `hooks_trusted`, `not_logged_in`): check lines, hooks into a `tmp_path` `CODEX_HOME`, the wait until trusted, save.

**Manual walkthrough (user, separate instance, the real `~/.codex`):** the command form, check, install, `/hooks` in Codex, the wait completes, save, restart by hand; the user decides whether to remove the instance's hooks afterwards (`codex-hooks uninstall` in the instance's environment).

- [ ] Merge `main` (with the Codex plan) and convert; full check green
- [ ] Commit `feat(codex): check and validation codes`
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): Codex wizard`

### Task S20: Discord and mail wizards (#53; Q1)

**Files:**
- Create: `src/zerknij/modules/discord/setup.py`, `modules/mail/setup.py`; tests `tests/modules/discord/test_setup.py`, `tests/modules/mail/test_setup.py`
- Modify: `modules/discord/__init__.py`, `modules/mail/__init__.py` (`setup=`, `setup_state=` the hub), `modules/mail/config.py` (`accounts` may be empty, default `[]`, per Q1), catalogs, `test_manifest.py`, `tests/modules/mail/test_config.py`, `docs/setup.md`

**Interfaces:**
- Discord: `CheckStep("running")` (the `check_discord` line), `SaveStep("save")`.
- Mail:
  1. `SaveStep("enable")` (writes `mail: {accounts: []}` when absent, otherwise keeps the section);
  2. `WaitStep("connected")` (the hub's `connected`; a disabled module gives its reason as the line);
  3. `ChooseStep("accounts", multiple=True, apply=…)` (options: the addresses `MailHub.mail_state()` reports; configured ones preselected; new entries `{email, label: email, webmail: "gmail"}` for `gmail.com` and `googlemail.com`, otherwise `{url: ""}`);
  4. `FormStep("details", fields=("accounts",))` (labels and webmail);
  5. `SaveStep("save")`.

**Acceptance tests:** the module runs with no accounts (topic ok, count 0) and the S2 goldens are unchanged; options from a fake hub; apply keeps configured entries; an empty webmail URL fails at the save with its path pointing at `details`; Discord lines with `FakeNotifications`.

**Manual walkthrough (user, separate instance):** Discord running → ✔ → save; mail: the add-on's options pointed at the instance (address `ws://127.0.0.1:18765`, the instance's token from `cat` by the user) → wait completes → choose → details → save; afterwards the add-on's options back to the service.

- [ ] Confirm Q1 with the user
- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): Discord and mail wizards`

### Task S21: Extension, add-on and board wizards (#54)

**Files:**
- Create: `src/zerknij/api/setup_steps.py`, `src/zerknij/modules/browser/setup.py`, `modules/mail/xpi.py`; tests `tests/api/test_setup_steps.py`, `tests/modules/browser/test_setup.py`, `tests/modules/mail/test_xpi.py`, `tests/settings/test_core_setup.py`
- Modify: `modules/browser/__init__.py` (`setup=`, `setup_state=` the hub), `modules/mail/setup.py` (the add-on steps first), `settings/core_setup.py` (`display_usb`), `src/zerknij/paths.py` (`extensions_dir()`), `platform/serial.py` (`AccessRule`, `SerialPorts.access_rule()`), `platform/linux/serial.py` (`UDEV_RULE`, `UDEV_RULE_FILE`), catalogs, `tests/platform/linux/test_serial*.py`, `docs/setup.md`

**Interfaces:**
- `api/setup_steps.py`: `show_api_token(ctx) -> StepOutcome` (one `CopyValue` with `secret=True`; never logged; note 9).
- `paths.extensions_dir()` (`daemon/extensions` of the checkout the package runs from).
- `mail/xpi.py`: `build_xpi(source_dir, target) -> Path` (zip of `extensions/thunderbird`, sorted names, fixed timestamps, mode 0644; into `paths.state_dir() / "zerknij-thunderbird.xpi"`).
- `AccessRule(present: bool, command: str)`; `SerialPorts.access_rule() -> AccessRule | None` (None: no rule needed on this platform). Linux: present when a rules file has a line with `303a`, `ID_MM_DEVICE_IGNORE` and `uaccess`; the command writes `UDEV_RULE` (the line from `docs/setup.md`) to `/etc/udev/rules.d/70-zerknij-esp.rules` with `sudo tee`, then `sudo udevadm control --reload-rules && sudo udevadm trigger`.
- Browser wizard: `InfoStep("load", values=…)` (the `extensions/chrome` directory with "Kopiuj"; chrome://extensions or edge://extensions → Developer mode → Load unpacked), `ActionStep("token", show_api_token)` (button "Pokaż token"), `WaitStep("connected")`.
- Mail wizard, prepended: `InfoStep("install", values=…)` (the XPI path with "Kopiuj"; Add-ons and Themes → gear → Install Add-on From File…), `ActionStep("token", show_api_token)`.
- Core `display_usb` wizard: `CheckStep("udev")` (`access_rule()`: present ✔; missing ✘ with the hint and the command as a `CopyValue`; `None` ✔ `display_usb.check.no_rule_needed`), `WaitStep("board")` (`health.display_usb.state == "connected"`, the line with port and firmware like the doctor's; `display_usb.enabled: false` → a line pointing at the Rdzeń card).

**Panel texts:** `wizard.show_token` "Pokaż token" / "Show token".

**Acceptance tests:** the token only to the cookie session and never in logs; the XPI is byte-identical across two builds and holds `manifest.json`; the extension directory exists; the hub waits; `access_rule` with rule-directory fixtures (present, missing, unreadable); `UDEV_RULE` equals the line in `docs/setup.md`; the board wait from `health` states.

**Manual walkthrough (user):** Chrome extension (options temporarily on the instance), Thunderbird add-on from the XPI, then mail as in S20; the board: with the user's OK stop the service, run the instance with `display_usb.enabled: true`, the udev check (✔ on pc30, where the rule exists), plug the board, the wait completes; start the service again.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings): extension, add-on and board wizards`

### Task S22: Macro icon SVGs from a deterministic generator

How the display draws the icons today: `display/tools/gen-fonts.sh` downloads Material Symbols Rounded (variable font and `.codepoints`) at commit `737e3324305806514d7909874fa1818ae1808232` into `display/assets-src/` (not in git) and converts the glyphs with `lv_font_conv` 1.5.2 at the font's default instance; `display/assets-src/LICENSES.md` records the source. All 53 names in `protocol/macro_icons.json` are in that `.codepoints` file. The panel's SVGs come from the same font file.

**Files:**
- Create: `display/tools/gen_macro_icon_svgs.py`, `daemon/src/zerknij/settings_ui/icons/<name>.svg` (53), `daemon/tests/settings/test_icons.py`
- Modify: `daemon/src/zerknij/settings_ui/LICENSES.md` (a Material Symbols Rounded entry: Apache-2.0, the commit, "paths generated from the font by `display/tools/gen_macro_icon_svgs.py`")

**Requirements (the tool):**
- Run from `display/`: `uv run --no-project --with fonttools==4.61.1 tools/gen_macro_icon_svgs.py`.
- Inputs: `../daemon/protocol/macro_icons.json` (`icons`); `assets-src/MaterialSymbolsRounded[FILL,GRAD,opsz,wght].ttf` and `.codepoints`, downloaded by the tool from gen-fonts.sh's `MS_BASE` when missing, verified by sha256: font `95b24392bb49efd1bc3e92cff4e2452ad094461bab7c97e7d8723fab97e330ca`, codepoints `225bd09137103cb7746bc93dc08d08764c9f0c3bd04f4b958d4a3c3c19432dd6`.
- The variable font instanced at the `fvar` default of every axis, as `lv_font_conv` draws the display's glyphs; the glyph found through the codepoints file.
- One file per icon: `<svg xmlns="http://www.w3.org/2000/svg" viewBox="…" fill="currentColor"><path d="…"/></svg>` and a newline; the viewBox is the glyph's em box (x from 0 to the advance, one em above the baseline, y negated), the tool asserts the outline lies inside it; coordinates rounded to two decimals; no metadata. Stale files in `icons/` are removed.
- Deterministic: two runs give identical bytes.

**Acceptance tests (`test_icons.py`):** `test_one_svg_per_macro_icon`, `test_svgs_are_a_single_current_color_path`, `test_no_scripts_or_external_references`.

- [ ] Write the tool; run it twice and compare `sha256sum` of `icons/`
- [ ] Tests, full check green
- [ ] Look at five icons next to the display's snapshot glyphs (`display/tests/snapshots/`)
- [ ] Commit `feat(settings-ui): macro icons as SVG from the display's icon font`

### Task S23: Macro editor (#55)

**Files:**
- Create: `src/zerknij/settings_ui/lib/macro_ops.js`, `lib/macro_look.js`, `ui/macros_page.js`, `ui/macro_form.js`; `tests/settings_ui/macro_ops.test.js`, `tests/settings/test_macro_look.py`
- Modify: `settings_ui/app.js`, `style.css`, core catalog (`panel.macros.*`)

**Interfaces:**
- `macro_ops.js` (pure):
  - `moveMacro(section, index, delta)`;
  - `addMacro(section, {id, label})` (id per `macro_look.id_pattern`, not a built-in id, unique);
  - `deleteMacro(section, id)` (also from `board.favorites`, note 26);
  - `updateMacro(section, id, changes)` (changing `id` throws);
  - `addStep(macro, kind)`, `moveStep`, `deleteStep`, `stepKind(step)`;
  - `setFavorites(section, ids)` (at most `favorites_max`, known or built-in ids, unique, in order);
  - `serializeSection(section)` (steps as `{kind: fields}`, empty optional fields left out).
- `macro_look.js`: `MACRO_COLOR_HEX` for the nine `MACRO_COLORS`, values equal to the display's (`display/src/ui/ds_macro_look.c` `COLORS` → `display/src/ui/ds_theme.h`).

**Requirements:**
- The "Makra" page: rows with icon, colour and label; up/down, edit, delete (with confirmation), add.
- The `macros.standup` form (generic) and the favourites editor.
- The macro form: `id` editable only when new; label; an icon grid of the 53 SVGs shown in the chosen colour; colour swatches; steps with up/down, add (one of the six `STEP_KINDS`), delete.
- Each step kind's form from `describeSection` (its tagged-union variant); `launch.env` as key/value rows; the `action` step's name chosen from `schema.actions` and its parameters from that action's `params_schema`.
- Save through `PUT config` with errors mapped to rows and steps.

**Panel texts:**

| Key | pl | en |
|---|---|---|
| `panel.macros.add` | Dodaj makro | Add macro |
| `panel.macros.edit` / `panel.macros.delete` | Edytuj / Usuń | Edit / Delete |
| `panel.macros.delete_confirm` | Usunąć makro {label}? | Delete the macro {label}? |
| `panel.macros.up` / `panel.macros.down` | W górę / W dół | Up / Down |
| `panel.macros.favorites` | Ulubione na ekranie (najwyżej {max}) | Favourites on the display (at most {max}) |
| `panel.macros.add_step` | Dodaj krok | Add step |
| `panel.macros.id_fixed` | Id ustala się przy tworzeniu makra; ulubione odwołują się do niego. | The id is set when the macro is created; favourites refer to it. |
| `panel.macros.icon` / `panel.macros.color` | Ikona / Kolor | Icon / Colour |

**Acceptance tests:** `macro_ops.test.js`: reorder macros and steps; add (id rules); delete (with a favourite); id immutable; favourites limit, order and unknown ids; serialization round trip for every step kind. `test_macro_look.py`: `test_colors_match_the_macros_module_and_the_display`, `test_icons_match_macro_icons_json`.

**Manual walkthrough (user, separate instance):** edit a macro (label, icon, colour, reorder steps, add a `wait` step), add one with an `action` step, set favourites, save, restart by hand; `uv run zerknij ui` in the instance's environment → the macro board runs the edited macro.

- [ ] Tests first, red
- [ ] Implement, full check green
- [ ] Manual walkthrough; fixes
- [ ] Commit `feat(settings-ui): macro editor`

### Task S24: Windows reconciliation (Latitude/Windows)

**Placement:** case A (the Windows plan merged into `main` before S25): on `feat/settings` before S25. Case B (S25 first): on `feat/windows-settings` from `feat/windows` after W7, W8 and W12, with `main` merged in, merged back into `feat/windows` before W18.

**Live check (first step, user present; a probe task `ZerknijRestartProbe` registered by a scratch script and deleted afterwards):**

| # | Check | Expected | Fallback |
|---|---|---|---|
| LR1 | A detached helper (`DETACHED_PROCESS`, `CREATE_NEW_PROCESS_GROUP` and, per W12's LL2, `CREATE_BREAKAWAY_FROM_JOB`) started by the task's process survives that process's exit with code 0 | survives | ask |
| LR2 | After the task's process exits, the helper's `Run()` on the task starts a new instance (`MultipleInstances` IgnoreNew does not block it) | new instance | ask |
| LR3 | Four such restarts in a row, then "End task" in Task Manager: Task Scheduler still restarts after the failure within about a minute; History shows exit code 0 for the four | restarted (budget untouched) | ask |
| LR4 | Which signal identifies the task's own process: `IRunningTask.EnginePID` equal to the daemon's PID, else the parent process being the Task Scheduler host | one of them holds | ask |

**Files:** `daemon/src/zerknij/platform/windows/service.py`, `platform/windows/service_logic.py`, `platform/windows/restart_helper.py` (runnable with `-m`), `platform/windows/serial.py`, tests next to W7's and W8's; the panel's private writes; catalogs; the Windows `diagnose` lines and validators added by the Windows plan.

**Requirements:**
- `WindowsServiceInstaller.restart()` starts `pythonw.exe -X utf8 -m zerknij.platform.windows.restart_helper <pid>` (detached per LR1), which waits for that PID to exit and runs the task (per LR2); returns `"self"` (the daemon then exits with code 0).
- `WindowsServiceInstaller.runs_this_process()` per LR4.
- `WindowsSerialPorts.access_rule()` returns `None`.
- The Windows plan's `Check(name, ok, detail)` lines and `ValueError` validators converted to codes, with goldens recorded first.
- The panel's private files through `PrivateFiles` (W3's `restrict`, `apply_mode`, `is_private`); W3's boundary rule green.

**Acceptance tests:** `test_service_logic.py` and `test_service.py` additions: `test_restart_spawns_detached_helper_and_returns_self`, `test_runs_this_process_per_lr4`, `test_helper_runs_task_after_pid_exit` (fakes); `test_access_rule_none_on_windows`; Linux tests unchanged; both CI workflows green.

**Windows walkthrough (user, Latitude):** `zerknij settings` opens the browser; save → "Uruchamianie ponowne…" → back; language switch; the Chrome/Edge extension wizard with edge://extensions; the Thunderbird add-on wizard; the board wizard (no udev step); the macro editor; Discord shows the loader's reason (#46).

- [ ] Live check LR1–LR4 with the user; record; commit `docs(settings): live check results (S24)`
- [ ] Tests first, red
- [ ] Implement, full check green, both workflows green
- [ ] Windows walkthrough; fixes
- [ ] Commit `feat(platform): settings panel restart and codes on Windows`

### Task S25: Merge and verify

- [ ] If the Codex plan's F1 is not on `main` and S19 is not done, ask Q2.
- [ ] Merge `main` into `feat/settings` (merge rules for anything that arrived), full check green; `git merge --ff-only feat/settings` on `main`, push; both CI workflows green on `main` (`gh run watch`).
- [ ] On pc30: `uv sync` in the main checkout, `systemctl --user restart zerknij`; `uv run zerknij doctor` gives the same lines as before the merge (the goldens' promise on real data).
- [ ] `uv run zerknij settings` walkthrough with the user: login; the status cards ("Sprawdź teraz"); a form save → "Uruchamianie ponowne…" → back on the real service; a hand edit while the panel is open → `config_changed`; the language switch to English and back; a macro edited and run from the board. Add a "Settings panel" section to `docs/verification.md` with these steps and the result.
- [ ] Close #49–#56, then #48, in GitHub Project "Road to public" (user `Dudeldel`, project 2) with `gh api graphql` (`gh project` is unavailable):
  - query `user(login: "Dudeldel") { projectV2(number: 2) { id field(name: "Status") { … on ProjectV2SingleSelectField { id options { id name } } } } }` for the project id, the Status field id and the "Done" option id;
  - for each issue: `repository(owner: "Dudeldel", name: "zerknij") { issue(number: N) { projectItems(first: 10) { nodes { id project { number } } } } }` for the item id in project 2;
  - mutation `updateProjectV2ItemFieldValue(input: {projectId, itemId, fieldId, value: {singleSelectOptionId}})` with the "Done" option;
  - `gh issue close N` with a one-line comment naming the merge commit.
  - In case of Q2's "S19 follows", leave #53 and #48 open with a comment saying why.
- [ ] Tell the user what the Latitude needs: `git pull`, `uv sync`, service restart; S24 when the Windows plan runs (case B).

---

## Live check results

Filled by S8, S16, S17 and S24 (date, machine, result, fallback chosen).

| # | Task | Result | Fallback used |
|---|---|---|---|
| L1a–L1c | S8 | 2026-10-21, pc30 (Ubuntu 22.04, systemd 249), transient unit `zerknij-restart-probe` running `python3 -I`. L1a: `systemctl --user --no-block restart` from inside the unit restarts it (new `MainPID` about 15 ms later); the old process is stopped within milliseconds of the call, so anything after it may never run. L1b: `MainPID` read inside the unit equals the process's own PID on every run (`INVOCATION_ID` also matches). L1c: the sixth start within 10 s fails with `start-limit-hit` (default burst 5 per 10 s), the unit stays `failed`. | L1a, L1b: none. L1c: asked; the user chose `StartLimitIntervalSec=0` in `[Unit]` of the unit template (crash restarts are already spaced by `RestartSec=3`). |
| LW1 | S16 | 2026-10-22, pc30. Both requests 200 without an API key; top-level keys `generationtime_ms`, `results`. `language=pl`: 3 results (Warszawa in Poland, Ukraine, Ohio); `language=en`: 1 result (the Ohio one: the name is matched against the names in the requested language, so the search language must follow the panel's language). `results[0]` keys: `name`, `latitude`, `longitude`, `country`, `admin1` (plus `id`, `elevation`, `feature_code`, `country_code`, `country_id`, `admin1_id`, `admin2`, `admin2_id`, `timezone`, and in some results `admin3`, `admin3_id`, `population`). `admin1` and `country` were present in all 4 results, but key sets differ between results, so the wizard treats `admin1`/`country` as optional. | none |
| LA1, LA2 | S16 | 2026-10-23, pc30: no probe; scopes given by the user. Jira: a token with scopes `read:jira-work`, `read:jira-user`, `write:jira-work`, which works only through the gateway `https://api.atlassian.com/ex/jira/<cloudId>` (cloud id from `GET https://<site>/_edge/tenant_info`, key `cloudId`); a classic token keeps working against the site. Bitbucket: a token with scopes `read:user:bitbucket`, `read:repository:bitbucket`, `read:pullrequest:bitbucket`. | none: `jira_check` detects the base (the gateway first; on 401/403 the site, with `api_base` removed) |
| LG1–LG3 | S17 | 2026-10-26, pc30: a scratch GCP project, consent screen External, a "Desktop app" client, a private Gmail account (a test user while in Testing); a probe outside the daemon (`google_auth_oauthlib` `Flow`, PKCE, `access_type=offline`, `prompt=consent`) listening on `127.0.0.1:18765`, all scopes of the three features. LG1: Testing gives a refresh token with `refresh_token_expires_in` 604799 (7 days); In production (unverified, "Publish app") a refresh token without `refresh_token_expires_in`. LG2: the Desktop client accepts `http://127.0.0.1:18765/settings/oauth/callback` (the redirect came back to that path with `code`, `state`, `scope`, `iss`, `authuser`, `prompt`; `state` matched). LG3: In production the consent shows "Google hasn't verified this app" → "Advanced" → "Go to … (unsafe)", then the scope list; all 9 scopes granted in both runs. Chat `spaces.list` answered 200 without the Chat API "Configuration" page filled, but on a private account without Chat; `docs/setup.md` (M3, a Workspace account) records HTTP 404 without the Chat app, so this does not settle it for Workspace. Calendar `calendarList` 200. | none: the wizard asks for "In production" ("Internal" enough in a Workspace organization's project); a `chat_app` info step for the chat on a Workspace account |
| LR1–LR4 | S24 | 2026-11-01, Latitude (Windows 11 Enterprise 24H2), run by the agent: a task `ZerknijRestartProbe` with the Zerknij task's settings (W7: registration trigger repeated every minute, IgnoreNew, `RestartCount` 3, interactive token, standard rights) running a probe under the venv's `pythonw.exe`, deleted afterwards. LR1: a helper started with `DETACHED_PROCESS \| CREATE_NEW_PROCESS_GROUP \| CREATE_BREAKAWAY_FROM_JOB` (accepted: breakaway is allowed) outlived the task's process exiting with code 0. LR2: after the process and its parent exited, `IRegisteredTask.Run(None)` on the `Ready` task started a new instance within about 0.3 s. LR3: four such restarts in a row (exit 0, last result 0 each), then the fifth killed with `taskkill /F`: the per-minute repetition started a new instance 39 s later. LR4: `IRunningTask.EnginePID` is the venv's `pythonw.exe` launcher, the **parent** of the process that runs Python (its own parent is `svchost.exe`); `runs_this_process()` therefore matches the running `Zerknij` task's `EnginePID` against the daemon's pid and its parent's. | none |
