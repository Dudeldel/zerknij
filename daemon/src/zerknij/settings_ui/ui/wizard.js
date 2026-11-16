// A setup wizard (`#/setup/<owner>`): one step at a time, from the wizard's JSON in the schema,
// with the state machine of `lib/wizard_machine.js`.
//
// The state is kept in `sessionStorage` (`persist`: the step, the draft and a save or sign-in under
// way, never a typed secret or an input), so the wizard resumes after the daemon restarts or the
// OAuth provider sends the browser back. Opening a wizard from its button or the module switch
// starts it afresh (`forgetWizard`); a reload of the route resumes it.
//
// Props: `owner`, `wizard`, `name` (shown as the heading), `draft` (the owner's section from the
// files without `enabled`, to start from), `base` (the section as the files hold it, null without
// one), `fields` and `secrets` (`describeSection` roots of the section and of its secrets model,
// null without one), `secretValues` (the secrets file's non-secret values), `settings`
// (`createSettingsApi`), `storage`, `t`, `unsavedElsewhere` (the panel's draft has unsaved edits
// of other sections, which a save's reload drops), `onSaved(answer)` (the panel's restart or
// reload after a save that went through), `onConflict()` (the section changed in the files since
// it was read: the panel reads them again and starts the wizard afresh) and `onClose()`.
import { useEffect, useRef, useState } from "preact/hooks";
import { getAt, unsetAt } from "../lib/draft.js";
import { checkRow } from "../lib/status.js";
import {
  afterSave,
  back,
  canAdvance,
  canSearch,
  current,
  editDraft,
  editSecret,
  fieldNode,
  goTo,
  markPending,
  mergeChosen,
  next,
  persist,
  record,
  requestBody,
  restore,
  setChosen,
  setInput,
  start,
  stepForField,
  storageKey,
  waitOutcome,
} from "../lib/wizard_machine.js";
import { outcome as answerOf } from "./api.js";
import { Field, SecretFieldAt } from "./fields.js";
import { html } from "./html.js";

const OK = { ok: true, lines: [], draft: {}, values: [] };
const SAVED = new Set(["restarting", "reloaded", "manual", "none"]);
const NO_PATHS = new Set();

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function readStored(storage, key) {
  try {
    return storage?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

function writeStored(storage, key, text) {
  try {
    if (text === null) storage?.removeItem(key);
    else storage?.setItem(key, text);
  } catch {
    // Blocked storage: the wizard works, it just does not resume after a reload.
  }
}

// Drops an owner's stored wizard, so the next opening starts afresh.
export function forgetWizard(storage, owner) {
  writeStored(storage, storageKey(owner), null);
}

// The typed secrets (nested) as the secrets form's pending changes (`{dotted path: change}`).
function secretChanges(value, prefix = [], into = {}) {
  for (const [key, item] of Object.entries(value)) {
    if (isPlain(item)) secretChanges(item, [...prefix, key], into);
    else into[[...prefix, key].join(".")] = { op: "set", value: item };
  }
  return into;
}

// Save errors by field key below the section, apart for the config and the secrets.
function errorsByField(errors) {
  const config = {};
  const secrets = {};
  for (const error of errors) {
    const secret = error.path[0] === "secrets";
    const key = error.path.slice(secret ? 2 : 1).join(".");
    ((secret ? secrets : config)[key] ??= []).push(error);
  }
  return { config, secrets };
}

function Lines({ lines, t }) {
  if (!lines?.length) return null;
  return html`<ul class="checks">
    ${lines.map(checkRow).map(
      (row) => html`<li class=${row.ok ? "check-row ok" : "check-row failed"}>
        <span class="mark" aria-hidden="true">${row.ok ? "✔" : "✘"}</span>
        <span>
          ${t(row.name.code, row.name.params)}: ${t(row.detail.code, row.detail.params)}
          ${row.hint ? html` <span class="hint">${t(row.hint.code, row.hint.params)}</span>` : null}
        </span>
      </li>`,
    )}
  </ul>`;
}

// Values to copy; a secret one is shown here only, never kept.
function Values({ values, t }) {
  const [copied, setCopied] = useState(null);
  if (!values?.length) return null;
  const copy = async (index, value) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(index);
    } catch {
      setCopied(null);
    }
  };
  return html`<dl class="copy-values">
    ${values.map(
      (item, index) => html`<div class="copy-value">
        <dt>${t(item.label.code, item.label.params)}</dt>
        <dd>
          <code>${item.value}</code>
          <button type="button" onClick=${() => copy(index, item.value)}>
            ${t(copied === index ? "wizard.copied" : "wizard.copy")}
          </button>
        </dd>
      </div>`,
    )}
  </dl>`;
}

function Inputs({ owner, step, state, update, t }) {
  return step.inputs.map((input) => {
    const id = `wizard-${owner}-${step.key}-${input.key}`;
    // A kept input shows its value from an earlier pass (it is sent with the request anyway).
    const value = state.inputs[input.key] ?? (input.keep ? state.kept[input.key] : undefined) ?? "";
    const set = (text) => update((s) => setInput(s, input.key, text));
    const label = t(`${owner}.setup.${step.key}.${input.key}`);
    let control;
    if (input.kind === "select") {
      // Nothing chosen yet: an empty first entry, so what is shown is what is sent.
      control = html`<select id=${id} onChange=${(event) => set(event.currentTarget.value)}>
        ${value === "" ? html`<option value="" selected disabled>—</option>` : null}
        ${input.options.map(
          (option) => html`<option value=${option} selected=${option === value}>
            ${t(`${owner}.setup.${step.key}.${input.key}.${option}`)}
          </option>`,
        )}
      </select>`;
    } else if (input.kind === "textarea") {
      const upload = async (event) => {
        const file = event.currentTarget.files?.[0];
        if (file) set(await file.text());
      };
      control = html`<textarea
          id=${id}
          rows="6"
          spellcheck="false"
          value=${value}
          onInput=${(event) => set(event.currentTarget.value)}
        ></textarea>
        ${input.upload
          ? html`<input type="file" aria-label=${label} onChange=${upload} />`
          : null}`;
    } else {
      control = html`<input
        type="text"
        id=${id}
        spellcheck="false"
        value=${value}
        onInput=${(event) => set(event.currentTarget.value)}
      />`;
    }
    return html`<div class="field" key=${input.key}>
      <label for=${id}>${label}</label>
      ${control}
    </div>`;
  });
}

// A step's link: opened in a new tab, shown as a button.
function LinkButton({ link, t }) {
  return html`<a class="link-button" href=${link.url} target="_blank" rel="noopener noreferrer">
    ${t(link.label_key)} ↗
  </a>`;
}

function FormStepBody({ owner, step, state, update, props, errors }) {
  const { t, fields, secrets, secretValues } = props;
  const byField = errorsByField(errors);
  const ctx = {
    t,
    errors: byField.config,
    idPrefix: `wizard-${owner}`,
    readonly: NO_PATHS,
    set: (at, value) => update((s) => editDraft(s, at, value)),
    unset: (at) => update((s) => ({ ...s, draft: unsetAt(s.draft, at) })),
  };
  const sctx = {
    ...ctx,
    idPrefix: `wizard-${owner}-secrets`,
    errors: byField.secrets,
    values: secretValues,
    changes: secretChanges(state.draftSecrets),
    // Only typed values: a wizard removes no secret.
    change: (path, change) =>
      update((s) => editSecret(s, path, change?.op === "set" ? change.value : null)),
    removable: false,
  };
  // Links by the field they stand next to (null: above the form).
  const linksAt = (field) =>
    step.links
      .filter((link) => link.field === field)
      .map((link) => html`<${LinkButton} key=${link.url} link=${link} t=${t} />`);
  const above = linksAt(null);
  return html`<form class="section-form" novalidate onSubmit=${(e) => e.preventDefault()}>
    ${above.length ? html`<p class="links-row">${above}</p>` : null}
    ${step.fields.map((path) => {
      const node = fields === null ? null : fieldNode(fields, path);
      const at = path.split(".");
      const links = linksAt(path);
      return node
        ? html`<${Field}
              key=${path}
              node=${node}
              value=${getAt(state.draft, at)}
              at=${at}
              ctx=${ctx}
            />${links.length ? html`<p class="links-row">${links}</p>` : null}`
        : null;
    })}
    ${step.secret_fields.map((path) => {
      const node = secrets === null ? null : fieldNode(secrets, path);
      const links = linksAt(path);
      return node
        ? html`<${SecretFieldAt}
            key=${path}
            node=${node}
            at=${path.split(".")}
            sctx=${sctx}
            extra=${links.length ? links : null}
          />`
        : null;
    })}
    <${Inputs} owner=${owner} step=${step} state=${state} update=${update} t=${t} />
  </form>`;
}

function Options({ step, state, options, update, t }) {
  // No options yet (before a search) or none found (its line says so): no empty box.
  if (options.length === 0) return null;
  const chosen = state.chosen;
  const isChosen = (value) =>
    step.multiple ? (chosen ?? []).some((item) => same(item, value)) : same(chosen, value);
  const toggle = (value) =>
    update((s) => {
      if (!step.multiple) return setChosen(s, value);
      const list = s.chosen ?? [];
      const has = list.some((item) => same(item, value));
      return setChosen(s, has ? list.filter((item) => !same(item, value)) : [...list, value]);
    });
  return html`<fieldset class="group choices">
    ${options.map((option, index) => {
      const { label } = option;
      const text = typeof label === "string" ? label : t(label.code, label.params);
      return html`<label class="choice" key=${index}>
        <input
          type=${step.multiple ? "checkbox" : "radio"}
          name=${`wizard-${step.key}`}
          checked=${isChosen(option.value)}
          onChange=${() => toggle(option.value)}
        />
        ${text}
      </label>`;
    })}
  </fieldset>`;
}

export function WizardPage(props) {
  const { owner, wizard, name, draft, base, settings, storage, t } = props;
  const { unsavedElsewhere, onSaved, onConflict, onClose } = props;
  const key = storageKey(owner);
  const [state, setState] = useState(
    () => restore(readStored(storage, key), wizard) ?? start(wizard, draft, base),
  );
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState(null);
  const [errors, setErrors] = useState([]);
  const [values, setValues] = useState([]);
  const [options, setOptions] = useState([]);
  const [query, setQuery] = useState("");
  const live = useRef(true);
  const step = current(state);
  const update = (change) => setState((s) => change(s));
  const prefix = step ? `${owner}.setup.${step.key}` : "";

  useEffect(() => () => (live.current = false), []);

  useEffect(() => {
    if (state.done) {
      forgetWizard(storage, owner);
      onClose();
    } else {
      writeStored(storage, key, persist(state));
    }
  }, [state]);

  async function call(op, extra = {}, { quiet = false } = {}) {
    if (!quiet) setBusy(true);
    const reply = await settings.setup(owner, step.key, requestBody(state, op, extra));
    if (!quiet) setBusy(false);
    if (reply.status === 200 && isPlain(reply.body)) return reply.body;
    const kind = answerOf(reply).kind;
    setProblem(t(kind === "session" ? "panel.session_missing" : "panel.unreachable"));
    return null;
  }

  // On entering a step: what it shows first.
  useEffect(() => {
    setValues([]);
    setOptions([]);
    setQuery("");
    setProblem(null);
    if (step === null) return undefined;
    for (const input of step.inputs ?? []) {
      if (input.kind === "select" && state.inputs[input.key] === undefined) {
        update((s) => setInput(s, input.key, input.options[0]));
      }
    }
    if (step.kind === "info" && step.values) {
      call("values").then((body) => {
        if (body === null) return;
        setValues(body.values ?? []);
        if (!body.ok) update((s) => record(s, { ...OK, ok: false, lines: body.lines }));
      });
    }
    if (step.kind === "choose" && !step.search) loadOptions();
    if (step.kind === "oauth" && state.awaiting === "oauth") {
      call("result").then((body) => {
        if (body?.status === "done" && isPlain(body.outcome)) {
          update((s) => record(s, body.outcome));
        }
        else update((s) => ({ ...s, awaiting: null }));
      });
    }
    if (step.kind === "wait") return poll(step);
    return undefined;
  }, [state.index, state.done]);

  async function loadOptions(extra = {}) {
    const body = await call("options", extra);
    if (body === null) return;
    const found = Array.isArray(body.options) ? body.options : [];
    setOptions(found);
    // Every answer replaces the lines of the one before (an error, "nothing found").
    const lines = Array.isArray(body.lines) ? body.lines : [];
    update((s) => {
      const recorded = record(s, { ...OK, ok: body.ok === true, lines });
      return setChosen(recorded, mergeChosen(step, s.chosen, found));
    });
  }

  // Polls a wait step every `interval_s` until done; stops when the step is left.
  function poll(waiting) {
    let stopped = false;
    const startedAt = new Date().toISOString();
    const once = async () => {
      if (stopped || !live.current) return;
      const body = await call("poll", { started_at: startedAt }, { quiet: true });
      if (stopped || !live.current) return;
      if (body !== null) update((s) => record(s, waitOutcome(body)));
      if (body?.done !== true) setTimeout(once, waiting.interval_s * 1000);
    };
    once();
    return () => {
      stopped = true;
    };
  }

  async function run() {
    const body = await call("run");
    if (body !== null) update((s) => record(s, body));
  }

  async function authorize() {
    const body = await call("start");
    if (body === null) return;
    if (!body.ok) {
      update((s) => record(s, { ...OK, ok: false, lines: body.lines }));
      return;
    }
    // Kept before leaving: the provider sends the browser back to `#/setup/<owner>`.
    writeStored(storage, key, persist(markPending(state, "oauth")));
    window.location.assign(body.url);
  }

  async function save() {
    setErrors([]);
    writeStored(storage, key, persist(markPending(state, "save")));
    setBusy(true);
    const reply = await settings.setup(owner, step.key, requestBody(state, "save"));
    setBusy(false);
    const answer = answerOf(reply);
    if (SAVED.has(answer.kind)) {
      const moved = afterSave(state);
      writeStored(storage, key, moved.done ? null : persist(moved));
      setState(moved);
      await onSaved(answer);
      return;
    }
    if (answer.kind === "config_changed") {
      // The section changed in the files since the wizard read it: saving the draft over it would
      // lose that edit, so the panel reads the files again and starts the wizard afresh.
      await onConflict();
      return;
    }
    update((s) => ({ ...s, awaiting: null }));
    if (answer.kind === "invalid") {
      setErrors(answer.errors);
      const target = answer.errors
        .map((error) => stepForField(wizard, error.path))
        .find((index) => index !== null);
      if (target !== undefined) update((s) => goTo(s, target));
      else setProblem(t("panel.save_invalid"));
      return;
    }
    if (answer.kind === "file_error") {
      setProblem(t(answer.message.code, answer.message.params));
    }
    else if (answer.kind === "session") setProblem(t("panel.session_missing"));
    else setProblem(t(answer.kind === "unreachable" ? "panel.unreachable" : "panel.save_failed"));
  }

  async function forward() {
    if (step.kind === "form" && step.submit) {
      // Kept inputs as sent, not as edited while the request was on its way.
      const sent = state.inputs;
      const body = await call("submit");
      if (body !== null) update((s) => next(s, body, sent));
    } else if (step.kind === "choose") {
      const chosen = state.chosen ?? (step.multiple ? [] : undefined);
      if (step.apply) {
        const body = await call("apply", { chosen });
        if (body !== null) update((s) => next(s, body));
      } else {
        update((s) => next(s, { ...OK, draft: { [step.field]: chosen } }));
      }
    } else if (step.kind === "info" || step.kind === "form") {
      update((s) => next(s, OK));
    } else {
      update((s) => next(s, s.outcome));
    }
  }

  function backward() {
    setErrors([]);
    if (state.index === 0) {
      forgetWizard(storage, owner);
      onClose();
    } else {
      update(back);
    }
  }

  if (step === null) return html`<section aria-busy="true"></section>`;
  const body = t.or(`${prefix}.body`, null);
  const last = state.index === state.steps.length - 1;
  let content = null;
  switch (step.kind) {
    case "info":
      content = html`${step.links.length
          ? html`<ul class="links">
              ${step.links.map(
                (link) => html`<li>
                  <a href=${link.url} target="_blank" rel="noopener noreferrer">
                    ${t(link.label_key)}
                  </a>
                </li>`,
              )}
            </ul>`
          : null}
        <${Values} values=${values} t=${t} />`;
      break;
    case "form":
      content = html`<${FormStepBody}
        owner=${owner}
        step=${step}
        state=${state}
        update=${update}
        props=${props}
        errors=${errors}
      />`;
      break;
    case "check":
    case "action": {
      // An action's own button text, or a shared one it names (e.g. `wizard.show_token`).
      let label = t("wizard.run");
      if (step.kind === "action") {
        label = step.button ? t(step.button) : t.or(`${prefix}.button`, label);
      }
      content = html`<p>
        <button type="button" disabled=${busy} onClick=${run}>${label}</button>
      </p>`;
      break;
    }
    case "choose":
      content = html`${step.search
          ? html`<form
              class="search"
              role="search"
              onSubmit=${(event) => {
                event.preventDefault();
                if (canSearch(step, query)) loadOptions({ query });
              }}
            >
              <input
                type="search"
                aria-label=${t("wizard.search")}
                value=${query}
                onInput=${(event) => setQuery(event.currentTarget.value)}
              />
              <button type="submit" disabled=${busy || !canSearch(step, query)}>
                ${t("wizard.search")}
              </button>
            </form>`
          : null}
        <${Options} step=${step} state=${state} options=${options} update=${update} t=${t} />`;
      break;
    case "oauth":
      content = html`<p>
        <button type="button" class="primary" disabled=${busy} onClick=${authorize}>
          ${t("wizard.authorize")}
        </button>
      </p>`;
      break;
    case "save":
      content = html`<p>
        <button type="button" class="primary" disabled=${busy} onClick=${save}>
          ${t(busy ? "panel.saving" : "panel.save")}
        </button>
      </p>`;
      break;
    case "wait":
      content =
        state.outcome?.ok === true
          ? null
          : html`<p class="waiting" role="status">${t("wizard.waiting")}</p>`;
      break;
    default:
  }
  return html`<section class="wizard" aria-busy=${busy ? "true" : null}>
    <h2>${name}</h2>
    <p class="wizard-progress">${state.index + 1} / ${state.steps.length}</p>
    ${unsavedElsewhere
      ? html`<p class="notice" role="status">${t("wizard.unsaved_elsewhere")}</p>`
      : null}
    <h3>${t(`${prefix}.title`)}</h3>
    ${body ? html`<p class="wizard-body">${body}</p>` : null}
    ${content}
    <${Lines} lines=${state.outcome?.lines} t=${t} />
    <${Values} values=${state.outcome?.values} t=${t} />
    ${problem ? html`<p class="errors" role="alert">${problem}</p>` : null}
    <div class="wizard-nav">
      <button type="button" disabled=${busy} onClick=${backward}>${t("wizard.back")}</button>
      ${step.kind === "save"
        ? null
        : html`<button
            type="button"
            class="primary"
            disabled=${busy || !canAdvance(state)}
            onClick=${forward}
          >
            ${t(last ? "wizard.finish" : "wizard.next")}
          </button>`}
    </div>
  </section>`;
}
