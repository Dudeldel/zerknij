// The panel's renderer against the vectors shared with `zerknij.core.i18n`.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { render, TextsError } from "../../src/zerknij/settings_ui/lib/i18n.js";

const vectors = JSON.parse(
  readFileSync(new URL("../fixtures/i18n_vectors.json", import.meta.url), "utf8"),
);
const problems = { missing_param: /missing parameter/, unsupported_value: /unsupported/ };

test("the vector file is not empty and has error cases", () => {
  assert.ok(vectors.length > 20);
  assert.ok(vectors.some((v) => "error" in v));
});

for (const vector of vectors) {
  test(vector.name, () => {
    if ("error" in vector) {
      assert.ok(vector.error in problems, vector.error);
      assert.throws(
        () => render(vector.catalog, vector.code, vector.params),
        (error) => error instanceof TextsError && problems[vector.error].test(error.message),
      );
    } else {
      assert.equal(render(vector.catalog, vector.code, vector.params), vector.expected);
    }
  });
}

test("names inherited from Object are not parameters or keys", () => {
  assert.throws(() => render({ "a.p": "{constructor}" }, "a.p", {}), TextsError);
  assert.equal(render({}, "toString", {}), "toString");
  assert.equal(render({}, "__proto__", {}), "__proto__");
});

test("a replacement is not a pattern", () => {
  assert.equal(render({ "a.d": "{x}" }, "a.d", { x: "$& $1 $$" }), "$& $1 $$");
});

test("objects that are not messages are rejected", () => {
  for (const x of [{}, { code: "a.d" }, { code: 1, params: {} }, { code: "a.d", params: [] }]) {
    assert.throws(() => render({ "a.d": "{x}" }, "a.d", { x }), TextsError);
  }
  assert.throws(() => render({ "a.d": "{x}" }, "a.d", { x: [{ code: "a.d" }] }), TextsError);
});

test("non-finite numbers and big integers are rejected", () => {
  for (const x of [NaN, Infinity, -Infinity, 10n, 0.1]) {
    assert.throws(() => render({ "a.d": "{x}" }, "a.d", { x }), TextsError);
  }
});
