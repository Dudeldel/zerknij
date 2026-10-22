// The panel's hash routes.
import assert from "node:assert/strict";
import { test } from "node:test";

import { parseRoute, routeHash } from "../../src/zerknij/settings_ui/lib/routes.js";

test("the three routes parse", () => {
  assert.deepEqual(parseRoute("#/modules"), { page: "modules" });
  assert.deepEqual(parseRoute("#/module/weather"), { page: "module", id: "weather" });
  assert.deepEqual(parseRoute("#/core"), { page: "core" });
});

test("anything else is the module list", () => {
  for (const hash of ["", "#", "#/", "#/module/", "#/module/We ather", "#/module/a/b", "#s=x", "#/cores"]) {
    assert.deepEqual(parseRoute(hash), { page: "modules" }, hash);
  }
});

test("routeHash is parseRoute's inverse", () => {
  for (const route of [{ page: "modules" }, { page: "module", id: "google" }, { page: "core" }]) {
    assert.deepEqual(parseRoute(routeHash(route)), route);
  }
  assert.equal(routeHash({ page: "module", id: "mail" }), "#/module/mail");
});
