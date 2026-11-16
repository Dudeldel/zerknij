// The layout editor's model: the `layout` key of the draft config, in the shape of the config
// file (`bar`, `screens`, each screen `name`, `icon`, `color` only when set, `widgets`, each widget
// `type`, `at`, `size`, `options` only when non-empty). No DOM and no framework; every function
// returns a new value and leaves its input as it is, or returns a refusal `{refused: <reason>}`
// (`outside`, `overlap`, `size`, `screens`, `bar`, `duplicate`). An index outside its list returns
// the layout unchanged.
//
// `catalog` is the editor payload (`GET /api/v1/settings/layout`): the composed `default` layout,
// the `widgets` (type, `min`, `max`, `available`, `options` with their `values` and `default`) and
// the `bar` entries. Gridstack only shows the layout and reports the user's moves here; this model
// decides. Whatever it lets through, the daemon's validation still checks.

// The grid and the limits of the config (`layout/config.py`), as the payload gives them too.
export const GRID = Object.freeze({ columns: 6, rows: 4 });
export const LIMITS = Object.freeze({ screens: 8, bar: 6, name: 24 });

const own = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const isPair = (value) => Array.isArray(value) && value.length === 2 && value.every(Number.isInteger);
const inRange = (list, index) => Number.isInteger(index) && index >= 0 && index < list.length;
const refused = (reason) => ({ refused: reason });
// An option value that means "not set".
const unset = (value) => value === undefined || value === null || value === "";

// --- parsing -----------------------------------------------------------------------------------

const isWidget = (widget) =>
  isPlain(widget) && typeof widget.type === "string" && isPair(widget.at) && isPair(widget.size);

const isScreen = (screen) =>
  isPlain(screen) &&
  typeof screen.name === "string" &&
  typeof screen.icon === "string" &&
  Array.isArray(screen.widgets) &&
  screen.widgets.every(isWidget);

// `{layout}` for a value of the documented structure (its values are the validation's concern),
// `{malformed: true}` for anything else (a hand edit the editor cannot show).
export function parseLayout(value) {
  const wellFormed =
    isPlain(value) &&
    Array.isArray(value.bar) &&
    Array.isArray(value.screens) &&
    value.screens.every(isScreen);
  return wellFormed ? { layout: value } : { malformed: true };
}

// The value to edit: the draft's `layout`, or a copy of the composed default when it has none.
export function materialize(draftValue, catalog) {
  return draftValue === undefined || draftValue === null
    ? structuredClone(catalog.default)
    : draftValue;
}

// --- widgets -----------------------------------------------------------------------------------

const specOf = (catalog, type) => catalog.widgets.find((widget) => widget.type === type) ?? null;

function widgetAt(layout, screen, index) {
  if (!inRange(layout.screens, screen)) return null;
  const { widgets } = layout.screens[screen];
  return inRange(widgets, index) ? widgets[index] : null;
}

// Whether the rectangle `at`, `size` lies on the grid.
const inside = (at, size) =>
  isPair(at) &&
  at[0] >= 0 &&
  at[1] >= 0 &&
  at[0] + size[0] <= GRID.columns &&
  at[1] + size[1] <= GRID.rows;

const overlaps = (a, b) =>
  a.at[0] < b.at[0] + b.size[0] &&
  b.at[0] < a.at[0] + a.size[0] &&
  a.at[1] < b.at[1] + b.size[1] &&
  b.at[1] < a.at[1] + a.size[1];

// Whether `place` (`{at, size}`) hits a widget of the screen other than the one at `skip`.
const collides = (widgets, place, skip) =>
  widgets.some((widget, index) => index !== skip && overlaps(widget, place));

function withWidgets(layout, screen, widgets) {
  const screens = layout.screens.map((s, i) => (i === screen ? { ...s, widgets } : s));
  return { ...layout, screens };
}

function withWidget(layout, screen, index, widget) {
  const widgets = layout.screens[screen].widgets.map((w, i) => (i === index ? widget : w));
  return withWidgets(layout, screen, widgets);
}

// A new widget of `type` at `at`, at its minimum size, each option at its `default` (`topic` has
// none and stays unset).
export function placeWidget(layout, screen, type, at, catalog) {
  const spec = specOf(catalog, type);
  if (spec === null) throw new TypeError(`unknown widget type ${JSON.stringify(type)}`);
  if (!inRange(layout.screens, screen)) return layout;
  const size = [...spec.min];
  if (!inside(at, size)) return refused("outside");
  const widgets = layout.screens[screen].widgets;
  if (collides(widgets, { at, size }, -1)) return refused("overlap");
  const widget = { type, at: [...at], size };
  const options = Object.fromEntries(
    spec.options.filter((option) => !unset(option.default)).map((o) => [o.name, o.default]),
  );
  if (Object.keys(options).length > 0) widget.options = options;
  return withWidgets(layout, screen, [...widgets, widget]);
}

export function moveWidget(layout, screen, index, at) {
  const widget = widgetAt(layout, screen, index);
  if (widget === null) return layout;
  if (!inside(at, widget.size)) return refused("outside");
  if (collides(layout.screens[screen].widgets, { at, size: widget.size }, index)) {
    return refused("overlap");
  }
  return withWidget(layout, screen, index, { ...widget, at: [...at] });
}

// A widget of an unknown type has no range, so it is never resized.
export function resizeWidget(layout, screen, index, size, catalog) {
  const widget = widgetAt(layout, screen, index);
  if (widget === null) return layout;
  const spec = specOf(catalog, widget.type);
  const fits =
    spec !== null &&
    isPair(size) &&
    [0, 1].every((axis) => spec.min[axis] <= size[axis] && size[axis] <= spec.max[axis]);
  if (!fits) return refused("size");
  if (!inside(widget.at, size)) return refused("outside");
  if (collides(layout.screens[screen].widgets, { at: widget.at, size }, index)) {
    return refused("overlap");
  }
  return withWidget(layout, screen, index, { ...widget, size: [...size] });
}

export function removeWidget(layout, screen, index) {
  if (widgetAt(layout, screen, index) === null) return layout;
  const widgets = layout.screens[screen].widgets.filter((_, i) => i !== index);
  return withWidgets(layout, screen, widgets);
}

// Sets option `name`; an unset value (null, undefined, "") removes it, and `options` goes with
// its last option.
export function setOption(layout, screen, index, name, value) {
  const widget = widgetAt(layout, screen, index);
  if (widget === null) return layout;
  const current = isPlain(widget.options) ? widget.options : {};
  const { [name]: dropped, ...others } = current;
  const options = unset(value) ? others : { ...current, [name]: value };
  const { options: previous, ...rest } = widget;
  const next = Object.keys(options).length > 0 ? { ...rest, options } : rest;
  return withWidget(layout, screen, index, next);
}

// `{known, available, min, max, missing}` of the widget at `index`, or null when there is none:
// `known` whether the catalog has its type (an unknown one has no range: `min`, `max` null);
// `missing` the catalog's options it has no value for; `available` whether it would show data:
// no option missing and every chosen value available (a widget without options: the catalog's
// `available`, false for an off module).
export function widgetState(layout, screen, index, catalog) {
  const widget = widgetAt(layout, screen, index);
  if (widget === null) return null;
  const spec = specOf(catalog, widget.type);
  if (spec === null) return { known: false, available: false, min: null, max: null, missing: [] };
  const chosen = isPlain(widget.options) ? widget.options : {};
  const missing = spec.options
    .filter((option) => !own(chosen, option.name) || unset(chosen[option.name]))
    .map((option) => option.name);
  const available =
    missing.length === 0 &&
    (spec.options.length === 0
      ? spec.available
      : spec.options.every((option) =>
          option.values.some((v) => v.value === chosen[option.name] && v.available),
        ));
  return { known: true, available, min: [...spec.min], max: [...spec.max], missing };
}

// --- screens -----------------------------------------------------------------------------------

function moved(list, from, to) {
  if (!inRange(list, from) || !inRange(list, to)) return null;
  if (from === to) return list;
  const copy = [...list];
  copy.splice(to, 0, ...copy.splice(from, 1));
  return copy;
}

// An empty screen at the end, named `nameFor(n)` for the lowest `n` no screen's name has.
export function addScreen(layout, nameFor) {
  if (layout.screens.length >= LIMITS.screens) return refused("screens");
  const names = new Set(layout.screens.map((screen) => screen.name));
  let n = 1;
  while (names.has(nameFor(n))) n += 1;
  const screen = { name: nameFor(n), icon: "dashboard", widgets: [] };
  return { ...layout, screens: [...layout.screens, screen] };
}

export function removeScreen(layout, index) {
  if (!inRange(layout.screens, index)) return layout;
  if (layout.screens.length <= 1) return refused("screens");
  return { ...layout, screens: layout.screens.filter((_, i) => i !== index) };
}

export function moveScreen(layout, from, to) {
  const screens = moved(layout.screens, from, to);
  return screens === null || screens === layout.screens ? layout : { ...layout, screens };
}

// Sets the screen's `name`, `icon` and `color` given in `changes` (a color unset drops it); the
// fields keep the file's order.
export function setScreen(layout, index, changes) {
  if (!inRange(layout.screens, index)) return layout;
  const merged = { ...layout.screens[index] };
  for (const key of ["name", "icon", "color"]) {
    if (own(changes, key)) merged[key] = changes[key];
  }
  const { name, icon, color, widgets, ...others } = merged;
  const screen = { name, icon, ...(unset(color) ? {} : { color }), widgets, ...others };
  return { ...layout, screens: layout.screens.map((s, i) => (i === index ? screen : s)) };
}

// --- the bar -----------------------------------------------------------------------------------

const sameEntry = (a, b) =>
  typeof a === "string" || typeof b === "string"
    ? a === b
    : isPlain(a) && isPlain(b) && a.counter === b.counter;

const inBar = (layout, entry) => layout.bar.some((present) => sameEntry(present, entry));

// The catalog's bar entries the bar does not hold yet.
export function barChoices(layout, catalog) {
  return catalog.bar.filter((choice) => !inBar(layout, choice.entry));
}

export function addBarEntry(layout, entry) {
  if (layout.bar.length >= LIMITS.bar) return refused("bar");
  if (inBar(layout, entry)) return refused("duplicate");
  return { ...layout, bar: [...layout.bar, structuredClone(entry)] };
}

export function removeBarEntry(layout, index) {
  if (!inRange(layout.bar, index)) return layout;
  return { ...layout, bar: layout.bar.filter((_, i) => i !== index) };
}

export function moveBarEntry(layout, from, to) {
  const bar = moved(layout.bar, from, to);
  return bar === null || bar === layout.bar ? layout : { ...layout, bar };
}

// --- errors ------------------------------------------------------------------------------------

const indexOf = (segment) => {
  if (Number.isInteger(segment) && segment >= 0) return segment;
  return typeof segment === "string" && /^\d+$/.test(segment) ? Number(segment) : null;
};

function append(map, key, error) {
  map.set(key, [...(map.get(key) ?? []), error]);
}

// The panel's errors (`{path, code, params}`, full paths) under `layout`, by where the editor
// shows them: `tiles` by `"<screen>.<widget>"` (a path through `screens.<s>.widgets.<w>`), `tabs`
// by screen index (the rest of `screens.<s>`), `bar` (`bar` and below) and `other` (anything else
// under `layout`). Errors outside `layout` are left out.
export function errorTargets(errors) {
  const targets = { tiles: new Map(), tabs: new Map(), bar: [], other: [] };
  for (const error of errors) {
    const [root, key, screenKey, widgetsKey, widgetKey] = error.path;
    if (root !== "layout") continue;
    const screen = key === "screens" ? indexOf(screenKey) : null;
    const widget = screen !== null && widgetsKey === "widgets" ? indexOf(widgetKey) : null;
    if (widget !== null) append(targets.tiles, `${screen}.${widget}`, error);
    else if (screen !== null) append(targets.tabs, screen, error);
    else if (key === "bar") targets.bar.push(error);
    else targets.other.push(error);
  }
  return targets;
}
