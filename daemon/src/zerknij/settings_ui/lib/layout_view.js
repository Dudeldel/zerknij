// What the layout editor page shows, worked out without the DOM: the page's mode for a draft
// value, the palette, a placed tile (its gridstack node, name, icon and marks), a tile's option
// choices, bar chip labels, where the selected tab goes after a move or a removal, and which
// widget picture a tile shows and how tall the grid's cells are for it. The edits themselves are
// `layout_draft.js`'s.
//
// Texts are returned as `{code, params}` (rendered by the page's `t`) or `{text}` (shown as it is:
// a type or entry the catalog does not know, a topic name).
import { joinPath } from "./errors.js";
import { GRID, parseLayout, widgetState } from "./layout_draft.js";

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

const specOf = (catalog, type) => catalog.widgets.find((spec) => spec.type === type) ?? null;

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

// --- widget pictures ----------------------------------------------------------------------------
//
// `widgets/index.json` (written by `daemon/tools/widget_images.py`) lists one JPEG of the widget as
// the display draws it per type, value of each of its options but a generic widget's `topic` (its
// picture shows a fixed sample topic) and size: `<type>[-<value>…]_<w>x<h>`, the values in the
// catalog's option order. `cell` and `gap` are the board's cell size and the space between cells,
// in pixels.

const PICTURE_DIR = "widgets/";
// A grid without pictures: the cell height and margin it had before them.
export const PLAIN_GRID = Object.freeze({ cellHeight: 84, margin: 4 });

const isCells = (value) =>
  Array.isArray(value) &&
  value.length === 2 &&
  value.every((n) => Number.isInteger(n) && n > 0);

// The pictures' index (`{cell, gap, images}`), or null for anything else (no pictures).
export function parsePictures(body) {
  if (!isPlain(body) || !isCells(body.cell) || !isPlain(body.images)) return null;
  if (!Number.isInteger(body.gap) || body.gap < 0) return null;
  if (!Object.values(body.images).every(isCells)) return null;
  return { cell: [...body.cell], gap: body.gap, images: body.images };
}

// The generic widgets: their `topic` option names the view's source, not part of the picture's
// name (`GENERIC_WIDGETS` in `settings/layout_editor.py`).
const GENERIC_WIDGETS = Object.freeze(["list", "value", "counter"]);

// The picture's name for `spec` with the option values `chosen` at `size`; null when an option
// that names it has no value (`needTopic`: a generic widget's missing `topic` too).
function pictureStem(spec, chosen, size, needTopic) {
  const generic = GENERIC_WIDGETS.includes(spec.type);
  const values = [];
  for (const option of spec.options) {
    const value = chosen[option.name];
    const set = typeof value === "string" && value !== "";
    if (generic && option.name === "topic") {
      if (needTopic && !set) return null;
    } else if (!set) {
      return null;
    } else {
      values.push(value);
    }
  }
  return `${[spec.type, ...values].join("-")}_${size[0]}x${size[1]}`;
}

// The picture's path (relative to the panel's page) when the index lists it for `size`, else null.
function pictureOf(pictures, stem, size) {
  if (pictures === null || stem === null || !Object.hasOwn(pictures.images, stem)) return null;
  const [w, h] = pictures.images[stem];
  return w === size[0] && h === size[1] ? `${PICTURE_DIR}${encodeURIComponent(stem)}.jpg` : null;
}

// The picture of a placed widget (its options and size), or null: an unknown type, an option
// without a value (`topic` too) or a value the pictures do not have (a hand edit).
export function widgetPicture(pictures, catalog, widget) {
  const spec = specOf(catalog, widget.type);
  if (spec === null) return null;
  const chosen = isPlain(widget.options) ? widget.options : {};
  return pictureOf(pictures, pictureStem(spec, chosen, widget.size, true), widget.size);
}

// The picture of a palette tile: the minimum size with each option's default (a generic widget's
// without a topic).
function palettePicture(pictures, spec) {
  const defaults = Object.fromEntries(spec.options.map((option) => [option.name, option.default]));
  return pictureOf(pictures, pictureStem(spec, defaults, spec.min, false), spec.min);
}

// gridstack's `cellHeight` and `margin` (px) for a grid `width` pixels wide, so that a tile of
// any size has the proportions of the board's widget of that size: a column is a board cell plus
// its gap, the margin half the gap, both scaled to the width. `PLAIN_GRID` without pictures.
export function gridMetrics(width, pictures, columns = GRID.columns) {
  if (pictures === null || !(width > 0)) return PLAIN_GRID;
  const [cellW, cellH] = pictures.cell;
  const scale = width / (columns * (cellW + pictures.gap));
  return { cellHeight: scale * (cellH + pictures.gap), margin: (scale * pictures.gap) / 2 };
}

// One palette tile per catalog widget, in the catalog's order: `size` its minimum, `draggable`
// false for a generic widget no topic offers a view for (`mark` `no_topics`), `mark`
// `module_off` for a widget that would show no data, `picture` the widget at its minimum size with
// the options' defaults (null: none).
export function paletteEntries(catalog, pictures = null) {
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
      picture: palettePicture(pictures, spec),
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

const overlaps = (a, b) =>
  a.at[0] < b.at[0] + b.size[0] &&
  b.at[0] < a.at[0] + a.size[0] &&
  a.at[1] < b.at[1] + b.size[1] &&
  b.at[1] < a.at[1] + a.size[1];

// Whether the widget at `index` is not where the key says gridstack can draw it: past the grid's
// edge, or on cells of a widget before it on the screen (a hand edit; gridstack moves it).
export function misplaced(layout, screen, index) {
  const widgets = layout.screens[screen].widgets;
  const { at, size } = widgets[index];
  const outside =
    at[0] < 0 || at[1] < 0 || at[0] + size[0] > GRID.columns || at[1] + size[1] > GRID.rows;
  return outside || widgets.slice(0, index).some((other) => overlaps(other, widgets[index]));
}

// Whether the widget at `index` already has `value` as its `key` (`at` or `size`): gridstack
// reports the end of every drag and resize, also one that changed nothing.
export function unchanged(layout, screen, index, key, value) {
  const widget = layout.screens[screen]?.widgets[index];
  return widget !== undefined && widget[key][0] === value[0] && widget[key][1] === value[1];
}

// A placed tile at `index` of `screen` (an index the layout has): `{node, name, icon, size, known,
// misplaced, off, picture, marks, errors}`. Marks: `unknown_widget` for a type the catalog does
// not know, `<option>: — wybierz —` for each option without a value, `module_off` for a widget
// that would show no data (`off`), `misplaced` for one gridstack cannot draw where the key has
// it. `errors` are the tile's from `errorTargets` (`tiles`). `picture`: `widgetPicture`'s.
export function tileView(layout, screen, index, catalog, targets, pictures = null) {
  const widget = layout.screens[screen].widgets[index];
  const state = widgetState(layout, screen, index, catalog);
  const spec = specOf(catalog, widget.type);
  const marks = [];
  if (!state.known) marks.push({ code: "panel.layout.unknown_widget" });
  for (const name of state.missing) {
    const option = spec.options.find((o) => o.name === name);
    marks.push({ code: option.text_key, choose: true });
  }
  const off = state.known && state.missing.length === 0 && !state.available;
  if (off) marks.push({ code: "panel.layout.module_off" });
  const away = misplaced(layout, screen, index);
  if (away) marks.push({ code: "panel.layout.misplaced" });
  return {
    node: gridNode(widget, state),
    name: spec ? { code: spec.text_key } : { text: widget.type },
    icon: spec ? spec.icon : "dashboard",
    size: sizeText(widget.size),
    known: state.known,
    misplaced: away,
    off,
    picture: widgetPicture(pictures, catalog, widget),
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

// The screen of the first widget or screen error (`errorTargets`), or null for none.
export function firstInvalidScreen(targets) {
  const tiles = [...targets.tiles.keys()].map((key) => Number(key.split(".")[0]));
  const screens = [...targets.tabs.keys(), ...tiles];
  return screens.length === 0 ? null : Math.min(...screens);
}

// How many segments of an error's path its place on the page (`errorTargets`) already names.
const DEPTH = Object.freeze({ tile: 5, tab: 3, bar: 2, other: 1 });

// An error's path below its place on the page: `tile` (`layout.screens.<s>.widgets.<w>`), `tab`
// (`layout.screens.<s>`), `bar` (`layout.bar`) or `other` (`layout`); "" for the place itself.
export const errorWhere = (error, place) => joinPath(error.path.slice(DEPTH[place]));

// The cell under a dragged copy of a palette tile: `point` the pointer, `offset` where on the
// copy it holds it, `box` the grid's rectangle (`{left, top, width, height}`), `grid` its
// `{columns, rows}`. The nearest cell to the copy's corner, possibly off the grid.
export function cellUnder(point, offset, box, grid) {
  return [
    Math.round(((point.x - offset.x - box.left) * grid.columns) / box.width),
    Math.round(((point.y - offset.y - box.top) * grid.rows) / box.height),
  ];
}
