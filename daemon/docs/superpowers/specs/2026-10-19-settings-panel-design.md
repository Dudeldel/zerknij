# Settings panel (M2) — design

Issues: #48 (epic), #49 (spec: settings panel), #50 (forms from module schemas), #51 (module status), #52–#54 (wizards), #55 (macro editor), #56 (Google OAuth strategy).

## Goal

A clickable settings panel served by the daemon replaces editing YAML by hand. Every module is configurable, and every connection is set up step by step. It is translatable from the start, in Polish and English, and works the same on Linux and Windows.

## Decisions (user, 2026-10-19)

1. Scope: the whole block (#48–#56) in one spec.
2. Technology: no build step. ES modules in the browser, with Preact + htm pinned and vendored in the repo.
3. Applying changes: the daemon restarts after every save.
4. YAML stays the source of truth. The panel rewrites `config.yaml` and `secrets.yaml` as plain YAML (comments are not kept).
5. Access: `zerknij settings` exchanges a one-time code for a session cookie, on 127.0.0.1 only.
6. Wizards: declarative steps in the module manifest (`setup` slot), with Python handlers in the module. Contributors write no JS.
7. Translations: the language is `ui.language` in the config. The core and each module carry their own catalogs.
8. Google OAuth (#56): each user brings their own OAuth client, and the wizard guides them through creating it.
9. Library: Preact + htm.
10. Doctor checks return a code and parameters, and the text comes from a catalog.
11. Macro editor ordering: up and down buttons.

## Architecture

### Serving and access

- **Static files.** The daemon serves the panel under `/settings/` from `src/zerknij/settings_ui/`, which ships inside the Python package, so it needs no `ui.dir`. Preact and htm sit pinned in `settings_ui/vendor/`, with their licences recorded in `LICENSES.md`.
- **Opening the panel.** `zerknij settings` asks the running daemon for a one-time code (valid 60 s, single use) and opens the browser at `http://127.0.0.1:<port>/settings/login?code=…`.
- **The session cookie.**
  - The daemon exchanges the code for a session cookie (`HttpOnly`, `SameSite=Strict`, `Path=/`, valid 12 h) and redirects to `/settings/`.
  - The cookie is signed with a key stored in the state directory (protected by `PrivateFiles`), so it survives daemon restarts.
  - The API token never reaches the browser.
- **API protection.** `/api/v1/settings/*` accepts only that cookie and requires an `Origin` header matching the daemon's own origin.

### API

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/settings/code` (API token) | One-time login code for `zerknij settings` |
| `GET /settings/login?code=` | Exchanges the code for the cookie and redirects |
| `GET /api/v1/settings/schema` | Every section, with: its JSON Schema from the pydantic model, `enabled`/`default_enabled`, which fields are secrets, the wizard description, and the catalog for the current language |
| `GET /api/v1/settings/config` | Current section values. Secrets appear only as `set` or `unset` and are never sent |
| `POST /api/v1/settings/validate` | Validates sections without saving. Errors come as a list of `{path, code, params}` |
| `PUT /api/v1/settings/config` | Saves the config: validate everything, write atomically, restart |
| `GET` / `POST /api/v1/settings/status` | Last doctor results per module / run the checks now |
| `POST /api/v1/settings/setup/<module>/<step>` | Wizard step handlers |
| `GET /settings/oauth/callback` | OAuth redirect target for the `oauth` wizard step |

### Saving and restarting

**YAML stays the source of truth.**
- The panel reads both files on every load, so hand edits keep working.
- A save rewrites both files with PyYAML, as the daemon does today: write a temporary file, then rename it. The permissions come from `PrivateFiles`.
- Before each save, one copy of each file is kept as `config.yaml.bak-panel` and `secrets.yaml.bak-panel`, overwritten every time and protected by `PrivateFiles`.

**Secret fields are write-only.** An empty value means "unchanged", and a separate "Usuń" button removes the secret.

**Restart after the save:**
- The daemon calls `ServiceInstaller.restart()`, a new method: on Linux `systemctl --user restart zerknij.service`; on Windows the mechanism from the Windows plan, which must not consume the Task Scheduler failure-restart budget and is checked live.
- When the daemon does not run as a service (`uv run zerknij run`), the panel shows "Zapisano. Uruchom daemona ponownie".
- The panel shows "Uruchamianie ponowne…", polls `GET /api/v1/settings/schema` until the daemon answers, then reloads.
- Wizard state is kept in `sessionStorage`, so a wizard resumes at the step after its save.

## Forms from module schemas (#50)

**Shapes.** The panel renders a section's form from its JSON Schema. Supported shapes:
- `str`, including URL, path and regex fields, which are validated on the server;
- `int` and `float` with bounds;
- `bool`, and `Literal`/enum;
- lists of scalars;
- lists of objects, with add, remove, and up/down ordering;
- nested models;
- `SecretStr` (write-only);
- tagged unions written in YAML as `{kind: {fields}}`, which the macro steps use.

**Contract test.** Every built-in section schema must render entirely from these shapes. A new module outside them fails the test. The module guide (`daemon/docs/modules.md`) and the template list the shapes. The only exception is `macros`, which has its own editor.

**Module switch:**
- Turning a module off writes `enabled: false`.
- Turning on a module that has no section creates the section with its defaults. When the model has required fields, or the module has a wizard, the wizard opens instead.

**Validation errors** appear next to their fields, from the pydantic error code and its parameters, rendered through the catalog. Custom validators raise `PydanticCustomError(code, message, params)` instead of `ValueError`: the panel translates the code, and the CLI keeps today's Polish message.

## Translations

- **Language.** New core key `ui.language` (`pl` or `en`, default `pl`). The panel's language switch saves it and restarts, like any other change.
- **Catalogs** are JSON files with flat keys:
  - core: `src/zerknij/i18n/{pl,en}.json`, holding the panel texts, the pydantic error codes, the core checks and the loader's disable reasons;
  - module: `modules/<id>/i18n/{pl,en}.json`, holding the module name, a label and help text for every section field, check texts and hints, and the wizard texts.
- **Tests:**
  - both languages have the same keys;
  - every field of every section model has a label;
  - every check code and every disable reason has a text.
- **Template and guide.** The module template gets catalogs, and the guide gets a section on them.

## Module status (#51)

- **Structured checks.** `Check` becomes `name`, `ok`, `code`, `params`, plus an optional `hint_code` and `hint_params`. Text comes from the catalog.
- **CLI output.** `zerknij doctor` renders Polish, and its output stays byte-identical to today's, pinned by golden outputs recorded before the migration.
- **Migration.** Every core and module check moves to codes, module by module. The loader's disable reasons (no section, `enabled: false`, missing capability, missing service) get codes too.
- **The status card.** Each module has a card in the panel with:
  - enabled, or disabled with its reason;
  - each check as ✔/✘ with its fix hint;
  - the wizard button.
- **Running checks.** The daemon runs them on demand (`POST /api/v1/settings/status`) and keeps the last result in memory with its time, because network checks take seconds.

## Wizards (#52–#54, #56)

`Module.setup` (the slot reserved in M1) becomes `SetupSpec(steps=(…))`. Handlers are async functions in `modules/<id>/setup.py` that receive a `SetupContext`: the draft section, the HTTP client factory, the platform and the services.

| Step | Behaviour |
|---|---|
| `info` | Catalog text, links, and values with a "Kopiuj" button (paths, commands) |
| `form` | Chosen section or secret fields, rendered as in the forms |
| `check` | A handler tests a connection and returns ok, or an error code with a hint |
| `choose` | A handler returns options (single or multiple); the choice goes into a field |
| `oauth` | A handler returns the authorization URL; the daemon receives the redirect at `/settings/oauth/callback` and stores the token |
| `action` | A button with a side effect, e.g. installing hooks |
| `save` | Saves the draft and restarts; the wizard resumes at the next step |
| `wait` | The panel polls a handler until its condition holds (extension connected, board connected, hooks trusted) |

A wizard builds a draft section until a `save` step. A `save` step in the middle is needed where later steps require the module to be running (e.g. an extension hub).

**Wizards per module:**
- **Weather:**
  1. location search through Open-Meteo geocoding;
  2. `choose`;
  3. `save`.
- **Atlassian:**
  1. Jira: site, e-mail and token;
  2. `check`;
  3. `choose` of statuses;
  4. Bitbucket: credentials;
  5. `check`;
  6. `choose` of repositories;
  7. `save`.
- **Google (#56, the user's own OAuth client):**
  1. `info` steps through creating a GCP project, enabling the Calendar, Chat and Tasks APIs, the consent screen, and a "Desktop app" client;
  2. `form` to paste or upload the client JSON;
  3. `oauth`;
  4. `choose` of features;
  5. `save`.

  The plan checks the token lifetime of an app left in "Testing" (7-day refresh tokens). The wizard tells the user to set it to "In production", unverified, for the owner's own use.
- **Claude:**
  1. `check` of the credentials and of `ccusage`;
  2. `action` to install the hooks;
  3. `wait` for the first hook event.
- **Codex:**
  1. `check` of the `codex` program and the limits;
  2. `action` to install the hooks;
  3. `info` "wpisz /hooks w Codexie i zaakceptuj";
  4. `wait` for trust, read through `hooks/list`.
- **Discord:** `check` that Discord runs. On Windows this follows the outcome of #46.
- **Mail:**
  1. `choose` from the accounts the Thunderbird add-on reports;
  2. `save`.
- **Chrome/Edge extension (#54):**
  1. `info` with the extension directory (with "Kopiuj") and the "Load unpacked" steps;
  2. a "Pokaż token" button with "Kopiuj";
  3. `wait` for the connection.
- **Thunderbird add-on:** the same, with the XPI file.
- **ESP board:**
  1. on Linux, `check` of the udev rule; when it is missing, the command to run with `sudo`, with "Kopiuj";
  2. `wait` for the board to connect.
- **No wizard:** `system`, `mic` and `media` (default-enabled; form only), and `macros` (editor).

## Macro editor (#55)

**Page "Makra":**
- the macro list (label, icon, colour) with up/down, add, delete (with confirmation) and edit;
- the built-in standup with its own `standup` section form;
- the favourites on the board: which macros, in what order, at most `FAVORITES_MAX`.

**Editing a macro:**
- **`id`:** entered only when the macro is created, then immutable, because favourites refer to it.
- **Label.**
- **Icon:** picked from a grid of the icons in `protocol/macro_icons.json`. The panel gets them as SVGs produced deterministically by a tool and committed, like other assets.
- **Colour:** picked from the `MACRO_COLORS` swatches.
- **Steps:** a list with up/down, add (pick the kind) and delete.
  - Each kind's form (`launch`, `tab_group`, `browser_tabs`, `terminal`, `action`, `wait`) comes from the generic form generator, using its tagged-union shape.
  - An `action` step picks from the registered actions.

## Testing

Python:
- **Login:** code expiry and single use, the cookie, the `Origin` check.
- **Schema:** the export, plus the renderability contract test for every built-in section.
- **Validation:** error codes for built-in and custom validators.
- **Saving:** the atomic save with backups.
- **Secrets:** write-only semantics; a secret's value is in no API response.
- **Restart:** through a fake `ServiceInstaller`.
- **Catalogs:** key parity, plus a label for every field and a text for every code.
- **Doctor:** byte-identical CLI output against the golden outputs.
- **Wizards:** every module's step handlers, with respx and fakes.

JS (`node --test`, pure logic without a DOM):
- schema to form description;
- error-to-field mapping;
- the wizard state machine, including resuming after a restart;
- macro editor operations: reorder, add, delete, step serialisation.

Manual, on pc30:
- every wizard in a browser;
- switching the language;
- editing a macro and running it from the board.

Windows gets the same pass when the Windows plan runs.

## Order of work

1. **Foundation:**
   - the i18n infrastructure and catalogs;
   - check codes with the doctor migration (golden outputs first);
   - custom validator codes;
   - `ServiceInstaller.restart()`.
2. **Server and access:** the panel API, login code and cookie, serving `/settings/`.
3. **Forms:** the generator and the module switches.
4. **Module status.**
5. **Wizards:**
   1. the format and engine;
   2. weather and Atlassian;
   3. Google;
   4. Claude and Codex;
   5. Discord and mail;
   6. extensions and the board.
6. **Macro editor.**
