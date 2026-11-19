# Layout editor — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A "Układ" page in the settings panel where the user builds the display's screens from static tiles (drag, resize, options, screens, bar counters); saving it reloads the screens on the board and the web display without a daemon restart.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-16-layout-editor-design.md` (decisions 1–4, not reopened here), on top of the layouts spec (`2026-11-13-layouts-and-widgets-design.md`). The daemon gets a reload path (`LayoutSource.reload`, a save that changes only `layout` answers `restart: "reloaded"`) and an editor endpoint (`GET /api/v1/settings/layout`: the composed default layout and the widget catalog). The panel edits `layout` in its shared draft through a pure model (`lib/layout_draft.js`); `gridstack.js` 14.0.0 (vendored) only shows the grid and reports the user's moves. The display already rebuilds its screens and subscription on a new `layout` topic; one test pins that on a live connection.

**Tech Stack:** Python 3.12 (uv), aiohttp, pydantic, pytest, mypy strict, ruff (daemon); Preact 10 + htm without a build step, `node --test` (panel); gridstack.js 14.0.0 (MIT, vendored UMD bundle); C11, LVGL 9.6, Unity (one display test).

**How to read this plan:** as the layouts plan: no code; binding names, interfaces, requirements, named acceptance tests, files and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen texts in Polish, quoted exactly.

**Issues:** #64 (closed in F1); epic #60 closes with it.

---

## Ground rules

- **Branches.** `feat/layout-editor` from `main` after this plan's commit. Each task in `.worktrees/led-<task>` on `feat/layout-editor-<task>`, merged back into `feat/layout-editor` after its review. F1 merges into `main`. On pc30 never run `uv sync` in the main checkout (the service runs from it).
- **Full check per task.** Daemon and panel tasks: `uv run ruff check src tests tools`, `uv run ruff format --check src tests tools`, `uv run mypy src tools`, `uv run pytest -q`, the CPython 3.12.3 run (`UV_PROJECT_ENVIRONMENT=<scratchpad>/venv-3123 uv sync --locked --python 3.12.3`, then `uv run --python 3.12.3 pytest -q` with the same variable), `(cd extensions && node --test)`, `(cd tests/settings_ui && node --test)`. Display task: `cmake --build build-host -j8` and `ctest --test-dir build-host --output-on-failure` free of sanitizer reports. Builds at most `-j8`.
- **Reviews.** One combined review per task; **deep review** for D1 (it decides whether a save restarts the daemon) and P2 (gridstack inside Preact: the draft must stay the only truth).
- **Tests never reach real services** (root `CLAUDE.md`: guards, fake DBus, fake network, no serial ports). A daemon started by hand for screenshots is a separate instance (`ZERKNIJ_CONFIG_DIR`, `ZERKNIJ_STATE_DIR` in a temporary directory, `api.listen: 127.0.0.1:18765`), never the service's config. Never read `~/.config/zerknij*`.
- **Vendored code is verbatim** (`settings_ui/LICENSES.md`): files copied from the npm tarball, checked against its `integrity` and their SHA-256; no edits.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines, never bare `git stash`. No features beyond the spec.

## Notes on the spec

1. **Saving is the panel's save bar.** The page edits the shared draft at `layout` (as the macros page edits its section); "Wgraj zmiany" and "Odrzuć" in the save bar save or drop it, as on every page. There is no separate "Zapisz" on the page, and no leave confirmation: the draft stays while the user moves between the panel's pages, and the save bar shows it is unsaved.
2. **"Przywróć domyślny" needs no confirmation dialog.** It removes `layout` from the draft; until "Wgraj zmiany" it is undone by "Odrzuć". The save then reloads the composed default.
3. **A generic widget without `topic` is caught by validation.** The panel's live validation (`POST /validate`, 400 ms after an edit) marks the tile with the missing field and the save is refused with the same mark; the tile's dialog shows the topic select at "— wybierz —". The save bar stays enabled, as on the other pages.
4. **Widget icons and names.** `WidgetSpec` gets `icon` (a macro icon name, table "Widget icons and names"); names are text keys: `<module id>.widget.<type>` in the owning module's catalogs, `panel.layout.widget.<type>` in the core catalogs for the core widgets.
5. **The key comes from `/config`, the rest from the editor endpoint.** `GET /api/v1/settings/layout` gives the composed default layout, the widget catalog and the bar entries; the `layout` key itself is the draft's (read from `GET /config` with the rest of the files), so the page and the save bar share one source.
6. **A malformed key.** A `layout` value without the documented structure (possible only through a hand edit while the daemon runs) shows "Klucz layout w config.yaml ma postać, której edytor nie obsługuje. Popraw go ręcznie albo przywróć układ domyślny." with only "Przywróć domyślny" enabled. A well-formed key with validation errors is edited as usual, its errors on tiles, tabs and the bar.
7. **Generic widgets with no source.** A generic widget type whose view no topic offers (today `list` and `counter`; `value` has `weather`) is greyed with "brak tematów z tym widokiem" and cannot be dragged.
8. **An unknown widget type** in the key (written by hand) is a tile with its type name and "nieznany widget": it can be moved and removed, not resized or configured.
9. **Reload compares with the running config.** A save reloads only when the secrets are not replaced and the saved config equals the config the daemon runs with except for `layout`. A save that also carries changes still waiting for a restart (e.g. from a save in `manual` mode) restarts as before.
10. **The bar never gets a duplicate** through the editor (the config accepts one).
11. **Tabs and bar chips are reordered with native HTML drag and drop**; gridstack is used only for the grid.
12. **Gridstack behaviour (14.0.0).** `column: 6`, `minRow: 4`, `maxRow: 4`, `mode: 'float'` (no packing), every tile `locked: true` (never pushed by another), resize handle at the bottom-right corner, `acceptWidgets` limited to the palette tiles (`GridStack.setupDragIn`, helper `clone`), `animate: false`. The bundle is the UMD `gridstack-all.js`, a classic script that defines `window.GridStack` (correction, K1: `window.GridStack` is the class itself, not an export object); the ES files of the package import paths without `.js` and cannot be served as modules. The library uses only CSSOM (`style.setProperty`), so the panel's CSP stays as it is.

## Binding interfaces

### Daemon

- `LayoutSource.reload(config: LayoutConfig | None) -> None` (`layout/source.py`), called on the event loop's thread. `run` publishes the resolved layout at start as today, then waits for reloads; each reload resolves the newest config and publishes the result when it differs from the last published `LayoutData`. A `resolve` failure keeps the last published layout and logs only the exception class (`layout_failed`), as at start. A reload before the first run is picked up by that run.
- `Daemon.layout_source: LayoutSource` (`app.py`), passed to the settings API as `reload_layout=self.layout_source.reload`.
- `Saved(changed: bool, config: Config | None = None, secrets_changed: bool = False)` (`settings/save.py`): with `changed`, `config` is the validated config that was written and `secrets_changed` says whether `secrets.yaml` was replaced.
- `layout_only(running: Config, saved: Config) -> bool` (`settings/restart.py`): the two configs are equal once both have `layout=None`.
- `SettingsApi(..., reload_layout: Callable[[LayoutConfig | None], None] | None = None)` (D1) and `catalog: TopicCatalog`, `topic_state: Callable[[str], TopicStatus | None]` (D2; a registered topic's status from the store, `None`: not registered). On a written save with `not secrets_changed` and `layout_only(running, saved)` and `reload_layout` set: `reload_layout(saved.layout)`, the API's running config takes the new `layout`, the answer is `{"ok": true, "restart": "reloaded"}` and no restart is scheduled (also in `manual` mode). Otherwise as today.
- `LAYOUT_PATH = "/api/v1/settings/layout"`, `GET`, behind the panel guard; body: the editor payload below. Built per request (cheap), not cached in the schema.
- `layout_to_raw(config: LayoutConfig) -> dict[str, Any]` (`layout/config.py`): the key's YAML shape (`color` only when set, `options` only when non-empty, `at` and `size` as two-element lists, a module counter as `{"counter": <topic>}`); `LayoutConfig.model_validate(layout_to_raw(c)) == c`.
- `WidgetSpec.icon: str = "dashboard"` (keyword field with a default, so the module template keeps working); every built-in widget sets its icon (table below).
- `settings/layout_editor.py`: pydantic models of the payload (`LayoutEditorPayload` and parts) and `editor_payload(catalog, modules, topic_state) -> LayoutEditorPayload`.

### Editor payload (`GET /api/v1/settings/layout`, binding for D2 and P1)

```
{
  "default": <layout_to_raw(default_layout(catalog, enabled))>,
  "grid": {"columns": 6, "rows": 4},
  "limits": {"screens": 8, "bar": 6, "name": 24},
  "widgets": [
    {
      "type": "messenger",
      "module": "browser",            # owning module id, null for a core widget
      "text_key": "browser.widget.messenger",
      "icon": "chat",
      "min": [3, 1], "max": [6, 4],
      "available": true,              # with the first value of each option
      "options": [
        {"name": "app", "text_key": "panel.layout.option.app",
         "values": [{"value": "messenger", "text_key": "panel.layout.value.messenger", "available": true},
                    {"value": "whatsapp", "text_key": "panel.layout.value.whatsapp", "available": true}],
         "default": "messenger"}       # null for `topic`: the user chooses
      ]
    }
  ],
  "bar": [
    {"entry": "mail", "text_key": "panel.layout.bar.mail", "available": true},
    {"entry": {"counter": "weather"}, "text_key": "panel.layout.bar.counter", "available": true}
  ]
}
```

- `widgets` order: by the first default placement (screens `start`, `comm`, `work`, `agents`, `system`, `music`, `macros`, then `order`), then widgets without one in catalog order, then `list`, `value`, `counter`.
- Options are enumerated from the options model: a `Literal` field lists its values; the `topic` field of `list`, `value`, `counter` lists the topics `t` with a registered `view.<t>.<type>` (value `t`, `text_key` null: the panel shows the topic name). Any other option kind is a build error (pinned by a test over the built-in catalog).
- `available`: a value is available when the widget with that value would be (resolve's rule: at least one of its topics registered and not `disabled`); a widget is available with the first value of each option, and a generic widget with no `topic` value is not.
- `bar`: the typed counters in `BAR_COUNTERS` order, then `{"counter": t}` for each `t` with a registered `view.<t>.counter`; `available` as resolve's bar rule (some topic of the entry on).
- `enabled` for the default is the store's: registered and not `disabled`, as `LayoutSource` uses.

### Panel

- Route `#/layout` (`{page: "layout"}`) in `lib/routes.js`; `errorRoute` sends every error whose path starts with `layout` there; `routePath` drops the leading `layout` on that page.
- `outcome` (`ui/api.js`) knows `restart: "reloaded"` (`{kind: "reloaded"}`); the shell treats it as `none` and `manual` (files read again) with the notice "Zapisano, ekrany przeładowane".
- `lib/layout_draft.js`, pure functions without DOM, each returning a new value (never mutating) or a refusal `{refused: <reason>}`; `catalog` is the editor payload:
  - `parseLayout(value)` → `{layout}` or `{malformed: true}` (well-formed: an object with lists `bar` and `screens`; a screen an object with a string `name`, a string `icon`, a list `widgets`; a widget an object with a string `type` and `at`, `size` lists of two integers).
  - `materialize(draftValue, catalog)`: the value to edit (the draft's `layout`, or a copy of `catalog.default` when the draft has none).
  - Widgets: `placeWidget(layout, screen, type, at, catalog)` (minimum size, each option's `default`; refusals `outside`, `overlap`), `moveWidget(layout, screen, index, at)`, `resizeWidget(layout, screen, index, size, catalog)` (refusals `outside`, `overlap`, `size`), `removeWidget`, `setOption(layout, screen, index, name, value)`.
  - Screens: `addScreen(layout, nameFor)` (`nameFor(n)` renders `panel.layout.screen_new`; the lowest `n` whose name no screen has, icon `dashboard`, no color, no widgets; refusal `screens` at the limit), `removeScreen` (refusal `screens` with one left), `moveScreen(layout, from, to)`, `setScreen(layout, index, {name, icon, color})`.
  - Bar: `barChoices(layout, catalog)` (entries not yet in the bar), `addBarEntry` (refusals `bar` at the limit, `duplicate`), `removeBarEntry`, `moveBarEntry`.
  - `widgetState(layout, screen, index, catalog)` → `{known, available, min, max, missing: [option names]}`.
  - `errorTargets(errors)` → `{tiles: Map("<screen>.<widget>" → errors), tabs: Map(screen → errors), bar: errors, other: errors}` for the panel's error objects with paths under `layout` (a path through `screens.<s>.widgets.<w>` is a tile, the rest of `screens.<s>` a tab, `bar` and below the bar, anything else `other`).
  - Every function keeps the key's YAML shape (`color` only when set, `options` only when non-empty).
- `tests/settings_ui/fixtures/layout_editor.json`: a payload in the shape above (all widget types of the catalog table, one off module, `value` with topic `weather`, one bar counter entry), used by the JS tests and validated by D2 against the daemon's model.

## Widget icons and names (binding for D2 and P2)

| Type | Owner | `icon` | Polish name |
|---|---|---|---|
| `meeting_next` | google | `event` | „Najbliższe spotkanie” |
| `meetings_today` | google | `calendar_month` | „Spotkania dziś” |
| `tasks` | google | `task_alt` | „Zadania” |
| `weather_now` | weather | `cloud` | „Pogoda teraz” |
| `weather_hours` | weather | `schedule` | „Pogoda na godziny” |
| `mail` | mail | `mail` | „Poczta” |
| `chats` | core | `forum` | „Czaty” |
| `messenger` | browser | `chat` | „Komunikator” |
| `jira` | atlassian | `confirmation_number` | „Jira” |
| `bitbucket` | atlassian | `merge` | „Bitbucket” |
| `agent_usage` | core | `monitoring` | „Zużycie agenta” |
| `agent_sessions` | core | `smart_toy` | „Sesje agenta” |
| `cpu` | system | `memory` | „Procesor” |
| `memory` | system | `database` | „Pamięć” |
| `temperature` | system | `monitoring` | „Temperatura” |
| `network` | system | `language` | „Sieć” |
| `disk` | system | `folder` | „Dysk” |
| `processes` | system | `terminal` | „Procesy” |
| `player` | media | `music_note` | „Odtwarzacz” |
| `mic` | mic | `mic` | „Mikrofon” |
| `macros` | macros | `bolt` | „Makra” |
| `list` | core | `description` | „Lista” |
| `value` | core | `star` | „Wartość” |
| `counter` | core | `receipt_long` | „Licznik” |

Option labels and values (core catalogs): `panel.layout.option.app` „Aplikacja”, `panel.layout.option.agent` „Agent”, `panel.layout.option.topic` „Temat”; `panel.layout.value.messenger` „Messenger”, `panel.layout.value.whatsapp` „WhatsApp”, `panel.layout.value.claude` „Claude”, `panel.layout.value.codex` „Codex”. Bar entries: `panel.layout.bar.mail` „Poczta”, `panel.layout.bar.chats` „Czaty”, `panel.layout.bar.messengers` „Komunikatory”, `panel.layout.bar.jira` „Jira”, `panel.layout.bar.bitbucket` „Bitbucket”, `panel.layout.bar.counter` „Licznik: {topic}”. English texts in the `en` catalogs.

## Page texts (binding for P2, core catalogs)

`panel.layout` „Układ”; `panel.layout.bar_label` „Pasek”; `panel.layout.add_counter` „+ licznik”; `panel.layout.add_screen` „+ ekran”; `panel.layout.screen_new` „Ekran {n}”; `panel.layout.screen_settings` „Ustawienia ekranu”; `panel.layout.screen_name` „Nazwa”; `panel.layout.screen_icon` „Ikona”; `panel.layout.screen_color` „Kolor”; `panel.layout.color_none` „bez koloru”; `panel.layout.remove_screen` „Usuń ekran”; `panel.layout.palette` „Przeciągnij na siatkę”; `panel.layout.module_off` „moduł wyłączony”; `panel.layout.no_topics` „brak tematów z tym widokiem”; `panel.layout.unknown_widget` „nieznany widget”; `panel.layout.size` „Rozmiar {size}, od {min} do {max}”; `panel.layout.choose` „— wybierz —”; `panel.layout.remove` „Usuń”; `panel.layout.close` „Zamknij”; `panel.layout.default_note` „Układ domyślny (złożony z włączonych modułów)”; `panel.layout.restore_default` „Przywróć domyślny”; `panel.layout.malformed` (note 6); `panel.layout.refused.outside` „Widget wychodzi poza siatkę”; `panel.layout.refused.overlap` „Tu stoi już inny widget”; `panel.layout.refused.size` „Ten widget nie może mieć takiego rozmiaru”; `panel.layout.refused.screens` „Ekranów może być od 1 do 8”; `panel.layout.refused.bar` „Pasek ma najwyżej 6 liczników”; `panel.saved_reloaded` „Zapisano, ekrany przeładowane”.

---

## Tasks

Order: **G1** D1, P1, E1 in parallel; **G2** D2 (after D1, which it shares `settings/api.py` and `app.py` with, and P1, whose fixture it validates); **G3** P2, D3 in parallel; then K1, L1, F1.

### Task D1: Reload instead of restart (deep review)

**Files:** `src/zerknij/layout/source.py`, `src/zerknij/settings/save.py`, `src/zerknij/settings/restart.py`, `src/zerknij/settings/api.py` (module docstring: the `reloaded` answer; `_write`), `src/zerknij/app.py`; tests `tests/layout/test_source.py`, `tests/settings/test_layout_reload.py` (new).

Requirements: the interfaces "Daemon" above for `reload`, `Saved`, `layout_only`, `SettingsApi(reload_layout=…)`, `Daemon.layout_source`. `LayoutSource`'s docstring no longer says a config change restarts the daemon.

Acceptance tests (names binding):
- `test_reload_publishes_new_layout`, `test_reload_same_layout_publishes_nothing`, `test_reload_marks_disabled_module_widget`, `test_reload_before_first_run_is_used`, `test_reload_failure_keeps_last_layout` (`tests/layout/test_source.py`).
- `test_layout_only_save_reloads` (answer `reloaded`, no restart scheduled, the `layout` topic carries the new screens), `test_removing_layout_reloads_default`, `test_layout_and_other_key_restarts`, `test_secret_change_with_layout_restarts`, `test_pending_change_restarts` (a `manual`-mode save of another key, then a layout-only save: `manual`, no reload), `test_reload_in_manual_mode` (a layout-only save in `manual` mode answers `reloaded`), `test_unchanged_layout_save_is_none`, `test_layout_only` (unit: equal configs, differing `layout`, differing other key) (`tests/settings/test_layout_reload.py`).

- [x] Tests first, red for the right reason
- [x] Implement; full check green
- [x] Commit `feat(layout): reload the layout on a layout-only save`

### Task P1: Panel foundations: gridstack, layout draft, route, reload answer

**Files:** `src/zerknij/settings_ui/vendor/gridstack-all.js`, `vendor/gridstack-all.js.LICENSE.txt`, `vendor/gridstack.min.css`, `vendor/LICENSE-gridstack.txt` (from `https://registry.npmjs.org/gridstack/-/gridstack-14.0.0.tgz`, `integrity` `sha512-jkoGugExoCUHNbC3IMQEHUtf3+quii8BI+tTsP8h0bpHjf3Jr3KdCUbHpmqGz3VVHEb5tqciL6foBLum8/32FQ==`; `package/dist/gridstack-all.js` SHA-256 `27ae971fd981c0341affc051c793d7e5417f4a785bbfef7dd88ff7f1139d8dcf`, `package/dist/gridstack-all.js.LICENSE.txt` `8cde80b1402a3509cbc74e8cc68d3419b842bcdb9cd68d0163e61cebee9b1e45`, `package/dist/gridstack.min.css` `74efc82159c5e8d28cb2cebd9f912be9d728bb07fa83896a6b62f4a843207126`, `package/LICENSE` → `LICENSE-gridstack.txt` `28d28a6e0b5c6ebca8759b162a644c31cea28aab591060c0d95c7737d8456764`), `settings_ui/LICENSES.md` (a row; the sentence about which files are served now names `gridstack-all.js` and `gridstack.min.css` too), `settings_ui/index.html` (`<link rel="stylesheet" href="./vendor/gridstack.min.css">` before `style.css`, `<script src="./vendor/gridstack-all.js"></script>` before the module script; the import map stays the only inline script), `settings_ui/lib/layout_draft.js` (new), `settings_ui/lib/routes.js`, `settings_ui/ui/api.js`; tests `tests/settings/test_vendor.py` (pins and integrity), `tests/settings/test_panel_smoke.py` (the classic script and the stylesheet are served), `tests/settings_ui/layout_draft.test.js` (new), `tests/settings_ui/routes.test.js`, `tests/settings_ui/api.test.js`, `tests/settings_ui/fixtures/layout_editor.json` (new).

Requirements: the "Panel" interfaces above (`#/layout`, `errorRoute`, `routePath`, `outcome` `reloaded`, `layout_draft.js`, the fixture).

Acceptance tests (names binding, `layout_draft.test.js`): `parse well-formed and malformed values`, `materialize copies the default`, `place at minimum size with option defaults`, `place refuses outside and overlap`, `move refuses overlap and keeps others`, `resize within min and max only`, `remove and set option keep the yaml shape`, `screens from 1 to 8 with lowest free name`, `move screen`, `bar up to 6 without duplicates`, `bar choices exclude present entries`, `widget state of off, unknown and missing option`, `error targets for tiles, tabs, bar and other`, `functions never mutate their input`. `routes.test.js`: the layout route and its errors. `api.test.js`: `reloaded`. Python: `test_vendored_files_match_recorded_checksums` and the integrity test cover the new files; `test_every_panel_import_is_served` (or a new smoke test) covers the classic script and the stylesheet.

- [x] Download the tarball into the scratchpad, check `integrity` and the four SHA-256 above, copy the files verbatim
- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(settings): gridstack and the layout draft model`

### Task E1: Display: a new layout on a live connection

**Files:** `display/tests/test_subscribe.c` (and, only if the test finds a gap, the display code it needs).

Requirement: a `layout` topic message with another layout, on the same connection (no reconnect), rebuilds the screens and the bar and subscribes to the new topic set; the next snapshot fills the new slots. ASan sees no use of a freed slot.

Acceptance test: `test_layout_topic_rebuilds_ui_without_reconnect` (default layout from `snapshot_active.json`, then `topic_layout_unavailable.json`: one screen, one counter, a subscribe frame; then `topic_layout_ok.json`: seven screens again).

- [x] Test first (red only if a gap exists; a green first run is recorded in the commit message)
- [x] Display check green
- [x] Commit `test(display): layout change on a live connection`

### Task D2: Editor endpoint, widget icons and names

**Files:** `src/zerknij/core/modules.py` (`WidgetSpec.icon`), the manifests of `google`, `weather`, `mail`, `browser`, `atlassian`, `system`, `media`, `mic`, `macros` (`icon=`), `src/zerknij/layout/core_widgets.py`, `src/zerknij/layout/config.py` (`layout_to_raw`), `src/zerknij/settings/layout_editor.py` (new), `src/zerknij/settings/api.py` (`LAYOUT_PATH`, route, `catalog`, `topic_state`), `src/zerknij/app.py`, the core catalogs `src/zerknij/i18n/{pl,en}.json` (core widget names, options, values, bar entries) and each owning module's `modules/<id>/i18n/{pl,en}.json` (`<id>.widget.<type>`); tests `tests/settings/test_layout_editor.py` (new), `tests/layout/test_catalog.py`, `tests/layout/test_config.py`, `tests/test_i18n_catalogs.py`.

Requirements: the "Editor payload" section and the "Widget icons and names" table.

Acceptance tests (names binding):
- `test_payload_default_without_key` (the default equals `layout_to_raw(default_layout(...))` for the enabled modules), `test_payload_widget_order`, `test_payload_sizes_match_catalog` (and `widget_sizes.json`), `test_payload_off_module_widget`, `test_payload_generic_topics` (`value` lists `weather`; `list` and `counter` none, not available), `test_payload_agent_option_availability` (codex off, claude on), `test_payload_bar_entries`, `test_payload_requires_panel_session` (guard), `test_js_fixture_matches_model` (`tests/settings_ui/fixtures/layout_editor.json` validates against `LayoutEditorPayload`) (`tests/settings/test_layout_editor.py`).
- `test_every_widget_option_is_enumerable`, `test_widget_icons_are_macro_icons` (`tests/layout/test_catalog.py`); `test_layout_to_raw_round_trip` (`tests/layout/test_config.py`); `test_every_widget_has_a_name`, `test_layout_option_and_bar_texts` (both languages) (`tests/test_i18n_catalogs.py`).

- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(settings): layout editor endpoint`

### Task P2: The "Układ" page (deep review)

**Files:** `src/zerknij/settings_ui/ui/layout_page.js` (page: note or malformed message, bar chips, tabs, grid, palette, "Przywróć domyślny"), `ui/layout_grid.js` (the gridstack view of one screen), `ui/layout_dialogs.js` (tile and screen dialogs, native `<dialog>` with `showModal`), `ui/shell.js` (route, nav link "Układ" after "Makra", the page, the editor payload read once the page opens, the `reloaded` notice, the "elsewhere" list naming the page), `settings_ui/style.css`, the core catalogs (page texts); tests `tests/test_i18n_catalogs.py` (page texts in both languages), `tests/settings/test_panel_smoke.py` (new modules served).

Requirements (spec §3, §4 with notes 1–3, 6–8, 10–12):
- The page edits the draft only through `layout_draft.js` and the shell's `edit`; the first edit of a draft without `layout` materializes the default. Gridstack never holds state of its own: after every draft change the grid is rebuilt from the draft (`batchUpdate`, `removeAll`, `addWidget` per tile with `x`, `y`, `w`, `h`, `minW`, `minH`, `maxW`, `maxH`, `locked: true`), and a move, resize or drop the draft refuses re-renders the tile where it was with the refusal's text as a short status line under the grid.
- Tiles are built with DOM APIs and `textContent` (no `innerHTML`, no gridstack `content`), show the icon (`icons/<name>.svg` as on the macros page), the name and `W×H`, and the marks: off module, unknown widget, missing option, errors from `errorTargets`.
- Palette tiles are Preact elements with `gs-w`, `gs-h` (minimum size) and `data-type`; on `dropped` the page removes gridstack's element and calls `placeWidget`. A palette tile of a generic widget without topics is not draggable.
- A click on a tile (not ending a drag) opens its dialog; ⚙ on the selected tab opens the screen dialog. The size line uses `panel.layout.size` with `W×H` texts.
- Tabs and bar chips reorder with native drag and drop (`draggable`, `dragstart`, `dragover`, `drop`).
- No inline `style` attributes in markup (the CSP forbids them); colors through classes in `style.css`.

Checks: the full check, plus a run in headless Chrome against a separate daemon instance (ground rules) with screenshots of: the default layout (note shown), an edited screen with the tile dialog open, a refused drop's status line, a tile with a validation error, the malformed message. The screenshots go to the scratchpad for K1.

- [x] Implement (UI glue; pure logic stays in `layout_draft.js` with tests)
- [x] Full check green; screenshots taken
- [x] Commit `feat(settings): layout editor page`

### Task D3: Documentation

**Files:** `daemon/docs/setup.md` ("Layout": the "Układ" page of `uv run zerknij settings`; a save from the page reloads the screens without a restart; a hand edit of the key still works and needs a restart; the sentence that the panel has no form for `layout` goes; "Settings panel": the new page), root `CLAUDE.md` (the settings API list: `GET /api/v1/settings/layout`; the save's `reloaded` answer; `LayoutSource.reload`), `daemon/CLAUDE.md` (spec and plan list: this spec and plan), `daemon/docs/modules.md` ("Views and widgets": `WidgetSpec.icon` and the `<id>.widget.<type>` text key a module adds for its widget).

Requirement: every name checked against the code; `tests/test_module_guide.py` stays green.

- [x] Write; check names
- [x] Full check green
- [x] Commit `docs(layout): layout editor`

### K1: Page review (controller with the user)

- [x] The controller shows the P2 screenshots in the visual companion; the user answers "ok" or changes (made as fix commits on `feat/layout-editor`)

**K1 decisions (user, 2026-11-17).** The save bar text stays as it is (it still names a restart on a layout-only save), and validation errors stay in their raw form (`options.topic: Pole jest wymagane`). **Tiles become pictures of the real widget** (replaces spec decision 1 "plain static tiles"): every tile on the grid and in the palette shows a JPEG of the widget drawn by the display's own code with sample data, one picture per widget type, per value of its `Literal` options and per allowed size (about 290 pictures). Tasks W1 and P3 below. Also recorded: in gridstack 14.0.0 `window.GridStack` is the class itself (note 12 is wrong there); a widget error selects its screen only after a refused save, live validation marks the tab with "!".

### Task W1: Widget pictures

**Files:** `display/tools/` (or `display/tests/`): a host-only executable `ds_widget_shots` (built with the host build, not a ctest) that reads a job list and writes one PNG per job; `daemon/tools/widget_images.py` (job list from the catalog, runs `ds_widget_shots` from a given host build directory, converts to JPEG with Pillow, quality 85, writes the pictures and `index.json`); `daemon/src/zerknij/settings_ui/widgets/` (the generated pictures and `index.json`, committed); `daemon/tests/settings/test_widget_images.py`; `display/CLAUDE.md` and `daemon/docs/modules.md` (how to regenerate; a module adding a widget regenerates the pictures).

Binding:
- Job: `{"type", "options": {name: value}, "size": [w, h], "file"}`. Jobs: every widget type of the catalog × every combination of its `Literal` options' values × every size from `min` to `max`. A generic widget (`list`, `value`, `counter`) uses one fixed sample topic with that view (the one the display's tests use) and has no `topic` in the file name.
- File name: `<type>[-<value>…]_<w>x<h>.jpg`, option values in the options model's field order (e.g. `messenger-whatsapp_3x1.jpg`, `cpu_2x2.jpg`).
- Picture: exactly the pixels the board draws for that widget at that size in the grid (the cell rect of the board's layout screen), unlocked session, sample data from `protocol/samples/` and the display's test samples, fixed clock (`EPOCH_0941` as in the widget tests). No bar, no tabs.
- `index.json`: `{"cell": [<cell width px>, <cell height px>], "gap": <px>, "images": {"<file stem>": [w, h], …}}` (whatever the panel needs to keep the board's cell proportions).
- Test: the set of files equals the job list of the current catalog (no missing, no extra), every file is a JPEG of the size `index.json` gives for its cells.

- [x] Implement; generate; full check (daemon and display ctest)
- [x] Commit `feat(settings): widget pictures for the layout editor`

### Task P3: Tiles show the pictures

**Files:** `settings_ui/lib/layout_view.js` (+ tests), `ui/layout_grid.js`, `ui/layout_page.js`, `style.css`, `ui/shell.js` (reads `widgets/index.json` with the editor payload).

Requirements:
- A tile on the grid shows `widgets/<file>` for its type, option values and current size, filling the tile; the name and `W×H` as a small caption over the picture; the marks (module off: picture greyed, missing option, unknown widget, misplaced, errors) stay as today, over the picture.
- A palette tile shows the picture at the minimum size with the options' default values.
- The panel grid keeps the board's cell proportions (`cellHeight` from the column width and `index.json`'s cell size, updated on window resize), so a picture is never stretched.
- No picture (unknown type, a value not in the jobs, e.g. a hand-written option, or `topic` missing): the current static tile.
- The pure part (which file for a widget, fallback) in `lib/layout_view.js` with tests.

- [x] Implement; full check; K1 screenshots again (approved by the user, 2026-11-17)
- [x] Commit `feat(settings): layout editor tiles show widget pictures`

### Task L1: Live checks on the board (user, pc30)

The service runs `feat/layout-editor` from a worktree (`uv sync` and `uv run zerknij install-service` there); the board keeps firmware `1be930d` (no display code changes; if E1 changed display code, build and ask before flashing, root `CLAUDE.md`). The user opens the panel with `uv run zerknij settings` from that worktree.

| # | Check | Expected |
|---|---|---|
| LE1 | A new screen built from scratch (several widgets, `value` with `weather`, a resize), "Wgraj zmiany" | "Zapisano, ekrany przeładowane"; the board shows it without a daemon restart (`systemctl --user status zerknij`: same start time) |
| LE2 | A widget moved and resized, saved | the board follows |
| LE3 | A generic widget without a topic | the tile marked, the save refused with the mark |
| LE4 | A hand edit of `config.yaml` while the page is open, then a save | the conflict message; after reading again the page shows the edited layout |
| LE5 | "Przywróć domyślny", saved | the board shows the default screens |
| LE6 | The web display (`zerknij ui`) after each save | the same as the board |

- [x] Run with the user; record ✔/✘ in this plan; fixes as separate commits on `feat/layout-editor`

**Results (user, pc30, 2026-11-19).** LE1 ✔, LE2 ✔, LE3 ✔, LE4 ✔, LE5 ✔, LE6 ✔; no fixes needed. The service (from `.worktrees/led-main`, board firmware `1be930d` unchanged) kept its start time 2026-11-17 13:27:33 through every save (`NRestarts=0`), so each layout-only save reloaded the screens without a restart. Reordering the screen tabs by drag and drop also works in Firefox (P2 review M7, checked by the user).

### Task F1: Merge and issues

- [x] Full check (both), CPython 3.12.3 run
- [x] `feat/layout-editor` merged into `main`, pushed after the user says so; the service back on the main checkout (`uv sync`, `install-service`); worktrees and merged branches removed
- [x] Project "Road to public": #64 Done and closed; epic #60 Done and closed
