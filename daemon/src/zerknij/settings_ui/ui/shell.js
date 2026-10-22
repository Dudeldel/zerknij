// The panel: loads the schema and both files, keeps the draft (config and pending secret
// changes) in page memory, routes between the pages, validates while editing and saves.
//
// A save answers how the daemon takes it: `restarting` (an overlay until the daemon answers with
// another instance, then a reload), `manual` and `none` (a note, the files read again), a
// conflict (the files read again, the draft dropped) or errors (next to their fields, and a list
// of those on other pages).
//
// The status report (the status cards on a module's page and the core page) is read once a page
// with a card opens, and checked again on "Sprawdź teraz".
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { getAt, setAt, setSecretChange, toggleModule } from "../lib/draft.js";
import { errorText, joinPath } from "../lib/errors.js";
import { errorRoute, parseRoute, routeHash, routePath } from "../lib/routes.js";
import { parseReport } from "../lib/status.js";
import { createSettingsApi, outcome, saveBody, secretChangeList } from "./api.js";
import { CorePage } from "./core_page.js";
import { html, translator } from "./html.js";
import { ModulePage, ModulesPage } from "./modules_page.js";
import { waitForRestart } from "./restart.js";

export const VALIDATE_DELAY_MS = 400;
// One poll of the restarting daemon may not hang the loop.
const POLL_TIMEOUT_MS = 5000;

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const samePage = (a, b) => a.page === b.page && a.id === b.id;

function Notice({ notice, schema, t }) {
  if (notice === null) return null;
  const role = notice.error ? "alert" : "status";
  return html`<div class=${notice.error ? "notice error" : "notice"} role=${role}>
    <p>${notice.text}</p>
    ${notice.elsewhere?.length
      ? html`<ul>
          ${notice.elsewhere.map(({ route, error }) => {
            const name =
              route.page === "core"
                ? t("panel.core")
                : (schema.sections.find((s) => s.id === route.id)?.name ?? route.id);
            const where = joinPath(routePath(error, route));
            return html`<li>
              <a href=${routeHash(route)}>${name}</a>: ${where ? `${where}: ` : ""}${errorText(
                t.texts,
                error,
              )}
            </li>`;
          })}
        </ul>`
      : null}
  </div>`;
}

function Header({ schema, route, draft, saving, t, onSave, onLanguage, inert }) {
  const hasMacros = schema.sections.some((section) => section.id === "macros");
  const links = [
    [{ page: "modules" }, "panel.modules"],
    ...(hasMacros ? [[{ page: "module", id: "macros" }, "panel.macros"]] : []),
    [{ page: "core" }, "panel.core"],
  ];
  // A module's page belongs to "Moduły", except the macros' own page.
  const inModules = route.page === "module" && route.id !== "macros";
  const current = (target) => samePage(target, route) || (target.page === "modules" && inModules);
  const language = getAt(draft, ["ui", "language"]) ?? schema.language;
  return html`<header class="top" inert=${inert}>
    <h1>${t("panel.title")}</h1>
    <nav>
      ${links.map(
        ([target, key]) =>
          html`<a href=${routeHash(target)} aria-current=${current(target) ? "page" : null}>
            ${t(key)}
          </a>`,
      )}
    </nav>
    <div class="actions">
      <label class="language">
        ${t("panel.language")}
        <select
          disabled=${saving}
          onChange=${(event) => onLanguage(event.currentTarget.value)}
        >
          ${schema.languages.map(
            (code) => html`<option value=${code} selected=${code === language}>${code}</option>`,
          )}
        </select>
      </label>
      <button type="button" class="primary" disabled=${saving} onClick=${() => onSave()}>
        ${t(saving ? "panel.saving" : "panel.save")}
      </button>
    </div>
  </header>`;
}

export function App({ api, location }) {
  const settings = useMemo(() => createSettingsApi(api), [api]);
  const [schema, setSchema] = useState(null);
  const [files, setFiles] = useState(null);
  const [draft, setDraft] = useState(null);
  const [secretChanges, setSecretChanges] = useState({});
  const [errors, setErrors] = useState([]);
  const [notice, setNotice] = useState(null);
  const [failure, setFailure] = useState(null);
  const [saving, setSaving] = useState(false);
  const [restarting, setRestarting] = useState(false);
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  const [status, setStatus] = useState({ report: null, checking: false, problem: null });
  const statusRead = useRef(false);
  const edited = useRef(false);
  const validation = useRef(0);

  const t = useMemo(() => translator(schema?.texts ?? {}), [schema]);
  const pages = useMemo(
    () => ({
      core: new Set(Object.keys(schema?.core.schema.properties ?? {})),
      sections: new Set((schema?.sections ?? []).map((section) => section.id)),
    }),
    [schema],
  );
  const overlay = useRef(null);
  // Where the focus was when a save started: the disabled page drops it to the body.
  const [focusBack, setFocusBack] = useState(null);

  useEffect(() => {
    const onHash = () => setRoute(parseRoute(location.hash));
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);

  // Both files again, the draft and pending changes dropped.
  async function reloadFiles() {
    const read = outcome(await settings.config());
    edited.current = false;
    validation.current += 1;
    setErrors([]);
    setSecretChanges({});
    if (read.kind !== "ok") {
      setFiles(null);
      setDraft(null);
      setFailure(read);
      return;
    }
    setFailure(null);
    setFiles(read.body);
    setDraft(read.body.config);
  }

  useEffect(() => {
    (async () => {
      const answer = await settings.schema();
      const read = outcome(answer);
      if (read.kind !== "ok") {
        // No catalog yet: the guard's own message (a constant text), if it gave one.
        setFailure({ ...read, message: answer.body?.error?.message });
        return;
      }
      setSchema(read.body);
      await reloadFiles();
      document.documentElement.dataset.ready = "true";
    })();
  }, [settings]);

  // Validation while editing: the whole draft, a moment after the last change.
  useEffect(() => {
    if (!edited.current || draft === null) return undefined;
    const ticket = ++validation.current;
    const timer = setTimeout(async () => {
      const answer = outcome(await settings.validate(draft, secretChangeList(secretChanges)));
      if (ticket !== validation.current) return;
      // A failed check says nothing about the draft: no errors rather than stale ones.
      const ok = answer.kind === "ok" && Array.isArray(answer.body.errors);
      setErrors(ok ? answer.body.errors : []);
    }, VALIDATE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [draft, secretChanges]);

  // The status report, read the first time a page with a status card opens.
  const hasCard = route.page === "core" || route.page === "module";
  useEffect(() => {
    if (!hasCard || schema === null || statusRead.current) return;
    statusRead.current = true;
    (async () => {
      const answer = outcome(await settings.status());
      setStatus((current) => {
        // A check that finished first has the newer report.
        if (current.report !== null) return current;
        if (answer.kind !== "ok") return { ...current, problem: statusProblem(answer) };
        return { ...current, report: parseReport(answer.body), problem: null };
      });
    })();
  }, [hasCard, schema]);

  // A failed status request: the session is gone, or the daemon gave no usable answer.
  const statusProblem = (answer) =>
    t(answer.kind === "session" ? "panel.session_missing" : "panel.unreachable");

  async function checkStatus() {
    setStatus((current) => ({ ...current, checking: true, problem: null }));
    const answer = outcome(await settings.checkStatus());
    const report = answer.kind === "ok" ? parseReport(answer.body) : null;
    setStatus((current) =>
      report !== null
        ? { report, checking: false, problem: null }
        : { ...current, checking: false, problem: statusProblem(answer) },
    );
  }

  // The restart overlay takes the focus (the page behind it is inert).
  useEffect(() => {
    if (restarting) overlay.current?.focus();
  }, [restarting]);

  useEffect(() => {
    if (focusBack !== null && focusBack.element.isConnected) focusBack.element.focus();
  }, [focusBack]);

  function edit(change) {
    edited.current = true;
    setNotice(null);
    setDraft((current) => change(current));
  }

  function setSecret(section, path, change) {
    edited.current = true;
    setNotice(null);
    setSecretChanges((current) => setSecretChange(current, section, path, change));
  }

  function onToggle(section, on) {
    const result = toggleModule(draft, section.id, on, {
      defaultEnabled: section.default_enabled,
      hasWizard: section.setup !== null,
      required: section.required,
    });
    if (result.config !== draft) edit(() => result.config);
    if (result.open !== "none") location.hash = routeHash({ page: "module", id: section.id });
  }

  function problem(answer) {
    switch (answer.kind) {
      case "file_error":
        return t(answer.message.code, answer.message.params);
      case "session":
        return t("panel.session_missing");
      case "unreachable":
        return t("panel.unreachable");
      default:
        return t("panel.save_failed");
    }
  }

  // Waits for a daemon other than `instance`, the one that answered the save.
  async function restart(instance) {
    setRestarting(true);
    const result = await waitForRestart({
      instance,
      fetchInstance: async () => {
        const signal = AbortSignal.timeout(POLL_TIMEOUT_MS);
        const answer = outcome(await settings.schema({ signal }));
        return answer.kind === "ok" ? answer.body.instance : null;
      },
      sleep,
      now: () => Date.now(),
    });
    if (result === "restarted") {
      location.reload();
      return;
    }
    setRestarting(false);
    setNotice({ text: t("panel.restart_timeout"), error: true });
  }

  async function save(config = draft) {
    const focused = document.activeElement;
    setSaving(true);
    setNotice(null);
    const answer = outcome(await settings.save(saveBody(files.revision, config, secretChanges)));
    setSaving(false);
    switch (answer.kind) {
      case "restarting":
        await restart(answer.instance ?? schema.instance);
        break;
      case "manual":
      case "none":
        await reloadFiles();
        setNotice({
          text: t(answer.kind === "manual" ? "panel.saved_manual" : "panel.saved_unchanged"),
        });
        break;
      case "config_changed":
        await reloadFiles();
        setNotice({ text: t("panel.config_changed"), error: true });
        break;
      case "invalid": {
        validation.current += 1;
        setErrors(answer.errors);
        const elsewhere = answer.errors
          .map((error) => ({ route: errorRoute(error, pages), error }))
          .filter((item) => !samePage(item.route, route));
        setNotice({ text: t("panel.save_invalid"), error: true, elsewhere });
        break;
      }
      default:
        setNotice({ text: problem(answer), error: true });
    }
    // Back where it was, once the page is enabled again (a new object, so the effect runs).
    if (focused instanceof HTMLElement && focused !== document.body) {
      setFocusBack({ element: focused });
    }
  }

  function onLanguage(code) {
    const next = setAt(draft, ["ui", "language"], code);
    edit(() => next);
    save(next);
  }

  if (schema === null || (files === null && failure !== null)) {
    if (failure === null) return html`<main aria-busy="true"></main>`;
    const text = schema === null ? (failure.message ?? failure.kind) : problem(failure);
    return html`<main>
      <div class="notice error" role="alert"><p>${text}</p></div>
    </main>`;
  }
  if (files === null) return html`<main aria-busy="true"></main>`;

  const page = {
    schema,
    files,
    draft,
    secretChanges,
    errors,
    t,
    edit,
    setSecret,
    onToggle,
    status,
    onCheck: checkStatus,
  };
  const section =
    route.page === "module" ? schema.sections.find((s) => s.id === route.id) : undefined;
  let body;
  if (route.page === "core") body = html`<${CorePage} ...${page} />`;
  else if (section) body = html`<${ModulePage} ...${page} section=${section} />`;
  else body = html`<${ModulesPage} ...${page} />`;

  // While a save is in flight (and the daemon restarts) nothing can be edited, so no edit is
  // lost to the reload that follows.
  const busy = saving || restarting;
  return html`
    <${Header}
      schema=${schema}
      route=${route}
      draft=${draft}
      saving=${busy}
      t=${t}
      onSave=${() => save()}
      onLanguage=${onLanguage}
      inert=${restarting}
    />
    <main inert=${restarting}>
      <${Notice} notice=${notice} schema=${schema} t=${t} />
      <fieldset class="page" disabled=${busy} aria-busy=${busy ? "true" : null}>${body}</fieldset>
    </main>
    ${restarting
      ? html`<div
          class="overlay"
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="overlay-text"
          tabindex="-1"
          ref=${overlay}
        >
          <p id="overlay-text" aria-live="assertive">${t("panel.restarting")}</p>
        </div>`
      : null}
  `;
}
