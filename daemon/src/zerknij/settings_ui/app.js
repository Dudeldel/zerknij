// The settings panel shell: Preact and htm from `vendor/`, resolved through the import map in
// index.html. The pages and forms come later; the title is the one the daemon put in index.html.
import { h, render } from "preact";
import { useEffect } from "preact/hooks";
import { startSession, windowStorage } from "./lib/session.js";
import htm from "./vendor/htm.module.js";

const html = htm.bind(h);

// Every settings API request goes through `api` (it adds the session header).
const api = startSession({
  location: window.location,
  history: window.history,
  storage: windowStorage(window),
  fetch: window.fetch.bind(window),
});

function App({ title }) {
  useEffect(() => {
    document.documentElement.dataset.ready = "true";
  }, []);
  return html`<main><h1>${title}</h1></main>`;
}

render(html`<${App} title=${document.title} api=${api} />`, document.getElementById("app"));
