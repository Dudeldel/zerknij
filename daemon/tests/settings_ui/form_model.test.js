// The form description against the schema fixture (`fixtures/schema.json`, generated from the
// models) and the kinds `zerknij.settings.shapes` gives its nodes (`fixtures/shapes.json`).
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

import { describeSection } from "../../src/zerknij/settings_ui/lib/form_model.js";

const read = (name) =>
  JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8"));
const fixture = read("schema.json");
const shapes = read("shapes.json");
const section = (id) => fixture.sections.find((s) => s.id === id);
const describe = (id, options = {}) => describeSection(section(id).schema, { keyPrefix: id, ...options });
const child = (node, name) => node.children.find((c) => c.name === name);

// Every node of a description in the order `shapes.json` lists them, with `shapes.py`'s paths
// (`[]` after a list, the tag after a union variant); the root is "".
function childrenOf(node, path) {
  const join = (name) => (path ? `${path}.${name}` : name);
  switch (node.kind) {
    case "object":
      return node.children.map((c) => [join(c.name), c]);
    case "object_list":
      return childrenOf(node.item, `${path}[]`);
    case "fixed_key_map":
      return childrenOf(node.item, path);
    case "optional":
    case "constant_or":
      return childrenOf(node.inner, path);
    case "tagged_union_list":
      return node.tags.flatMap((tag) => {
        const variant = node.variants[tag];
        const tagged = `${path}[].${tag}`;
        return variant.kind === "unsupported" ? [[tagged, variant]] : childrenOf(variant, tagged);
      });
    default:
      return [];
  }
}

function kinds(node, path = "") {
  return [[path, node.kind], ...childrenOf(node, path).flatMap(([p, c]) => kinds(c, p))];
}

// --- the classification is `shapes.py`'s -------------------------------------------------------

test("every schema of the fixture gets the kinds shapes.py gives it", () => {
  const schemas = {
    core: fixture.core.schema,
    template: fixture.template.schema,
    "template.secrets": fixture.template.secrets_schema,
  };
  for (const entry of fixture.sections) {
    schemas[entry.id] = entry.schema;
    if (entry.secrets_schema) schemas[`${entry.id}.secrets`] = entry.secrets_schema;
  }
  assert.deepEqual(Object.keys(schemas).sort(), Object.keys(shapes).sort());
  for (const [name, schema] of Object.entries(schemas)) {
    assert.deepEqual(kinds(describeSection(schema, { keyPrefix: name })), shapes[name], name);
  }
});

test("only macros has unsupported nodes, the two key/value step fields", () => {
  const unsupported = (node) =>
    kinds(node).filter(([, kind]) => kind === "unsupported").map(([path]) => path);
  for (const entry of fixture.sections) {
    const found = unsupported(describeSection(entry.schema, { keyPrefix: entry.id }));
    assert.deepEqual(
      found,
      entry.id === "macros" ? ["items[].steps[].launch.env", "items[].steps[].action.params"] : [],
      entry.id,
    );
  }
});

test("the fixture covers every kind of shapes.py", () => {
  const seen = new Set(Object.values(shapes).flatMap((list) => list.map(([, kind]) => kind)));
  assert.deepEqual(
    [...seen].sort(),
    [
      "boolean", "constant_or", "enum", "fixed_key_map", "integer", "number", "number_list",
      "object", "object_list", "optional", "path", "secret", "string", "string_list",
      "tagged_union_list", "unsupported",
    ],
  );
});

// --- one test per kind ---------------------------------------------------------------------------

const obj = (properties, extra = {}) => ({
  type: "object", properties, additionalProperties: false, ...extra,
});
const field = (name, schema, { prefix = "t", required = [] } = {}) =>
  child(describeSection(obj({ [name]: schema }, { required }), { keyPrefix: prefix }), name);

test("string, with its length bounds", () => {
  const node = field("x", { type: "string", minLength: 2, maxLength: 9, default: "ab" });
  assert.equal(node.kind, "string");
  assert.deepEqual([node.minLength, node.maxLength], [2, 9]);
  assert.equal(node.default, "ab");
});

test("path: format path", () => {
  assert.equal(field("x", { type: "string", format: "path" }).kind, "path");
});

test("integer and number carry their bounds", () => {
  const integer = field("x", { type: "integer", minimum: 1, maximum: 5 });
  assert.deepEqual([integer.kind, integer.minimum, integer.maximum], ["integer", 1, 5]);
  const number = field("x", { type: "number", exclusiveMinimum: 0, maximum: 600 });
  assert.deepEqual(
    [number.kind, number.exclusiveMinimum, number.minimum, number.maximum],
    ["number", 0, undefined, 600],
  );
});

test("boolean", () => {
  assert.equal(field("x", { type: "boolean", default: false }).kind, "boolean");
});

test("enum lists its values with their optional label keys; a const is a single value", () => {
  const node = field("level", { type: "string", enum: ["A", "B"] }, { prefix: "p" });
  assert.equal(node.kind, "enum");
  assert.deepEqual(node.values, ["A", "B"]);
  assert.deepEqual(
    node.options,
    [
      { value: "A", labelKey: "p.field.level.value.A" },
      { value: "B", labelKey: "p.field.level.value.B" },
    ],
  );
  const single = field("x", { type: "string", const: "all" });
  assert.deepEqual([single.kind, single.values], ["enum", ["all"]]);
  assert.deepEqual(field("n", { type: "integer", enum: [1, 2] }).values, [1, 2]);
});

test("a boolean enum is not an enum", () => {
  assert.equal(field("x", { enum: [true, false] }).kind, "unsupported");
});

test("string_list, with a plain item or an enum item", () => {
  const plain = field("x", { type: "array", items: { type: "string" }, minItems: 1 });
  assert.deepEqual([plain.kind, plain.item.kind, plain.minItems, plain.maxItems], ["string_list", "string", 1, undefined]);
  const days = field("d", { type: "array", items: { type: "string", enum: ["mon", "tue"] } });
  assert.deepEqual([days.kind, days.item.kind, days.item.values], ["string_list", "enum", ["mon", "tue"]]);
  const paths = field("p", { type: "array", items: { type: "string", format: "path" } });
  assert.equal(paths.item.kind, "path");
});

test("number_list carries the item bounds", () => {
  const node = field("x", { type: "array", items: { type: "integer", minimum: 1, maximum: 1440 } });
  assert.equal(node.kind, "number_list");
  assert.deepEqual([node.item.kind, node.item.minimum, node.item.maximum], ["integer", 1, 1440]);
});

test("object_list has an object item and bounds", () => {
  // `mail.accounts` may be empty (the mail wizard starts the module before choosing them).
  const node = describe("mail").children[0];
  assert.deepEqual([node.name, node.kind, node.item.kind, node.minItems, node.required], ["accounts", "object_list", "object", undefined, false]);
  assert.deepEqual(node.item.children.map((c) => c.name), ["email", "label", "webmail"]);
  const bounded = field("x", { type: "array", items: { type: "object", properties: { a: { type: "string" } } }, minItems: 1 });
  assert.deepEqual([bounded.kind, bounded.minItems], ["object_list", 1]);
});

test("object has children in the schema's order with their required flags", () => {
  const jira = child(child(describe("atlassian"), "jira").inner, "site");
  assert.deepEqual([jira.kind, jira.required, jira.path], ["string", true, "jira.site"]);
  const interval = child(child(describe("atlassian"), "jira").inner, "interval_s");
  assert.deepEqual([interval.required, interval.default, interval.minimum], [false, 60, 30]);
});

test("secret is write-only: no value, a flag and the state from secretFields", () => {
  const credentials = describeSection(section("atlassian").secrets_schema, {
    keyPrefix: "atlassian",
    secretFields: { "jira.api_token": "set", "bitbucket.api_token": "unset" },
  });
  const token = child(child(credentials, "jira").inner, "api_token");
  assert.deepEqual([token.kind, token.secret, token.secretState], ["secret", true, "set"]);
  const email = child(child(credentials, "jira").inner, "email");
  assert.deepEqual([email.kind, email.secret, email.secretState], ["string", false, null]);
  assert.equal(child(child(credentials, "bitbucket").inner, "api_token").secretState, "unset");
  assert.equal("value" in token, false);
});

test("secretFields as a list of paths marks the nodes without a state", () => {
  const credentials = describeSection(section("atlassian").secrets_schema, {
    keyPrefix: "atlassian",
    secretFields: ["jira.api_token"],
  });
  const token = child(child(credentials, "jira").inner, "api_token");
  assert.deepEqual([token.secret, token.secretState], [true, null]);
});

test("optional wraps the inner node under the same path and defaults to null", () => {
  const node = child(describe("atlassian"), "dev_repo");
  assert.deepEqual([node.kind, node.inner.kind, node.default, node.required], ["optional", "path", null, false]);
  assert.equal(node.inner.path, node.path);
  assert.equal(node.inner.labelKey, node.labelKey);
});

test("fixed_key_map has its keys and an object item without a path segment of its own", () => {
  const accounts = child(describe("google"), "accounts");
  assert.deepEqual([accounts.kind, accounts.keys, accounts.item.kind], ["fixed_key_map", ["work", "private"], "object"]);
  assert.equal(accounts.minProperties, 1);
  assert.equal(child(accounts.item, "email").labelKey, "google.field.accounts.email.label");
});

test("constant_or has the constants and the other node", () => {
  const lists = child(child(describe("google"), "tasks").inner, "lists");
  assert.deepEqual([lists.kind, lists.constants, lists.inner.kind, lists.default], ["constant_or", ["all"], "string_list", "all"]);
  const webmail = child(child(describe("mail"), "accounts").item, "webmail");
  assert.deepEqual([webmail.kind, webmail.constants, webmail.inner.kind, webmail.required], ["constant_or", ["gmail"], "object", true]);
  assert.equal(child(webmail.inner, "url").labelKey, "mail.field.accounts.webmail.url.label");
});

test("tagged_union_list has the tags and a variant node by tag", () => {
  const steps = child(child(describe("macros"), "items").item, "steps");
  assert.deepEqual(
    [steps.kind, steps.tags, steps.minItems, steps.maxItems],
    ["tagged_union_list", ["launch", "browser.tab_group", "browser.tabs", "terminal", "action", "wait"], 1, 50],
  );
  assert.deepEqual(Object.keys(steps.variants), steps.tags);
  const launch = steps.variants.launch;
  assert.deepEqual([launch.kind, launch.tag], ["object", "launch"]);
  assert.equal(child(launch, "env").kind, "unsupported");
  assert.equal(child(launch, "argv").kind, "string_list");
});

test("a variant that is not an object, and an open object, are unsupported", () => {
  const steps = field("steps", {
    type: "array",
    items: { oneOf: [{ type: "string", "x-zerknij-tag": "bare" }], "x-zerknij-tags": ["bare"] },
  });
  assert.equal(steps.kind, "tagged_union_list");
  assert.equal(steps.variants.bare.kind, "unsupported");
  assert.equal(field("m", { type: "object", additionalProperties: true }).kind, "unsupported");
  assert.equal(field("u", { anyOf: [{ type: "string" }, { type: "integer" }] }).kind, "unsupported");
  assert.equal(describeSection({ type: "string" }, { keyPrefix: "t" }).kind, "unsupported");
});

test("a $ref keeps the default beside it", () => {
  const meet = child(describe("browser"), "meet");
  assert.deepEqual([meet.kind, meet.default], ["object", { camera: false, microphone: false }]);
});

// --- keys, defaults and flags --------------------------------------------------------------------

test("label keys: dotted field names, lists add nothing, variants add their tag", () => {
  const google = describe("google");
  const email = child(child(google, "accounts").item, "email");
  assert.equal(email.labelKey, "google.field.accounts.email.label");
  assert.equal(email.helpKey, "google.field.accounts.email.help");
  assert.equal(email.path, "accounts.email");
  const steps = child(child(describe("macros"), "items").item, "steps");
  const argv = child(steps.variants.launch, "argv");
  assert.equal(argv.labelKey, "macros.field.items.steps.launch.argv.label");
  assert.equal(argv.helpKey, "macros.field.items.steps.launch.argv.help");
  const group = child(steps.variants["browser.tab_group"], "urls");
  assert.equal(group.labelKey, "macros.field.items.steps.browser.tab_group.urls.label");
  const lists = child(child(google, "tasks").inner, "lists");
  assert.equal(lists.labelKey, "google.field.tasks.lists.label");
  assert.equal(lists.inner.labelKey, lists.labelKey);
});

test("core keys use the prefix core and the key first", () => {
  const core = describeSection(fixture.core.schema, { keyPrefix: "core" });
  assert.deepEqual(core.children.map((c) => c.name), ["api", "carousel", "display_usb", "logging", "privacy", "ui"]);
  const language = child(child(core, "ui"), "language");
  assert.equal(language.labelKey, "core.field.ui.language.label");
  assert.equal(language.helpKey, "core.field.ui.language.help");
  assert.deepEqual(language.values, ["pl", "en"]);
  assert.equal(child(core, "api").labelKey, "core.field.api.label");
});

test("the root has no label and is required; item nodes are required", () => {
  const root = describe("weather");
  assert.deepEqual([root.kind, root.path, root.name, root.labelKey, root.helpKey, root.required], ["object", "", null, null, null, true]);
  assert.equal(describe("mail").children[0].item.required, true);
});

test("defaults: schema defaults, factory defaults as exported, none as undefined", () => {
  const weather = describe("weather");
  assert.equal(child(weather, "interval_s").default, 900);
  assert.equal(child(weather, "interval_s").hasDefault, true);
  const latitude = child(weather, "latitude");
  assert.deepEqual([latitude.default, latitude.hasDefault, latitude.required], [undefined, false, true]);
  const claude = describe("claude");
  assert.equal(child(claude, "ccusage_command").default.length > 0, true);
  assert.equal(child(claude, "credentials_file").default, "/home/user/.claude/.credentials.json");
  // `null`: the platform's browser (an optional field whose default is none).
  const chrome = child(describe("browser"), "chrome_command");
  assert.deepEqual([chrome.default, chrome.hasDefault], [null, true]);
});

test("required fields of the fixture's sections", () => {
  const required = (id) => describe(id).children.filter((c) => c.required).map((c) => c.name);
  assert.deepEqual(required("mail"), []);
  assert.deepEqual(required("weather"), ["latitude", "longitude"]);
  assert.deepEqual(required("system"), []);
});

test("secret flags: secrets schemas mark SecretStr, config schemas none", () => {
  const flagged = (node) =>
    kinds(node).filter(([, kind]) => kind === "secret").length;
  assert.equal(flagged(describeSection(section("atlassian").secrets_schema, { keyPrefix: "a" })), 2);
  for (const entry of fixture.sections) {
    assert.equal(flagged(describeSection(entry.schema, { keyPrefix: entry.id })), 0, entry.id);
  }
  const example = describeSection(fixture.template.secrets_schema, { keyPrefix: "example" });
  assert.deepEqual(
    example.children.map((c) => [c.name, c.secret]),
    [["api_token", true]],
  );
});
