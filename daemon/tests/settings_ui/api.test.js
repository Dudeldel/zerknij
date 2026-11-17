// The panel's requests and what their responses mean.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  createSettingsApi,
  outcome,
  saveBody,
  secretChangeList,
} from "../../src/zerknij/settings_ui/ui/api.js";

const response = (status, body) => ({
  status,
  json: async () => {
    if (body === undefined) throw new SyntaxError("no JSON");
    return body;
  },
});

function fakeApi(...answers) {
  const calls = [];
  const api = async (path, init = {}) => {
    calls.push({ path, init });
    const next = answers.shift();
    if (next instanceof Error) throw next;
    return next;
  };
  return { api, calls };
}

test("secret changes become the request list; an empty value is left out", () => {
  const changes = {
    atlassian: {
      "jira.api_token": { op: "set", value: "t" },
      "jira.email": { op: "remove" },
      "bitbucket.api_token": { op: "set", value: "" },
    },
    example: { api_token: { op: "remove" } },
  };
  assert.deepEqual(secretChangeList(changes), [
    { section: "atlassian", path: ["jira", "api_token"], op: "set", value: "t" },
    { section: "atlassian", path: ["jira", "email"], op: "remove" },
    { section: "example", path: ["api_token"], op: "remove" },
  ]);
  assert.deepEqual(secretChangeList({}), []);
});

test("the save body carries the revision, the draft and the secret changes", () => {
  const config = { version: 2, weather: { latitude: 1 } };
  const changes = { example: { api_token: { op: "set", value: "x" } } };
  assert.deepEqual(saveBody("r1", config, changes), {
    revision: "r1",
    config,
    secret_changes: [{ section: "example", path: ["api_token"], op: "set", value: "x" }],
  });
});

test("requests go to the settings API with JSON bodies", async () => {
  const { api, calls } = fakeApi(
    response(200, { instance: "a" }),
    response(200, { revision: "r" }),
    response(200, { ok: true, errors: [] }),
    response(200, { ok: true, restart: "none" }),
    response(200, { checked_at: null }),
    response(200, { checked_at: "t", core: [], modules: {} }),
    response(200, { widgets: [] }),
    response(200, { cell: [118, 82] }),
  );
  const settings = createSettingsApi(api);
  assert.deepEqual(await settings.schema(), { status: 200, body: { instance: "a" } });
  assert.deepEqual(await settings.config(), { status: 200, body: { revision: "r" } });
  await settings.validate({ a: 1 }, []);
  await settings.save({ revision: "r", config: {}, secret_changes: [] });
  assert.deepEqual(await settings.status(), { status: 200, body: { checked_at: null } });
  await settings.checkStatus();
  assert.deepEqual(await settings.layout(), { status: 200, body: { widgets: [] } });
  assert.deepEqual(await settings.widgetPictures(), { status: 200, body: { cell: [118, 82] } });
  assert.deepEqual(
    calls.map((c) => [c.path, c.init.method ?? "GET"]),
    [
      ["/api/v1/settings/schema", "GET"],
      ["/api/v1/settings/config", "GET"],
      ["/api/v1/settings/validate", "POST"],
      ["/api/v1/settings/config", "PUT"],
      ["/api/v1/settings/status", "GET"],
      ["/api/v1/settings/status", "POST"],
      ["/api/v1/settings/layout", "GET"],
      ["/settings/widgets/index.json", "GET"],
    ],
  );
  assert.deepEqual(JSON.parse(calls[2].init.body), { config: { a: 1 }, secret_changes: [] });
  assert.equal(calls[3].init.headers["Content-Type"], "application/json");
});

test("a failed request or a body that is not JSON does not throw", async () => {
  const { api } = fakeApi(new TypeError("offline"), response(502));
  const settings = createSettingsApi(api);
  assert.deepEqual(await settings.schema(), { status: 0, body: null });
  assert.deepEqual(await settings.schema(), { status: 502, body: null });
});

test("save outcomes", () => {
  for (const restart of ["manual", "none"]) {
    assert.deepEqual(outcome({ status: 200, body: { ok: true, restart } }), { kind: restart });
  }
  // A restart names the daemon that answered: the panel waits for another one.
  const restarting = { ok: true, restart: "restarting", instance: "i-1" };
  assert.deepEqual(outcome({ status: 200, body: restarting }), {
    kind: "restarting",
    instance: "i-1",
  });
  const unnamed = { ok: true, restart: "restarting" };
  assert.deepEqual(outcome({ status: 200, body: unnamed }), { kind: "restarting", instance: null });
  const errors = [{ path: ["weather", "latitude"], code: "missing", params: {} }];
  assert.deepEqual(outcome({ status: 400, body: { ok: false, errors } }), {
    kind: "invalid",
    errors,
  });
  const changed = { ok: false, error: { code: "config_changed", message: "m" } };
  assert.deepEqual(outcome({ status: 409, body: changed }), { kind: "config_changed" });
  const file = { error: { code: "core.error.symlink", params: { path: "/c" } } };
  assert.deepEqual(outcome({ status: 409, body: file }), {
    kind: "file_error",
    message: { code: "core.error.symlink", params: { path: "/c" } },
  });
  assert.deepEqual(outcome({ status: 0, body: null }), { kind: "unreachable" });
  assert.deepEqual(outcome({ status: 401, body: { ok: false, error: {} } }), { kind: "session" });
  assert.deepEqual(outcome({ status: 403, body: null }), { kind: "session" });
  const failed = { ok: false, error: { code: "write_failed", message: "m" } };
  assert.deepEqual(outcome({ status: 500, body: failed }), { kind: "failed" });
  assert.deepEqual(outcome({ status: 400, body: { ok: false, error: {} } }), { kind: "failed" });
});

test("reloaded", () => {
  // A save that changed only `layout`: the screens were reloaded, no restart.
  assert.deepEqual(outcome({ status: 200, body: { ok: true, restart: "reloaded" } }), {
    kind: "reloaded",
  });
  assert.deepEqual(outcome({ status: 200, body: { ok: false, restart: "reloaded" } }), {
    kind: "ok",
    body: { ok: false, restart: "reloaded" },
  });
});

test("a successful read is ok with its body", () => {
  const body = { ok: true, errors: [] };
  assert.deepEqual(outcome({ status: 200, body }), { kind: "ok", body });
  assert.deepEqual(outcome({ status: 200, body: null }), { kind: "failed" });
});
