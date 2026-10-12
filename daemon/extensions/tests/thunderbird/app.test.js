// Extension assembly tests: listeners, daemon connection and sending `mail_state`.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, it } from "node:test";

import { EXT_NAME, startExtension } from "../../thunderbird/lib/app.js";
import {
  FakeTimers,
  FakeWebSocket,
  flush,
  inboxFolder,
  makeMessenger,
  standardScenario,
} from "./fakes.js";

const FIXTURE = JSON.parse(
  readFileSync(new URL("./fixtures/mail_state.json", import.meta.url), "utf8"),
);
const INBOX = inboxFolder("account1");
const JUNK = { id: "account1://Spam", accountId: "account1", specialUse: ["junk"] };
const PLAIN = { id: "account1://Archive", accountId: "account1" };

let started = [];

beforeEach(() => {
  FakeWebSocket.instances = [];
});

afterEach(() => {
  for (const { link, sync } of started) {
    sync.stop();
    link.stop();
  }
  started = [];
});

async function boot({ scenario = standardScenario(), connect = true } = {}) {
  const messenger = makeMessenger(scenario);
  const timers = new FakeTimers();
  const ext = startExtension({ messenger, WebSocketImpl: FakeWebSocket, timers });
  started.push(ext);
  await flush();
  const socket = FakeWebSocket.instances.at(-1);
  if (connect) {
    socket.open();
    socket.receive({ v: 1, type: "config" });
    await flush();
  }
  return { messenger, timers, socket, ...ext };
}

const mailStates = (socket) => socket.frames().filter((frame) => frame.type === "mail_state");

describe("startExtension", () => {
  it("registers four listeners synchronously", () => {
    const messenger = makeMessenger();
    const timers = new FakeTimers();
    started.push(startExtension({ messenger, WebSocketImpl: FakeWebSocket, timers }));
    assert.equal(messenger.messages.onNewMailReceived.addCalls, 1);
    assert.equal(messenger.messages.onUpdated.addCalls, 1);
    assert.equal(messenger.folders.onFolderInfoChanged.addCalls, 1);
    assert.equal(messenger.storage.onChanged.addCalls, 1);
  });

  it("connects with the token, sends hello, mail_state after config", async () => {
    const { socket } = await boot({ connect: false });
    assert.equal(EXT_NAME, "thunderbird");
    assert.equal(socket.url, "ws://127.0.0.1:8765/ext/thunderbird?token=test-token");
    socket.open();
    assert.equal(socket.sent[0], '{"v":1,"type":"hello","ext":"thunderbird","version":"0.1.0"}');
    assert.deepEqual(mailStates(socket), []);
    socket.receive({ v: 1, type: "config" });
    await flush();
    assert.deepEqual(mailStates(socket), [{ ...FIXTURE, type: "mail_state", v: 1 }]);
  });

  it("other messages from the daemon do not trigger collection", async () => {
    const { socket, messenger } = await boot();
    const before = messenger.calls.accountsList.length;
    socket.receive({ v: 1, type: "cmd", id: "1", name: "x", params: {} });
    await flush();
    assert.equal(messenger.calls.accountsList.length, before);
  });

  it("onUpdated with the read flag in the Inbox: mail_state after 500 ms", async () => {
    const { socket, messenger, timers } = await boot();
    messenger.messages.onUpdated.fire({ id: 12, folder: INBOX }, { read: true }, { read: false });
    timers.advance(499);
    await flush();
    assert.equal(mailStates(socket).length, 1);
    timers.advance(1);
    await flush();
    assert.equal(mailStates(socket).length, 2);
  });

  it("onUpdated outside the Inbox or without the read flag: no frame", async () => {
    const { socket, messenger, timers } = await boot();
    messenger.messages.onUpdated.fire({ id: 12, folder: JUNK }, { read: true }, {});
    messenger.messages.onUpdated.fire({ id: 12, folder: INBOX }, { flagged: true }, {});
    timers.advance(1000);
    await flush();
    assert.equal(mailStates(socket).length, 1);
  });

  it("onFolderInfoChanged with the unread counter in the Inbox", async () => {
    const { socket, messenger, timers } = await boot();
    messenger.folders.onFolderInfoChanged.fire(INBOX, { totalMessageCount: 9 });
    messenger.folders.onFolderInfoChanged.fire(PLAIN, { unreadMessageCount: 5 });
    timers.advance(1000);
    await flush();
    assert.equal(mailStates(socket).length, 1);
    messenger.folders.onFolderInfoChanged.fire(INBOX, { unreadMessageCount: 5 });
    timers.advance(500);
    await flush();
    assert.equal(mailStates(socket).length, 2);
  });

  it("onNewMailReceived in the Inbox", async () => {
    const { socket, messenger, timers } = await boot();
    messenger.messages.onNewMailReceived.fire(PLAIN, { id: null, messages: [] });
    timers.advance(1000);
    await flush();
    assert.equal(mailStates(socket).length, 1);
    messenger.messages.onNewMailReceived.fire(INBOX, { id: null, messages: [] });
    timers.advance(500);
    await flush();
    assert.equal(mailStates(socket).length, 2);
  });

  it("before config, events do not trigger collection", async () => {
    const { socket, messenger, timers } = await boot({ connect: false });
    socket.open();
    messenger.messages.onNewMailReceived.fire(INBOX, { id: null, messages: [] });
    messenger.messages.onUpdated.fire({ id: 12, folder: INBOX }, { read: true }, {});
    timers.advance(1000);
    await flush();
    assert.deepEqual(messenger.calls.messagesQuery, []);
    assert.deepEqual(messenger.calls.accountsList, []);
  });

  it("full resync every 5 min", async () => {
    const { socket, timers } = await boot();
    timers.advance(300000);
    await flush();
    assert.equal(mailStates(socket).length, 2);
  });

  it("a token change in local restarts the connection, other changes do not", async () => {
    const { socket, messenger } = await boot();
    messenger.storage.onChanged.fire({ other: { newValue: 1 } }, "local");
    messenger.storage.onChanged.fire({ token: { newValue: "t2" } }, "sync");
    await flush();
    assert.equal(FakeWebSocket.instances.length, 1);
    assert.deepEqual(socket.closeCalls, []);

    messenger.storageData.token = "t2";
    messenger.storage.onChanged.fire({ token: { newValue: "t2" } }, "local");
    await flush();
    assert.deepEqual(socket.closeCalls, [1000]);
    assert.equal(FakeWebSocket.instances.length, 2);
    assert.equal(FakeWebSocket.instances[1].url, "ws://127.0.0.1:8765/ext/thunderbird?token=t2");

    messenger.storage.onChanged.fire({ daemon_url: { newValue: "ws://127.0.0.1:9000" } }, "local");
    await flush();
    assert.equal(FakeWebSocket.instances.length, 3);
  });

  it("collection error: one console.warn without the error content, connection keeps working", async (t) => {
    const scenario = standardScenario();
    scenario.fail = { "messages.query": new Error("SECRET") };
    const calls = [];
    for (const method of ["log", "info", "warn", "error", "debug", "trace"]) {
      t.mock.method(console, method, (...args) => calls.push({ method, args }));
    }
    const { socket } = await boot({ scenario });

    const warns = calls.filter((call) => call.method === "warn");
    assert.equal(warns.length, 1);
    for (const call of calls) {
      for (const arg of call.args) {
        const text = typeof arg === "string" ? arg : JSON.stringify(arg) ?? String(arg);
        assert.ok(!text.includes("SECRET"), `${call.method}: ${text}`);
      }
    }
    assert.deepEqual(mailStates(socket), []);
    assert.equal(socket.readyState, 1);
    assert.deepEqual(socket.closeCalls, []);
  });
});
