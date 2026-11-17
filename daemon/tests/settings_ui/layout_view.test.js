// What the layout editor page shows, worked out without the DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { errorTargets } from "../../src/zerknij/settings_ui/lib/layout_draft.js";
import {
  afterRemove,
  barEntryView,
  cellUnder,
  clampIndex,
  editorView,
  errorWhere,
  firstInvalidScreen,
  followMove,
  misplaced,
  optionChoices,
  paletteEntries,
  screenInvalid,
  sizeText,
  tileView,
  unchanged,
} from "../../src/zerknij/settings_ui/lib/layout_view.js";

const catalog = JSON.parse(readFileSync(new URL("./fixtures/layout_editor.json", import.meta.url)));
const NO_ERRORS = errorTargets([]);

function sample() {
  return {
    bar: ["mail"],
    screens: [
      {
        name: "Start",
        icon: "schedule",
        widgets: [
          { type: "mail", at: [0, 0], size: [3, 2] },
          { type: "value", at: [3, 0], size: [1, 1] },
          { type: "gadget", at: [0, 2], size: [2, 2] },
          { type: "mic", at: [4, 0], size: [2, 1] },
          { type: "disk", at: [3, 3], size: [3, 1] },
        ],
      },
      { name: "Drugi", icon: "dashboard", widgets: [] },
    ],
  };
}

test("editor view of no key, a key and a malformed key", () => {
  assert.deepEqual(editorView(undefined, catalog), { mode: "default", layout: catalog.default });
  assert.deepEqual(editorView(null, catalog), { mode: "default", layout: catalog.default });
  const layout = sample();
  assert.deepEqual(editorView(layout, catalog), { mode: "key", layout });
  assert.deepEqual(editorView({ screens: "x" }, catalog), { mode: "malformed", layout: null });
  assert.deepEqual(editorView([], catalog), { mode: "malformed", layout: null });
});

test("selection follows a move and a removal", () => {
  assert.equal(followMove(2, 2, 0), 0);
  assert.equal(followMove(0, 2, 0), 1);
  assert.equal(followMove(1, 0, 2), 0);
  assert.equal(followMove(3, 0, 2), 3);
  assert.equal(afterRemove(2, 2), 1);
  assert.equal(afterRemove(0, 0), 0);
  assert.equal(afterRemove(3, 1), 2);
  assert.equal(afterRemove(1, 3), 1);
  assert.equal(clampIndex(5, 3), 2);
  assert.equal(clampIndex(-1, 3), 0);
  assert.equal(clampIndex(4, 0), 0);
  assert.equal(sizeText([3, 2]), "3×2");
});

test("palette marks off modules and generic widgets without topics", () => {
  const entries = paletteEntries(catalog);
  assert.deepEqual(
    entries.map((entry) => entry.type),
    catalog.widgets.map((spec) => spec.type),
  );
  const byType = Object.fromEntries(entries.map((entry) => [entry.type, entry]));
  assert.deepEqual(byType.mail, {
    type: "mail",
    name: { code: "mail.widget.mail" },
    icon: "mail",
    size: [3, 2],
    draggable: true,
    mark: null,
  });
  assert.equal(byType.mic.draggable, true);
  assert.deepEqual(byType.mic.mark, { code: "panel.layout.module_off" });
  assert.equal(byType.list.draggable, false);
  assert.deepEqual(byType.list.mark, { code: "panel.layout.no_topics" });
  assert.equal(byType.value.draggable, true);
  assert.equal(byType.value.mark, null);
});

test("tile view of a known, a missing option, an unknown and an off widget", () => {
  const layout = sample();
  const mail = tileView(layout, 0, 0, catalog, NO_ERRORS);
  assert.deepEqual(mail, {
    node: { x: 0, y: 0, w: 3, h: 2, minW: 3, minH: 2, maxW: 6, maxH: 4, locked: true },
    name: { code: "mail.widget.mail" },
    icon: "mail",
    size: "3×2",
    known: true,
    misplaced: false,
    range: { min: "3×2", max: "6×4" },
    marks: [],
    errors: [],
  });
  const value = tileView(layout, 0, 1, catalog, NO_ERRORS);
  assert.deepEqual(value.marks, [{ code: "panel.layout.option.topic", choose: true }]);
  const unknown = tileView(layout, 0, 2, catalog, NO_ERRORS);
  assert.deepEqual(unknown.node, {
    x: 0,
    y: 2,
    w: 2,
    h: 2,
    minW: 2,
    minH: 2,
    maxW: 2,
    maxH: 2,
    noResize: true,
    locked: true,
  });
  assert.deepEqual(unknown.name, { text: "gadget" });
  assert.equal(unknown.icon, "dashboard");
  assert.equal(unknown.range, null);
  assert.deepEqual(unknown.marks, [{ code: "panel.layout.unknown_widget" }]);
  const mic = tileView(layout, 0, 3, catalog, NO_ERRORS);
  assert.deepEqual(mic.marks, [{ code: "panel.layout.module_off" }]);
});

test("tile range holds a hand-written size outside the catalog's", () => {
  // disk: min 2×1, max 6×1; the key says 3×1 (in range) — widen it by hand to 3×2.
  const layout = sample();
  layout.screens[0].widgets[4].size = [3, 2];
  layout.screens[0].widgets[4].at = [3, 2];
  const disk = tileView(layout, 0, 4, catalog, NO_ERRORS);
  assert.equal(disk.node.maxH, 2);
  assert.equal(disk.node.minH, 1);
});

test("tile errors come from the error targets", () => {
  const errors = [
    {
      path: ["layout", "screens", 0, "widgets", 1, "options", "topic"],
      code: "missing",
      params: {},
    },
    { path: ["layout", "screens", 1, "name"], code: "string_too_short", params: {} },
  ];
  const targets = errorTargets(errors);
  assert.deepEqual(tileView(sample(), 0, 1, catalog, targets).errors, [errors[0]]);
  assert.equal(screenInvalid(targets, 0), true);
  assert.equal(screenInvalid(targets, 1), true);
  assert.equal(screenInvalid(targets, 2), false);
  assert.equal(screenInvalid(NO_ERRORS, 0), false);
});

test("option choices: unset topic, chosen value and a value the catalog does not list", () => {
  assert.deepEqual(optionChoices(catalog, { type: "value", at: [0, 0], size: [1, 1] }), [
    {
      name: "topic",
      label: { code: "panel.layout.option.topic" },
      value: "",
      values: [{ value: "weather", label: { text: "weather" }, available: true }],
    },
  ]);
  const messenger = { type: "messenger", at: [0, 0], size: [3, 1], options: { app: "whatsapp" } };
  const [app] = optionChoices(catalog, messenger);
  assert.equal(app.value, "whatsapp");
  assert.deepEqual(
    app.values.map((v) => v.label),
    [{ code: "panel.layout.value.messenger" }, { code: "panel.layout.value.whatsapp" }],
  );
  const odd = { type: "messenger", at: [0, 0], size: [3, 1], options: { app: "signal" } };
  assert.deepEqual(optionChoices(catalog, odd)[0].values.at(-1), {
    value: "signal",
    label: { text: "signal" },
    available: false,
  });
  assert.deepEqual(optionChoices(catalog, { type: "gadget", at: [0, 0], size: [1, 1] }), []);
  assert.deepEqual(optionChoices(catalog, { type: "mail", at: [0, 0], size: [3, 2] }), []);
});

test("bar entry labels", () => {
  assert.deepEqual(barEntryView("mail", catalog), {
    label: { code: "panel.layout.bar.mail", params: {} },
    available: true,
  });
  assert.deepEqual(barEntryView({ counter: "weather" }, catalog), {
    label: { code: "panel.layout.bar.counter", params: { topic: "weather" } },
    available: true,
  });
  assert.deepEqual(barEntryView("fax", catalog), { label: { text: "fax" }, available: false });
  assert.deepEqual(barEntryView({ counter: "nope" }, catalog), {
    label: { text: '{"counter":"nope"}' },
    available: false,
  });
});

test("a widget off the grid or on an earlier one is misplaced", () => {
  const layout = sample();
  assert.deepEqual(
    layout.screens[0].widgets.map((_, index) => misplaced(layout, 0, index)),
    [false, false, false, false, false],
  );
  // value (3,0) moved onto mail (0,0 3×2): the later one is misplaced, not the earlier.
  layout.screens[0].widgets[1].at = [2, 1];
  assert.equal(misplaced(layout, 0, 0), false);
  assert.equal(misplaced(layout, 0, 1), true);
  // Past the right edge, past the bottom, before the start.
  for (const [at, size] of [[[5, 0], [2, 1]], [[0, 3], [2, 2]], [[-1, 0], [1, 1]]]) {
    const widgets = [{ type: "mail", at, size }];
    const one = { bar: [], screens: [{ name: "A", icon: "x", widgets }] };
    assert.equal(misplaced(one, 0, 0), true, JSON.stringify(at));
  }
  const view = tileView(layout, 0, 1, catalog, NO_ERRORS);
  assert.equal(view.misplaced, true);
  assert.deepEqual(view.marks.at(-1), { code: "panel.layout.misplaced" });
  assert.equal(tileView(layout, 0, 0, catalog, NO_ERRORS).marks.length, 0);
});

test("a grid report that changes nothing is unchanged", () => {
  const layout = sample();
  assert.equal(unchanged(layout, 0, 0, "at", [0, 0]), true);
  assert.equal(unchanged(layout, 0, 0, "at", [0, 1]), false);
  assert.equal(unchanged(layout, 0, 0, "size", [3, 2]), true);
  assert.equal(unchanged(layout, 0, 0, "size", [3, 3]), false);
  assert.equal(unchanged(layout, 0, 9, "at", [0, 0]), false);
  assert.equal(unchanged(layout, 5, 0, "at", [0, 0]), false);
});

test("the first screen with an error", () => {
  assert.equal(firstInvalidScreen(NO_ERRORS), null);
  const at = (...path) => ({ path: ["layout", ...path], code: "x", params: {} });
  assert.equal(firstInvalidScreen(errorTargets([at("screens", 3, "widgets", 0, "at")])), 3);
  assert.equal(
    firstInvalidScreen(errorTargets([at("screens", 3, "widgets", 0), at("screens", 1, "name")])),
    1,
  );
  assert.equal(firstInvalidScreen(errorTargets([at("bar", 0), at("version")])), null);
});

test("an error's path below its place", () => {
  const at = (...path) => ({ path: ["layout", ...path], code: "x", params: {} });
  const targets = errorTargets([
    at("screens", 0, "widgets", 1, "options", "topic"),
    at("screens", 0, "widgets", 2),
    at("screens", 1, "name"),
    at("bar", 2),
    at("bar"),
    at("extra"),
  ]);
  assert.deepEqual(
    targets.tiles.get("0.1").map((e) => errorWhere(e, "tile")),
    ["options.topic"],
  );
  assert.deepEqual(targets.tiles.get("0.2").map((e) => errorWhere(e, "tile")), [""]);
  assert.deepEqual(targets.tabs.get(1).map((e) => errorWhere(e, "tab")), ["name"]);
  assert.deepEqual(targets.bar.map((e) => errorWhere(e, "bar")), ["2", ""]);
  assert.deepEqual(targets.other.map((e) => errorWhere(e, "other")), ["extra"]);
});

test("the cell under a dragged palette copy", () => {
  const box = { left: 100, top: 50, width: 600, height: 400 };
  const grid = { columns: 6, rows: 4 };
  // Cells are 100×100; the copy is held 20,30 from its corner.
  assert.deepEqual(cellUnder({ x: 120, y: 80 }, { x: 20, y: 30 }, box, grid), [0, 0]);
  assert.deepEqual(cellUnder({ x: 375, y: 285 }, { x: 20, y: 30 }, box, grid), [3, 2]);
  assert.deepEqual(cellUnder({ x: 345, y: 270 }, { x: 20, y: 30 }, box, grid), [2, 2]);
  assert.deepEqual(cellUnder({ x: 30, y: 80 }, { x: 20, y: 30 }, box, grid), [-1, 0]);
});
