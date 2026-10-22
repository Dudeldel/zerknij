// The mapping of validation errors onto the fields of a form.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { errorText, joinPath, mapErrors } from "../../src/zerknij/settings_ui/lib/errors.js";
import { describeSection } from "../../src/zerknij/settings_ui/lib/form_model.js";

const fixture = JSON.parse(readFileSync(new URL("./fixtures/schema.json", import.meta.url), "utf8"));
const entry = (id) => fixture.sections.find((s) => s.id === id);
const nodes = (id) => ({
  id,
  config: describeSection(entry(id).schema, { keyPrefix: id }),
  secrets: entry(id).secrets_schema
    ? describeSection(entry(id).secrets_schema, { keyPrefix: id })
    : null,
});
const error = (path, code = "int_parsing", params = {}) => ({ path, code, params });

test("an error on a field lands on the field, keyed by the dotted path", () => {
  const e = error(["weather", "latitude"], "less_than_equal", { le: 90 });
  const { byField, section } = mapErrors([e], nodes("weather"));
  assert.deepEqual(byField, { latitude: [e] });
  assert.deepEqual(section, []);
});

test("several errors on one field are kept in order", () => {
  const a = error(["weather", "latitude"], "a");
  const b = error(["weather", "latitude"], "b");
  assert.deepEqual(mapErrors([a, b], nodes("weather")).byField, { latitude: [a, b] });
});

test("an error under a list item lands on its field, and on the row itself", () => {
  const field = error(["mail", "accounts", 0, "email"]);
  const row = error(["mail", "accounts", 1]);
  const list = error(["mail", "accounts"], "too_short", { min_length: 1 });
  const { byField } = mapErrors([field, row, list], nodes("mail"));
  assert.deepEqual(byField, {
    "accounts.0.email": [field],
    "accounts.1": [row],
    accounts: [list],
  });
});

test("a row of a scalar list and a field of a union variant", () => {
  const item = error(["browser", "chrome_command", 2]);
  assert.deepEqual(mapErrors([item], nodes("browser")).byField, { "chrome_command.2": [item] });
  const step = error(["macros", "items", 0, "steps", 1, "launch", "argv"], "too_short");
  assert.deepEqual(mapErrors([step], nodes("macros")).byField, { "items.0.steps.1.launch.argv": [step] });
});

test("through optional objects and fixed keys", () => {
  const jira = error(["atlassian", "jira", "site"]);
  const account = error(["google", "accounts", "work", "email"]);
  const calendar = error(["google", "calendar", "remind_minutes", 0]);
  assert.deepEqual(mapErrors([jira], nodes("atlassian")).byField, { "jira.site": [jira] });
  const { byField } = mapErrors([account, calendar], nodes("google"));
  assert.deepEqual(byField, { "accounts.work.email": [account], "calendar.remind_minutes.0": [calendar] });
});

test("an unknown path goes to the nearest known ancestor", () => {
  const unknown = error(["weather", "wind", "speed"], "extra_forbidden");
  const nested = error(["mail", "accounts", 0, "colour"], "extra_forbidden");
  const deep = error(["google", "accounts", "other", "email"], "literal_error");
  const { byField, section } = mapErrors([unknown, nested, deep], nodes("mail"));
  assert.deepEqual(byField, { "accounts.0": [nested] });
  assert.deepEqual(section, []);
  assert.deepEqual(mapErrors([unknown], nodes("weather")).section, [unknown]);
  assert.deepEqual(mapErrors([deep], nodes("google")).byField, { accounts: [deep] });
});

test("an error on the section, or an unknown key at its top, goes to the section", () => {
  const whole = error(["weather"], "model_type");
  const extra = error(["weather", "extra"], "extra_forbidden");
  const { byField, section } = mapErrors([whole, extra], nodes("weather"));
  assert.deepEqual(byField, {});
  assert.deepEqual(section, [whole, extra]);
});

test("a union's inner error: the constant_or node takes what its inner node does not", () => {
  const url = error(["mail", "accounts", 0, "webmail", "url"]);
  const odd = error(["mail", "accounts", 0, "webmail", "WebmailUrlConfig", "url"]);
  const { byField } = mapErrors([url, odd], nodes("mail"));
  assert.deepEqual(byField, { "accounts.0.webmail.url": [url], "accounts.0.webmail": [odd] });
});

test("a secrets path maps to the secret field of that module", () => {
  const token = error(["secrets", "atlassian", "jira", "api_token"], "missing");
  const email = error(["secrets", "atlassian", "jira", "email"], "string_type");
  const { byField, bySecretField, section } = mapErrors([token, email], nodes("atlassian"));
  assert.deepEqual(bySecretField, { "jira.api_token": [token], "jira.email": [email] });
  assert.deepEqual(byField, {});
  assert.deepEqual(section, []);
});

test("an unknown secrets path goes to the nearest secrets ancestor or the section; no secrets model, the section", () => {
  const extra = error(["secrets", "atlassian", "jira", "extra"], "extra_forbidden");
  const top = error(["secrets", "atlassian"], "model_type");
  const { bySecretField, section } = mapErrors([extra, top], nodes("atlassian"));
  assert.deepEqual(bySecretField, { jira: [extra] });
  assert.deepEqual(section, [top]);
  const stray = error(["secrets", "weather", "x"]);
  assert.deepEqual(mapErrors([stray], nodes("weather")).section, [stray]);
});

test("errors of another section are returned apart", () => {
  const mine = error(["weather", "latitude"]);
  const theirs = error(["mail", "accounts"]);
  const secret = error(["secrets", "atlassian", "jira", "api_token"]);
  const result = mapErrors([mine, theirs, secret], nodes("weather"));
  assert.deepEqual(result.byField, { latitude: [mine] });
  assert.deepEqual(result.section, []);
  assert.deepEqual(result.other, [theirs, secret]);
});

test("core keys have no section prefix", () => {
  const core = { id: null, config: describeSection(fixture.core.schema, { keyPrefix: "core" }), secrets: null };
  const language = error(["ui", "language"], "literal_error");
  const unknown = error(["telemetry"], "extra_forbidden");
  const { byField, section } = mapErrors([language, unknown], core);
  assert.deepEqual(byField, { "ui.language": [language] });
  assert.deepEqual(section, [unknown]);
});

test("core keys: an error of another section is returned apart, not put on the core page", () => {
  const core = { id: null, config: describeSection(fixture.core.schema, { keyPrefix: "core" }), secrets: null };
  const theirs = error(["weather", "latitude"]);
  const theirsDeep = error(["mail", "accounts", 0, "email"]);
  const secret = error(["secrets", "weather", "api_key"]);
  const language = error(["ui", "language"], "literal_error");
  const unknown = error(["telemetry"], "extra_forbidden");
  const result = mapErrors([theirs, language, theirsDeep, secret, unknown], core);
  assert.deepEqual(result.byField, { "ui.language": [language] });
  assert.deepEqual(result.section, [unknown]);
  assert.deepEqual(result.other, [theirs, theirsDeep, secret]);
});

test("no errors, no entries", () => {
  assert.deepEqual(mapErrors([], nodes("weather")), {
    byField: {},
    bySecretField: {},
    section: [],
    other: [],
  });
});

test("joinPath makes the key a renderer looks its field up with", () => {
  assert.equal(joinPath(["accounts", 0, "email"]), "accounts.0.email");
  assert.equal(joinPath([]), "");
});

test("errorText renders a pydantic type through error.<type> and a custom code as it is", () => {
  const texts = {
    "error.less_than_equal": "at most {le}",
    "weather.error.x": "bad {what}",
  };
  assert.equal(errorText(texts, error(["weather", "latitude"], "less_than_equal", { le: 90 })), "at most 90");
  assert.equal(errorText(texts, error([], "weather.error.x", { what: "it" })), "bad it");
  assert.equal(errorText(texts, error([], "no_text")), "error.no_text");
  assert.equal(errorText(texts, error([], "weather.error.x")), "weather.error.x");
});

test("config and secrets fields with the same path stay apart", () => {
  const config = error(["atlassian", "jira"], "model_type");
  const secrets = error(["secrets", "atlassian", "jira"], "model_type");
  const { byField, bySecretField } = mapErrors([config, secrets], nodes("atlassian"));
  assert.deepEqual(byField, { jira: [config] });
  assert.deepEqual(bySecretField, { jira: [secrets] });
});

test("core keys: the loader's unknown top-level key (a typo of a section) is the page's own", () => {
  const core = { id: null, config: describeSection(fixture.core.schema, { keyPrefix: "core" }), secrets: null };
  const typo = error(["wether"], "core.error.unknown_key");
  assert.deepEqual(mapErrors([typo], core).section, [typo]);
});
