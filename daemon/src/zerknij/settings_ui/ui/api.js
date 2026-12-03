// The settings API as the panel calls it, and what each answer means. No DOM and no framework:
// `api` is the session's fetch (`lib/session.js`), which adds the session header.

export const SCHEMA_PATH = "/api/v1/settings/schema";
export const CONFIG_PATH = "/api/v1/settings/config";
export const VALIDATE_PATH = "/api/v1/settings/validate";
export const STATUS_PATH = "/api/v1/settings/status";
export const SETUP_PATH = "/api/v1/settings/setup";
export const LAYOUT_PATH = "/api/v1/settings/layout";
// The layout editor's widget pictures (a static file of the panel).
export const WIDGET_PICTURES_PATH = "/settings/widgets/index.json";

const isPlain = (value) => typeof value === "object" && value !== null && !Array.isArray(value);

// `{status, body}`; status 0 when the request itself failed, body null when it is not JSON.
async function call(api, path, init = {}) {
  let response;
  try {
    response = await api(path, init);
  } catch {
    return { status: 0, body: null };
  }
  let body = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }
  return { status: response.status, body };
}

const send = (method, payload) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(payload),
});

export function createSettingsApi(api) {
  return {
    schema: (init = {}) => call(api, SCHEMA_PATH, init),
    config: () => call(api, CONFIG_PATH),
    validate: (config, secretChanges) =>
      call(api, VALIDATE_PATH, send("POST", { config, secret_changes: secretChanges })),
    save: (body) => call(api, CONFIG_PATH, send("PUT", body)),
    // The last status report; `checkStatus` runs the checks for a new one.
    status: () => call(api, STATUS_PATH),
    checkStatus: () => call(api, STATUS_PATH, { method: "POST" }),
    // The layout editor's payload: the composed default layout and the widget catalog.
    layout: () => call(api, LAYOUT_PATH),
    // The index of the widget pictures the layout editor's tiles show.
    widgetPictures: () => call(api, WIDGET_PICTURES_PATH),
    // One wizard step request (`{op, draft, draft_secrets, inputs}`).
    setup: (owner, step, body) => {
      const path = `${SETUP_PATH}/${encodeURIComponent(owner)}/${encodeURIComponent(step)}`;
      return call(api, path, send("POST", body));
    },
  };
}

// The pending secret changes (`{section: {dotted path: {op: "set", value} | {op: "remove"}}}`)
// as the API takes them. An empty value means "unchanged", so it is never sent.
export function secretChangeList(changes) {
  const list = [];
  for (const [section, byPath] of Object.entries(changes)) {
    for (const [path, change] of Object.entries(byPath)) {
      if (change.op === "set" && change.value === "") continue;
      const item = { section, path: path.split("."), op: change.op };
      if (change.op === "set") item.value = change.value;
      list.push(item);
    }
  }
  return list;
}

export function saveBody(revision, config, changes) {
  return { revision, config, secret_changes: secretChangeList(changes) };
}

const RESTARTS = ["manual", "none", "reloaded"];

// What an answer means: `{kind}` with
// - `restarting` (`instance`: the daemon that answered, or null), `manual`, `none`, `reloaded`
//   (only `layout` and `carousel` changed: the screens were reloaded, no restart): a save went through (what
//   happens to the daemon now);
// - `invalid` (`errors`): a save was refused by validation;
// - `config_changed`: the files changed since they were read;
// - `file_error` (`message`, a catalog `{code, params}`): a file cannot be read or written;
// - `session`: the panel's session is gone; `unreachable`: no answer at all;
// - `ok` (`body`): any other successful read; `failed`: anything else.
export function outcome({ status, body }) {
  if (status === 0) return { kind: "unreachable" };
  if (status === 401 || status === 403) return { kind: "session" };
  if (isPlain(body) && body.ok === undefined && isPlain(body.error)) {
    const { code, params } = body.error;
    if (typeof code === "string" && isPlain(params)) {
      return { kind: "file_error", message: { code, params } };
    }
  }
  if (status === 409 && body?.ok === false && body.error?.code === "config_changed") {
    return { kind: "config_changed" };
  }
  if (status === 400 && body?.ok === false && Array.isArray(body.errors)) {
    return { kind: "invalid", errors: body.errors };
  }
  if (status === 200 && isPlain(body)) {
    if (body.ok === true && body.restart === "restarting") {
      const instance = typeof body.instance === "string" && body.instance ? body.instance : null;
      return { kind: "restarting", instance };
    }
    if (body.ok === true && RESTARTS.includes(body.restart)) return { kind: body.restart };
    return { kind: "ok", body };
  }
  return { kind: "failed" };
}
