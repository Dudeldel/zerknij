// What the layout editor page shows, worked out without the DOM: the page's mode for a draft
// value, the palette, a placed tile (its gridstack node, name, icon and marks), a tile's option
// choices, bar chip labels and where the selected tab goes after a move or a removal. The edits
// themselves are `layout_draft.js`'s.
//
// Texts are returned as `{code, params}` (rendered by the page's `t`) or `{text}` (shown as it is:
// a type or entry the catalog does not know, a topic name).
import { parseLayout, widgetState } from "./layout_draft.js";

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

export const sizeText = ([w, h]) => `${w}×${h}`;

// `{mode, layout}`: `default` (no key: the catalog's composed default, shown until the first
// edit), `key` (a well-formed key) or `malformed` (`layout` null: only "restore default").
export function editorView(draftValue, catalog) {
  if (draftValue === undefined || draftValue === null) {
    return { mode: "default", layout: catalog.default };
  }
  const parsed = parseLayout(draftValue);
  if (parsed.malformed) return { mode: "malformed", layout: null };
  return { mode: "key", layout: parsed.layout };
}

// The selected index once the item at `from` moved to `to`.
export function followMove(selected, from, to) {
  if (selected === from) return to;
  if (from < selected && selected <= to) return selected - 1;
  if (to <= selected && selected < from) return selected + 1;
  return selected;
}

// The selected index once the item at `removed` is gone (the one before takes a removed
// selection's place).
export function afterRemove(selected, removed) {
  if (selected > removed) return selected - 1;
  if (selected === removed) return Math.max(0, removed - 1);
  return selected;
}

// A selected index inside a list of `count` (0 for an empty one).
export const clampIndex = (selected, count) => Math.max(0, Math.min(selected, count - 1));

const topicOption = (spec) => spec.options.find((option) => option.name === "topic");

// One palette tile per catalog widget, in the catalog's order: `size` its minimum, `draggable`
// false for a generic widget no topic offers a view for (`mark` `no_topics`), `mark`
// `module_off` for a widget that would show no data.
export function paletteEntries(catalog) {
  return catalog.widgets.map((spec) => {
    const topic = topicOption(spec);
    const noTopics = topic !== undefined && topic.values.length === 0;
    let mark = null;
    if (noTopics) mark = { code: "panel.layout.no_topics" };
    else if (!spec.available) mark = { code: "panel.layout.module_off" };
    return {
      type: spec.type,
      name: { code: spec.text_key },
      icon: spec.icon,
      size: [...spec.min],
      draggable: !noTopics,
      mark,
    };
  });
}

// The gridstack node of a placed widget: its place, and a range that holds its own size too (a
// hand-written size outside the catalog's range is shown as it is; resizing to it is the draft's
// to refuse). An unknown widget is not resizable.
function gridNode(widget, state) {
  const [x, y] = widget.at;
  const [w, h] = widget.size;
  if (!state.known) {
    return { x, y, w, h, minW: w, minH: h, maxW: w, maxH: h, noResize: true, locked: true };
  }
  return {
    x,
    y,
    w,
    h,
    minW: Math.min(state.min[0], w),
    minH: Math.min(state.min[1], h),
    maxW: Math.max(state.max[0], w),
    maxH: Math.max(state.max[1], h),
    locked: true,
  };
}

const specOf = (catalog, type) => catalog.widgets.find((spec) => spec.type === type) ?? null;

// A placed tile at `index` of `screen` (an index the layout has): `{node, name, icon, size, known,
// marks, errors}`. Marks: `unknown_widget` for a type the catalog does not know, `<option>:
// — wybierz —` for each option without a value, `module_off` for a widget that would show no
// data. `errors` are the tile's from `errorTargets` (`tiles`).
export function tileView(layout, screen, index, catalog, targets) {
  const widget = layout.screens[screen].widgets[index];
  const state = widgetState(layout, screen, index, catalog);
  const spec = specOf(catalog, widget.type);
  const marks = [];
  if (!state.known) marks.push({ code: "panel.layout.unknown_widget" });
  for (const name of state.missing) {
    const option = spec.options.find((o) => o.name === name);
    marks.push({ code: option.text_key, choose: true });
  }
  if (state.known && state.missing.length === 0 && !state.available) {
    marks.push({ code: "panel.layout.module_off" });
  }
  return {
    node: gridNode(widget, state),
    name: spec ? { code: spec.text_key } : { text: widget.type },
    icon: spec ? spec.icon : "dashboard",
    size: sizeText(widget.size),
    known: state.known,
    range: state.known ? { min: sizeText(state.min), max: sizeText(state.max) } : null,
    marks,
    errors: targets.tiles.get(`${screen}.${index}`) ?? [],
  };
}

// The selects of a tile's dialog, one per catalog option: `value` the widget's ("" when unset,
// then the select starts at "— wybierz —"), `values` the catalog's (`label` a text key, or the
// value itself for a topic) and the widget's own value when the catalog does not list it.
export function optionChoices(catalog, widget) {
  const spec = specOf(catalog, widget.type);
  if (spec === null) return [];
  const chosen = isPlain(widget.options) ? widget.options : {};
  return spec.options.map((option) => {
    const current = chosen[option.name];
    const value = current === undefined || current === null ? "" : String(current);
    const values = option.values.map((v) => ({
      value: v.value,
      label: v.text_key === null ? { text: v.value } : { code: v.text_key },
      available: v.available,
    }));
    if (value !== "" && !values.some((v) => v.value === value)) {
      values.push({ value, label: { text: value }, available: false });
    }
    return { name: option.name, label: { code: option.text_key }, value, values };
  });
}

const sameEntry = (a, b) =>
  typeof a === "string" || typeof b === "string"
    ? a === b
    : isPlain(a) && isPlain(b) && a.counter === b.counter;

// A bar entry's label (`{code, params}`, or `{text}` for an entry the catalog does not know) and
// whether it would show data.
export function barEntryView(entry, catalog) {
  const choice = catalog.bar.find((c) => sameEntry(c.entry, entry)) ?? null;
  const params = isPlain(entry) ? { topic: String(entry.counter) } : {};
  if (choice !== null) {
    return { label: { code: choice.text_key, params }, available: choice.available };
  }
  const text = isPlain(entry) ? JSON.stringify(entry) : String(entry);
  return { label: { text }, available: false };
}

// Whether a screen holds an error (its own or a tile's).
export function screenInvalid(targets, screen) {
  if (targets.tabs.has(screen)) return true;
  return [...targets.tiles.keys()].some((key) => key.startsWith(`${screen}.`));
}
