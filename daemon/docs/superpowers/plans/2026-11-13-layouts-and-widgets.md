# Layouts and widgets — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The display draws screens from a layout in `config.yaml` (a 6×4 grid of widgets bound to topics; today's screens as the default layout composed from the enabled modules), with topic slots instead of the fixed model and generic widgets for module views.

**Architecture:** Spec `daemon/docs/superpowers/specs/2026-11-13-layouts-and-widgets-design.md` (decisions 1–8, not reopened here). The daemon validates the `layout` key, composes the default layout, resolves availability and publishes the core topic `layout` with the list of topics it needs; modules declare widgets (`WidgetSpec`) and views (`TopicSpec.views`), the core publishes views as derived topics with the source's lock policy. The display subscribes to the layout's topics, keeps them in slots, and builds the carousel from widget types in a C registry; today's seven screens are split into widgets.

**Tech Stack:** Python 3.12 (uv), pydantic, pytest, mypy strict, ruff (daemon); C11, LVGL 9.6, cJSON, Unity with ASan and UBSan, pixel snapshots, Emscripten (web), ESP-IDF v6.1 (firmware build only).

**How to read this plan:** as the tray plans: no code; binding names, interfaces, requirements, named acceptance tests, files and checkbox steps; the implementer writes the code in TDD. Comments, docstrings and commits in English; on-screen texts in Polish, quoted exactly.

**Issues:** #61, #62, #63, #65 (closed in F1); epic #60 stays open for #64 (editor).

---

## Ground rules

- **Branches.** `feat/layouts` from `main` (36bb51e). Each task in `.worktrees/lay-<task>` on `feat/layouts-<task>`, merged back into `feat/layouts` after its review. F1 merges `feat/layouts` into `main`. On pc30 never run `uv sync` in the main checkout (the service runs from it).
- **Full check per task.** Daemon tasks: `uv run ruff check src tests tools`, `uv run ruff format --check src tests tools`, `uv run mypy src tools`, `uv run pytest -q`, the CPython 3.12.3 run (`UV_PROJECT_ENVIRONMENT=<scratchpad>/venv-3123 uv sync --locked --python 3.12.3`, then `uv run --python 3.12.3 pytest -q` with the same variable), `(cd extensions && node --test)`. Display tasks: `cmake --build build-host -j8` and `ctest --test-dir build-host --output-on-failure` free of sanitizer reports. Tasks that touch the protocol samples run both. Builds at most `-j8`.
- **Reviews.** One combined review per task; **deep review** for D5 (views carry topic data past the privacy gate), E1 (memory: every topic moves to the heap), E2 (protocol and subscription: a wrong order leaves the board empty) and E10 (the switch-over).
- **Snapshots.** A new widget gets new baselines; changing an existing baseline is a decision. All new and changed PNGs of the display are shown to the user in K1 (E10) before F1; until then they live on the branch only.
- **Tests never reach real services** (root `CLAUDE.md`: guards, fake DBus, fake network, no serial ports). No firmware flash without the user (root `CLAUDE.md` rule on firmware versions).
- **Privacy.** Views never carry more than their source topic: the gate projects them with the source's policy (D5). The display logs only constants and topic names.
- **Commits** in Conventional Commits style, `git add` with explicit paths, no attribution lines. No features beyond the spec.

## Notes on the spec

1. **Every declared view is published, not only those the layout uses.** The catalog derives a topic `view.<topic>.<shape>` from each declared view, so views are registered, disabled and listed in `hello` like any topic. The layout's `topics` still lists only what the layout needs, so the display subscribes only to those.
2. **Counter targets are resolved by the daemon.** Each `layout.bar` entry carries `screen` (index of the first screen with an available widget bound to the entry's topic, or `null`); the layout carries `macros_screen` (first screen with an available `macros` widget, or `null`). The display does not search.
3. **Views of `counter` sources carry `count`.** For a source with `lock="counter"` the publisher puts `count` (the source's count function on the source data) into every view's data; the derived view spec's `count` reads that field. A missing or invalid value is the gate's fail-closed `data: null`.
4. **Cross-module widgets belong to the core.** `chats` (topics `chat`, `discord`), `agent_usage` and `agent_sessions` (option `agent` → `claude_*` or `codex_*`) span modules, so they are declared in the core catalog next to `list`, `value`, `counter`. A widget is available when at least one of its topics is registered and not `disabled`; otherwise its reason is `module_off`.
5. **Screen icons come from the macro vocabulary.** `MACRO_LOOK` (public in `zerknij.modules.macros`) gives icon and color names. `memory` (the chip glyph the Komputer tab uses today) is added to the vocabulary (D6, E3). Default icons: Start `schedule`, Komunikacja `forum`, Praca `confirmation_number`, Agenci `smart_toy`, Komputer `memory`, Muzyka `music_note`, Makra `bolt`; default colors are the nearest of the nine macro colors. Two visible changes, shown in K1: the Agents tab no longer switches to the agent's logo, and the Music tab shows `music_note` instead of the Spotify logo (brand logos are not in the shared vocabulary).
6. **Display memory goes through an allocator hook.** Slot data is allocated with `ds_model_alloc`/`ds_model_free` (default `malloc`/`free`; the firmware sets PSRAM, as for cJSON); tests wrap the hook to count the peak. The change mask becomes a `uint64_t` by slot index (`DS_MAX_SLOTS` 40).
7. **Layout errors have codes** `core.error.layout_outside`, `layout_overlap`, `layout_size`, `layout_screens`, `layout_bar`, `layout_icon`, `layout_color` with texts in the core i18n catalogs (`pl`, `en`), placed at the offending widget, screen or bar entry.
8. **Views are volatile** (recomputed from their source, never saved) and their status mirrors the source (`ok`, `stale`, `error`, `disabled`).
9. **The settings panel keeps `layout` as it is** on save and shows no form for it until the editor (#64).
10. **Default templates respect minimum sizes.** When a template slot is smaller than a widget's `min_size`, the next larger template (up to 4 slots) is used with its extra slots left empty, and when even the 4-slot template does not fit the widgets keep their full-arrangement positions (e.g. Komunikacja with three widgets gets three 3×2 quarters).
11. **Per-widget tolerance on the display.** Only structure and count bounds reject a whole layout; a widget whose type or options exceed the display's bounds is drawn as unavailable ("Nieznany widget"). `list` views keep their texts in a 6 KiB arena per view.
12. **Komunikacja default reproduces today's look.** `mail` and `chats` are 3×3 and the two `messenger`s 3×1 (today's bottom row of 84 px); `messenger` has minimum 3×1 (E5 follow-up).
13. **Start default: `weather_now` 3×4 with the hours (today's tall card); `weather_hours` is not in the default layout** (it stays in the catalog). The full arrangement is `meeting_next` 0,0 → 3×2, `meetings_today` 0,2 → 3×2, `weather_now` 3,0 → 3×4 (E10 follow-up).

## Widget catalog (binding for D2, D3 and the E tasks)

Sizes are `[columns, rows]`. They come from today's cards; a task that finds a minimum unreadable in its snapshot raises it and records the change here.

| Type | Owner | Topics | Options | Min | Max |
|---|---|---|---|---|---|
| `meeting_next` | google | `calendar` | — | 3×2 | 6×2 |
| `meetings_today` | google | `calendar` | — | 3×2 | 6×4 |
| `weather_now` | weather | `weather` | — | 3×2 | 6×4 |
| `weather_hours` | weather | `weather` | — | 3×2 | 6×2 |
| `mail` | mail | `mail` | — | 3×2 | 6×4 |
| `chats` | core | `chat`, `discord` | — | 3×2 | 6×4 |
| `messenger` | browser | `messengers` | `app`: `messenger`, `whatsapp` | 3×1 | 6×4 |
| `jira` | atlassian | `jira` | — | 2×3 | 6×4 |
| `bitbucket` | atlassian | `bitbucket` | — | 2×3 | 6×4 |
| `tasks` | google | `tasks` | — | 2×3 | 6×4 |
| `agent_usage` | core | `claude_usage` or `codex_usage` | `agent`: `claude`, `codex` | 3×2 | 6×4 |
| `agent_sessions` | core | `claude_sessions` or `codex_sessions` | `agent`: `claude`, `codex` | 3×2 | 6×4 |
| `cpu`, `memory`, `temperature`, `network` | system | `system` | — | 2×2 | 6×4 |
| `disk` | system | `system` | — | 2×1 | 6×1 |
| `processes` | system | `system` | — | 2×3 | 3×4 |
| `player` | media | `media` | — | 4×3 | 6×4 |
| `mic` | mic | `mic` | — | 2×1 | 6×1 |
| `macros` | macros | `macros` | — | 2×2 | 6×4 |
| `list` | core | `view.<topic>.list` | `topic` | 2×2 | 6×4 |
| `value` | core | `view.<topic>.value` | `topic` | 1×1 | 3×2 |
| `counter` | core | `view.<topic>.counter` | `topic` | 1×1 | 2×2 |

**Default screens and full arrangements** (`at` → `size`):

- Start (`schedule`): `meeting_next` 0,0 → 3×2; `meetings_today` 0,2 → 3×2; `weather_now` 3,0 → 3×4 (note 13).
- Komunikacja (`forum`): `mail` 0,0 → 3×3; `chats` 3,0 → 3×3; `messenger` (`app: messenger`) 0,3 → 3×1; `messenger` (`app: whatsapp`) 3,3 → 3×1.
- Praca (`confirmation_number`): `jira` 0,0 → 2×4; `bitbucket` 2,0 → 2×4; `tasks` 4,0 → 2×4.
- Agenci (`smart_toy`): `agent_usage` claude 0,0 → 3×2; `agent_sessions` claude 3,0 → 3×2; `agent_usage` codex 0,2 → 3×2; `agent_sessions` codex 3,2 → 3×2.
- Komputer (`memory`): `cpu` 0,0 → 2×2; `memory` 2,0 → 2×2; `temperature` 0,2 → 2×2; `network` 2,2 → 2×2; `disk` 4,0 → 2×1; `processes` 4,1 → 2×3.
- Muzyka (`music_note`): `player` 0,0 → 6×3; `mic` 0,3 → 6×1.
- Makra (`bolt`): `macros` 0,0 → 6×4.
- Templates for a screen with some widgets missing, in the screen's order: 1 → 0,0 6×4; 2 → 0,0 and 3,0, 3×4 each; 3 → 0,0, 2,0, 4,0, 2×4 each; 4 → 0,0, 3,0, 0,2, 3,2, 3×2 each. A size above the type's maximum is clamped, anchored top-left. Only Komputer has more than four default widgets, and its six share the `system` topic, so they are all present (full arrangement) or all absent.
- Default bar: `mail`, `chats`, `messengers`, `jira`, `bitbucket`, each only when its topic (for `chats`: `chat` or `discord`) is enabled.

## Task order

| Task | Runs on | Starts after | Parallel group |
|---|---|---|---|
| D1 Layout config model and validation | pc30 | this plan's commit | G1 |
| D5 Views (deep) | pc30 | this plan's commit | G1 |
| E1 Display topic slots (deep) | pc30 | this plan's commit | G1 |
| D2 `WidgetSpec` and the widget catalog | pc30 | D1 | — |
| D3 Default layout and resolution | pc30 | D2 | — |
| D4 Topic `layout` | pc30 | D3 | — |
| D6 Protocol contract | pc30 | D4, D5 | — |
| D7 Daemon documentation | pc30 | D6 | G3 |
| E2 Layout, views and subscription on the display (deep) | pc30 | D6, E1 | — |
| E3 Widget runtime | pc30 | E2 | — |
| E4 Widgets: Start | pc30 | E3 | G2 |
| E5 Widgets: Komunikacja | pc30 | E3 | G2 |
| E6 Widgets: Praca | pc30 | E3 | G2 |
| E7 Widgets: Agenci, Muzyka, Makra | pc30 | E3 | G2 |
| E8 Widgets: Komputer | pc30 | E3 | G2 |
| E9 Generic widgets | pc30 | E3 | G2 |
| E10 Switch-over, memory budget, K1 (deep) | pc30 | E4–E9, D7 | — |
| L1 Live checks on the board (user) | pc30 | E10 | — |
| F1 Merge, issues | pc30 | L1 | — |

Shared files: `config.py` (D1 only), `core/modules.py` (D2 adds `WidgetSpec`, D5 adds `views`: separate fields, merge in order), `catalog.py` (D2 widgets, D5 view topics), `app.py` (D4, D5), `display/src/model/*` (E1, E2), `display/cmake/ds_sources.cmake` and `display/tests/CMakeLists.txt` (each E task appends its own lines), `display/src/ui/scr_util.*` (E4–E9 may only add helpers, appended at the end of the file).

---

### Task D1: Layout config model and validation

**Files:**
- Create: `daemon/src/zerknij/layout/__init__.py`, `daemon/src/zerknij/layout/config.py`; tests `daemon/tests/layout/test_config.py`
- Modify: `daemon/src/zerknij/config.py` (`Config.layout`), `daemon/src/zerknij/i18n/pl.json`, `en.json` (codes of note 7), `daemon/tests/settings/` (the save test below)

**Interfaces:**
- `layout/config.py`: `GRID_COLS = 6`, `GRID_ROWS = 4`, `MAX_SCREENS = 8`, `MAX_BAR = 6`, `MAX_NAME = 24`; models (strict, as `_Strict` in `config.py`) `WidgetConfig(type: str, at: tuple[int, int], size: tuple[int, int], options: dict[str, Any] = {})`, `ScreenConfig(name: str, icon: str, color: str | None = None, widgets: list[WidgetConfig])`, `BarCounter(counter: str)`, `LayoutConfig(bar: list[str | BarCounter], screens: list[ScreenConfig])`.
- `Config.layout: LayoutConfig | None = None` (a core key; `None` means the default layout).

**Requirements:**
- Structure: `at` and `size` two non-negative integers, `size` at least 1×1; 1 to `MAX_SCREENS` screens; at most `MAX_BAR` bar entries; a bar string is one of `mail`, `chats`, `messengers`, `jira`, `bitbucket`; `name` 1 to `MAX_NAME` characters; `icon` in `MACRO_LOOK.icons`, `color` in `MACRO_LOOK.colors` (imported from `zerknij.modules.macros`).
- Geometry: a widget outside the 6×4 grid → `layout_outside`; two widgets of one screen sharing a cell → `layout_overlap` (at the later widget).
- Type-specific checks (sizes, options) are D2's; here any `type` string passes.
- A panel save (`settings/save.py`) of a config with `layout` writes the key back unchanged.

**Acceptance tests:** `test_valid_layout_loads`, `test_no_layout_is_none`, `test_widget_outside_grid` (each edge), `test_widgets_overlap_reported_at_later_widget`, `test_too_many_screens`, `test_too_many_bar_entries`, `test_unknown_bar_counter`, `test_bad_icon_and_color`, `test_name_length`, `test_unknown_widget_type_passes`, `test_layout_error_codes_have_texts` (pl and en), `test_panel_save_keeps_layout`.

- [x] Tests first, red for the right reason
- [x] Implement; full check (daemon) green
- [x] Commit `feat(layout): layout key in the config`

### Task D2: `WidgetSpec` and the widget catalog

**Files:**
- Modify: `daemon/src/zerknij/core/modules.py` (`WidgetSpec`, `DefaultPlacement`, `Module.widgets`), `daemon/src/zerknij/catalog.py` (widgets), manifests of `weather`, `google`, `mail`, `browser`, `atlassian`, `system`, `media`, `mic`, `macros`; `daemon/src/zerknij/layout/config.py` (type checks)
- Create: `daemon/src/zerknij/layout/core_widgets.py`; tests `daemon/tests/layout/test_catalog.py`, additions to each touched module's `tests/modules/<id>/test_manifest.py`

**Interfaces:**
- `DefaultPlacement(screen: str, order: int, options: Mapping[str, Any] = {})`: a default instance on a default screen (`start`, `comm`, `work`, `agents`, `system`, `music`, `macros`).
- `WidgetSpec(type: str, topics: Callable[[Mapping[str, Any]], tuple[str, ...]], min_size: tuple[int, int], max_size: tuple[int, int], options: type[BaseModel] | None = None, defaults: tuple[DefaultPlacement, ...] = ())`; `topics` maps validated options to topic names.
- `Module.widgets: tuple[WidgetSpec, ...] = ()`; `TopicCatalog.widgets: Mapping[str, WidgetSpec]` (core widgets from `CORE_WIDGETS` in `layout/core_widgets.py` plus every module's, enabled or not; a type declared twice is a `ValueError`).

**Requirements:**
- The table "Widget catalog" above, with its owners, topics, options and sizes; defaults as in "Default screens".
- `layout/config.py` checks a widget of a known type: size within `min_size`..`max_size` → `layout_size`; options validated by the type's options model (errors at `…widgets[n].options`); a type without options rejects any option. Unknown types still pass.
- `list`, `value`, `counter`: option `topic` names a topic; its view topic is `view.<topic>.<shape>`; whether that view exists is D3's availability, not a config error.

**Acceptance tests:** `test_catalog_has_every_widget_of_the_table` (types, sizes, options), `test_widget_declared_twice_fails`, `test_topics_follow_options` (`agent`, `app`, generic `topic`), `test_size_below_min_and_above_max`, `test_bad_option_value`, `test_option_on_type_without_options`, per module `test_manifest_widgets`.

- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(layout): widget catalog`

### Task D3: Default layout and resolution

**Files:**
- Create: `daemon/src/zerknij/layout/defaults.py` (default screens: id, name, icon, color, full arrangement), `daemon/src/zerknij/layout/resolve.py`, `daemon/src/zerknij/layout/model.py` (the topic model); tests `daemon/tests/layout/test_defaults.py`, `daemon/tests/layout/test_resolve.py`

**Interfaces:**
- `layout/model.py` (protocol models): `LayoutWidget(type, at, size, options, topics: list[str], available: bool, reason: Literal["unknown_type", "module_off"] | None)`, `LayoutScreen(name, icon, color, widgets)`, `LayoutBarEntry(kind: str, topic: str, screen: int | None)` (`kind` a typed counter name or `counter`), `LayoutData(version: Literal[1], grid: GridSize(cols=6, rows=4), bar, screens, macros_screen: int | None, topics: list[str])`.
- `default_layout(catalog: TopicCatalog, enabled: Callable[[str], bool]) -> LayoutConfig`.
- `resolve(config: LayoutConfig | None, catalog: TopicCatalog, enabled: Callable[[str], bool], registered: Callable[[str], bool]) -> LayoutData`.

**Requirements:**
- `default_layout`: the default screens and full arrangements of this plan; widgets whose topics are all disabled drop out; templates and clamping as listed; empty screens dropped; the default bar.
- `resolve`: `None` → `default_layout`. Each widget: unknown type → `available: false`, `reason: unknown_type`, `topics: []`; no topic registered and enabled → `module_off` (topics kept); otherwise available. A generic widget whose view topic is not registered → `module_off`. `bar` entries resolved to `kind`, `topic` (`chats` → `chat`; `{counter: t}` → `view.t.counter`) and `screen` (note 2); entries whose topics are all disabled are dropped. `macros_screen` (note 2). `topics`: sorted, unique, the topics of available widgets and kept bar entries plus `weather` and `mic` (the fixed bar), without `session`, `clock`, `health`, `layout` (the display always has those).
- The Agents switch: both agents → the full arrangement; one → template 2 (usage and sessions 3×4); none → no Agenci screen.

**Acceptance tests:** `test_default_everything_on_is_todays_screens` (all seven screens, arrangements, bar), `test_default_without_google`, `test_default_without_atlassian`, `test_default_one_agent`, `test_default_only_system_and_media` (two screens; `mic` clamped to 6×1), `test_default_drops_empty_screens`, `test_resolve_unknown_type`, `test_resolve_module_off_keeps_widget`, `test_resolve_generic_without_view`, `test_bar_screen_targets`, `test_macros_screen`, `test_topics_list`.

- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(layout): default layout and resolution`

### Task D4: Topic `layout`

**Files:**
- Create: `daemon/src/zerknij/layout/source.py`; tests `daemon/tests/layout/test_source.py`
- Modify: `daemon/src/zerknij/core_topics.py`, `daemon/src/zerknij/app.py`, `daemon/tests/test_app.py` (pinned topic order, if it lists core topics)

**Interfaces:** `TopicSpec("layout", LayoutData, lock="visible", volatile=True)` in `CORE_TOPICS`; `LayoutSource`: publishes `resolve(config.layout, full_catalog(modules), …)` once, after the modules are added (disabled topics known), then waits until cancelled.

**Requirements:**
- `enabled` and `registered` come from the store's states after `Daemon._add_modules` (a disabled topic is not enabled).
- A resolve failure (a bug) publishes nothing and logs `layout_failed` with the exception class only; the topic stays `error`.
- The layout is not restored from SQLite (volatile): every start computes it.

**Acceptance tests:** `test_daemon_publishes_layout` (`make_daemon`, default config: seven screens minus the modules the test config leaves off), `test_layout_from_config`, `test_layout_marks_disabled_module_widget`, `test_layout_visible_when_locked` (gate projection), `test_layout_not_persisted`.

- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(layout): layout topic`

### Task D5: Views (deep review)

**Files:**
- Create: `daemon/src/zerknij/core/views.py` (shapes and the publisher); tests `daemon/tests/core/test_views.py`
- Modify: `daemon/src/zerknij/core/modules.py` (`TopicSpec.views`), `daemon/src/zerknij/core/store.py` (`set_derived`), `daemon/src/zerknij/catalog.py` (derived view specs), `daemon/src/zerknij/app.py` (publisher), `daemon/src/zerknij/modules/weather/__init__.py` (+ its view function), `daemon/src/zerknij/modules/_template/__init__.py` (+ a `list` view), `daemon/tests/core/test_privacy.py`

**Interfaces:**
- `core/views.py`: `ViewShape = Literal["list", "value", "counter"]`; models `ListItem(title, subtitle=None, icon=None, badge=None, action: ViewAction | None = None)`, `ViewAction(name, params: dict[str, Any] = {})`, `ListView(header, items: list[ListItem] (max 20), count: int | None = None)`, `ValueView(label, value, detail=None, count=None)`, `CounterView(count: int, label)`; text limits: `title`, `subtitle`, `label`, `value` at most 96 characters, `header` 48, `badge` 16, `detail` 96, action `params` at most 128 bytes as JSON; `view_topic(topic, shape) -> str` (`"view.<topic>.<shape>"`).
- `TopicSpec.views: Mapping[ViewShape, Callable[[BaseModel], BaseModel]] = {}` (a function gets the validated source model).
- `StateStore.set_derived(name: str, state: TopicState) -> None`: sets a registered derived topic's state as given, notifies only on change, never persists.
- `ViewPublisher(store, catalog, registry)`: registers every declared view of a registered source (disabled with the source's reason when the source is disabled); recomputes on every source change (subscription to the store) and once after `restore`.

**Requirements:**
- Status mirrors the source (note 8): `ok`/`stale` with the view of the source data, `error` and `disabled` with the source's error; a view function that raises, or a result that fails its model → view `error` with `ErrorKind` of a source failure and message `"Widok: <exception class>"`.
- A `ListItem.action` whose name is not in `ActionRegistry` is dropped from the item (logged `view_action_unknown` with the topic name).
- `count` (note 3) for `counter` sources.
- Catalog: for each source with views, a derived `TopicSpec(view_topic(...), <shape model>, lock=<source lock>, count=<reads count> if counter, volatile=True)`; `full_catalog().privacy()` therefore covers views.
- Weather: `value` view = label "Pogoda", value the current temperature (e.g. "13°"), detail the description. Template module: `list` view of its example items.

**Deep review probes:** a locked session never shows a `list` item or a `value` of a `hidden` or `counter` source (each shape, snapshot and topic messages); a source flapping between `ok` and `error` leaves the view in step after each change; a view function that is slow or raises does not stop other topics; no view text reaches the log.

**Acceptance tests:** `test_view_follows_source_states`, `test_view_of_disabled_source_is_disabled`, `test_raising_view_is_error_without_text`, `test_invalid_view_result_is_error`, `test_unknown_action_dropped`, `test_counter_source_views_carry_count`, `test_views_volatile`, `test_view_locked_projection` (`hidden`, `visible`, `counter` × three shapes), `test_weather_value_view`, `test_template_list_view`, `test_catalog_declares_view_topics`.

- [x] Tests first, red
- [x] Implement; full check green
- [x] Commit `feat(core): topic views for generic widgets`

### Task D6: Protocol contract

**Files:**
- Modify: `daemon/protocol/schema.json` (regenerated), `daemon/protocol/macro_icons.json` (`memory`), `daemon/src/zerknij/modules/macros/look.py` (`memory`), `daemon/tests/test_protocol_samples.py` (file count, hello topic count), `daemon/tests/core/test_privacy.py` (`layout` in `PINNED_VISIBLE`, the view rule), `daemon/protocol/samples/hello.json`, `snapshot_active.json`, `snapshot_locked.json`
- Create: `daemon/protocol/samples/topic_layout_ok.json` (the default layout with everything on), `topic_layout_unavailable.json` (one widget per reason), `topic_view_list_ok.json`, `topic_view_value_ok.json`, `topic_view_counter_ok.json`, `topic_view_list_locked.json`

**Requirements:**
- `uv run zerknij schema > protocol/schema.json` after D4 and D5; `tests/test_schema.py` green.
- Samples valid against the models and their projection consistent with the gate (the existing sample tests); `topic_view_list_locked.json` is a `counter` source's list view while locked (`data: {count: N}`).
- `hello.json` and the snapshots list `layout` and the weather view.

**Acceptance tests:** the existing sample and schema tests with the new files; `test_layout_sample_is_resolved_default` (the sample equals `resolve(None, …)` for a daemon with every module on); `test_macro_icons_has_memory`.

- [x] Tests first, red
- [x] Implement; full check (daemon and display: the display's tests read the samples) green
- [x] Commit `feat(protocol): layout and view samples`

### Task D7: Daemon documentation

**Files:** Modify `daemon/docs/modules.md` (a section: declaring widgets and views, with the weather view as the example), `daemon/docs/setup.md` (the `layout` key: example, grid, sizes, errors, default layout), `daemon/CLAUDE.md` (spec and plan lines), root `CLAUDE.md` (the architecture bullets: `layout`, views).

- [x] Write; check every name against the code
- [x] Commit `docs(layout): layouts and views`

### Task E1: Display topic slots (deep review)

**Files:**
- Modify: `display/src/model/ds_model.{h,c}`, `ds_topics.{h,c}`, `ds_proto.{h,c}`, `display/src/app/ds_app.c`, every user of `ds_model_t` fields and of the topic mask in `display/src/ui/` and `display/src/main/`, `display/firmware/main/main_esp.c` (allocator), `display/tests/*` (accessors)
- Create: `display/tests/test_model_slots.c`

**Interfaces:**
- `DS_MAX_SLOTS 40`; `typedef uint64_t ds_slot_mask_t`; `ds_model_set_alloc(void *(*alloc)(size_t), void (*free)(void *))`.
- A slot: topic name, kind (`ds_topic_kind_t`: the known parsers, plus `DS_TK_VIEW_LIST`, `DS_TK_VIEW_VALUE`, `DS_TK_VIEW_COUNTER` for E2), `ds_topic_meta_t`, data pointer, counter (`data_count`).
- `int ds_model_slot(const ds_model_t *m, const char *name)` (index or -1); `bool ds_model_add_slot(ds_model_t *m, const char *name)`; `void ds_model_remove_slot(ds_model_t *m, const char *name)`; typed accessors `const ds_mail_t *ds_model_mail(const ds_model_t *m, const char *name)` and alike for every kind (NULL without a slot or with another kind); `ds_model_meta(m, name)`.
- `ds_proto_apply(..., ds_slot_mask_t *changed, ...)`; `ds_ui_model_changed(m, ds_slot_mask_t changed)`; screen `update(m, changed)` with the slot mask; `DS_TOPIC_BIT` removed.

**Requirements:**
- Until E2, `ds_model_init` adds a slot for every known topic name (today's behaviour); the core four (`session`, `clock`, `health`, `layout` once E2 adds its kind) are never removed.
- A topic without a slot is skipped by the parser; lock and disconnect clear the data of content slots as `ds_model_clear_content` does today (kept: `clock`, `session`, `weather`).
- `ds_model_t` itself is a small table (no topic data inline); `sizeof(ds_model_t)` below 8 KiB.
- Firmware: the hook allocates in PSRAM (`heap_caps_malloc(…, MALLOC_CAP_SPIRAM)`, falling back to internal memory only for blocks under 1 KiB).

**Deep review probes:** add, remove and re-add a slot under ASan; a topic message for a removed slot; lock with slots of every kind; allocation failure on add (slot not created, model consistent); no topic data left in freed memory reachable from the model.

**Acceptance tests (Unity):** `test_slots_for_known_topics_by_default`, `test_add_remove_slot`, `test_slot_limit`, `test_unknown_topic_skipped`, `test_wrong_kind_accessor_is_null`, `test_clear_content_keeps_kept_topics`, `test_alloc_failure_leaves_model_consistent`, `test_model_struct_small`; every existing display test green (screens through accessors, unchanged snapshots).

- [x] Tests first, red
- [x] Implement; host build and ctest green, no sanitizer reports; firmware builds (`cmake --build firmware/build -j8`)
- [x] Commit `refactor(display): topic slots instead of the fixed model`

### Task E2: Layout, views and subscription on the display (deep review)

**Files:**
- Create: `display/src/model/ds_layout.{h,c}` (layout parser and struct), `display/src/model/ds_views.{h,c}` (view kinds); tests `display/tests/test_layout_proto.c`, `display/tests/test_subscribe.c`
- Modify: `display/src/model/ds_proto.c`, `ds_model.c`, `display/src/app/ds_app.{h,c}`, `display/src/ui/ds_ui.{h,c}` (the "no layout" layer)

**Interfaces:**
- `ds_layout_t` (static bounds: 8 screens, 24 widgets per screen, 6 bar entries, 40 topics): screens (`name[25]`, `icon[24]`, `color[12]`), widgets (`type[24]`, `at`, `size`, `options` as fixed fields `agent`, `app`, `topic[48]`, `topics[4][48]`, `available`, `reason`), bar entries (`kind`, `topic`, `screen`), `macros_screen`, `topics`.
- `const ds_layout_t *ds_model_layout(const ds_model_t *m)` (NULL until received).
- View data `ds_view_list_t`, `ds_view_value_t`, `ds_view_counter_t` with the text limits of D5 (+1 for the terminator); accessors `ds_model_view_list(m, name)` etc.

**Requirements:**
- Slots follow the layout: when `layout` arrives or changes, slots for its `topics` are added (kind by name: known topics by table, `view.*.<shape>` by shape) and slots of topics no longer listed are removed (never the core four plus `weather` and `mic`).
- Subscription: after `hello`, if its `topics` contain `layout`, `ds_app` sends `{"v":1,"type":"subscribe","topics":["session","clock","health","layout"]}`; after a `layout` that changed the topic set, `subscribe` with those four plus `layout.topics`. Each `subscribe` is answered by a snapshot (the daemon's behaviour).
- `hello` without `layout` (old daemon): no `subscribe`, and the shell shows the layer "Brak układu: zaktualizuj daemona" (`ds_ui_set_no_layout(bool)`), cleared by the next connection that has a layout.
- Bounds exceeded in a layout message (too many screens, long names): the layout is rejected as a whole (`ds_model_layout` stays as before), logged `layout_rejected`.

**Deep review probes:** reconnect with a different layout (slots replaced, no leak, no stale pointer in the UI); a `topic` message for a view before its slot exists; `subscribe` sent once per change, not per snapshot; USB link path (`ds_net_usb.c` sends `subscribe` the same way); lock: `layout` kept, view data cleared.

**Acceptance tests:** `test_parse_layout_sample` (`topic_layout_ok.json`), `test_parse_layout_unavailable_sample`, `test_layout_bounds_reject`, `test_view_samples_parse` (three shapes, locked list), `test_subscribe_after_hello`, `test_subscribe_after_layout`, `test_no_subscribe_without_layout_topic`, `test_no_layout_layer`, `test_slots_follow_layout`.

- [x] Tests first, red
- [x] Implement; host build and ctest green, no sanitizer reports
- [x] Commit `feat(display): layout, views and subscription`

### Task E3: Widget runtime

**Files:**
- Create: `display/src/ui/ds_widget.{h,c}` (registry, geometry), `display/src/ui/scr_layout.{h,c}`; tests `display/tests/test_widget_runtime.c`
- Modify: `display/src/ui/ds_ui.{h,c}`, `ds_carousel.{h,c}`, `ds_bar.{h,c}`, `ds_macro_look.c` (`memory`), `display/src/main/ds_main.c` (behind `ds_main_start_layout`, the old start stays until E10)

**Interfaces:**
- `ds_widget_type_t { const char *name; uint8_t min_w, min_h; void *(*create)(lv_obj_t *parent, const ds_layout_widget_t *cfg); void (*update)(void *state, const ds_model_t *m, ds_slot_mask_t changed); void (*destroy)(void *state); }`; `void ds_widget_register(const ds_widget_type_t *t)`; `const ds_widget_type_t *ds_widget_find(const char *name)`.
- Geometry: `ds_widget_rect(at, size) -> lv_area_t` on the 800×`DS_UI_TILE_H` tile: outer margin 16 px, gap 12 px (today's cards), cells of equal size, the last column and row absorbing rounding.
- `ds_ui_apply_layout(const ds_layout_t *l)`: rebuilds the carousel (1–8 tiles), the bottom bar from names, icons (`ds_macro_look`) and colors, and the top bar's counters from `l->bar`; `ds_screen_t` becomes a screen index.

**Requirements:**
- A widget whose type is not registered, or with `available: false`, gets the unavailable card: "Nieznany widget" (`unknown_type` or not registered), "Moduł wyłączony" (`module_off`).
- Bar counters: typed kinds count as today (`chats` = chat + discord); `counter` reads `view.<t>.counter`; a tap shows `screen` (no action when `null`); the macros button shows `macros_screen` and is hidden when `null`.
- `update` is called with the slot mask; widgets get only changes of their own topics.
- The carousel is rebuilt only when the layout changes, not on every snapshot.

**Acceptance tests:** `test_grid_rects` (every cell, spans, edges), `test_register_and_find`, `test_unknown_type_card`, `test_module_off_card`, `test_layout_builds_tiles_and_tabs` (snapshot with a test widget type), `test_bar_counters_from_layout` (snapshot), `test_counter_tap_targets`, `test_macros_button_hidden_without_screen`, `test_rebuild_only_on_layout_change`.

- [x] Tests first, red
- [x] Implement; host build and ctest green
- [x] Commit `feat(display): widget runtime`

### Tasks E4–E9: Widgets

Each task ports one group of today's cards to widget types (`display/src/ui/w_<type>.{h,c}`, registered in `ds_widget_register_all()` in `display/src/ui/ds_widgets_all.c`, which each task extends by its lines), with its own test file `display/tests/test_w_<group>.c`. The card's behaviour moves unchanged (actions, modals, refresh by long press, the unavailable card for the topic's state, clearing on lock); the old `scr_*.c` stays untouched until E10. Each widget has snapshots at its minimum size and at its size in the default layout, from the protocol samples.

| Task | Widget types | Behaviour tests moved from |
|---|---|---|
| E4 Start | `meeting_next`, `meetings_today`, `weather_now`, `weather_hours` | `scr_start` tests (countdown, "Dołącz", tomorrow, no meetings) |
| E5 Komunikacja | `mail`, `chats`, `messenger` (`app`) | `scr_comm` tests (mail list, stale, chats variants, full-list modal) |
| E6 Praca | `jira`, `bitbucket`, `tasks` | `scr_work` tests (transitions modal, complete and "Cofnij", disabled tasks) |
| E7 Agenci, Muzyka, Makra | `agent_usage`, `agent_sessions` (`agent`), `player`, `mic`, `macros` | `scr_agents`, `scr_music`, `scr_macros` tests (weekly only, cover art, no art, board, standup modal) |
| E8 Komputer | `cpu`, `memory`, `temperature`, `network`, `disk`, `processes` | `scr_system` tests (no sensor, start, snapshot-drawn charts redrawn when visible) |
| E9 Generic | `list`, `value`, `counter` | new: list with actions (tap → `ds_ui_action` with the item's action), long list scroll, value, counter, locked list (count only) |

**Requirements common to E4–E9:** a widget draws within its rect at every size from its minimum to its maximum (a size test per type walks min, default and max); a widget never reads a slot it did not declare; `agent_*` keep the OpenAI-mark rule (black, `DS_C_CODEX`); `processes` and `disk` read the `system` slot; E8 keeps the issue #100 behaviour (charts drawn into images once per change, only while visible).

- [x] (each task) Tests first, red; implement; host build and ctest green; commit `feat(display): <group> widgets`

### Task E10: Switch-over, memory budget, K1 (deep review)

**Files:**
- Modify: `display/src/main/ds_main.c` (layout start only), `display/src/ui/ds_ui.{h,c}` (no `DS_SCR_*`, no fixed screen table), `display/cmake/ds_sources.cmake`, `display/CLAUDE.md`, `display/firmware/main/main_esp.c` if needed
- Delete: `display/src/ui/scr_start.*`, `scr_comm.*`, `scr_work.*`, `scr_agents.*`, `scr_system.*`, `scr_music.*`, `scr_macros.*` and their old tests (moved in E4–E8)
- Create: `display/tests/test_default_layout.c` (screens from `topic_layout_ok.json` and the sample topics), `display/tests/test_memory_budget.c`

**Requirements:**
- `ds_main_start` draws only from the layout; before the first layout the carousel is empty and the "no layout" or offline layer shows as E2 says.
- Memory budget (spec §9): a worst-case layout (every typed topic plus 16 `list` views with full items) fits in 512 KiB counted through the allocator hook; the per-kind sizes measured on the host and on ESP (`size` of the structs in the firmware build) go into `display/CLAUDE.md` with the budget.
- `display/CLAUDE.md`: the registry, slots, subscription and budget replace the notes on the fixed model, the seven screens and `DS_TOPIC_BIT`.
- Web: `index.html` builds and `tools/web-smoke.sh` passes; firmware builds, `size` recorded.

**K1 (user):** the snapshots of every new widget and of the seven default screens are shown to the user next to today's screens (old baselines from `main`), with the two tab changes of note 5. Approved baselines are committed; requested changes are made in the widget's task files and K1 repeats for those.

**Deep review probes:** no reference to the removed screens or masks left; lock, disconnect and reconnect with a changed layout on the full UI; a layout with eight screens of 24 one-cell `counter` widgets (bounds) under ASan.

**Acceptance tests:** `test_default_layout_screens` (seven snapshots), `test_memory_budget_worst_case`, `test_eight_screens_bounds`, the full suite.

- [x] Tests first, red
- [x] Implement; host, web and firmware builds; full check (both)
- [x] K1 with the user
- [x] Commit `feat(display): screens from the layout`

### Task L1: Live checks on the board (user, pc30)

The service and the board run `feat/layouts` (service from a worktree, as the tray plan did; firmware flashed only after the user agrees, version compared as the root `CLAUDE.md` says).

| # | Check | Expected | Result (2026-11-16, board 1be930d) |
|---|---|---|---|
| LL1 | No `layout` key | the seven screens as in K1 | ✔ |
| LL2 | A `layout` key with two screens (written by hand from `docs/setup.md`) and a restart | the board shows those two screens and the bar from the layout | ✔ (screens Test and Komp, bar mail and chats) |
| LL3 | A widget with a wrong size | `zerknij doctor` and `run` name `layout_size`; the service does not start | ✔ (`disk` 3×4: `rozmiar 3×4 poza zakresem 2×1–6×1 dla widgetu disk` in doctor and the journal, unit failed) |
| LL4 | The `mail` module `enabled: false`, restart | its widget shows "Moduł wyłączony", the mail counter is gone | ✔ ("Moduł wyłączony" on the board and the web display, no mail counter) |
| LL5 | Win+L / Super+L | the layout frame stays, content cleared | ✔ corrected: the locked display shows only the dimmed clock over the layout, as before this plan |
| LL6 | A `value` widget of `weather` | the temperature, and while locked the value stays (weather is visible) | ✔ unlocked; while locked the dimmed clock covers it (LL5), the view's lock policy is covered by the daemon tests |
| LL7 | The web display (`zerknij ui`) | the same layout | ✔ |

- [x] Run with the user; record ✔/✘ in this plan; fixes as separate commits on `feat/layouts` (none needed)

### Task F1: Merge and issues

- [ ] Full check (both), CPython 3.12.3 run, firmware build
- [ ] `feat/layouts` merged into `main` (fast-forward or merge commit), pushed after the user says so; the service back on the main checkout (`uv sync`, `install-service`); worktrees removed
- [ ] Project "Road to public": #61, #62, #63, #65 Done and closed; epic #60 stays open (In Progress) for #64
