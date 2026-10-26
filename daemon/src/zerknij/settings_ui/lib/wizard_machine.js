// A setup wizard's state in the panel, step by step. No DOM and no framework: every function
// returns a new state and leaves its input as it is.
//
// `wizard` is a wizard's JSON from the schema (`{steps: [{kind, key, ...}]}`), a state is
// `{steps, index, base, draft, draftSecrets, inputs, kept, chosen, outcome, awaiting, done}`:
//
// - `base`: the owner's section as last read from (or saved to) the files, null when absent; a save
//   sends it, and the daemon refuses the save when the file holds something else (a hand edit);
// - `draft`: the owner's config section as drafted; `draftSecrets`: the secrets typed in this run,
//   nested as in `secrets.yaml` (page memory only, plan note 27);
// - `inputs`, `chosen`: the current step's form inputs and choice (page memory only: an input may
//   hold a client secret);
// - `kept`: the values of inputs marked `keep` (text or a select, never a secret) from form steps
//   passed with an ok outcome, sent with every later request and persisted;
// - `outcome`: the current step's last outcome `{ok, lines, draft, values}`;
// - `awaiting`: `"save"` while a save is on its way, `"oauth"` while the browser is away at the
//   provider; `done`: past the last step.
//
// `persist` keeps only the step, the base, the draft, `kept` and `awaiting`, for `sessionStorage`; `restore` resumes
// from it: after a save at the following step, after an OAuth callback at the OAuth step.
import { getAt, setAt, unsetAt } from "./draft.js";

export const STORAGE_PREFIX = "zerknij.wizard.";
const VERSION = 1;
const AWAITING = new Set(["save", "oauth"]);

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// The `sessionStorage` key of an owner's wizard.
export const storageKey = (owner) => `${STORAGE_PREFIX}${owner}`;

function at(steps, index, draft, base, kept = {}) {
  return {
    steps,
    index: Math.min(index, steps.length),
    base,
    draft,
    draftSecrets: {},
    inputs: {},
    kept,
    chosen: undefined,
    outcome: null,
    awaiting: null,
    done: index >= steps.length,
  };
}

// `base`: the owner's section as the files hold it (null without one).
export function start(wizard, draft, base = null) {
  return at(wizard.steps, 0, isPlain(draft) ? draft : {}, base ?? null);
}

// The current step, or null once the wizard is done.
export function current(state) {
  return state.done ? null : state.steps[state.index];
}

// Moves to step `index`: the step's own memory (inputs, choice, outcome) starts empty.
export function goTo(state, index) {
  const moved = at(state.steps, Math.max(0, index), state.draft, state.base, state.kept);
  return { ...moved, draftSecrets: state.draftSecrets };
}

// An outcome's draft changes (dotted path -> value, null deletes) applied to `draft`.
function applyDraft(draft, changes) {
  let result = draft;
  for (const [path, value] of Object.entries(changes ?? {})) {
    const keys = path.split(".");
    result = value === null ? unsetAt(result, keys) : setAt(result, keys, value);
  }
  return result;
}

// Records the current step's outcome; an ok one applies its draft changes. An outcome ends a
// pending authorization.
export function record(state, outcome) {
  const draft = outcome.ok ? applyDraft(state.draft, outcome.draft) : state.draft;
  return { ...state, draft, outcome, awaiting: null };
}

// The values of the current form step's inputs marked `keep` (from `inputs`), added to `kept`.
function keptAfter(state, inputs) {
  const step = current(state);
  if (step?.kind !== "form") return state.kept;
  const kept = { ...state.kept };
  for (const input of step.inputs) {
    if (input.keep && Object.hasOwn(inputs, input.key)) kept[input.key] = inputs[input.key];
  }
  return kept;
}

// The step's outcome arrives: recorded, and on to the next step when it is ok (with the step's
// kept inputs; `sent`: the inputs the outcome answers, when they may have changed since).
export function next(state, outcome, sent = state.inputs) {
  const recorded = record(state, outcome);
  if (!outcome.ok) return recorded;
  return goTo({ ...recorded, kept: keptAfter(state, sent) }, state.index + 1);
}

// A save went through: on to the next step, with the saved draft as the base of the next save.
export function afterSave(state) {
  return { ...goTo(state, state.index + 1), base: state.draft, awaiting: null };
}

export function back(state) {
  return goTo(state, state.index - 1);
}

// Whether "Dalej" may be pressed on the current step. A form and a choice by handler run their
// handler on it; check, action, OAuth and wait need their ok outcome first; a save has its own
// button.
export function canAdvance(state) {
  const step = current(state);
  if (step === null) return false;
  switch (step.kind) {
    case "info":
    case "form":
      return true;
    case "choose":
      return step.multiple || state.chosen !== undefined;
    case "save":
      return false;
    default:
      return state.outcome?.ok === true;
  }
}

export function editDraft(state, path, value) {
  return { ...state, draft: setAt(state.draft, path, value) };
}

// A typed secret at its dotted path; null (an emptied input) drops it.
export function editSecret(state, path, value) {
  const keys = path.split(".");
  if (value === null || value === "") {
    if (getAt(state.draftSecrets, keys) === undefined) return state;
    return { ...state, draftSecrets: prune(unsetAt(state.draftSecrets, keys)) };
  }
  return { ...state, draftSecrets: setAt(state.draftSecrets, keys, value) };
}

// Mappings emptied by a removal go too.
function prune(value) {
  if (!isPlain(value)) return value;
  const kept = Object.entries(value)
    .map(([key, item]) => [key, prune(item)])
    .filter(([, item]) => !(isPlain(item) && Object.keys(item).length === 0));
  return Object.fromEntries(kept);
}

// Whether a search step's query is long enough to search (`min_query` characters, spaces aside).
export function canSearch(step, query) {
  const length = typeof query === "string" ? query.trim().length : 0;
  return length >= Math.max(1, step.min_query ?? 1);
}

export function setInput(state, key, value) {
  return { ...state, inputs: { ...state.inputs, [key]: value } };
}

export function setChosen(state, chosen) {
  return { ...state, chosen };
}

// Marks a save or an authorization under way (what `restore` resumes from).
export function markPending(state, what) {
  return { ...state, awaiting: what };
}

// A wait poll (`{done, line}`) as an outcome.
export function waitOutcome({ done, line }) {
  return { ok: done === true, lines: line ? [line] : [], draft: {}, values: [] };
}

// The body of a step request: the draft, the typed secrets and the step's inputs with `extra`.
// A save also carries the base.
export function requestBody(state, op, extra = {}) {
  const body = {
    op,
    draft: state.draft,
    draft_secrets: state.draftSecrets,
    inputs: { ...state.kept, ...state.inputs, ...extra },
  };
  return op === "save" ? { ...body, base: state.base } : body;
}

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

// The choice after options arrive: one choice is the option they mark selected; several keep what
// was chosen before (another search) and add what they mark selected.
export function mergeChosen(step, chosen, options) {
  const selected = options.filter((option) => option.selected).map((option) => option.value);
  if (!step.multiple) return selected[0];
  const kept = Array.isArray(chosen) ? chosen : [];
  return [...kept, ...selected.filter((value) => !kept.some((item) => same(item, value)))];
}

// What survives a reload: no typed secret, no input, no outcome.
export function persist(state) {
  const step = current(state);
  return JSON.stringify({
    version: VERSION,
    step: step === null ? null : step.key,
    done: state.done,
    base: state.base,
    draft: state.draft,
    kept: state.kept,
    awaiting: state.awaiting,
  });
}

// The persisted state of `wizard`, or null when `text` is not one. A save under way resumes at the
// step after it (the daemon restarted after it), an authorization at its OAuth step.
export function restore(text, wizard) {
  let saved;
  try {
    saved = JSON.parse(text);
  } catch {
    return null;
  }
  if (!isPlain(saved) || saved.version !== VERSION || !isPlain(saved.draft)) return null;
  if (!Object.hasOwn(saved, "base")) return null;
  const awaiting = saved.awaiting ?? null;
  if (awaiting !== null && !AWAITING.has(awaiting)) return null;
  // Only text values: a kept input is text or a select.
  const kept = isPlain(saved.kept)
    ? Object.fromEntries(Object.entries(saved.kept).filter(([, value]) => typeof value === "string"))
    : {};
  const { steps } = wizard;
  if (saved.done === true) return at(steps, steps.length, saved.draft, saved.base, kept);
  const index = steps.findIndex((step) => step.key === saved.step);
  if (index < 0) return null;
  const state = at(steps, index, saved.draft, saved.base, kept);
  if (awaiting === "save" && steps[index].kind === "save") return afterSave(state);
  if (awaiting === "oauth" && steps[index].kind === "oauth") return markPending(state, "oauth");
  return state;
}

const segments = (path) => path.split(".");
const overlaps = (a, b) => a.every((key, i) => i >= b.length || String(b[i]) === key);

// The form step with the field of a save error (`path`: `[<owner>, ...]` or
// `["secrets", <owner>, ...]`), or null. A field matches its own errors, those below it and those
// of a parent it is in.
export function stepForField(wizard, path) {
  const secret = path[0] === "secrets";
  const below = path.slice(secret ? 2 : 1);
  if (below.length === 0) return null;
  const index = wizard.steps.findIndex(
    (step) =>
      step.kind === "form" &&
      (secret ? step.secret_fields : step.fields).some((field) => overlaps(segments(field), below)),
  );
  return index < 0 ? null : index;
}

// The described field (`describeSection`'s node) at a dotted path, through optional nodes; null.
export function fieldNode(root, path) {
  let node = root;
  for (const name of segments(path)) {
    while (node?.kind === "optional") node = node.inner;
    node = node?.kind === "object" ? (node.children.find((c) => c.name === name) ?? null) : null;
    if (node === null) return null;
  }
  return node;
}
