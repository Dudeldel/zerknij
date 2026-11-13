# Layouts and widgets: design

- **Date:** 2026-11-13
- **Issues:** epic #60 (Widget system); this spec covers #61 (spec), #62 (widget runtime on the display), #63 (dynamic topics in the display model) and #65 (default layouts). The layout editor in the settings panel (#64) gets its own spec, written on top of this one.
- **Status:** accepted in brainstorming, 2026-11-13.

## 1. Goal

Each display screen is a 6×4 grid of widgets bound to topics, described by a layout in the daemon's config, instead of seven screens hardcoded in C. Today's screens become the default layout. Modules can show their topics on the display through generic widgets without new C code.

## 2. User decisions (2026-11-13)

1. Two specs: this one (#61, #62, #63, #65), then the editor (#64).
2. Both kinds of widgets: typed widgets in C reproduce today's cards with their behaviour; a small set of generic widgets (list, value, counter) shows any topic whose module describes it.
3. Grid 6×4 (cells about 133×99 px on the 800×396 tile).
4. The top bar stays fixed (clock, date, weather, microphone, connection dot, macros button); the layout chooses which counters it shows and in which order.
5. The layout lives in `config.yaml` under a new core key `layout`.
6. Typed widgets are today's cards, split where natural (about 20 types).
7. New installs get a default layout composed from the enabled modules.
8. Architecture: the daemon resolves the layout and the topics; the display only draws.

## 3. Layout in `config.yaml`

```yaml
layout:
  bar: [mail, chats, messengers, jira, bitbucket]
  screens:
    - name: Start
      icon: schedule
      color: accent
      widgets:
        - {type: meeting_next,   at: [0, 0], size: [3, 2]}
        - {type: meetings_today, at: [0, 2], size: [3, 2]}
        - {type: weather_now,    at: [3, 0], size: [3, 2]}
        - {type: weather_hours,  at: [3, 2], size: [3, 2]}
    - name: Agenci
      icon: smart_toy
      widgets:
        - {type: agent_usage,    options: {agent: claude}, at: [0, 0], size: [3, 2]}
        - {type: agent_sessions, options: {agent: claude}, at: [3, 0], size: [3, 2]}
        - {type: agent_usage,    options: {agent: codex},  at: [0, 2], size: [3, 2]}
        - {type: agent_sessions, options: {agent: codex},  at: [3, 2], size: [3, 2]}
```

- `layout` is a core key (next to `api`, `privacy`, `logging`, `ui`, `display_usb`), validated by its pydantic model in `config.py`; no config version bump (the key is new and optional).
- `screens`: 1 to 8 entries (the bottom bar holds 8 tabs). `name` up to 24 characters; `icon` and `color` from the names in `protocol/macro_icons.json` (the icon list gains the icons of today's screens where it lacks them); `color` is optional (a default per icon).
- A widget: `type`, `at: [column, row]` of its top-left cell (0-based), `size: [columns, rows]`, `options` (per type, below). The same type may appear any number of times with different options.
- `bar`: up to 6 entries, each a typed counter name (`mail`, `chats`, `messengers`, `jira`, `bitbucket`) or `{counter: <topic>}` for a module's counter view (section 6). Tapping a counter shows the first screen with a widget bound to its topic; the macros button shows the first screen with a `macros` widget and is hidden without one.

**Config errors** (exit code 2, as any config error; `doctor` shows them): a widget outside the grid, two widgets overlapping, a size below the type's minimum or above its maximum, more than 8 screens or 6 bar entries, wrong structure or option types of a known widget type.

**Not config errors:** a widget of an unknown type or of a module that is off (no section, `enabled: false`, missing capability or service) stays in the config and is drawn as the grey "unavailable" card with a reason. Turning a module off never stops the daemon.

## 4. Widget catalog

Typed widgets are declared by the module that owns their topics, in its manifest: `WidgetSpec(type, topics, min_size, max_size, options model, default placement)`, next to `TopicSpec`. The core collects them into the widget catalog (`full_catalog()`, like topics: a type declared twice is an error). Generic widgets (`list`, `value`, `counter`) belong to the core.

| Screen today | Widget types (topics) |
| --- | --- |
| Start | `meeting_next`, `meetings_today` (`calendar`); `weather_now`, `weather_hours` (`weather`) |
| Komunikacja | `mail` (`mail`); `chats` (`chat`, `discord`); `messenger` (`messengers`, option `app`: `messenger`, `whatsapp`) |
| Praca | `jira` (`jira`); `bitbucket` (`bitbucket`); `tasks` (`tasks`) |
| Agenci | `agent_usage`, `agent_sessions` (option `agent`: `claude` → `claude_usage`/`claude_sessions`, `codex` → `codex_*`) |
| Komputer | `cpu`, `memory`, `temperature`, `network`, `disk`, `processes` (`system`) |
| Muzyka | `player` (`media`); `mic` (`mic`) |
| Makra | `macros` (`macros`; favourites stay in `macro_board.favorites`) |
| (any) | `list`, `value`, `counter` (option `topic`: a topic with that view, section 6) |

Minimum and maximum sizes are set per type in the plan from what today's card needs (e.g. `cpu` at least 2×2, `jira` at least 2×3, `mic` at most 6×1).

## 5. Default layout

While `config.yaml` has no `layout` key, the daemon composes the layout from the enabled modules:

- Default screens in today's order with today's names and icons: Start, Komunikacja, Praca, Agenci, Komputer, Muzyka, Makra. Each widget spec says on which default screen it goes and in which order (two `messenger` instances, two `agent_*` pairs).
- Widgets whose topics are disabled drop out. A screen with all its default widgets present uses its full arrangement (today's screen); otherwise the remaining widgets follow a template by count: 1 → 6×4; 2 → two 3×4 columns; 3 → three 2×4 columns; 4 → 2×2 of 3×2. A size above the widget's maximum is clamped, anchored top-left. A screen with no widgets is dropped.
- The default bar is today's counters whose topics are enabled.
- Saving a layout in the editor (#64) writes it to the config; from then on it is used as written.

The Agents screen's switch between the 2×2 grid and one agent's full layout follows from this composition and leaves the display.

## 6. Views for generic widgets

A module may declare views of its topic in its `TopicSpec`: functions from the topic model to one of three shapes:

- `list`: a header and up to 20 items; an item has `title`, optional `subtitle`, `icon` (macro icon names), `badge` and `action` (`name` and `params`; the name must be registered in `ActionRegistry`, so a tap runs only what the module already exposes).
- `value`: `label`, `value` (text) and optional `detail`.
- `counter`: `count` and `label` (also used by `{counter: <topic>}` on the bar).

The daemon publishes each view used by the layout as a derived topic `view.<topic>.<shape>`, recomputed whenever the source topic changes (same status, `stale` and `error` as the source). A view function that raises gives the view `error` with the exception's class name only (the `health` rule).

**Privacy:** a view inherits the source topic's `lock`: `hidden` → `redacted`; `visible` → in full; `counter` → `data: {count: N}` from the source's count function for every shape (a `list` loses its items). `tests/core/test_privacy.py` pins this rule for all views (not each view by name).

At the start views are declared by the module template (`modules/_template`, so `docs/modules.md` teaches the path) and by the weather module (`value`: the current temperature), so the path is exercised from module to display.

## 7. Daemon → display

- **Topic `layout`** (core, `core_topics.py`): the resolved layout, published once at start (a config save in the panel restarts the daemon). Content: `version: 1`, `grid: {cols: 6, rows: 4}`, `bar` (entries with their topics), `screens` (name, icon, color, widgets with `type`, `at`, `size`, `options`, `topics`, `available` and, when not available, `reason`: `unknown_type` or `module_off`), and `topics`: every topic the layout and the fixed bar need (bar: `weather`, `mic` and the counters' topics). `lock="visible"`: screen names and widget types are not data, and the display keeps the layout frame while locked.
- **Subscription** with the existing `subscribe` message: after `hello` the display subscribes to `session`, `clock`, `health` and `layout`; when the layout arrives it subscribes to `layout.topics` plus those four, and the daemon answers with a snapshot. The same over WebSocket and USB. `zerknij watch` and other clients are unchanged.
- **Compatibility:** an old display (no layout support) ignores the unknown `layout` topic and, without `subscribe`, keeps getting every topic and drawing today's screens. A new display connected to an old daemon gets no `layout` and shows a layer "Brak układu: zaktualizuj daemona" (no fallback layout in C). `hello.protocol` stays 1 (the change is additive).
- **Contract:** the `layout` model and the view shapes in `schema.json`; samples `topic_layout_ok.json` (today's layout as default), `topic_layout_unavailable.json` (a widget with each reason), `topic_view_list_ok.json`, `topic_view_value_ok.json`, `topic_view_counter_ok.json`, `topic_view_list_locked.json` (counter projection), checked by `tests/test_protocol_samples.py` and read by the display's tests; `layout` and the view rule in the pinned privacy policy.

## 8. Display: widget runtime (#62)

- **Registry:** `ds_widget_type_t` with `name`, minimum size and `create(parent, cfg)`, `update(slots, changed)`, `destroy`. Today's `scr_*.c` are split into one file per widget type, `src/ui/w_<type>.c`; shared parts (`scr_util`: actions, lists, the unavailable card, time) stay.
- **Screens:** one generic `scr_layout.c` replaces the seven `ds_scr_*_ops()`: each layout screen is a carousel tile with its widgets in containers computed from the grid (outer margin and gaps as today's cards). The bottom bar is built from the screens' names, icons and colors. The carousel is rebuilt only when a new layout arrives (after a connection); the top bar takes its counters from `layout.bar`.
- **Unavailable widgets:** `available: false` and a type the display does not know (newer daemon, older firmware) draw the unavailable card ("Moduł wyłączony", "Nieznany widget").
- **Look:** the default layout reproduces today's screens, not pixel for pixel (the grid moves some edges); their snapshots get new baselines, reviewed by the user before commit.

## 9. Display: topic slots and memory (#63)

- **Slots instead of `ds_model_t`** (322,760 B on the host today): a slot holds a topic's name, meta (status, stale, error, counter) and data allocated by its parser (typed parsers for known topics, one parser per view shape). Slots exist for `session`, `clock`, `health`, `layout` always and for `layout.topics`; a topic leaving `layout.topics` frees its slot; a topic without a slot is skipped when parsed. Lock and disconnect clear the data as today; `layout` stays.
- **Change tracking:** a changed flag per slot replaces the 32-bit topic mask (today at most 31 topics), so the number of view topics is bounded only by the slot limit.
- **Budget on ESP (PSRAM):** at most 40 slots; a `list` view at most 20 items with fixed text sizes. Sizes of today's typed data on the host: `mail` 55,024 B, `tasks` 40,361, `calendar` 36,552, `jira` 27,768, `bitbucket` 27,368, `chat` 23,216, `macros` 21,536, `claude_sessions`/`codex_sessions` 20,968 each, `discord` 17,776, `health` 12,120, `media` 3,921, `system` 1,688, the rest under 1 KB each. The budget for topic data is 512 KiB: every typed topic plus 16 list views must fit. A host test loads the worst-case layout and checks the peak with an allocation counter (like `ds_art_peak_bytes`); the numbers go into `display/CLAUDE.md`.

## 10. Tests

**Daemon:**
- Layout validation: outside the grid, overlap, below minimum, above maximum, 8 screens, 6 bar entries, unknown type and module off kept as unavailable.
- Default composition for module sets: everything on (today's screens), no Google, no Atlassian, one agent, only system and media.
- The `layout` topic and its `topics`; subscribe and the snapshot that follows.
- Views: shapes, recomputation, error from a raising view, privacy when locked.
- `schema.json` and the samples.

**Display:**
- Grid geometry.
- Slot allocation and freeing under ASan.
- The memory peak test.
- A snapshot of each widget type at its minimum and typical size.
- Snapshots of the default layout's screens (reviewed).
- The unavailable card for each reason and for an unknown type.
- The "Brak układu" layer.
- Subscription order with the fake network.

**Manual on the board (pc30):**
- A layout from the config.
- A change in the config, then a restart, then the new layout on the board.
- A lock keeps the layout frame.
- A module turned off shows its card.

## 11. Documentation

- `docs/modules.md`: how a module declares widgets (`WidgetSpec`) and views.
- `docs/setup.md`: the `layout` key with an example.
- `display/CLAUDE.md`: the widget registry, slots and the memory budget, replacing the fixed-model and seven-screens notes.
