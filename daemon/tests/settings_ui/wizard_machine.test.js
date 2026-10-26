// The wizard state machine: transitions per step kind, persisting and resuming, error paths.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  afterSave,
  back,
  canAdvance,
  canSearch,
  current,
  editDraft,
  editSecret,
  fieldNode,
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
} from "../../src/zerknij/settings_ui/lib/wizard_machine.js";

// As `GET /api/v1/settings/schema` lists the sample wizard (`tests/helpers/sample_modules.py`).
const WIZARD = Object.freeze({
  steps: [
    { kind: "info", key: "intro", links: [], values: true },
    {
      kind: "form",
      key: "details",
      fields: ["level", "nested.inner"],
      secret_fields: ["token"],
      inputs: [
        { key: "note", kind: "text", options: [], upload: false, keep: false },
        { key: "flavour", kind: "select", options: ["sweet", "sour"], upload: false, keep: true },
      ],
      submit: true,
    },
    { kind: "check", key: "probe" },
    { kind: "action", key: "act" },
    {
      kind: "choose",
      key: "pick",
      field: "level",
      multiple: false,
      search: false,
      min_query: 1,
      apply: false,
    },
    {
      kind: "choose",
      key: "tags",
      field: null,
      multiple: true,
      search: true,
      min_query: 1,
      apply: true,
    },
    { kind: "oauth", key: "consent" },
    { kind: "save", key: "save" },
    { kind: "wait", key: "ready", interval_s: 2 },
  ],
});
const OK = { ok: true, lines: [], draft: {}, values: [] };
const FAILED = { ok: false, lines: [{ code: "x" }], draft: { level: 9 }, values: [] };
const index = (key) => WIZARD.steps.findIndex((step) => step.key === key);
const at = (key, draft = { level: 1 }) => {
  let state = start(WIZARD, draft);
  while (current(state).key !== key) state = next(state, OK);
  return state;
};

test("start begins at the first step with the draft and nothing typed", () => {
  const state = start(WIZARD, { level: 1 });
  assert.equal(current(state).key, "intro");
  assert.deepEqual(state.draft, { level: 1 });
  assert.deepEqual(state.draftSecrets, {});
  assert.equal(state.done, false);
  assert.equal(canAdvance(state), true);
});

test("info and form advance on an ok outcome; a failed one stays and keeps the draft", () => {
  let state = next(start(WIZARD, { level: 1 }), OK);
  assert.equal(current(state).key, "details");
  assert.equal(canAdvance(state), true);
  state = editDraft(state, ["level"], 2);
  const failed = next(state, FAILED);
  assert.equal(current(failed).key, "details");
  assert.equal(failed.outcome, FAILED);
  assert.deepEqual(failed.draft, { level: 2 }); // a failed outcome's draft is not applied
  const passed = next(state, { ...OK, draft: { level: 3, "nested.inner": "x", old: null } });
  assert.equal(current(passed).key, "probe");
  assert.deepEqual(passed.draft, { level: 3, nested: { inner: "x" } });
  assert.equal(passed.outcome, null);
});

test("check and action advance only after an ok run", () => {
  for (const key of ["probe", "act"]) {
    let state = at(key);
    assert.equal(canAdvance(state), false);
    state = record(state, FAILED);
    assert.equal(canAdvance(state), false);
    assert.equal(current(state).key, key);
    state = record(state, { ...OK, draft: { api_base: "https://x" } });
    assert.equal(canAdvance(state), true);
    assert.equal(state.draft.api_base, "https://x");
    const moved = next(state, state.outcome);
    assert.equal(moved.index, index(key) + 1);
  }
});

test("choose: one value needs a choice, several do not", () => {
  let state = at("pick");
  assert.equal(canAdvance(state), false);
  state = setChosen(state, 2);
  assert.equal(canAdvance(state), true);
  state = next(state, { ...OK, draft: { level: state.chosen } });
  assert.equal(current(state).key, "tags");
  assert.equal(state.draft.level, 2);
  assert.equal(state.chosen, undefined);
  assert.equal(canAdvance(state), true);
});

test("oauth: pending while authorizing, ok after the result", () => {
  let state = at("consent");
  assert.equal(canAdvance(state), false);
  state = markPending(state, "oauth");
  assert.equal(state.awaiting, "oauth");
  state = record(state, OK);
  assert.equal(state.awaiting, null);
  assert.equal(canAdvance(state), true);
});

test("save has its own button; wait advances once done; the last step finishes", () => {
  let state = at("save");
  assert.equal(canAdvance(state), false);
  state = next(state, OK);
  assert.equal(current(state).key, "ready");
  state = record(state, waitOutcome({ done: false, line: null }));
  assert.equal(canAdvance(state), false);
  const line = { name: "n", ok: true, code: "c" };
  state = record(state, waitOutcome({ done: true, line }));
  assert.deepEqual(state.outcome.lines, [line]);
  assert.equal(canAdvance(state), true);
  state = next(state, state.outcome);
  assert.equal(state.done, true);
  assert.equal(current(state), null);
  assert.equal(canAdvance(state), false);
});

test("back goes one step back and forgets the step's outcome and inputs", () => {
  let state = record(setInput(at("probe"), "note", "x"), OK);
  state = back(state);
  assert.equal(current(state).key, "details");
  assert.equal(state.outcome, null);
  assert.deepEqual(state.inputs, {});
  assert.equal(back(start(WIZARD, {})).index, 0);
});

test("resume after a save at the following step", () => {
  const saving = markPending(editDraft(at("save"), ["level"], 4), "save");
  const resumed = restore(persist(saving), WIZARD);
  assert.equal(current(resumed).key, "ready");
  assert.equal(resumed.awaiting, null);
  assert.deepEqual(resumed.draft, { level: 4 });
  // The panel also persists the advanced state once the save answers.
  const advanced = restore(persist(next(at("save"), OK)), WIZARD);
  assert.equal(current(advanced).key, "ready");
  // A wizard saved at its last step resumes finished.
  const short = { steps: [WIZARD.steps[0], WIZARD.steps[7]] };
  let last = next(start(short, {}), OK);
  last = restore(persist(markPending(last, "save")), short);
  assert.equal(last.done, true);
});

test("resume at the OAuth step after the callback", () => {
  const authorizing = markPending(at("consent"), "oauth");
  const resumed = restore(persist(authorizing), WIZARD);
  assert.equal(current(resumed).key, "consent");
  assert.equal(resumed.awaiting, "oauth");
  // Without a pending authorization it resumes at the step, not authorizing.
  assert.equal(restore(persist(at("consent")), WIZARD).awaiting, null);
});

test("no secrets or inputs in the persisted state", () => {
  let state = editSecret(at("details"), "token", "zz-typed-secret");
  state = setInput(state, "note", "zz-client-json");
  assert.deepEqual(state.draftSecrets, { token: "zz-typed-secret" });
  const text = persist(state);
  assert.ok(!text.includes("zz-typed-secret"));
  assert.ok(!text.includes("zz-client-json"));
  const resumed = restore(text, WIZARD);
  assert.deepEqual(resumed.draftSecrets, {});
  assert.deepEqual(resumed.inputs, {});
  // An emptied secret input is no typed secret.
  assert.deepEqual(editSecret(state, "token", null).draftSecrets, {});
});

test("restore refuses what it cannot resume", () => {
  const good = JSON.parse(persist(at("probe")));
  for (const text of [
    null,
    "",
    "{",
    "[]",
    JSON.stringify({ ...good, version: 99 }),
    JSON.stringify({ ...good, step: "nope" }),
    JSON.stringify({ ...good, draft: [] }),
    JSON.stringify({ ...good, awaiting: "elsewhere" }),
  ]) {
    assert.equal(restore(text, WIZARD), null, text);
  }
  assert.equal(current(restore(JSON.stringify(good), WIZARD)).key, "probe");
});

test("error path to its form step", () => {
  const details = index("details");
  assert.equal(stepForField(WIZARD, ["sample", "level"]), details);
  assert.equal(stepForField(WIZARD, ["sample", "nested", "inner", 0]), details);
  assert.equal(stepForField(WIZARD, ["sample", "nested"]), details); // its parent is missing
  assert.equal(stepForField(WIZARD, ["secrets", "sample", "token"]), details);
  assert.equal(stepForField(WIZARD, ["secrets", "sample", "level"]), null);
  assert.equal(stepForField(WIZARD, ["sample", "other"]), null);
  assert.equal(stepForField(WIZARD, ["sample"]), null);
});

// As `GET /api/v1/settings/schema` lists the mail wizard (`MAIL_SETUP.to_json()`).
const MAIL_WIZARD = Object.freeze({
  steps: [
    { kind: "info", key: "install", links: [], values: true },
    { kind: "action", key: "token", button: "wizard.show_token" },
    { kind: "save", key: "enable" },
    { kind: "wait", key: "connected", interval_s: 2.0 },
    { kind: "choose", key: "accounts", field: null, multiple: true, search: false, apply: true },
    { kind: "form", key: "details", fields: ["accounts"], secret_fields: [], inputs: [], submit: false },
    { kind: "save", key: "save" },
  ],
});

test("mail save errors point at details", () => {
  // The paths of an empty webmail URL as the daemon answers the save (both arms of the union;
  // `tests/modules/mail/test_setup.py::test_an_empty_webmail_url_fails_the_save_at_details`).
  const details = MAIL_WIZARD.steps.findIndex((step) => step.key === "details");
  assert.equal(stepForField(MAIL_WIZARD, ["mail", "accounts", 0, "webmail", "literal['gmail']"]), details);
  assert.equal(
    stepForField(MAIL_WIZARD, ["mail", "accounts", 0, "webmail", "WebmailUrlConfig", "url"]),
    details,
  );
});

test("request bodies carry the draft, the typed secrets and the step's inputs", () => {
  let state = editSecret(at("details"), "jira.api_token", "t");
  state = setInput(state, "note", "hi");
  assert.deepEqual(requestBody(state, "submit"), {
    op: "submit",
    draft: { level: 1 },
    draft_secrets: { jira: { api_token: "t" } },
    inputs: { note: "hi" },
  });
  assert.deepEqual(requestBody(state, "options", { query: "al" }).inputs, {
    note: "hi",
    query: "al",
  });
});

test("kept inputs go to later steps' requests and survive a reload; others stay behind", () => {
  let state = setInput(at("details"), "flavour", "sour");
  state = setInput(state, "note", "zz-not-kept");
  // A failed outcome keeps nothing.
  assert.deepEqual(next(state, FAILED).kept, {});
  state = next(state, OK);
  assert.equal(current(state).key, "probe");
  assert.deepEqual(state.kept, { flavour: "sour" });
  assert.deepEqual(requestBody(state, "run").inputs, { flavour: "sour" });
  // On through the steps, and back to the form, where typing it again replaces it.
  state = next(state, OK);
  assert.deepEqual(state.kept, { flavour: "sour" });
  const text = persist(state);
  assert.ok(!text.includes("zz-not-kept"));
  assert.deepEqual(restore(text, WIZARD).kept, { flavour: "sour" });
  // Only text values come back from storage.
  const forged = JSON.parse(text);
  forged.kept = { flavour: { x: 1 }, other: "y" };
  assert.deepEqual(restore(JSON.stringify(forged), WIZARD).kept, { other: "y" });
  // A fresh start forgets them.
  assert.deepEqual(start(WIZARD, {}).kept, {});
  // What was sent counts, not an edit made while the request was on its way.
  const sent = { flavour: "sweet" };
  const edited = setInput(setInput(at("details"), "flavour", "sweet"), "flavour", "sour");
  assert.deepEqual(next(edited, OK, sent).kept, { flavour: "sweet" });
});

test("fieldNode finds a described field by its dotted path", () => {
  const leaf = { kind: "string", name: "inner" };
  const root = {
    kind: "object",
    children: [
      { kind: "integer", name: "level" },
      { kind: "optional", name: "nested", inner: { kind: "object", children: [leaf] } },
    ],
  };
  assert.equal(fieldNode(root, "nested.inner"), leaf);
  assert.equal(fieldNode(root, "level").kind, "integer");
  assert.equal(fieldNode(root, "nope"), null);
  assert.equal(storageKey("sample"), "zerknij.wizard.sample");
});

test("the base: kept, sent with a save, persisted, and moved on by a save", () => {
  const base = { level: 1, enabled: false };
  let state = start(WIZARD, { level: 1 }, base);
  assert.equal(state.base, base);
  assert.equal(start(WIZARD, {}).base, null); // no section in the files
  assert.deepEqual(requestBody(state, "run"), {
    op: "run",
    draft: { level: 1 },
    draft_secrets: {},
    inputs: {},
  });
  while (current(state).key !== "save") state = next(state, OK);
  state = editDraft(state, ["level"], 5);
  assert.deepEqual(requestBody(state, "save").base, base);
  assert.deepEqual(restore(persist(state), WIZARD).base, base);
  // A save that went through: the saved section is the next save's base.
  const saved = afterSave(state);
  assert.equal(current(saved).key, "ready");
  assert.deepEqual(saved.base, { level: 5 });
  assert.deepEqual(restore(persist(saved), WIZARD).base, { level: 5 });
  // A save under way resumes past it with the draft as its base.
  const resumed = restore(persist(markPending(state, "save")), WIZARD);
  assert.deepEqual(resumed.base, { level: 5 });
  // A persisted state without a base cannot be resumed safely.
  const { base: dropped, ...rest } = JSON.parse(persist(state));
  assert.equal(restore(JSON.stringify(rest), WIZARD), null);
});

test("several choices survive a new search; one choice is the options' own", () => {
  const tags = WIZARD.steps[index("tags")];
  const pick = WIZARD.steps[index("pick")];
  const found = [
    { label: "alpha", value: "alpha", selected: false },
    { label: "beta", value: { id: 2 }, selected: true },
  ];
  assert.deepEqual(mergeChosen(tags, undefined, found), [{ id: 2 }]);
  assert.deepEqual(mergeChosen(tags, ["gamma", { id: 2 }], found), ["gamma", { id: 2 }]);
  assert.deepEqual(mergeChosen(pick, 7, found), { id: 2 });
  assert.equal(mergeChosen(pick, 7, [found[0]]), undefined);
});

test("a search needs at least min_query characters, spaces aside", () => {
  const step = { kind: "choose", key: "place", search: true, min_query: 2 };
  assert.equal(canSearch(step, ""), false);
  assert.equal(canSearch(step, " W  "), false);
  assert.equal(canSearch(step, "Wa"), true);
  assert.equal(canSearch({ ...step, min_query: undefined }, "W"), true);
  assert.equal(canSearch({ ...step, min_query: undefined }, "   "), false);
});
