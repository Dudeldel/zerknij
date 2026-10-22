// The macro editor's edits of the `macros` section: macros, steps, favourites and the shape saved.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  addMacro,
  addStep,
  deleteMacro,
  deleteMacroAt,
  deleteStep,
  envProblems,
  envRows,
  envValue,
  MacroError,
  moveMacro,
  moveStep,
  serializeSection,
  setFavorites,
  stepKind,
  updateMacro,
  updateMacroAt,
} from "../../src/zerknij/settings_ui/lib/macro_ops.js";

const freeze = (value) => {
  if (typeof value === "object" && value !== null) {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
  return value;
};

const LOOK = freeze({
  favorites_max: 3,
  id_pattern: "^[a-z][a-z0-9_-]*(\\.[a-z0-9_-]+)*$",
  builtin_ids: ["standup", "branch.open_ticket"],
  step_kinds: ["launch", "browser.tab_group", "browser.tabs", "terminal", "action", "wait"],
});

const macro = (id, steps = [{ wait: { seconds: 1 } }]) => ({ id, label: id.toUpperCase(), steps });
const sample = () =>
  freeze({
    items: [macro("a"), macro("b"), macro("c")],
    board: { favorites: ["b", "standup"] },
    standup: { repos: ["/r"], author_email: "x@y.z" },
  });
const ids = (section) => section.items.map((m) => m.id);

test("moveMacro moves a macro up and down and ignores a move past either end", () => {
  const section = sample();
  assert.deepEqual(ids(moveMacro(section, 0, 1)), ["b", "a", "c"]);
  assert.deepEqual(ids(moveMacro(section, 2, -1)), ["a", "c", "b"]);
  assert.equal(moveMacro(section, 0, -1), section);
  assert.equal(moveMacro(section, 2, 1), section);
  assert.deepEqual(ids(section), ["a", "b", "c"]); // not mutated
});

test("moveStep and deleteStep reorder and remove a macro's steps", () => {
  const m = freeze(macro("a", [{ wait: { seconds: 1 } }, { launch: { argv: ["x"] } }]));
  assert.deepEqual(moveStep(m, 0, 1).steps.map(stepKind), ["launch", "wait"]);
  assert.deepEqual(moveStep(m, 1, -1).steps.map(stepKind), ["launch", "wait"]);
  assert.equal(moveStep(m, 1, 1), m);
  assert.deepEqual(deleteStep(m, 0).steps, [{ launch: { argv: ["x"] } }]);
  assert.equal(deleteStep(m, 5), m);
});

test("addStep appends an empty step of a known kind", () => {
  const m = freeze(macro("a"));
  for (const kind of LOOK.step_kinds) {
    const added = addStep(m, kind);
    assert.equal(added.steps.length, 2);
    assert.deepEqual(added.steps[1], { [kind]: {} });
    assert.equal(stepKind(added.steps[1]), kind);
  }
  assert.throws(() => addStep(m, "nope"), TypeError);
});

test("stepKind is the one key of a step, else null", () => {
  assert.equal(stepKind({ "browser.tabs": { tabs: [] } }), "browser.tabs");
  assert.equal(stepKind({ wait: {}, launch: {} }), null);
  assert.equal(stepKind("wait"), null);
  assert.equal(stepKind(null), null);
});

test("addMacro appends a macro with its id and label and no steps yet", () => {
  const added = addMacro(sample(), { id: "new.one", label: " Nowe " }, LOOK);
  assert.deepEqual(added.items.at(-1), { id: "new.one", label: "Nowe", steps: [] });
  assert.deepEqual(addMacro(undefined, { id: "x", label: "X" }, LOOK), {
    items: [{ id: "x", label: "X", steps: [] }],
  });
});

test("addMacro checks the id: pattern, length, built-in and unique", () => {
  const section = sample();
  const code = (id, label = "L") => {
    try {
      addMacro(section, { id, label }, LOOK);
    } catch (exc) {
      assert.ok(exc instanceof MacroError);
      return [exc.code, exc.params];
    }
    return null;
  };
  assert.deepEqual(code("Bad"), ["macros.error.macro_id", {}]);
  assert.deepEqual(code(""), ["macros.error.macro_id", {}]);
  assert.deepEqual(code("a..b"), ["macros.error.macro_id", {}]);
  assert.deepEqual(code("a".repeat(65)), ["macros.error.macro_id", {}]);
  assert.equal(code("a".repeat(64)), null);
  assert.deepEqual(code("standup"), ["macros.error.macro_id_reserved", { value: "standup" }]);
  assert.deepEqual(code("b"), ["macros.error.macro_duplicate", { macro_id: "b" }]);
  assert.deepEqual(code("z", "  "), ["macros.error.macro_label", {}]);
});

test("deleteMacro removes the macro and its favourite", () => {
  const section = sample();
  const deleted = deleteMacro(section, "b");
  assert.deepEqual(ids(deleted), ["a", "c"]);
  assert.deepEqual(deleted.board.favorites, ["standup"]);
  assert.deepEqual(deleteMacro(section, "a").board, section.board);
  assert.equal(deleteMacro(section, "missing"), section);
});

test("updateMacro changes fields but never the id", () => {
  const section = sample();
  const updated = updateMacro(section, "b", { label: "Bee", icon: "bolt", color: "red" });
  assert.deepEqual(updated.items[1], { ...macro("b"), label: "Bee", icon: "bolt", color: "red" });
  assert.deepEqual(updateMacro(updated, "b", { icon: undefined }).items[1].icon, undefined);
  assert.ok(!("icon" in updateMacro(updated, "b", { icon: undefined }).items[1]));
  assert.deepEqual(updateMacro(section, "b", { id: "b" }).items[1], section.items[1]);
  assert.throws(() => updateMacro(section, "b", { id: "x" }), TypeError);
  assert.throws(() => updateMacro(section, "missing", { label: "x" }), RangeError);
});

test("setFavorites keeps known and built-in ids, unique, in order, at most the limit", () => {
  const section = sample();
  assert.deepEqual(setFavorites(section, ["c", "a"], LOOK).board.favorites, ["c", "a"]);
  assert.deepEqual(
    setFavorites(section, ["branch.open_ticket", "x", "a", "a"], LOOK).board.favorites,
    ["branch.open_ticket", "a"],
  );
  assert.deepEqual(setFavorites(section, ["a", "b", "c", "standup"], LOOK).board.favorites, [
    "a",
    "b",
    "c",
  ]);
  assert.ok(!("board" in setFavorites(section, [], LOOK)));
  assert.deepEqual(section.board.favorites, ["b", "standup"]);
});

// Every step kind with every field set: serialization keeps all of it.
const FULL = freeze({
  items: [
    {
      id: "all",
      label: "All",
      icon: "rocket_launch",
      color: "cyan",
      steps: [
        {
          launch: {
            argv: ["code", "/p"],
            skip_if_running: "code",
            env: { A: "1" },
            continue_on_error: true,
            timeout_s: 20,
          },
        },
        { "browser.tab_group": { title: "T", color: "blue", urls: ["https://a.example"] } },
        {
          "browser.tabs": {
            tabs: [{ url: "https://b.example", title: "B" }, { url: "https://c.example" }],
          },
        },
        { terminal: { tabs: [{ cwd: "/p", command: "make" }, { cwd: "/q" }] } },
        { action: { name: "source.refresh", params: { topic: "weather" } } },
        { wait: { seconds: 2, timeout_s: 9 } },
      ],
    },
  ],
  board: { favorites: ["all"] },
  standup: { repos: ["/r"], author_email: "x@y.z" },
});

test("serializeSection round-trips every step kind", () => {
  const saved = serializeSection(FULL);
  assert.deepEqual(saved, FULL);
  assert.deepEqual(serializeSection(JSON.parse(JSON.stringify(saved))), FULL);
  assert.deepEqual(
    saved.items[0].steps.map(stepKind),
    ["launch", "browser.tab_group", "browser.tabs", "terminal", "action", "wait"],
  );
});

test("serializeSection leaves out empty optional fields", () => {
  const section = freeze({
    items: [
      {
        id: "e",
        label: "E",
        icon: null,
        color: "",
        steps: [
          {
            launch: {
              argv: ["x"],
              skip_if_running: "",
              env: {},
              continue_on_error: false,
              timeout_s: null,
            },
          },
          {
            "browser.tabs": {
              tabs: ["https://a.example", { url: "https://b.example", title: "" }],
            },
          },
          { terminal: { tabs: [{ cwd: "/p", command: null }] } },
          { action: { name: "session.lock", params: {} } },
          { wait: {} },
        ],
      },
    ],
    board: { favorites: [] },
  });
  assert.deepEqual(serializeSection(section), {
    items: [
      {
        id: "e",
        label: "E",
        steps: [
          { launch: { argv: ["x"] } },
          {
            "browser.tabs": { tabs: [{ url: "https://a.example" }, { url: "https://b.example" }] },
          },
          { terminal: { tabs: [{ cwd: "/p" }] } },
          { action: { name: "session.lock" } },
          { wait: {} },
        ],
      },
    ],
  });
});

test("serializeSection keeps what it does not know as it is", () => {
  const section = freeze({ items: [{ id: "u", label: "U", steps: ["odd", { a: 1, b: 2 }] }] });
  assert.deepEqual(serializeSection(section), section);
  assert.deepEqual(serializeSection(undefined), {});
});

// A file may hold two macros with one id (the save then names `macro_duplicate`) or one without
// an id: the rows work by index.
const twins = () =>
  freeze({
    items: [macro("a"), { ...macro("a"), label: "Second" }, { label: "No id", steps: [] }],
    board: { favorites: ["a", "standup"] },
  });

test("deleteMacroAt removes that row; the favourite goes with the last macro of its id", () => {
  const section = twins();
  const once = deleteMacroAt(section, 1);
  assert.deepEqual(once.items.map((m) => m.label), ["A", "No id"]);
  assert.deepEqual(once.board.favorites, ["a", "standup"]);
  const twice = deleteMacroAt(once, 0);
  assert.deepEqual(twice.items.map((m) => m.label), ["No id"]);
  assert.deepEqual(twice.board.favorites, ["standup"]);
  assert.deepEqual(deleteMacroAt(section, 2).items.map((m) => m.label), ["A", "Second"]);
  assert.equal(deleteMacroAt(section, 3), section);
});

test("updateMacroAt changes that row only and still refuses an id change", () => {
  const section = twins();
  const updated = updateMacroAt(section, 1, { color: "red" });
  assert.equal(updated.items[1].color, "red");
  assert.equal(updated.items[0], section.items[0]);
  assert.deepEqual(updateMacroAt(section, 2, { label: "Named" }).items[2].label, "Named");
  assert.throws(() => updateMacroAt(section, 1, { id: "b" }), TypeError);
  assert.throws(() => updateMacroAt(section, 2, { id: "b" }), TypeError);
  assert.throws(() => updateMacroAt(section, 3, { label: "x" }), RangeError);
});

test("a label's length counts code points, as the daemon does", () => {
  const emoji = "\u{1F680}";
  assert.equal(addMacro({}, { id: "x", label: emoji.repeat(64) }, LOOK).items[0].label.length, 128);
  assert.throws(() => addMacro({}, { id: "x", label: emoji.repeat(65) }, LOOK), MacroError);
});

test("env rows come from a map or from the pairs kept while they are invalid", () => {
  assert.deepEqual(envRows({ A: "1", B: "2" }), [
    { name: "A", text: "1" },
    { name: "B", text: "2" },
  ]);
  assert.deepEqual(envRows([["A", "1"], ["A", "2"]]), [
    { name: "A", text: "1" },
    { name: "A", text: "2" },
  ]);
  assert.deepEqual(envRows(undefined), []);
});

test("envProblems names an empty name and a repeated one; blank rows are fine", () => {
  const rows = [
    { name: "A", text: "1" },
    { name: "", text: "2" },
    { name: "A", text: "3" },
    { name: "", text: "" },
  ];
  assert.deepEqual(envProblems(rows), [null, "empty", "duplicate", null]);
});

test("envValue is a map when the rows are valid, else every row as a pair (nothing lost)", () => {
  assert.equal(envValue([]), undefined);
  assert.equal(envValue([{ name: "", text: "" }]), undefined);
  assert.deepEqual(envValue([{ name: "A", text: "1" }, { name: "", text: "" }]), { A: "1" });
  assert.deepEqual(
    envValue([
      { name: "A", text: "1" },
      { name: "A", text: "2" },
      { name: "", text: "" },
    ]),
    [
      ["A", "1"],
      ["A", "2"],
    ],
  );
  assert.deepEqual(envValue([{ name: "", text: "x" }]), [["", "x"]]);
  const pairs = envValue([{ name: "A", text: "1" }, { name: "A", text: "2" }]);
  assert.deepEqual(envRows(pairs), [
    { name: "A", text: "1" },
    { name: "A", text: "2" },
  ]);
});

test("serializeSection keeps env pairs as they are", () => {
  const section = freeze({
    items: [
      {
        id: "e",
        label: "E",
        steps: [{ launch: { argv: ["x"], env: [["A", "1"], ["A", "2"]] } }],
      },
    ],
  });
  assert.deepEqual(serializeSection(section), section);
});
