// The layout editor's model: the `layout` key edited without the DOM.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import {
  GRID,
  LIMITS,
  addBarEntry,
  addScreen,
  barChoices,
  errorTargets,
  materialize,
  moveBarEntry,
  moveScreen,
  moveWidget,
  parseLayout,
  placeWidget,
  removeBarEntry,
  removeScreen,
  removeWidget,
  resizeWidget,
  setOption,
  setScreen,
  widgetState,
} from "../../src/zerknij/settings_ui/lib/layout_draft.js";

const catalog = JSON.parse(readFileSync(new URL("./fixtures/layout_editor.json", import.meta.url)));
const copy = (value) => JSON.parse(JSON.stringify(value));
const nameFor = (n) => `Ekran ${n}`;

// One screen: mail at 0,0 (3×2, min 3×2, max 6×4), cpu at 3,0 (2×2, min 2×2, max 6×4).
function sample() {
  return {
    bar: ["mail"],
    screens: [
      {
        name: "Start",
        icon: "schedule",
        color: "orange",
        widgets: [
          { type: "mail", at: [0, 0], size: [3, 2] },
          { type: "cpu", at: [3, 0], size: [2, 2] },
        ],
      },
      { name: "Druga", icon: "dashboard", widgets: [] },
    ],
  };
}

const widgets = (layout, screen = 0) => layout.screens[screen].widgets;

test("the fixture is an editor payload over the whole widget table", () => {
  assert.deepEqual(catalog.grid, GRID);
  assert.deepEqual(catalog.limits, LIMITS);
  // The plan's table "Widget icons and names": every type with its icon.
  const icons = {
    meeting_next: "event",
    meetings_today: "calendar_month",
    tasks: "task_alt",
    weather_now: "cloud",
    weather_hours: "schedule",
    mail: "mail",
    chats: "forum",
    messenger: "chat",
    jira: "confirmation_number",
    bitbucket: "merge",
    agent_usage: "monitoring",
    agent_sessions: "smart_toy",
    cpu: "memory",
    memory: "database",
    temperature: "monitoring",
    network: "language",
    disk: "folder",
    processes: "terminal",
    player: "music_note",
    mic: "mic",
    macros: "bolt",
    list: "description",
    value: "star",
    counter: "receipt_long",
  };
  assert.equal(catalog.widgets.length, Object.keys(icons).length);
  assert.deepEqual(Object.fromEntries(catalog.widgets.map((w) => [w.type, w.icon])), icons);
  assert.ok(catalog.widgets.some((w) => w.module === "mic" && !w.available));
  assert.ok(catalog.bar.some((b) => typeof b.entry === "object" && b.entry.counter === "weather"));
  assert.ok(parseLayout(catalog.default).layout);
});

test("parse well-formed and malformed values", () => {
  for (const value of [
    catalog.default,
    sample(),
    { bar: [], screens: [] },
    { bar: [{ counter: "x" }, "nope"], screens: [{ name: "", icon: "?", widgets: [] }], extra: 1 },
    { bar: [], screens: [{ name: "A", icon: "x", widgets: [{ type: "?", at: [9, 9], size: [0, 7] }] }] },
  ]) {
    assert.deepEqual(parseLayout(value), { layout: value });
    assert.equal(parseLayout(value).layout, value);
  }
  const screen = (fields) => ({ bar: [], screens: [{ name: "A", icon: "x", widgets: [], ...fields }] });
  const widget = (fields) =>
    screen({ widgets: [{ type: "cpu", at: [0, 0], size: [2, 2], ...fields }] });
  for (const value of [
    undefined,
    null,
    "layout",
    7,
    [],
    { bar: [] },
    { screens: [] },
    { bar: {}, screens: [] },
    { bar: [], screens: {} },
    { bar: [], screens: [null] },
    { bar: [], screens: ["A"] },
    screen({ name: 1 }),
    screen({ name: undefined }),
    screen({ icon: null }),
    screen({ widgets: {} }),
    screen({ widgets: [null] }),
    widget({ type: 3 }),
    widget({ type: undefined }),
    widget({ at: [0] }),
    widget({ at: [0, 0, 0] }),
    widget({ at: ["0", 0] }),
    widget({ at: { 0: 0, 1: 0 } }),
    widget({ size: [1.5, 2] }),
    widget({ size: undefined }),
  ]) {
    assert.deepEqual(parseLayout(value), { malformed: true }, JSON.stringify(value));
  }
});

test("materialize copies the default", () => {
  for (const missing of [undefined, null]) {
    const value = materialize(missing, catalog);
    assert.deepEqual(value, catalog.default);
    assert.notEqual(value, catalog.default);
    assert.notEqual(value.screens[0], catalog.default.screens[0]);
    value.screens[0].widgets[0].at[0] = 5;
    assert.equal(catalog.default.screens[0].widgets[0].at[0], 0);
  }
  const own = sample();
  assert.equal(materialize(own, catalog), own);
});

test("place at minimum size with option defaults", () => {
  let layout = placeWidget(sample(), 0, "messenger", [0, 2], catalog);
  assert.deepEqual(widgets(layout)[2], {
    type: "messenger",
    at: [0, 2],
    size: [3, 1],
    options: { app: "messenger" },
  });
  assert.deepEqual(Object.keys(widgets(layout)[2]), ["type", "at", "size", "options"]);
  layout = placeWidget(layout, 0, "agent_usage", [3, 2], catalog);
  assert.deepEqual(widgets(layout)[3], {
    type: "agent_usage",
    at: [3, 2],
    size: [3, 2],
    options: { agent: "claude" },
  });
  // No default for `topic` and none for a widget without options: no `options` at all.
  layout = placeWidget(sample(), 1, "value", [5, 3], catalog);
  assert.deepEqual(widgets(layout, 1), [{ type: "value", at: [5, 3], size: [1, 1] }]);
  layout = placeWidget(layout, 1, "cpu", [0, 0], catalog);
  assert.deepEqual(widgets(layout, 1)[1], { type: "cpu", at: [0, 0], size: [2, 2] });
  // A widget of a module that is off is placed all the same.
  layout = placeWidget(layout, 1, "mic", [0, 3], catalog);
  assert.deepEqual(widgets(layout, 1)[2], { type: "mic", at: [0, 3], size: [2, 1] });
  assert.throws(() => placeWidget(sample(), 0, "nope", [0, 3], catalog), TypeError);
});

test("place refuses outside and overlap", () => {
  const layout = sample();
  for (const at of [[4, 2], [0, 4], [-1, 2], [0, -1], [5, 3], [0.5, 2], ["0", 2], [0], null]) {
    assert.deepEqual(placeWidget(layout, 0, "messenger", at, catalog), { refused: "outside" }, String(at));
  }
  // Touching the corner of a full grid fits.
  assert.ok(placeWidget(layout, 0, "messenger", [3, 3], catalog).screens);
  for (const at of [[0, 0], [2, 1], [3, 1], [4, 0]]) {
    assert.deepEqual(placeWidget(layout, 0, "cpu", at, catalog), { refused: "overlap" }, String(at));
  }
});

test("move refuses overlap and keeps others", () => {
  const layout = sample();
  const moved = moveWidget(layout, 0, 1, [4, 2]);
  assert.deepEqual(widgets(moved)[1], { type: "cpu", at: [4, 2], size: [2, 2] });
  assert.equal(widgets(moved)[0], widgets(layout)[0]);
  assert.equal(moved.screens[1], layout.screens[1]);
  assert.equal(moved.bar, layout.bar);
  assert.equal(moved.screens[0].color, "orange");
  // Its own old cells do not count.
  assert.deepEqual(widgets(moveWidget(layout, 0, 1, [4, 0]))[1].at, [4, 0]);
  assert.deepEqual(moveWidget(layout, 0, 1, [2, 0]), { refused: "overlap" });
  assert.deepEqual(moveWidget(layout, 0, 0, [1, 1]), { refused: "overlap" });
  assert.deepEqual(moveWidget(layout, 0, 1, [5, 0]), { refused: "outside" });
  assert.deepEqual(moveWidget(layout, 0, 1, [0, 3]), { refused: "outside" });
  // A widget of an unknown type moves too.
  const unknown = { ...sample(), screens: [{ name: "A", icon: "x", widgets: [{ type: "?", at: [0, 0], size: [1, 1] }] }] };
  assert.deepEqual(widgets(moveWidget(unknown, 0, 0, [5, 3]))[0], { type: "?", at: [5, 3], size: [1, 1] });
  // An index outside the list leaves the layout as it is.
  assert.equal(moveWidget(layout, 0, 7, [0, 3]), layout);
  assert.equal(moveWidget(layout, 5, 0, [0, 3]), layout);
});

test("resize within min and max only", () => {
  const layout = sample();
  assert.deepEqual(widgets(resizeWidget(layout, 0, 0, [3, 4], catalog))[0].size, [3, 4]);
  assert.deepEqual(widgets(resizeWidget(layout, 0, 1, [3, 4], catalog))[1].size, [3, 4]);
  assert.equal(widgets(resizeWidget(layout, 0, 1, [3, 4], catalog))[0], widgets(layout)[0]);
  for (const size of [[2, 2], [3, 1], [0, 2], [3, 5], [7, 2], [2.5, 2], null]) {
    assert.deepEqual(resizeWidget(layout, 0, 0, size, catalog), { refused: "size" }, String(size));
  }
  // Within its range but past the grid's edge, or onto another widget.
  assert.deepEqual(resizeWidget(layout, 0, 1, [4, 2], catalog), { refused: "outside" });
  assert.deepEqual(resizeWidget(layout, 0, 0, [4, 2], catalog), { refused: "overlap" });
  // `processes` (max 3×4) and `mic` (max 6×1).
  const tall = placeWidget(sample(), 1, "processes", [0, 0], catalog);
  assert.deepEqual(resizeWidget(tall, 1, 0, [4, 4], catalog), { refused: "size" });
  const thin = placeWidget(sample(), 1, "mic", [0, 0], catalog);
  assert.deepEqual(resizeWidget(thin, 1, 0, [2, 2], catalog), { refused: "size" });
  // An unknown type is never resized.
  const unknown = { bar: [], screens: [{ name: "A", icon: "x", widgets: [{ type: "?", at: [0, 0], size: [1, 1] }] }] };
  assert.deepEqual(resizeWidget(unknown, 0, 0, [1, 1], catalog), { refused: "size" });
});

test("remove and set option keep the yaml shape", () => {
  const layout = placeWidget(sample(), 0, "messenger", [0, 2], catalog);
  const removed = removeWidget(layout, 0, 0);
  assert.deepEqual(
    widgets(removed).map((w) => w.type),
    ["cpu", "messenger"],
  );
  assert.equal(removeWidget(layout, 0, 9), layout);
  const whatsapp = setOption(layout, 0, 2, "app", "whatsapp");
  assert.deepEqual(widgets(whatsapp)[2].options, { app: "whatsapp" });
  // Setting an option keeps the options' order.
  const two = setOption(setOption(layout, 0, 2, "extra", 1), 0, 2, "app", "whatsapp");
  assert.deepEqual(Object.keys(widgets(two)[2].options), ["app", "extra"]);
  // Unset: the option goes, and `options` with its last one.
  for (const empty of [null, undefined, ""]) {
    const unset = setOption(layout, 0, 2, "app", empty);
    assert.deepEqual(widgets(unset)[2], { type: "messenger", at: [0, 2], size: [3, 1] });
  }
  const listed = setOption(placeWidget(sample(), 1, "list", [0, 0], catalog), 1, 0, "topic", "weather");
  assert.deepEqual(widgets(listed, 1)[0], {
    type: "list",
    at: [0, 0],
    size: [2, 2],
    options: { topic: "weather" },
  });
  // Screens: `color` only when set.
  const plain = setScreen(layout, 0, { color: null });
  assert.deepEqual(Object.keys(plain.screens[0]), ["name", "icon", "widgets"]);
  for (const color of [undefined, ""]) {
    assert.equal(Object.hasOwn(setScreen(layout, 0, { color }).screens[0], "color"), false);
  }
  const renamed = setScreen(plain, 0, { name: "Dom", icon: "home", color: "blue" });
  assert.deepEqual(
    { ...renamed.screens[0], widgets: [] },
    { name: "Dom", icon: "home", color: "blue", widgets: [] },
  );
  assert.deepEqual(Object.keys(renamed.screens[0]), ["name", "icon", "color", "widgets"]);
  assert.equal(renamed.screens[0].widgets, plain.screens[0].widgets);
  // Fields left out of the change stay.
  assert.equal(setScreen(layout, 0, { name: "X" }).screens[0].color, "orange");
  assert.equal(setScreen(layout, 9, { name: "X" }), layout);
});

test("screens from 1 to 8 with lowest free name", () => {
  let layout = { bar: [], screens: [{ name: "Ekran 1", icon: "home", widgets: [] }, { name: "Ekran 3", icon: "home", widgets: [] }] };
  layout = addScreen(layout, nameFor);
  assert.deepEqual(layout.screens[2], { name: "Ekran 2", icon: "dashboard", widgets: [] });
  assert.deepEqual(Object.keys(layout.screens[2]), ["name", "icon", "widgets"]);
  layout = addScreen(layout, nameFor);
  assert.equal(layout.screens[3].name, "Ekran 4");
  while (layout.screens.length < LIMITS.screens) layout = addScreen(layout, nameFor);
  assert.deepEqual(
    layout.screens.map((s) => s.name),
    ["Ekran 1", "Ekran 3", "Ekran 2", "Ekran 4", "Ekran 5", "Ekran 6", "Ekran 7", "Ekran 8"],
  );
  assert.deepEqual(addScreen(layout, nameFor), { refused: "screens" });
  while (layout.screens.length > 1) {
    const next = removeScreen(layout, 0);
    assert.equal(next.screens.length, layout.screens.length - 1);
    assert.deepEqual(next.screens, layout.screens.slice(1));
    layout = next;
  }
  assert.deepEqual(removeScreen(layout, 0), { refused: "screens" });
  const two = sample();
  assert.equal(removeScreen(two, 4), two);
});

test("move screen", () => {
  const layout = addScreen(sample(), nameFor);
  const names = (value) => value.screens.map((s) => s.name);
  assert.deepEqual(names(moveScreen(layout, 0, 2)), ["Druga", "Ekran 1", "Start"]);
  assert.deepEqual(names(moveScreen(layout, 2, 0)), ["Ekran 1", "Start", "Druga"]);
  assert.equal(moveScreen(layout, 0, 2).screens[2], layout.screens[0]);
  for (const [from, to] of [[0, 3], [-1, 0], [3, 0], [0.5, 1], [1, 1]]) {
    assert.equal(moveScreen(layout, from, to), layout);
  }
});

test("bar up to 6 without duplicates", () => {
  let layout = sample();
  layout = addBarEntry(layout, "chats");
  layout = addBarEntry(layout, { counter: "weather" });
  assert.deepEqual(layout.bar, ["mail", "chats", { counter: "weather" }]);
  assert.deepEqual(addBarEntry(layout, "mail"), { refused: "duplicate" });
  assert.deepEqual(addBarEntry(layout, { counter: "weather" }), { refused: "duplicate" });
  for (const entry of ["jira", "bitbucket", "messengers"]) layout = addBarEntry(layout, entry);
  assert.equal(layout.bar.length, LIMITS.bar);
  assert.deepEqual(addBarEntry(layout, { counter: "other" }), { refused: "bar" });
  assert.deepEqual(moveBarEntry(layout, 2, 0).bar.slice(0, 3), [{ counter: "weather" }, "mail", "chats"]);
  assert.equal(moveBarEntry(layout, 0, 6), layout);
  assert.equal(moveBarEntry(layout, 2, 2), layout);
  const removed = removeBarEntry(layout, 2);
  assert.deepEqual(removed.bar, ["mail", "chats", "jira", "bitbucket", "messengers"]);
  assert.equal(removeBarEntry(layout, 6), layout);
  // The entry added is the layout's own value, not the catalog's object.
  const entry = catalog.bar.at(-1).entry;
  const added = addBarEntry(sample(), entry);
  assert.deepEqual(added.bar.at(-1), entry);
  assert.notEqual(added.bar.at(-1), entry);
});

test("bar choices exclude present entries", () => {
  const all = barChoices({ ...sample(), bar: [] }, catalog);
  assert.deepEqual(all, catalog.bar);
  const layout = { ...sample(), bar: ["mail", { counter: "weather" }, "jira"] };
  assert.deepEqual(
    barChoices(layout, catalog).map((choice) => choice.entry),
    ["chats", "messengers", "bitbucket"],
  );
  assert.equal(barChoices(layout, catalog)[0], catalog.bar[1]);
});

test("widget state of off, unknown and missing option", () => {
  let layout = { bar: [], screens: [{ name: "A", icon: "x", widgets: [] }] };
  layout = placeWidget(layout, 0, "mic", [0, 0], catalog);
  layout = placeWidget(layout, 0, "list", [0, 1], catalog);
  layout = placeWidget(layout, 0, "value", [2, 1], catalog);
  layout = placeWidget(layout, 0, "messenger", [3, 0], catalog);
  layout = placeWidget(layout, 0, "cpu", [3, 1], catalog);
  layout = setOption(layout, 0, 2, "topic", "weather");
  layout = {
    ...layout,
    screens: [
      {
        ...layout.screens[0],
        widgets: [
          ...widgets(layout),
          { type: "gauge", at: [5, 3], size: [1, 1] },
          { type: "value", at: [2, 2], size: [1, 1], options: { topic: "nowhere" } },
          { type: "agent_usage", at: [0, 3], size: [3, 1] },
        ],
      },
    ],
  };
  const state = (index) => widgetState(layout, 0, index, catalog);
  assert.deepEqual(state(0), { known: true, available: false, min: [2, 1], max: [6, 1], missing: [] });
  assert.deepEqual(state(1), { known: true, available: false, min: [2, 2], max: [6, 4], missing: ["topic"] });
  assert.deepEqual(state(2), { known: true, available: true, min: [1, 1], max: [3, 2], missing: [] });
  assert.deepEqual(state(3), { known: true, available: true, min: [3, 1], max: [6, 4], missing: [] });
  assert.deepEqual(state(4), { known: true, available: true, min: [2, 2], max: [6, 4], missing: [] });
  assert.deepEqual(state(5), { known: false, available: false, min: null, max: null, missing: [] });
  // A topic no view offers, and a required option left out by hand.
  assert.equal(state(6).available, false);
  assert.deepEqual(state(6).missing, []);
  assert.deepEqual(state(7).missing, ["agent"]);
  assert.equal(state(7).available, false);
  assert.equal(widgetState(layout, 0, 99, catalog), null);
});

test("error targets for tiles, tabs, bar and other", () => {
  const err = (...path) => ({ path, code: "core.error.x", params: {} });
  const tile = err("layout", "screens", 0, "widgets", 1, "size");
  const tileString = err("layout", "screens", "1", "widgets", "0");
  const tileOptions = err("layout", "screens", 0, "widgets", 1, "options", "topic");
  const tabName = err("layout", "screens", 1, "name");
  const tab = err("layout", "screens", 0);
  const tabWidgets = err("layout", "screens", 0, "widgets");
  const bar = err("layout", "bar");
  const barEntry = err("layout", "bar", 2);
  const screens = err("layout", "screens");
  const whole = err("layout");
  const unknownKey = err("layout", "pages");
  const elsewhere = err("ui", "language");
  const targets = errorTargets([
    tile,
    tileString,
    tileOptions,
    tabName,
    tab,
    tabWidgets,
    bar,
    barEntry,
    screens,
    whole,
    unknownKey,
    elsewhere,
  ]);
  assert.deepEqual(
    targets.tiles,
    new Map([
      ["0.1", [tile, tileOptions]],
      ["1.0", [tileString]],
    ]),
  );
  assert.deepEqual(
    targets.tabs,
    new Map([
      [1, [tabName]],
      [0, [tab, tabWidgets]],
    ]),
  );
  assert.deepEqual(targets.bar, [bar, barEntry]);
  assert.deepEqual(targets.other, [screens, whole, unknownKey]);
  const none = errorTargets([]);
  assert.deepEqual(none, { tiles: new Map(), tabs: new Map(), bar: [], other: [] });
});

function deepFreeze(value) {
  if (typeof value === "object" && value !== null) {
    for (const inner of Object.values(value)) deepFreeze(inner);
    Object.freeze(value);
  }
  return value;
}

test("functions never mutate their input", () => {
  const frozenCatalog = deepFreeze(copy(catalog));
  const base = placeWidget(sample(), 0, "messenger", [0, 2], catalog);
  const layout = deepFreeze(copy(base));
  const before = JSON.stringify(layout);
  const calls = [
    () => parseLayout(layout),
    () => materialize(undefined, frozenCatalog),
    () => materialize(layout, frozenCatalog),
    () => placeWidget(layout, 1, "cpu", [0, 0], frozenCatalog),
    () => placeWidget(layout, 0, "cpu", [0, 0], frozenCatalog),
    () => moveWidget(layout, 0, 1, [4, 2]),
    () => resizeWidget(layout, 0, 0, [3, 2], frozenCatalog),
    () => resizeWidget(layout, 0, 1, [2, 3], frozenCatalog),
    () => removeWidget(layout, 0, 0),
    () => setOption(layout, 0, 2, "app", "whatsapp"),
    () => setOption(layout, 0, 2, "app", null),
    () => setOption(layout, 0, 0, "topic", "weather"),
    () => addScreen(layout, nameFor),
    () => removeScreen(layout, 1),
    () => moveScreen(layout, 0, 1),
    () => setScreen(layout, 0, { name: "X", icon: "home", color: null }),
    () => setScreen(layout, 1, { color: "blue" }),
    () => barChoices(layout, frozenCatalog),
    () => addBarEntry(layout, "chats"),
    () => addBarEntry(layout, frozenCatalog.bar.at(-1).entry),
    () => removeBarEntry(layout, 0),
    () => moveBarEntry(layout, 0, 0),
    () => widgetState(layout, 0, 2, frozenCatalog),
    () => errorTargets(deepFreeze([{ path: ["layout", "bar"], code: "x", params: {} }])),
  ];
  for (const call of calls) {
    const result = call();
    assert.ok(result !== undefined, String(call));
  }
  assert.equal(JSON.stringify(layout), before);
  assert.deepEqual(frozenCatalog, catalog);
  // A materialized default is a copy the editor may change freely.
  const value = materialize(undefined, frozenCatalog);
  assert.equal(Object.isFrozen(value), false);
  // An entry added from the frozen catalog is not frozen with it.
  const added = addBarEntry({ bar: [], screens: [] }, frozenCatalog.bar.at(-1).entry);
  assert.equal(Object.isFrozen(added.bar[0]), false);
});
