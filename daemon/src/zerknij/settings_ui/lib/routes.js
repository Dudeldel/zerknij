// The panel's hash routes: `#/modules` (the module list), `#/module/<id>` (a module's page),
// `#/core` (the core keys), `#/layout` (the layout editor) and `#/setup/<owner>` (a wizard: a
// module id or a core key). Anything else is the module list. No DOM and no framework.

const MODULE = /^\/module\/([a-z][a-z0-9_]*)$/;
const SETUP = /^\/setup\/([a-z][a-z0-9_]*)$/;

export function parseRoute(hash) {
  const path = hash.startsWith("#") ? hash.slice(1) : hash;
  if (path === "/core") return { page: "core" };
  if (path === "/layout") return { page: "layout" };
  const setup = SETUP.exec(path);
  if (setup) return { page: "setup", id: setup[1] };
  const match = MODULE.exec(path);
  return match ? { page: "module", id: match[1] } : { page: "modules" };
}

export function routeHash(route) {
  if (route.page === "core") return "#/core";
  if (route.page === "layout") return "#/layout";
  if (route.page === "module") return `#/module/${route.id}`;
  if (route.page === "setup") return `#/setup/${route.id}`;
  return "#/modules";
}

// The page an error belongs to: the layout editor's for the `layout` key, its section's (also for
// `["secrets", <id>, ...]`) or the core's, which also shows an unknown top-level key. `pages`:
// `{core, sections}`, sets of the core keys and of the section ids.
export function errorRoute(error, pages) {
  const [first, second] = error.path;
  if (first === "layout") return { page: "layout" };
  const id = first === "secrets" ? second : first;
  if (pages.sections.has(id)) return { page: "module", id };
  return { page: "core" };
}

// An error's path below its page's root: a section's id (and `secrets`) dropped, or `layout` on
// the layout editor's page.
export function routePath(error, route) {
  if (route.page === "layout") return error.path.slice(1);
  if (route.page !== "module") return error.path;
  return error.path.slice(error.path[0] === "secrets" ? 2 : 1);
}
