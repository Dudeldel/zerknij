// The panel's session value: from the login page's fragment into sessionStorage, then a header.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  adoptFragment,
  createApi,
  SESSION_HEADER,
  sessionValue,
  startSession,
  STORAGE_KEY,
} from "../../src/zerknij/settings_ui/lib/session.js";

const VALUE = "A".repeat(20) + "b-_".repeat(7) + "z".repeat(2); // 43 base64url characters
const ORIGIN = "http://127.0.0.1:18765";

function memoryStorage() {
  const items = new Map();
  return {
    items,
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => items.set(key, String(value)),
  };
}

function browser(href) {
  const url = new URL(href);
  const location = {
    href: url.href,
    origin: url.origin,
    pathname: url.pathname,
    search: url.search,
    hash: url.hash,
  };
  const replaced = [];
  const history = {
    state: { kept: true },
    replaceState: (state, title, path) => replaced.push({ state, title, path }),
  };
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, init });
    return { ok: true };
  };
  return { location, history, replaced, storage: memoryStorage(), fetch, calls };
}

test("the fragment moves into storage and leaves the URL", () => {
  const b = browser(`${ORIGIN}/settings/?x=1#s=${VALUE}`);
  assert.equal(adoptFragment(b), true);
  assert.equal(b.storage.items.get(STORAGE_KEY), VALUE);
  assert.deepEqual(b.replaced, [{ state: { kept: true }, title: "", path: "/settings/?x=1" }]);
  assert.equal(sessionValue(b.storage), VALUE);
});

test("no fragment leaves the URL and the stored value alone", () => {
  const b = browser(`${ORIGIN}/settings/`);
  b.storage.setItem(STORAGE_KEY, VALUE);
  assert.equal(adoptFragment(b), false);
  assert.deepEqual(b.replaced, []);
  assert.equal(sessionValue(b.storage), VALUE);
  const other = browser(`${ORIGIN}/settings/#section=weather`);
  assert.equal(adoptFragment(other), false);
  assert.deepEqual(other.replaced, []);
});

test("a malformed value is dropped from the URL but not stored", () => {
  for (const bad of ["", "short", `${VALUE}x`, `${VALUE.slice(1)}=`, `${VALUE.slice(1)}%`]) {
    const b = browser(`${ORIGIN}/settings/#s=${bad}`);
    assert.equal(adoptFragment(b), false, bad);
    assert.equal(b.replaced.length, 1, bad);
    assert.equal(b.storage.items.size, 0, bad);
  }
});

test("blocked storage does not throw", () => {
  const b = browser(`${ORIGIN}/settings/#s=${VALUE}`);
  const blocked = {
    getItem() {
      throw new Error("SecurityError");
    },
    setItem() {
      throw new Error("SecurityError");
    },
  };
  assert.equal(adoptFragment({ ...b, storage: blocked }), false);
  assert.equal(adoptFragment({ ...b, storage: null }), false);
  assert.equal(sessionValue(blocked), null);
  assert.equal(sessionValue(null), null);
});

test("the header goes with every settings API request", async () => {
  const b = browser(`${ORIGIN}/settings/#s=${VALUE}`);
  const api = startSession(b);
  await api("/api/v1/settings/schema");
  await api("/api/v1/settings/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: "{}",
  });
  await api(`${ORIGIN}/api/v1/settings/config`);
  assert.deepEqual(
    b.calls.map((c) => [c.url, c.init.headers.get(SESSION_HEADER)]),
    [
      [`${ORIGIN}/api/v1/settings/schema`, VALUE],
      [`${ORIGIN}/api/v1/settings/validate`, VALUE],
      [`${ORIGIN}/api/v1/settings/config`, VALUE],
    ],
  );
  assert.equal(b.calls[1].init.method, "POST");
  assert.equal(b.calls[1].init.body, "{}");
  assert.equal(b.calls[1].init.headers.get("Content-Type"), "application/json");
});

test("no header for other paths or other origins", async () => {
  const b = browser(`${ORIGIN}/settings/`);
  b.storage.setItem(STORAGE_KEY, VALUE);
  const api = createApi(b);
  const others = [
    "/api/v1/state",
    "/settings/app.js",
    "/api/v1/settings",
    "/api/v1/settings/../state",
    "http://127.0.0.1:8765/api/v1/settings/schema",
    "http://evil.example/api/v1/settings/schema",
  ];
  for (const path of others) {
    await api(path, { headers: { [SESSION_HEADER]: "forged" } });
  }
  for (const call of b.calls) {
    assert.equal(call.init.headers.get(SESSION_HEADER), null, call.url);
  }
});

test("no header without a stored value", async () => {
  const b = browser(`${ORIGIN}/settings/`);
  const api = createApi(b);
  await api("/api/v1/settings/schema");
  assert.equal(b.calls[0].init.headers.get(SESSION_HEADER), null);
});
