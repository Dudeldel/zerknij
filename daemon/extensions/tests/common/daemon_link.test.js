// Tests of the shared daemon connection module: fake WebSocket and timers, no waiting.
import assert from "node:assert/strict";
import { afterEach, beforeEach, describe, it } from "node:test";

import {
  BACKOFF_MAX_MS,
  CLOSE_BAD_HELLO,
  CLOSE_REPLACED,
  DEFAULT_DAEMON_URL,
  PING_INTERVAL_MS,
  PROTOCOL_VERSION,
  SETTINGS_KEYS,
  DaemonLink,
  backoffDelay,
  endpointUrl,
  normalizeSettings,
} from "../../common/daemon_link.js";

class FakeWebSocket {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.sent = [];
    this.closeCalls = [];
    this.listeners = {};
    FakeWebSocket.instances.push(this);
  }

  addEventListener(type, listener) {
    (this.listeners[type] ??= []).push(listener);
  }

  send(data) {
    this.sent.push(data);
  }

  close(code) {
    this.closeCalls.push(code);
    this.readyState = 3;
  }

  emit(type, event = {}) {
    for (const listener of this.listeners[type] ?? []) listener(event);
  }

  open() {
    this.readyState = 1;
    this.emit("open");
  }

  receive(data) {
    this.emit("message", { data: typeof data === "string" ? data : JSON.stringify(data) });
  }

  drop(code = 1006) {
    this.readyState = 3;
    this.emit("close", { code });
  }

  frames() {
    return this.sent.map((data) => JSON.parse(data));
  }
}

class FakeTimers {
  constructor() {
    this.now = 0;
    this.nextId = 1;
    this.items = new Map();
  }

  setTimeout = (fn, ms) => this.#add(fn, ms, false);
  setInterval = (fn, ms) => this.#add(fn, ms, true);
  clearTimeout = (id) => this.items.delete(id);
  clearInterval = (id) => this.items.delete(id);

  #add(fn, ms, repeat) {
    const id = this.nextId++;
    this.items.set(id, { fn, ms, repeat, due: this.now + ms });
    return id;
  }

  get pending() {
    return this.items.size;
  }

  advance(ms) {
    const target = this.now + ms;
    for (;;) {
      let next = null;
      for (const [id, item] of this.items) {
        if (item.due <= target && (next === null || item.due < next.item.due)) next = { id, item };
      }
      if (next === null) break;
      this.now = next.item.due;
      if (next.item.repeat) next.item.due += next.item.ms;
      else this.items.delete(next.id);
      next.item.fn();
    }
    this.now = target;
  }
}

const flush = () => new Promise((resolve) => setImmediate(resolve));

describe("constants and helper functions", () => {
  it("constants have the values from the plan", () => {
    assert.equal(PROTOCOL_VERSION, 1);
    assert.equal(PING_INTERVAL_MS, 20000);
    assert.equal(DEFAULT_DAEMON_URL, "ws://127.0.0.1:8765");
    assert.deepEqual(SETTINGS_KEYS, { daemonUrl: "daemon_url", token: "token" });
    assert.equal(CLOSE_REPLACED, 4002);
    assert.equal(CLOSE_BAD_HELLO, 4400);
    assert.equal(BACKOFF_MAX_MS, 30000);
  });

  it("backoffDelay grows 1 s, 2 s, ... up to 30 s", () => {
    assert.equal(backoffDelay(0), 1000);
    assert.equal(backoffDelay(1), 2000);
    assert.equal(backoffDelay(4), 16000);
    assert.equal(backoffDelay(5), 30000);
    assert.equal(backoffDelay(10), 30000);
  });

  it("normalizeSettings gives the default address and an empty token", () => {
    assert.deepEqual(normalizeSettings({}), { daemonUrl: "ws://127.0.0.1:8765", token: "" });
    assert.deepEqual(normalizeSettings(undefined), {
      daemonUrl: "ws://127.0.0.1:8765",
      token: "",
    });
  });

  it("normalizeSettings trims values and trailing slashes", () => {
    assert.deepEqual(normalizeSettings({ daemon_url: " ws://127.0.0.1:9000/ ", token: " t " }), {
      daemonUrl: "ws://127.0.0.1:9000",
      token: "t",
    });
    assert.equal(normalizeSettings({ daemon_url: "   " }).daemonUrl, DEFAULT_DAEMON_URL);
  });

  it("endpointUrl encodes the token", () => {
    assert.equal(
      endpointUrl("ws://h:1", "chrome", "a&b=c d"),
      "ws://h:1/ext/chrome?token=a%26b%3Dc%20d",
    );
  });
});

describe("DaemonLink", () => {
  let timers;
  let settings;
  let messages;
  let statuses;
  let link;

  const make = (overrides = {}) =>
    new DaemonLink({
      ext: "chrome",
      version: "0.1.0",
      loadSettings: async () => ({ ...settings }),
      onMessage: (msg) => messages.push(msg),
      onStatus: (status) => statuses.push(status),
      WebSocketImpl: FakeWebSocket,
      timers,
      ...overrides,
    });

  const sockets = () => FakeWebSocket.instances;
  const last = () => FakeWebSocket.instances.at(-1);
  const advance = async (ms) => {
    timers.advance(ms);
    await flush();
  };
  const startAndOpen = async () => {
    link.start();
    await flush();
    last().open();
    return last();
  };

  beforeEach(() => {
    FakeWebSocket.instances = [];
    timers = new FakeTimers();
    settings = { token: "tok" };
    messages = [];
    statuses = [];
    link = make();
  });

  afterEach(() => {
    link.stop();
  });

  describe("start and settings", () => {
    it("without a token: no_token, no socket, and restart() after saving the token connects once", async () => {
      settings = {};
      link.start();
      await flush();
      assert.equal(link.status, "no_token");
      assert.equal(sockets().length, 0);
      await advance(120000);
      assert.equal(sockets().length, 0);

      settings = { token: "new" };
      link.restart();
      await flush();
      assert.equal(sockets().length, 1);
      assert.equal(link.status, "connecting");
      assert.equal(last().url, "ws://127.0.0.1:8765/ext/chrome?token=new");
    });

    it("an address without ws:// or wss:// gives bad_url with no socket", async () => {
      settings = { token: "t", daemon_url: "http://x" };
      link.start();
      await flush();
      assert.equal(link.status, "bad_url");
      assert.equal(sockets().length, 0);
      await advance(120000);
      assert.equal(sockets().length, 0);
    });

    it("wss:// is allowed, and a socket constructor that throws gives bad_url", async () => {
      settings = { token: "t", daemon_url: "wss://host:1" };
      link.start();
      await flush();
      assert.equal(last().url, "wss://host:1/ext/chrome?token=t");
      link.stop();

      class Throwing {
        constructor() {
          throw new SyntaxError("bad address");
        }
      }
      link = make({ WebSocketImpl: Throwing });
      link.start();
      await flush();
      assert.equal(link.status, "bad_url");
    });

    it("two quick start() calls give one socket", async () => {
      link.start();
      link.start();
      await flush();
      link.start();
      assert.equal(sockets().length, 1);
    });

    it("connecting status is reported via onStatus only on change", async () => {
      link.start();
      await flush();
      last().open();
      last().receive({ v: 1, type: "config" });
      last().receive({ v: 1, type: "config" });
      assert.deepEqual(statuses, ["connecting", "connected"]);
    });
  });

  describe("connection and ping", () => {
    it("after open the first frame is hello, then ping every 20 s only while the socket is open", async () => {
      const ws = await startAndOpen();
      assert.deepEqual(ws.frames(), [{ v: 1, type: "hello", ext: "chrome", version: "0.1.0" }]);

      await advance(20000);
      assert.deepEqual(ws.frames().at(-1), { v: 1, type: "ping" });
      assert.equal(ws.frames().length, 2);
      await advance(20000);
      assert.equal(ws.frames().length, 3);

      ws.drop();
      await advance(19000);
      assert.equal(ws.frames().length, 3);
      assert.equal(sockets().length, 2);
    });

    it("ping is not sent to a socket that is no longer open", async () => {
      const ws = await startAndOpen();
      ws.readyState = 2;
      await advance(20000);
      assert.equal(ws.frames().length, 1);
    });

    it("config changes the status to connected and reaches onMessage", async () => {
      const ws = await startAndOpen();
      assert.equal(link.status, "connecting");
      ws.receive({ v: 1, type: "config", watch: ["a"] });
      assert.equal(link.status, "connected");
      assert.deepEqual(messages, [{ v: 1, type: "config", watch: ["a"] }]);
    });

    it("other types reach onMessage without a status change", async () => {
      const ws = await startAndOpen();
      ws.receive({ v: 1, type: "cmd", id: "1", name: "x", params: {} });
      assert.equal(link.status, "connecting");
      assert.equal(messages.length, 1);
      assert.equal(messages[0].type, "cmd");
    });
  });

  describe("retrying", () => {
    it("backoff 1 s, 2 s, and after config 1 s again", async () => {
      const ws = await startAndOpen();
      ws.drop();
      assert.equal(link.status, "waiting");
      await advance(999);
      assert.equal(sockets().length, 1);
      await advance(1);
      assert.equal(sockets().length, 2);
      assert.equal(link.status, "connecting");

      last().drop();
      await advance(1999);
      assert.equal(sockets().length, 2);
      await advance(1);
      assert.equal(sockets().length, 3);

      last().open();
      last().receive({ v: 1, type: "config" });
      last().drop();
      await advance(1000);
      assert.equal(sockets().length, 4);
    });

    it("opening alone without config does not reset the attempt counter", async () => {
      const ws = await startAndOpen();
      ws.drop();
      await advance(1000);
      last().open();
      last().drop();
      await advance(1999);
      assert.equal(sockets().length, 2);
      await advance(1);
      assert.equal(sockets().length, 3);
    });

    for (const code of [CLOSE_REPLACED, CLOSE_BAD_HELLO]) {
      it(`closing with code ${code} waits 30 s`, async () => {
        const ws = await startAndOpen();
        ws.receive({ v: 1, type: "config" });
        ws.drop(code);
        await advance(29999);
        assert.equal(sockets().length, 1);
        await advance(1);
        assert.equal(sockets().length, 2);
      });
    }

    it("error, then close: one retry", async () => {
      const ws = await startAndOpen();
      ws.emit("error");
      ws.drop();
      assert.equal(link.status, "waiting");
      await advance(1000);
      assert.equal(sockets().length, 2);
      assert.equal(timers.pending, 0); // the new socket is not open yet: no ping and no retries
      await advance(60000);
      assert.equal(sockets().length, 2);
    });

    it("error alone without close: exactly one retry", async () => {
      const ws = await startAndOpen();
      ws.emit("error");
      assert.equal(link.status, "waiting");
      assert.deepEqual(ws.closeCalls, [1000]);
      await advance(999);
      assert.equal(sockets().length, 1);
      await advance(1);
      assert.equal(sockets().length, 2);
      await advance(60000);
      assert.equal(sockets().length, 2);
    });

    it("a retry reads the settings anew", async () => {
      const ws = await startAndOpen();
      ws.drop();
      settings = { token: "other" };
      await advance(1000);
      assert.equal(last().url, "ws://127.0.0.1:8765/ext/chrome?token=other");
    });

    it("a settings read error schedules a retry", async () => {
      let calls = 0;
      link = make({
        loadSettings: async () => {
          calls += 1;
          if (calls === 1) throw new Error("storage");
          return { token: "t" };
        },
      });
      link.start();
      await flush();
      assert.equal(link.status, "waiting");
      assert.equal(sockets().length, 0);
      await advance(1000);
      assert.equal(sockets().length, 1);
    });
  });

  describe("one socket and one retry (restart, stop)", () => {
    it("restart() in the waiting state gives exactly one new socket and none after the old delay", async () => {
      const ws = await startAndOpen();
      ws.drop();
      assert.equal(link.status, "waiting");

      link.restart();
      await flush();
      assert.equal(sockets().length, 2);
      await advance(30000);
      assert.equal(sockets().length, 2);
    });

    it("restart() closes the current socket with code 1000, resets attempts and ignores its late events", async () => {
      const ws = await startAndOpen();
      ws.drop();
      await advance(1000);
      last().drop();
      await advance(2000);
      assert.equal(sockets().length, 3);

      const old = last();
      old.open();
      link.restart();
      assert.deepEqual(old.closeCalls, [1000]);
      await flush();
      assert.equal(sockets().length, 4);

      old.drop(); // late close of the old socket
      await advance(60000);
      assert.equal(sockets().length, 4);

      last().drop(); // attempts reset, so 1 s again
      await advance(1000);
      assert.equal(sockets().length, 5);
    });

    it("restart() during a settings read does not create two sockets", async () => {
      link.start();
      link.restart();
      await flush();
      assert.equal(sockets().length, 1);
    });

    it("restart() sets the waiting status until the new settings read finishes", async () => {
      const ws = await startAndOpen();
      ws.receive({ v: 1, type: "config" });
      assert.equal(link.status, "connected");

      link.restart();
      assert.equal(link.status, "waiting");
      await flush();
      assert.equal(link.status, "connecting");
    });

    it("restart() during a read: an old read resolved after the new one does not create a second socket", async () => {
      const pending = [];
      link.stop();
      link = make({
        loadSettings: () => new Promise((resolve) => pending.push(resolve)),
      });
      link.start();
      link.restart();
      assert.equal(pending.length, 2);

      pending[1]({ token: "new" });
      await flush();
      pending[0]({ token: "old" });
      await flush();
      assert.equal(sockets().length, 1);
      assert.equal(last().url, "ws://127.0.0.1:8765/ext/chrome?token=new");
    });

    it("stop() closes the socket with code 1000, sets stopped and does not retry after closing", async () => {
      const ws = await startAndOpen();
      link.stop();
      assert.deepEqual(ws.closeCalls, [1000]);
      assert.equal(link.status, "stopped");
      ws.drop();
      await advance(120000);
      assert.equal(sockets().length, 1);
      assert.equal(link.status, "stopped");
      assert.equal(timers.pending, 0);
    });

    it("stop() in the waiting state cancels the retry", async () => {
      const ws = await startAndOpen();
      ws.drop();
      link.stop();
      await advance(120000);
      assert.equal(sockets().length, 1);
    });

    it("stop() during a settings read does not create a socket", async () => {
      link.start();
      link.stop();
      await flush();
      assert.equal(sockets().length, 0);
      assert.equal(link.status, "stopped");
    });

    it("start() after stop() reconnects", async () => {
      await startAndOpen();
      link.stop();
      link.start();
      await flush();
      assert.equal(sockets().length, 2);
    });
  });

  describe("receiving", () => {
    it("skips invalid frames, without v or with a different version", async () => {
      const ws = await startAndOpen();
      ws.receive("{zly");
      ws.receive("[1]");
      ws.receive("null");
      ws.receive("42");
      ws.receive({ type: "config" });
      ws.receive({ v: 2, type: "config" });
      ws.receive({ v: 1 });
      ws.receive({ v: 1, type: 5 });
      ws.emit("message", { data: new ArrayBuffer(2) });
      assert.equal(link.status, "connecting");
      assert.deepEqual(messages, []);
    });

    it("an exception from onMessage is caught and later messages still arrive", async () => {
      const seen = [];
      const warnings = [];
      const originalWarn = console.warn;
      console.warn = (...args) => warnings.push(args);
      try {
        link.stop();
        link = make({
          onMessage: (msg) => {
            seen.push(msg.type);
            if (msg.type === "cmd") throw new Error("SECRET");
          },
        });
        const ws = await startAndOpen();
        ws.receive({ v: 1, type: "cmd", id: "1", name: "n", params: { t: "SECRET" } });
        ws.receive({ v: 1, type: "config" });
        assert.deepEqual(seen, ["cmd", "config"]);
        assert.equal(link.status, "connected");
        assert.ok(!JSON.stringify(warnings).includes("SECRET"));
      } finally {
        console.warn = originalWarn;
      }
    });

    it("an exception from onStatus does not break the connection", async () => {
      link.stop();
      link = make({
        onStatus: () => {
          throw new Error("ui");
        },
      });
      const originalWarn = console.warn;
      console.warn = () => {};
      try {
        const ws = await startAndOpen();
        ws.receive({ v: 1, type: "config" });
        assert.equal(link.status, "connected");
      } finally {
        link.stop();
        console.warn = originalWarn;
      }
    });
  });

  describe("send", () => {
    it("sends a frame with v: 1 when the socket is open", async () => {
      const ws = await startAndOpen();
      assert.equal(link.send({ type: "tabs", v: 7 }), true);
      assert.equal(ws.sent.at(-1), '{"type":"tabs","v":1}');
    });

    it("returns false and sends nothing when the socket is not open", async () => {
      assert.equal(link.send({ type: "tabs" }), false);

      link.start();
      await flush();
      assert.equal(link.send({ type: "tabs" }), false); // connecting
      assert.equal(last().sent.length, 0);

      last().open();
      const before = last().sent.length;
      last().drop();
      assert.equal(link.send({ type: "tabs" }), false);
      assert.equal(last().sent.length, before);
    });
  });
});
