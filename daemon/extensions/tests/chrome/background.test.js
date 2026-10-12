import test, { afterEach } from "node:test";
import assert from "node:assert/strict";

import { startBackground } from "../../chrome/lib/background.js";
import { FakeWebSocket, FakeTimers, fakeChrome, flush } from "./fakes.js";

const WATCH = {
  messenger: ["https://www.messenger.com/*"],
  whatsapp: ["https://web.whatsapp.com/*"],
};

const MESSENGER_TAB = { id: 1, windowId: 1, url: "https://www.messenger.com/", title: "(3) Messenger", active: true, groupId: -1 };
const WHATSAPP_TAB = { id: 3, windowId: 1, url: "https://web.whatsapp.com/", title: "WhatsApp", active: false, groupId: -1 };
const SECRET_TAB = { id: 2, windowId: 1, url: "https://example.com/SECRET", title: "SECRET", active: false, groupId: -1 };

let restoreConsole = () => {};
afterEach(() => {
  restoreConsole();
  restoreConsole = () => {};
});

function setup(state = {}, opts = {}) {
  FakeWebSocket.reset();
  const timers = new FakeTimers();
  const api = fakeChrome(state);
  const logs = [];
  const origWarn = console.warn;
  const origLog = console.log;
  const origError = console.error;
  console.warn = (...a) => logs.push(a);
  console.log = (...a) => logs.push(a);
  console.error = (...a) => logs.push(a);
  restoreConsole = () => {
    console.warn = origWarn;
    console.log = origLog;
    console.error = origError;
  };
  const bg = startBackground({ api, WebSocketImpl: FakeWebSocket, timers, runCommand: opts.runCommand });
  return { timers, api, bg, logs };
}

function tabsCount(ws) {
  return ws.sentJson.filter((f) => f.type === "tabs").length;
}

async function connect(api, ws, { watch = WATCH, meet = { microphone: false, camera: false } } = {}) {
  ws.open();
  ws.message({ v: 1, type: "config", watch, meet });
  await flush();
}

function meetSender(api, url = "https://meet.google.com/abc-defg-hij") {
  return { id: api.runtime.id, tab: { id: 3 }, url };
}

test("startBackground registers eight listeners and sets the access level", () => {
  const { api } = setup({});
  assert.equal(api.tabs.onCreated.listeners.length, 1);
  assert.equal(api.tabs.onUpdated.listeners.length, 1);
  assert.equal(api.tabs.onRemoved.listeners.length, 1);
  assert.equal(api.tabs.onReplaced.listeners.length, 1);
  assert.equal(api.storage.onChanged.listeners.length, 1);
  assert.equal(api.runtime.onMessage.listeners.length, 1);
  assert.equal(api.runtime.onStartup.listeners.length, 1);
  assert.equal(api.runtime.onInstalled.listeners.length, 1);
  assert.deepEqual(api.storage.local.calls.setAccessLevel[0], { accessLevel: "TRUSTED_CONTEXTS" });
});

test("one socket with the token, the first frame is hello", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  assert.equal(FakeWebSocket.instances.length, 1);
  const ws = FakeWebSocket.instances[0];
  assert.equal(ws.url, "ws://127.0.0.1:8765/ext/chrome?token=t");
  ws.open();
  assert.deepEqual(ws.sentJson[0], { v: 1, type: "hello", ext: "chrome", version: "0.1.0" });
});

test("config stores meet in the session and sends a report of watched tabs only", async () => {
  const { api } = setup({ local: { token: "t" }, tabs: [MESSENGER_TAB, WHATSAPP_TAB, SECRET_TAB] });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: WATCH, meet: { microphone: true, camera: false } });

  assert.deepEqual(api.storage.session.calls.set.at(-1), { meet: { microphone: true, camera: false } });
  const tabsFrame = ws.sentJson.find((f) => f.type === "tabs");
  assert.ok(tabsFrame);
  assert.deepEqual(
    tabsFrame.tabs.map((t) => t.id).sort(),
    [1, 3],
  );
});

test("Review Focus 1: content of a tab outside watch reaches neither the daemon nor the console", async () => {
  const { api, logs } = setup({ local: { token: "t" }, tabs: [MESSENGER_TAB, SECRET_TAB] });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws);

  // a title change of the secret tab must not reveal anything either
  api.tabs.onUpdated.emit(2, { title: "SECRET-2" });
  await flush();

  assert.ok(!JSON.stringify(ws.sentJson).includes("SECRET"));
  assert.ok(!JSON.stringify(logs).includes("SECRET"));
});

test("tab events schedule a new report, irrelevant ones do not", async () => {
  const { api, timers } = setup({ local: { token: "t" }, tabs: [MESSENGER_TAB] });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws);
  const before = tabsCount(ws);

  api.tabs.onUpdated.emit(1, { title: "(4) Messenger" });
  timers.advance(300);
  await flush();
  assert.equal(tabsCount(ws), before + 1);

  api.tabs.onUpdated.emit(1, { favIconUrl: "x" });
  timers.advance(300);
  await flush();
  assert.equal(tabsCount(ws), before + 1);

  api.tabs.onCreated.emit({});
  timers.advance(300);
  await flush();
  api.tabs.onRemoved.emit(1);
  timers.advance(300);
  await flush();
  api.tabs.onReplaced.emit(5, 1);
  timers.advance(300);
  await flush();
  assert.equal(tabsCount(ws), before + 4);
});

test("onStartup and onInstalled while connected do not create a second socket", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  api.runtime.onStartup.emit();
  api.runtime.onInstalled.emit();
  await flush();
  assert.equal(FakeWebSocket.instances.length, 1);
});

test("cmd with an unknown command gives unknown_command", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  ws.message({ v: 1, type: "cmd", id: "d1", name: "nieznana", params: {} });
  await flush();
  const res = ws.sentJson.find((f) => f.type === "cmd_result" && f.id === "d1");
  assert.deepEqual(res, { type: "cmd_result", id: "d1", ok: false, error: { code: "unknown_command" }, v: 1 });
});

test("an exception from runCommand gives failed with no content in the console", async () => {
  const throwing = async () => {
    throw new Error("SECRET");
  };
  const { api, logs } = setup({ local: { token: "t" } }, { runCommand: throwing });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  ws.message({ v: 1, type: "cmd", id: "d2", name: "open_or_focus", params: {} });
  await flush();
  const res = ws.sentJson.find((f) => f.type === "cmd_result" && f.id === "d2");
  assert.deepEqual(res, { type: "cmd_result", id: "d2", ok: false, error: { code: "failed" }, v: 1 });
  assert.ok(!JSON.stringify(logs).includes("SECRET"));
});

test("cmd without a string id is ignored", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  const before = ws.sentJson.filter((f) => f.type === "cmd_result").length;
  ws.message({ v: 1, type: "cmd", id: 7, name: "nieznana" });
  await flush();
  assert.equal(ws.sentJson.filter((f) => f.type === "cmd_result").length, before);
});

test("a token change in storage.local restarts the connection with the new token", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });

  api.storage.local._store.set("token", "t2");
  api.storage.onChanged.emit({ token: { newValue: "t2" } }, "local");
  await flush();

  assert.equal(FakeWebSocket.instances.length, 2);
  assert.equal(FakeWebSocket.instances[1].url, "ws://127.0.0.1:8765/ext/chrome?token=t2");
});

test("keepalive calls getPlatformInfo when not connected, and not after config", async () => {
  const { api, timers } = setup({ local: { token: "t" } });
  await flush();
  // socket in the connecting state, no ping yet: exactly one interval (keepalive)
  assert.equal(timers.intervalCount, 1);
  const before = api.runtime._platformInfoCalls;

  timers.advance(20000);
  await flush();
  assert.equal(api.runtime._platformInfoCalls, before + 1);

  timers.advance(20000);
  await flush();
  assert.equal(api.runtime._platformInfoCalls, before + 2);

  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  timers.advance(20000);
  await flush();
  assert.equal(api.runtime._platformInfoCalls, before + 2);
});

test("meet_settings returns the settings after config and defaults before it; a foreign sender gets no response", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  ws.open();

  const sender = meetSender(api);
  assert.deepEqual(await api.runtime.onMessage.emit({ type: "meet_settings" }, sender), {
    microphone: false,
    camera: false,
  });

  ws.message({ v: 1, type: "config", watch: {}, meet: { microphone: true, camera: false } });
  await flush();
  assert.deepEqual(await api.runtime.onMessage.emit({ type: "meet_settings" }, sender), {
    microphone: true,
    camera: false,
  });

  const framesBefore = ws.sentJson.length;
  assert.equal(
    await api.runtime.onMessage.emit({ type: "meet_settings" }, meetSender(api, "https://evil.example/")),
    undefined,
  );
  assert.equal(
    await api.runtime.onMessage.emit({ type: "meet_settings" }, { id: api.runtime.id, url: "https://meet.google.com/x" }),
    undefined,
  );
  assert.equal(ws.sentJson.length, framesBefore);
});

test("meet_result becomes an event with the path only and a constant reason", async () => {
  const { api } = setup({ local: { token: "t" } });
  await flush();
  const ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });
  const sender = meetSender(api);

  await api.runtime.onMessage.emit({ type: "meet_result", kind: "meet_autojoin_failed", reason: "no_join_button" }, sender);
  assert.deepEqual(ws.sentJson.filter((f) => f.type === "event").at(-1), {
    type: "event",
    kind: "meet_autojoin_failed",
    data: { path: "/abc-defg-hij", reason: "no_join_button" },
    v: 1,
  });

  await api.runtime.onMessage.emit({ type: "meet_result", kind: "meet_joined" }, sender);
  assert.deepEqual(ws.sentJson.filter((f) => f.type === "event").at(-1), {
    type: "event",
    kind: "meet_joined",
    data: { path: "/abc-defg-hij" },
    v: 1,
  });

  await api.runtime.onMessage.emit({ type: "meet_result", kind: "meet_autojoin_failed", reason: "Bad reason!" }, sender);
  assert.deepEqual(ws.sentJson.filter((f) => f.type === "event").at(-1).data, { path: "/abc-defg-hij" });

  const count = ws.sentJson.filter((f) => f.type === "event").length;
  await api.runtime.onMessage.emit({ type: "meet_result", kind: "inne" }, sender);
  assert.equal(ws.sentJson.filter((f) => f.type === "event").length, count);
});

test("events with a closed socket wait in a queue and go out after config (the last 10)", async () => {
  const { api, timers } = setup({ local: { token: "t" } });
  await flush();
  let ws = FakeWebSocket.instances[0];
  await connect(api, ws, { watch: {}, meet: {} });

  ws.close(1006);
  await flush();

  for (let i = 0; i < 11; i += 1) {
    await api.runtime.onMessage.emit(
      { type: "meet_result", kind: "meet_joined" },
      { id: api.runtime.id, tab: { id: 3 }, url: `https://meet.google.com/p${i}` },
    );
  }

  timers.advance(30000);
  await flush();
  const ws2 = FakeWebSocket.instances[1];
  await connect(api, ws2, { watch: {}, meet: {} });

  const events = ws2.sentJson.filter((f) => f.type === "event");
  assert.equal(events.length, 10);
  assert.deepEqual(
    events.map((e) => e.data.path),
    Array.from({ length: 10 }, (_, i) => `/p${i + 1}`),
  );
});
