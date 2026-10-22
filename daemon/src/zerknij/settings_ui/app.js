// The settings panel: Preact and htm from `vendor/`, resolved through the import map in
// index.html; the pages are in `ui/` (the shell is `ui/shell.js`).
import { render } from "preact";
import { startSession, windowStorage } from "./lib/session.js";
import { html } from "./ui/html.js";
import { App } from "./ui/shell.js";

// Every settings API request goes through `api` (it adds the session header).
const storage = windowStorage(window);
const api = startSession({
  location: window.location,
  history: window.history,
  storage,
  fetch: window.fetch.bind(window),
});

// `storage` also keeps a wizard's state across a restart (`ui/wizard.js`).
render(
  html`<${App} api=${api} location=${window.location} storage=${storage} />`,
  document.getElementById("app"),
);
