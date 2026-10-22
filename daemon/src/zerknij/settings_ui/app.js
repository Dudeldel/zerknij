// The settings panel: Preact and htm from `vendor/`, resolved through the import map in
// index.html; the pages are in `ui/` (the shell is `ui/shell.js`).
import { render } from "preact";
import { startSession, windowStorage } from "./lib/session.js";
import { html } from "./ui/html.js";
import { App } from "./ui/shell.js";

// Every settings API request goes through `api` (it adds the session header).
const api = startSession({
  location: window.location,
  history: window.history,
  storage: windowStorage(window),
  fetch: window.fetch.bind(window),
});

render(html`<${App} api=${api} location=${window.location} />`, document.getElementById("app"));
