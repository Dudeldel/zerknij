// The panel's hash routes: `#/modules` (the module list), `#/module/<id>` (a module's page) and
// `#/core` (the core keys). Anything else is the module list. No DOM and no framework.

const MODULE = /^\/module\/([a-z][a-z0-9_]*)$/;

export function parseRoute(hash) {
  const path = hash.startsWith("#") ? hash.slice(1) : hash;
  if (path === "/core") return { page: "core" };
  const match = MODULE.exec(path);
  return match ? { page: "module", id: match[1] } : { page: "modules" };
}

export function routeHash(route) {
  if (route.page === "core") return "#/core";
  if (route.page === "module") return `#/module/${route.id}`;
  return "#/modules";
}
