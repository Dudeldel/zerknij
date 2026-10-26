// The draft helpers: paths into a config, list edits and the module switch.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  dirty,
  dirtyOutside,
  rebaseOwner,
  getAt,
  listInsert,
  listMove,
  listRemove,
  moduleIsOn,
  setAt,
  setSecretChange,
  toggleModule,
  unsetAt,
} from "../../src/zerknij/settings_ui/lib/draft.js";

const freeze = (value) => {
  if (typeof value === "object" && value !== null) {
    Object.values(value).forEach(freeze);
    Object.freeze(value);
  }
  return value;
};
const sample = () => freeze({ mail: { accounts: [{ email: "a" }, { email: "b" }] }, ui: { language: "pl" } });

test("getAt reads objects and lists, and gives undefined for a missing path", () => {
  const config = sample();
  assert.equal(getAt(config, ["mail", "accounts", 1, "email"]), "b");
  assert.equal(getAt(config, ["mail", "nope", 3]), undefined);
  assert.equal(getAt(config, []), config);
  assert.equal(getAt(config, ["ui", "language", "x"]), undefined);
  assert.equal(getAt(config, ["constructor"]), undefined);
});

test("setAt returns a new object, shares what it does not change, and leaves the input alone", () => {
  const config = sample();
  const next = setAt(config, ["mail", "accounts", 0, "email"], "z");
  assert.equal(getAt(next, ["mail", "accounts", 0, "email"]), "z");
  assert.equal(getAt(config, ["mail", "accounts", 0, "email"]), "a");
  assert.notEqual(next, config);
  assert.notEqual(next.mail.accounts, config.mail.accounts);
  assert.equal(next.mail.accounts[1], config.mail.accounts[1]);
  assert.equal(next.ui, config.ui);
});

test("setAt creates the missing containers: a list before an index, an object before a name", () => {
  const next = setAt({}, ["a", "b", 0, "c"], 7);
  assert.ok(Array.isArray(next.a.b));
  assert.equal(next.a.b.length, 1);
  assert.deepEqual(next.a.b[0], { c: 7 });
  assert.deepEqual(setAt(sample(), [], 5), 5);
});

test("setAt treats an integer-like string as the index of a list, as getAt does", () => {
  const next = setAt({ l: [1, 2] }, ["l", "0"], 9);
  assert.deepEqual(next, { l: [9, 2] });
  assert.ok(Array.isArray(next.l));
  assert.deepEqual(setAt({ l: [{ a: 1 }] }, ["l", "0", "a"], 2), { l: [{ a: 2 }] });
});

test("setAt with an index past the end of a list leaves the input alone; the end appends", () => {
  const config = freeze({ l: [1, 2] });
  assert.equal(setAt(config, ["l", 5], 9), config);
  assert.equal(setAt(config, ["l", "5"], 9), config);
  assert.equal(setAt(config, ["l", 3, "a"], 9), config);
  assert.deepEqual(setAt(config, ["l", 2], 9), { l: [1, 2, 9] });
});

test("setAt keeps a key named like a prototype property as plain data", () => {
  const next = setAt({}, ["__proto__", "x"], 1);
  assert.equal(Object.getPrototypeOf(next), Object.prototype);
  assert.equal(({}).x, undefined);
  assert.deepEqual(Object.keys(next), ["__proto__"]);
});

test("unsetAt removes a key or a list element, keeps empty parents, and ignores a missing path", () => {
  const config = sample();
  const next = unsetAt(config, ["ui", "language"]);
  assert.deepEqual(next.ui, {});
  assert.deepEqual(config.ui, { language: "pl" });
  assert.deepEqual(unsetAt(config, ["mail", "accounts", 0]).mail.accounts, [{ email: "b" }]);
  assert.equal(unsetAt(config, ["nope", "x"]), config);
  assert.equal(unsetAt(config, ["ui", "other"]), config);
});

test("list helpers return new lists and leave the input alone", () => {
  const config = sample();
  const path = ["mail", "accounts"];
  const moved = listMove(config, path, 0, 1);
  assert.deepEqual(getAt(moved, path), [{ email: "b" }, { email: "a" }]);
  assert.deepEqual(getAt(listMove(moved, path, 1, 0), path), [{ email: "a" }, { email: "b" }]);
  const inserted = listInsert(config, path, 1, { email: "m" });
  assert.deepEqual(getAt(inserted, path).map((a) => a.email), ["a", "m", "b"]);
  const removed = listRemove(config, path, 0);
  assert.deepEqual(getAt(removed, path), [{ email: "b" }]);
  assert.deepEqual(getAt(config, path).map((a) => a.email), ["a", "b"]);
});

test("listInsert appends past the end, creates a missing list, and a bad index is a no-op for move and remove", () => {
  const config = sample();
  const path = ["mail", "accounts"];
  assert.equal(getAt(listInsert(config, path, 99, { email: "z" }), path).at(-1).email, "z");
  assert.deepEqual(getAt(listInsert({}, ["a", "list"], 0, 1), ["a", "list"]), [1]);
  assert.equal(listMove(config, path, 0, 5), config);
  assert.equal(listMove(config, path, -1, 0), config);
  assert.equal(listRemove(config, path, 2), config);
  assert.equal(listRemove(config, ["ui"], 0), config);
});

// --- the module switch ---------------------------------------------------------------------------

const plain = { defaultEnabled: false, hasWizard: false, required: false };

test("switch off writes enabled: false and keeps the rest of the section", () => {
  const config = freeze({ weather: { latitude: 1 } });
  const result = toggleModule(config, "weather", false, plain);
  assert.deepEqual(result, { config: { weather: { latitude: 1, enabled: false } }, open: "none" });
  assert.deepEqual(config, { weather: { latitude: 1 } });
});

test("switch off without a section: a default-enabled module gets enabled: false, another stays as it is", () => {
  const config = freeze({});
  assert.deepEqual(toggleModule(config, "system", false, { ...plain, defaultEnabled: true }), {
    config: { system: { enabled: false } },
    open: "none",
  });
  assert.equal(toggleModule(config, "codex", false, plain).config, config);
});

test("switch on drops enabled and keeps the rest", () => {
  const config = freeze({ weather: { latitude: 1, enabled: false } });
  assert.deepEqual(toggleModule(config, "weather", true, { ...plain, required: true }), {
    config: { weather: { latitude: 1 } },
    open: "none",
  });
  const only = freeze({ system: { enabled: false } });
  assert.deepEqual(toggleModule(only, "system", true, plain).config, { system: {} });
});

test("switch on without a section writes an empty one", () => {
  const config = freeze({ ui: {} });
  assert.deepEqual(toggleModule(config, "media", true, plain), {
    config: { ui: {}, media: {} },
    open: "none",
  });
});

test("switch on without a section opens the wizard, with no section written", () => {
  const config = freeze({});
  const result = toggleModule(config, "codex", true, { ...plain, hasWizard: true });
  assert.deepEqual(result, { config: {}, open: "wizard" });
  assert.equal(result.config, config);
  // A wizard wins over required fields.
  assert.equal(toggleModule(config, "mail", true, { ...plain, hasWizard: true, required: true }).open, "wizard");
});

test("switch on without a section but with required fields opens the form", () => {
  const config = freeze({});
  assert.deepEqual(toggleModule(config, "weather", true, { ...plain, required: true }), {
    config: {},
    open: "form",
  });
});

test("switch on a section that holds nothing but enabled: false, with required fields, opens the form", () => {
  const config = freeze({ weather: { enabled: false } });
  assert.deepEqual(toggleModule(config, "weather", true, { ...plain, required: true }), {
    config,
    open: "form",
  });
});

test("switch on a non-object section value is treated as no section", () => {
  assert.deepEqual(toggleModule(freeze({ media: null }), "media", true, plain).config, { media: {} });
});

test("moduleIsOn reads the draft as the loader does", () => {
  assert.equal(moduleIsOn({ weather: { latitude: 1 } }, "weather", false), true);
  assert.equal(moduleIsOn({ weather: { enabled: false, latitude: 1 } }, "weather", false), false);
  assert.equal(moduleIsOn({ weather: { enabled: true } }, "weather", false), true);
  assert.equal(moduleIsOn({}, "weather", false), false);
  assert.equal(moduleIsOn({}, "claude", true), true);
  assert.equal(moduleIsOn({ mic: null }, "mic", false), false);
  assert.equal(moduleIsOn({ mic: null }, "mic", true), true);
  assert.equal(moduleIsOn({ claude: { enabled: false } }, "claude", true), false);
  assert.equal(moduleIsOn(Object.create({ weather: {} }), "weather", false), false);
});

test("setSecretChange adds, replaces and drops one pending change without mutating", () => {
  const empty = freeze({});
  const one = setSecretChange(empty, "atlassian", "jira.api_token", { op: "set", value: "x" });
  assert.deepEqual(one, { atlassian: { "jira.api_token": { op: "set", value: "x" } } });
  assert.deepEqual(empty, {});
  freeze(one);
  const two = setSecretChange(one, "atlassian", "jira.email", { op: "remove" });
  assert.deepEqual(two.atlassian, {
    "jira.api_token": { op: "set", value: "x" },
    "jira.email": { op: "remove" },
  });
  const dropped = setSecretChange(two, "atlassian", "jira.api_token", null);
  assert.deepEqual(dropped, { atlassian: { "jira.email": { op: "remove" } } });
  assert.deepEqual(setSecretChange(dropped, "atlassian", "jira.email", null), {});
});

test("dirtyOutside: unsaved edits of other sections, not of the owner's", () => {
  const saved = freeze({ version: 2, weather: { latitude: 1 }, sample: { level: 1 }, ui: {} });
  assert.equal(dirtyOutside(saved, saved, {}, "sample"), false);
  // The owner's own edits (its switch included) do not count.
  const owner = { ...saved, sample: { level: 2, enabled: false } };
  assert.equal(dirtyOutside(owner, saved, {}, "sample"), false);
  assert.equal(dirtyOutside(saved, saved, { sample: { token: { op: "set", value: "x" } } }, "sample"), false);
  // Key order is no edit.
  const reordered = { ui: {}, sample: { level: 1 }, weather: { latitude: 1 }, version: 2 };
  assert.equal(dirtyOutside(reordered, saved, {}, "sample"), false);
  assert.equal(dirtyOutside({ ...saved, weather: { latitude: 2 } }, saved, {}, "sample"), true);
  assert.equal(dirtyOutside({ ...saved, mail: {} }, saved, {}, "sample"), true);
  const { weather, ...without } = saved;
  assert.equal(dirtyOutside(without, saved, {}, "sample"), true);
  assert.equal(dirtyOutside(saved, saved, { weather: { key: { op: "remove" } } }, "sample"), true);
});

test("dirty: any unsaved edit of the config or the secrets", () => {
  const saved = freeze({ version: 2, weather: { latitude: 1 }, ui: {} });
  assert.equal(dirty(saved, saved, {}), false);
  assert.equal(dirty({ ui: {}, weather: { latitude: 1 }, version: 2 }, saved, {}), false);
  assert.equal(dirty({ ...saved, weather: { latitude: 2 } }, saved, {}), true);
  assert.equal(dirty(saved, saved, { weather: { key: { op: "remove" } } }), true);
});

test("rebaseOwner: the owner's section from the files, the rest of the draft kept", () => {
  const draft = freeze({ weather: { latitude: 2 }, sample: { level: 9 }, ui: {} });
  const changes = freeze({
    weather: { key: { op: "set", value: "w" } },
    sample: { token: { op: "set", value: "s" } },
  });
  const fresh = freeze({ weather: { latitude: 1 }, sample: { level: 1, signed_in: true } });
  const result = rebaseOwner(draft, changes, fresh, "sample");
  assert.deepEqual(result.config, {
    weather: { latitude: 2 },
    sample: { level: 1, signed_in: true },
    ui: {},
  });
  assert.deepEqual(result.secretChanges, { weather: { key: { op: "set", value: "w" } } });
  // A section the files no longer hold leaves the draft too.
  const gone = rebaseOwner(draft, {}, { weather: {} }, "sample");
  assert.deepEqual(gone.config, { weather: { latitude: 2 }, ui: {} });
});
