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
  gridMetrics,
  misplaced,
  optionChoices,
  paletteEntries,
  parsePictures,
  PLAIN_GRID,
  screenInvalid,
  sizeText,
  tileView,
  unchanged,
  widgetPicture,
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
    picture: null,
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
    off: false,
    picture: null,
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
  assert.equal(mic.off, true);
  assert.equal(unknown.off, false);
  assert.equal(value.off, false);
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

// --- widget pictures -------------------------------------------------------------------------

const PICTURES = parsePictures({
  cell: [118, 82],
  gap: 12,
  images: {
    "mail_3x2": [3, 2],
    "mail_4x2": [4, 2],
    "messenger-messenger_3x1": [3, 1],
    "messenger-whatsapp_6x4": [6, 4],
    "value_1x1": [1, 1],
    "value_2x1": [2, 1],
    "agent_usage-claude_3x2": [3, 2],
  },
});
// The committed pictures of the daemon's catalog (`daemon/tools/widget_images.py`).
const COMMITTED = parsePictures(
  JSON.parse(
    readFileSync(
      new URL("../../src/zerknij/settings_ui/widgets/index.json", import.meta.url),
    ),
  ),
);

const widget = (type, size, options) => ({ type, at: [0, 0], size, ...(options && { options }) });

test("a widget's picture names its type, option values and size", () => {
  assert.equal(widgetPicture(PICTURES, catalog, widget("mail", [3, 2])), "widgets/mail_3x2.jpg");
  assert.equal(widgetPicture(PICTURES, catalog, widget("mail", [4, 2])), "widgets/mail_4x2.jpg");
  assert.equal(
    widgetPicture(PICTURES, catalog, widget("messenger", [6, 4], { app: "whatsapp" })),
    "widgets/messenger-whatsapp_6x4.jpg",
  );
  // A generic widget's topic is not in the name: every topic shows the sample one.
  assert.equal(
    widgetPicture(PICTURES, catalog, widget("value", [2, 1], { topic: "weather" })),
    "widgets/value_2x1.jpg",
  );
  assert.equal(
    widgetPicture(PICTURES, catalog, widget("value", [1, 1], { topic: "hand-written" })),
    "widgets/value_1x1.jpg",
  );
});

test("no picture: unknown type, missing option or topic, a value or size not drawn", () => {
  const none = [
    widget("gadget", [2, 2]),
    widget("mail", [5, 4]),
    widget("messenger", [3, 1]),
    widget("messenger", [3, 1], { app: "telegram" }),
    widget("messenger", [3, 1], { app: "" }),
    widget("messenger", [3, 1], { app: 3 }),
    widget("value", [1, 1]),
    widget("value", [1, 1], { topic: null }),
    widget("agent_usage", [3, 2], { agent: "codex" }),
  ];
  for (const w of none) assert.equal(widgetPicture(PICTURES, catalog, w), null, JSON.stringify(w));
  assert.equal(widgetPicture(null, catalog, widget("mail", [3, 2])), null);
  // An index entry whose cells disagree with its name is not trusted.
  const wrong = parsePictures({ cell: [118, 82], gap: 12, images: { mail_3x2: [3, 3] } });
  assert.equal(widgetPicture(wrong, catalog, widget("mail", [3, 2])), null);
});

test("tiles and palette tiles carry their pictures", () => {
  const layout = sample();
  assert.equal(tileView(layout, 0, 0, catalog, NO_ERRORS, PICTURES).picture, "widgets/mail_3x2.jpg");
  // value without a topic: the static tile.
  assert.equal(tileView(layout, 0, 1, catalog, NO_ERRORS, PICTURES).picture, null);
  assert.equal(tileView(layout, 0, 2, catalog, NO_ERRORS, PICTURES).picture, null);
  const byType = Object.fromEntries(
    paletteEntries(catalog, PICTURES).map((entry) => [entry.type, entry]),
  );
  assert.equal(byType.mail.picture, "widgets/mail_3x2.jpg");
  assert.equal(byType.messenger.picture, "widgets/messenger-messenger_3x1.jpg");
  assert.equal(byType.agent_usage.picture, "widgets/agent_usage-claude_3x2.jpg");
  assert.equal(byType.value.picture, "widgets/value_1x1.jpg");
  assert.equal(byType.cpu.picture, null);
});

test("the committed pictures cover every palette tile and size of the catalog", () => {
  assert.notEqual(COMMITTED, null);
  for (const entry of paletteEntries(catalog, COMMITTED)) {
    assert.match(entry.picture ?? "", /^widgets\/.+\.jpg$/, entry.type);
  }
  // Every combination of the options' values (a topic without values: any topic name).
  const combinations = (options) =>
    options.reduce(
      (sets, option) => {
        const values = option.values.length > 0 ? option.values.map((v) => v.value) : ["x"];
        return sets.flatMap((set) => values.map((value) => ({ ...set, [option.name]: value })));
      },
      [{}],
    );
  let checked = 0;
  for (const spec of catalog.widgets) {
    for (const options of combinations(spec.options)) {
      for (let w = spec.min[0]; w <= spec.max[0]; w++) {
        for (let h = spec.min[1]; h <= spec.max[1]; h++) {
          const found = widgetPicture(COMMITTED, catalog, widget(spec.type, [w, h], options));
          assert.notEqual(found, null, `${spec.type} ${JSON.stringify(options)} ${w}×${h}`);
          checked++;
        }
      }
    }
  }
  assert.equal(checked, Object.keys(COMMITTED.images).length);
});

test("a typed widget's option named topic is part of the picture's name", () => {
  const custom = {
    widgets: [
      {
        type: "gauge",
        options: [{ name: "topic", values: [{ value: "a" }, { value: "b" }], default: "a" }],
        min: [1, 1],
        max: [1, 1],
      },
    ],
  };
  const pictures = parsePictures({ cell: [118, 82], gap: 12, images: { "gauge-b_1x1": [1, 1] } });
  assert.equal(
    widgetPicture(pictures, custom, widget("gauge", [1, 1], { topic: "b" })),
    "widgets/gauge-b_1x1.jpg",
  );
  assert.equal(widgetPicture(pictures, custom, widget("gauge", [1, 1], { topic: "a" })), null);
});

test("pictures index: only a well-formed one is used", () => {
  for (const body of [
    null,
    [],
    { cell: [118], gap: 12, images: {} },
    { cell: [118, 82], gap: -1, images: {} },
    { cell: [118, 82], gap: 12, images: [] },
    { cell: [118, 82], gap: 12, images: { a_1x1: [1] } },
    { cell: [118, 82], gap: 12, images: { a_1x1: [0, 1] } },
  ]) {
    assert.equal(parsePictures(body), null, JSON.stringify(body));
  }
});

test("the grid's cells keep the board's proportions", () => {
  assert.deepEqual(gridMetrics(780, null), PLAIN_GRID);
  assert.deepEqual(gridMetrics(0, PICTURES), PLAIN_GRID);
  // 780 px for 6 columns of 118 + 12: the board's pixels one to one.
  assert.deepEqual(gridMetrics(780, PICTURES), { cellHeight: 94, margin: 6 });
  const { cellHeight, margin } = gridMetrics(1000, PICTURES);
  const column = 1000 / 6;
  // A tile w×h cells is w columns and h rows less a margin on each side.
  for (const [w, h] of [
    [1, 1],
    [3, 2],
    [6, 4],
  ]) {
    const tileW = w * column - 2 * margin;
    const tileH = h * cellHeight - 2 * margin;
    const boardW = w * 118 + (w - 1) * 12;
    const boardH = h * 82 + (h - 1) * 12;
    assert.ok(Math.abs(tileW / tileH - boardW / boardH) < 1e-9, `${w}×${h}`);
  }
});
