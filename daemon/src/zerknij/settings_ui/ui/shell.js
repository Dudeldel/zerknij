// The panel: loads the schema and both files, keeps the draft (config and pending secret
// changes) in page memory, routes between the pages, validates while editing and saves.
//
// A save answers how the daemon takes it: `restarting` (an overlay until the daemon answers with
// another instance, then a reload), `manual` and `none` (a note, the files read again), a
// conflict (the files read again, the draft dropped) or errors (next to their fields, and a list
// of those on other pages).
//
// The save bar at the bottom shows while the draft holds unsaved edits (not on a wizard's page,
// which saves through its own step): "Odrzuć" reads the files again, "Wgraj zmiany" saves.
//
// The status report (the status cards on a module's page and the core page) is read once a page
// with a card opens, and checked again on "Sprawdź teraz". The layout editor's payload (the
// composed default layout and the widget catalog) and the index of its widget pictures are read
// once the "Układ" page opens; a save that
// changed only `layout` and `carousel` answers `reloaded` (the screens reloaded, no restart).
//
// A wizard (`#/setup/<owner>`, `ui/wizard.js`) opens from its status card button and from a
// module switch that needs it; it saves through its own `save` step, then the panel restarts or
// reloads as after its own save.
import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import {
  dirty,
  dirtyOutside,
  getAt,
  rebaseOwner,
  setAt,
  setSecretChange,
  toggleModule,
} from "../lib/draft.js";
import { errorText, joinPath } from "../lib/errors.js";
import { describeSection } from "../lib/form_model.js";
import { parsePictures } from "../lib/layout_view.js";
import { errorRoute, parseRoute, routeHash, routePath } from "../lib/routes.js";
import { parseReport } from "../lib/status.js";
import { createSettingsApi, outcome, saveBody, secretChangeList } from "./api.js";
import { CorePage } from "./core_page.js";
import { html, translator } from "./html.js";
import { LayoutPage } from "./layout_page.js";
import { ModulePage, ModulesPage } from "./modules_page.js";
import { waitForRestart } from "./restart.js";
import { forgetWizard, WizardPage } from "./wizard.js";

export const VALIDATE_DELAY_MS = 400;
// One poll of the restarting daemon may not hang the loop.
const POLL_TIMEOUT_MS = 5000;

// Each language under its own name.
const LANGUAGE_NAMES = { pl: "Polski", en: "English" };

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const samePage = (a, b) => a.page === b.page && a.id === b.id;
const own = (object, key) => Object.prototype.hasOwnProperty.call(object ?? {}, key);
const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// What the wizard of `owner` edits: a module's section or a core key, or null for no wizard.
function wizardTarget(schema, files, owner) {
  const section = schema.sections.find((s) => s.id === owner && s.setup !== null);
  if (section) {
    const secrets = files.secrets[owner] ?? null;
    const raw = files.config[owner];
    // The wizard turns the module on: its draft has no `enabled`.
    const { enabled, ...rest } = isPlain(raw) ? raw : {};
    return {
      wizard: section.setup,
      name: section.name,
      draft: rest,
      base: raw ?? null,
      fields: describeSection(section.schema, { keyPrefix: owner }),
      secrets: section.secrets_schema
        ? describeSection(section.secrets_schema, {
            secretFields: secrets?.secret_fields ?? section.secret_fields,
            keyPrefix: owner,
          })
        : null,
      secretValues: secrets?.values ?? {},
      back: { page: "module", id: owner },
    };
  }
  if (!own(schema.core.setup, owner)) return null;
  const core = describeSection(schema.core.schema, { keyPrefix: "core" });
  const raw = files.config[owner];
  return {
    wizard: schema.core.setup[owner],
    name: schema.texts[`core.field.${owner}.label`] ?? owner,
    draft: isPlain(raw) ? raw : {},
    base: raw ?? null,
    fields: core.children.find((child) => child.name === owner) ?? null,
    secrets: null,
    secretValues: {},
    back: { page: "core" },
  };
}

function Notice({ notice, schema, t }) {
  if (notice === null) return null;
  const role = notice.error ? "alert" : "status";
  return html`<div class=${notice.error ? "notice error" : "notice"} role=${role}>
    <p>${notice.text}</p>
    ${notice.elsewhere?.length
      ? html`<ul>
          ${notice.elsewhere.map(({ route, error }) => {
            let name;
            if (route.page === "core") name = t("panel.core");
            else if (route.page === "layout") name = t("panel.layout");
            else name = schema.sections.find((s) => s.id === route.id)?.name ?? route.id;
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

function Header({ schema, route, draft, saving, t, onLanguage, inert }) {
  const hasMacros = schema.sections.some((section) => section.id === "macros");
  const links = [
    [{ page: "modules" }, "panel.modules"],
    ...(hasMacros ? [[{ page: "module", id: "macros" }, "panel.macros"]] : []),
    [{ page: "layout" }, "panel.layout"],
    [{ page: "core" }, "panel.core"],
  ];
  // A module's page (and its wizard) belongs to "Moduły", except the macros' own page.
  const inModules =
    (route.page === "module" || (route.page === "setup" && !own(schema.core.setup, route.id))) &&
    route.id !== "macros";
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
            (code) =>
              html`<option value=${code} selected=${code === language}>
                ${LANGUAGE_NAMES[code] ?? code}
              </option>`,
          )}
        </select>
      </label>
    </div>
  </header>`;
}

function SaveBar({ saving, t, onSave, onDiscard, inert }) {
  return html`<div class="save-bar" role="region" aria-label=${t("panel.unsaved")} inert=${inert}>
    <p>
      <strong>${t("panel.unsaved")}</strong>
      <span class="save-note">${t("panel.unsaved_note")}</span>
    </p>
    <div class="save-actions">
      <button type="button" disabled=${saving} onClick=${() => onDiscard()}>
        ${t("panel.discard")}
      </button>
      <button type="button" class="primary" disabled=${saving} onClick=${() => onSave()}>
        ${t(saving ? "panel.saving" : "panel.save")}
      </button>
    </div>
  </div>`;
}

export function App({ api, location, storage = null }) {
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
  // Bumped to start a wizard afresh (a new key remounts it).
  const [wizardRun, setWizardRun] = useState(0);
  const statusRead = useRef(false);
  // The layout editor's payload: null until read, `{problem}` (a text) when it could not be.
  const [layoutCatalog, setLayoutCatalog] = useState(null);
  const layoutRead = useRef(false);
  // The widget pictures' index (`parsePictures`); null: none (the tiles stay plain).
  const [widgetPictures, setWidgetPictures] = useState(null);
  // Bumped when a save is refused by validation (the layout page then shows a screen with errors).
  const [saveRefusals, setSaveRefusals] = useState(0);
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

  // The layout editor's payload, read the first time its page opens.
  const onLayout = route.page === "layout";
  useEffect(() => {
    if (!onLayout || schema === null || layoutRead.current) return;
    layoutRead.current = true;
    setLayoutCatalog((current) => (current?.problem ? null : current));
    (async () => {
      const [layoutAnswer, picturesAnswer] = await Promise.all([
        settings.layout(),
        settings.widgetPictures(),
      ]);
      const answer = outcome(layoutAnswer);
      const ok = answer.kind === "ok" && Array.isArray(answer.body.widgets);
      setWidgetPictures(picturesAnswer.status === 200 ? parsePictures(picturesAnswer.body) : null);
      // A failed read is tried again the next time the page opens.
      if (!ok) layoutRead.current = false;
      setLayoutCatalog(ok ? answer.body : { problem: statusProblem(answer) });
    })();
  }, [onLayout, schema]);

  // A failed status (or layout payload) request: the session is gone, or the daemon gave no
  // usable answer.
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

  // A wizard opened by hand starts afresh; a reload of its route resumes it.
  function openWizard(owner) {
    forgetWizard(storage, owner);
    location.hash = routeHash({ page: "setup", id: owner });
  }

  function onToggle(section, on) {
    const result = toggleModule(draft, section.id, on, {
      defaultEnabled: section.default_enabled,
      hasWizard: section.setup !== null,
      required: section.required,
    });
    if (result.config !== draft) edit(() => result.config);
    if (result.open === "wizard") openWizard(section.id);
    else if (result.open !== "none") location.hash = routeHash({ page: "module", id: section.id });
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

  // After a save that went through (the panel's or a wizard's): wait for the restart, or read the
  // files again with a note.
  async function saved(answer) {
    if (answer.kind === "restarting") {
      await restart(answer.instance ?? schema.instance);
      return;
    }
    await reloadFiles();
    const notes = { manual: "panel.saved_manual", reloaded: "panel.saved_reloaded" };
    setNotice({ text: t(notes[answer.kind] ?? "panel.saved_unchanged") });
  }

  // A wizard's save found its section changed in the files: read them again and start the wizard
  // afresh from them (its stored state dropped). Nothing was saved, so the draft's edits of other
  // sections and their pending secret changes stay; only the owner's section is taken from the
  // files. When another key changed in the files too, everything is read again (as after the main
  // save's conflict), so no later save writes over that edit.
  async function wizardConflict(owner) {
    const read = outcome(await settings.config());
    if (read.kind === "ok" && !dirtyOutside(read.body.config, files.config, {}, owner)) {
      const rebased = rebaseOwner(draft, secretChanges, read.body.config, owner);
      validation.current += 1;
      setErrors([]);
      setFiles(read.body);
      setDraft(rebased.config);
      setSecretChanges(rebased.secretChanges);
    } else {
      await reloadFiles();
    }
    forgetWizard(storage, owner);
    setNotice({ text: t("panel.config_changed"), error: true });
    setWizardRun((run) => run + 1);
  }

  async function save(config = draft) {
    const focused = document.activeElement;
    setSaving(true);
    setNotice(null);
    const answer = outcome(await settings.save(saveBody(files.revision, config, secretChanges)));
    setSaving(false);
    switch (answer.kind) {
      case "restarting":
      case "manual":
      case "none":
      case "reloaded":
        await saved(answer);
        break;
      case "config_changed":
        await reloadFiles();
        setNotice({ text: t("panel.config_changed"), error: true });
        break;
      case "invalid": {
        validation.current += 1;
        setErrors(answer.errors);
        setSaveRefusals((count) => count + 1);
        const elsewhere = answer.errors
          .map((error) => ({ route: errorRoute(error, pages), error }))
          .filter((item) => !samePage(item.route, route));
        setNotice({ text: t("panel.save_invalid"), error: true, elsewhere });
        window.scrollTo({ top: 0 });
        break;
      }
      default:
        setNotice({ text: problem(answer), error: true });
        window.scrollTo({ top: 0 });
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

  // While a save is in flight (and the daemon restarts) nothing can be edited, so no edit is
  // lost to the reload that follows.
  const busy = saving || restarting;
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
    onWizard: openWizard,
    // Errors found before rows moved or went sit on the wrong rows until the next check.
    clearErrors: () => setErrors([]),
  };
  const section =
    route.page === "module" ? schema.sections.find((s) => s.id === route.id) : undefined;
  const target = route.page === "setup" ? wizardTarget(schema, files, route.id) : null;
  let body;
  if (target !== null) {
    const backName = target.back.page === "core" ? t("panel.core") : target.name;
    body = html`<a class="back" href=${routeHash(target.back)}>← ${backName}</a>
      <${WizardPage}
      key=${`${route.id}:${wizardRun}`}
      owner=${route.id}
      ...${target}
      settings=${settings}
      storage=${storage}
      t=${t}
      unsavedElsewhere=${dirtyOutside(draft, files.config, secretChanges, route.id)}
      onSaved=${saved}
      onConflict=${() => wizardConflict(route.id)}
      onClose=${() => {
        location.hash = routeHash(target.back);
      }}
    />`;
  } else if (route.page === "core") body = html`<${CorePage} ...${page} />`;
  else if (route.page === "layout") {
    body = html`<${LayoutPage}
      ...${page}
      catalog=${layoutCatalog}
      pictures=${widgetPictures}
      busy=${busy}
      saveRefusals=${saveRefusals}
    />`;
  }
  else if (section) body = html`<${ModulePage} ...${page} section=${section} />`;
  else body = html`<${ModulesPage} ...${page} />`;

  const unsaved = target === null && (busy || dirty(draft, files.config, secretChanges));
  return html`
    <${Header}
      schema=${schema}
      route=${route}
      draft=${draft}
      saving=${busy}
      t=${t}
      onLanguage=${onLanguage}
      inert=${restarting}
    />
    <main class=${unsaved ? "with-bar" : null} inert=${restarting}>
      <${Notice} notice=${notice} schema=${schema} t=${t} />
      <fieldset class="page" disabled=${busy} aria-busy=${busy ? "true" : null}>${body}</fieldset>
    </main>
    ${unsaved
      ? html`<${SaveBar}
          saving=${busy}
          t=${t}
          onSave=${() => save()}
          onDiscard=${() => reloadFiles().then(() => setNotice(null))}
          inert=${restarting}
        />`
      : null}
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
