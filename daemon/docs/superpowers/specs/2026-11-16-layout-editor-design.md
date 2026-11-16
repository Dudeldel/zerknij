# Layout editor in the settings panel: design

- **Date:** 2026-11-16
- **Issues:** #64 (layout editor in the settings panel), epic #60 (Widget system). Built on the layouts spec (`2026-11-13-layouts-and-widgets-design.md`), which defines the `layout` key, the widget catalog, the default layout and the `layout` topic.
- **Status:** accepted in brainstorming, 2026-11-16.

## 1. Goal

A user builds the display's screens in the settings panel: places widgets on the 6×4 grid by dragging, resizes them, sets their options, edits the screens and the bar's counters, and saves. After the save the board and the web display show the new screens without a daemon restart.

## 2. User decisions (2026-11-16)

1. The editor shows plain static tiles (icon, name, size), not rendered widgets; nothing of the display runs in the panel. The real look comes from the board and the web display after "Zapisz".
2. "Zapisz" reloads the screens: a save that changes only `layout` publishes the new layout without restarting the daemon.
3. Page arrangement (variant B): the grid across the full width; under it, ready tiles of every widget type to drag onto the grid (not badges); a tile's properties in a small dialog opened by clicking the tile.
4. Dragging and resizing through the `gridstack.js` library, vendored next to Preact.

## 3. The page

A new panel page "Układ" in the panel's navigation, built like the macros page (its own page module, not the schema-driven section form).

From top to bottom:

- **Bar:** the bar's counters as chips in their order, each with ✕; "+ licznik" offers the entries the layout spec allows (`mail`, `chats`, `messengers`, `jira`, `bitbucket`, `{counter: <topic>}` for each topic with a `counter` view) that are not yet in the bar. Up to 6; at 6 "+ licznik" is hidden. Chips are reordered by dragging.
- **Screen tabs:** one tab per screen (name, icon, color) and "+ ekran". Tabs are reordered by dragging. ⚙ on the selected tab opens the screen dialog: name (1 to 24 characters), icon (the macro icon names), color (the macro colors, or none), "Usuń ekran". "+ ekran" adds an empty screen named "Ekran N" with icon `dashboard` and selects it; it is hidden at 8 screens; "Usuń ekran" is disabled with one screen. An empty screen is allowed.
- **Grid:** the selected screen's widgets as tiles on a gridstack grid of 6 columns and 4 rows, without automatic packing (a tile stays where it is put). A tile shows the widget's icon, name and size (`3×2`). Dragging moves a tile to free cells; the corner handle resizes within the widget's min and max; gridstack refuses overlapping and out-of-grid positions, and the tile returns to where it was.
- **Widget tiles under the grid:** one ready tile per widget type, each at its minimum size, grouped in the default layout's screen order, then the generic widgets. A tile is dragged onto the grid and lands at its minimum size; when there is no room for it, it is refused and stays under the grid. A tile whose module is off is greyed with "moduł wyłączony" and can still be placed (the display then shows "Moduł wyłączony").
- **Tile dialog** (click on a placed tile): name, size with its range ("3×4, od 3×2 do 6×4"), the widget's options, "Usuń". Options are selects: `messenger`'s `app` (`messenger`, `whatsapp`), `agent_usage` and `agent_sessions`' `agent` (`claude`, `codex`), and `list`, `value`, `counter`'s `topic` (the topics with that view). A widget with a required option gets its first value when placed; `topic` has no default and stays empty until chosen.
- **Buttons:** "Przywróć domyślny" and "Zapisz".

## 4. States and messages

- **Default layout.** With no `layout` key the editor shows the composed default layout and above the grid "Układ domyślny (złożony z włączonych modułów)"; "Przywróć domyślny" is disabled. The first save writes the key.
- **Unsaved changes.** "Zapisz" is enabled only with changes. Leaving the page with changes asks for confirmation, as the panel's other pages do.
- **Missing option.** A generic widget without `topic` is marked on its tile and "Zapisz" stays disabled; the tile's dialog names the missing option.
- **Validation errors.** A 400 from the save with paths under `layout.` is mapped onto the editor: a path in a widget (`layout.screens.0.widgets.1…`) marks that tile and selects its screen, a path in a screen marks its tab, a path in `bar` marks the bar; each mark shows the error's text. Errors the editor cannot map are listed above the grid.
- **Conflict.** A 409 `config_changed` (a hand edit of the config since the page loaded) shows the panel's conflict message with "Wczytaj ponownie".
- **Saved.** "Zapisano, ekrany przeładowane" after a reload; after a save that restarted the daemon, the panel's usual restart message.
- **Restoring the default.** "Przywróć domyślny" asks for confirmation, then saves the config without the `layout` key (a reload, §6) and the editor shows the composed default.

## 5. Panel code

- `settings_ui/vendor/gridstack…`: the library's ES module and CSS at an exact version, its license in `LICENSES.md` and `vendor/LICENSE-gridstack.txt`. Local files, so the panel's CSP does not change.
- `settings_ui/lib/layout_draft.js`: the editor's model, pure functions without the DOM: from the API's layout to a draft and back to the `layout` value; add, move, resize and remove a widget (bounds, min and max, overlap); add, remove, reorder and edit screens (1 to 8); bar entries (up to 6, no duplicates); a widget's missing options; mapping save errors to tiles, tabs and the bar. Gridstack only shows the draft and reports the user's moves to it; the draft decides.
- `settings_ui/ui/layout_page.js` (page, tabs, bar, grid and widget tiles) and `settings_ui/ui/layout_dialogs.js` (tile and screen dialogs), on the panel's existing components (`html.js`, `fields.js`), routes and texts.
- Texts in the panel's `pl` and `en` catalogs: the page's labels and every widget type's name.

## 6. Daemon

- **`GET /api/v1/settings/layout`** (behind the panel's guard, like the other settings endpoints) returns:
  - `layout`: the `layout` key as in the config, or the composed default layout in the same shape, and `default: true|false`;
  - `widgets`: per widget type its name, module, whether the module is enabled, min and max size, and its options with their allowed values (the topics with the matching view for `topic`), from the widget catalog and `widget_sizes.json`'s source;
  - `bar`: the allowed bar entries, with whether each entry's topic is on;
  - `icons` and `colors`: the macro icon and color names.
- **Saving** goes through the existing `PUT /config` with the whole config the panel loaded, `layout` replaced (or removed for the default): the same revision conflict, `.bak-panel` backup, validation (`LayoutConfig` and its error paths) and write as any other panel save.
- **Reload instead of restart.** When the saved config differs from the running one only in `layout` (the key changed, added or removed), the save does not restart the daemon: it hands the new value to `LayoutSource`, which resolves it as at start and publishes the `layout` topic (an unchanged resolved layout is not published again), and answers `restart: "reloaded"`. Any other change restarts as today. The board and the web display already rebuild their screens and subscription on a new `layout` topic.
- `LayoutSource` keeps running after its first publication and waits for reloads; its docstring's "a config change restarts the daemon" changes accordingly.

## 7. Tests

- **Daemon (pytest):** `GET /settings/layout` with no key (composed default, `default: true`), with a key, with a widget of a disabled module, the `topic` values of the generic widgets, the bar entries; the widget list matches the catalog and `widget_sizes.json`. A save changing only `layout` answers `reloaded`, publishes the new layout and does not restart; removing the key publishes the default; a save changing `layout` and another key restarts; an invalid `layout` answers 400 with `layout.` paths. `LayoutSource` reload: a new layout is published, the same one is not, a widget turning unavailable is published as such.
- **Panel JS (`tests/settings_ui`, `node --test`):** `layout_draft.js`: round trip with the API's layout, add (min size, no room), move and resize (bounds, min and max, overlap), remove, screens 1 to 8 and reorder, bar up to 6 without duplicates, missing `topic`, error paths mapped to tiles, tabs and the bar. Every widget type has a name in both catalogs.
- **Snapshots of the page** in the visual companion for the user before merging (K1).

## 8. Documentation

- `docs/setup.md`, "Layout": the editor in the panel ("Układ" page, `uv run zerknij settings`), saving without a restart, a hand edit of the key still works and still needs a restart; the sentence that the panel has no form for `layout` goes.
- Root `CLAUDE.md` and `daemon/CLAUDE.md`: the reload path (`restart: "reloaded"`, `LayoutSource` reload) where the panel's save and the `layout` topic are described.

## 9. Live checks (user, pc30)

1. A new screen built from scratch in the editor (several widgets, a generic widget with a topic, a resize), saved: the board shows it without a daemon restart.
2. A widget's size and position changed and saved: the board follows.
3. "Przywróć domyślny": the board shows the default screens again.
4. A generic widget without a topic: "Zapisz" stays disabled and the tile is marked.
5. A hand edit of `config.yaml` while the editor is open, then "Zapisz": the conflict message, "Wczytaj ponownie" shows the edited layout.
6. The web display shows the same as the board after each save.
