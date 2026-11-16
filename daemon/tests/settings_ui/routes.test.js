// The panel's hash routes.
import assert from "node:assert/strict";
import { test } from "node:test";

import { errorRoute, parseRoute, routeHash, routePath } from "../../src/zerknij/settings_ui/lib/routes.js";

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

const pages = { core: new Set(["api", "ui"]), sections: new Set(["weather", "atlassian"]) };
const err = (path) => ({ path, code: "x", params: {} });

test("an error's page: its section, its secrets' section, or the core", () => {
  assert.deepEqual(errorRoute(err(["weather", "latitude"]), pages), { page: "module", id: "weather" });
  assert.deepEqual(errorRoute(err(["secrets", "atlassian", "jira"]), pages), {
    page: "module",
    id: "atlassian",
  });
  assert.deepEqual(errorRoute(err(["ui", "language"]), pages), { page: "core" });
  assert.deepEqual(errorRoute(err([]), pages), { page: "core" });
});

test("an unknown top-level key (a typo) belongs to the core page, which shows it", () => {
  assert.deepEqual(errorRoute(err(["wether"]), pages), { page: "core" });
  assert.deepEqual(errorRoute(err(["secrets", "nope", "x"]), pages), { page: "core" });
});

test("an error's path below its page", () => {
  assert.deepEqual(routePath(err(["weather", "latitude"]), { page: "module", id: "weather" }), [
    "latitude",
  ]);
  assert.deepEqual(
    routePath(err(["secrets", "atlassian", "jira", "email"]), { page: "module", id: "atlassian" }),
    ["jira", "email"],
  );
  assert.deepEqual(routePath(err(["ui", "language"]), { page: "core" }), ["ui", "language"]);
  assert.deepEqual(routePath(err(["wether"]), { page: "core" }), ["wether"]);
});

test("a wizard's route", () => {
  assert.deepEqual(parseRoute("#/setup/weather"), { page: "setup", id: "weather" });
  assert.deepEqual(parseRoute("#/setup/display_usb"), { page: "setup", id: "display_usb" });
  assert.deepEqual(parseRoute("#/setup/Bad"), { page: "modules" });
  assert.equal(routeHash({ page: "setup", id: "weather" }), "#/setup/weather");
});

test("the layout route and its errors", () => {
  assert.deepEqual(parseRoute("#/layout"), { page: "layout" });
  assert.equal(routeHash({ page: "layout" }), "#/layout");
  for (const hash of ["#/layout/", "#/layouts", "#/layout/0"]) {
    assert.deepEqual(parseRoute(hash), { page: "modules" }, hash);
  }
  const layoutPages = { core: new Set(["api", "ui", "layout"]), sections: new Set(["weather"]) };
  const layout = { page: "layout" };
  for (const path of [["layout"], ["layout", "bar", 1], ["layout", "screens", 0, "widgets", 2, "size"]]) {
    assert.deepEqual(errorRoute(err(path), layoutPages), layout, path.join("."));
  }
  assert.deepEqual(errorRoute(err(["ui", "language"]), layoutPages), { page: "core" });
  assert.deepEqual(errorRoute(err(["weather", "latitude"]), layoutPages), {
    page: "module",
    id: "weather",
  });
  assert.deepEqual(routePath(err(["layout", "screens", 0, "name"]), layout), ["screens", 0, "name"]);
  assert.deepEqual(routePath(err(["layout"]), layout), []);
});
