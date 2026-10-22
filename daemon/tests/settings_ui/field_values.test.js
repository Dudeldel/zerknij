// Values of the list and map controls, without a DOM.
import assert from "node:assert/strict";
import { test } from "node:test";

import { linesToList, withoutKey } from "../../src/zerknij/settings_ui/lib/field_values.js";

test("lines become trimmed items; blank lines are dropped", () => {
  assert.deepEqual(linesToList(" In Dev \r\n\n  To Test\n   \n", { numbers: false }), [
    "In Dev",
    "To Test",
  ]);
  assert.deepEqual(linesToList("", { numbers: false }), []);
});

test("number lines become numbers; text that is not one stays text for validation", () => {
  assert.deepEqual(linesToList(" 5\n1 \nabc\n1e3", { numbers: true }), [5, 1, "abc", 1000]);
});

test("withoutKey drops one key of a map and reports an emptied map", () => {
  const map = Object.freeze({ work: { email: "a" }, private: { email: "b" } });
  assert.deepEqual(withoutKey(map, "work"), { private: { email: "b" } });
  assert.deepEqual(map, { work: { email: "a" }, private: { email: "b" } });
  assert.equal(withoutKey({ work: {} }, "work"), undefined);
  assert.equal(withoutKey(undefined, "work"), undefined);
});
