// `StateSync` tests: batching delay, one collection at a time, resync, stopping.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { BATCH_DELAY_MS, RESYNC_INTERVAL_MS, StateSync } from "../../thunderbird/lib/sync.js";
import { FakeTimers, flush } from "./fakes.js";

/** `collect` with manually resolved promises; counts in-flight and total calls. */
function makeHarness({ connected = true } = {}) {
  const timers = new FakeTimers();
  const pending = [];
  const sent = [];
  const errors = [];
  const h = {
    timers,
    sent,
    errors,
    pending,
    connected,
    calls: 0,
    active: 0,
    maxActive: 0,
  };
  h.sync = new StateSync({
    collect: () => {
      h.calls += 1;
      h.active += 1;
      h.maxActive = Math.max(h.maxActive, h.active);
      return new Promise((resolve, reject) => {
        pending.push({
          resolve: (value) => {
            h.active -= 1;
            resolve(value);
          },
          reject: (error) => {
            h.active -= 1;
            reject(error);
          },
        });
      });
    },
    send: (state) => sent.push(state),
    isConnected: () => h.connected,
    timers,
    onError: (error) => errors.push(error),
  });
  return h;
}

describe("constants", () => {
  it("500 ms and 5 min", () => {
    assert.equal(BATCH_DELAY_MS, 500);
    assert.equal(RESYNC_INTERVAL_MS, 300000);
  });
});

describe("StateSync", () => {
  it("schedule collects after 500 ms and sends the result", async () => {
    const h = makeHarness();
    h.sync.schedule();
    h.timers.advance(499);
    assert.equal(h.calls, 0);
    h.timers.advance(1);
    assert.equal(h.calls, 1);
    h.pending[0].resolve({ n: 1 });
    await flush();
    assert.deepEqual(h.sent, [{ n: 1 }]);
  });

  it("subsequent schedule calls do not postpone the deadline", async () => {
    const h = makeHarness();
    h.sync.schedule();
    h.timers.advance(100);
    h.sync.schedule();
    h.timers.advance(300);
    h.sync.schedule();
    h.timers.advance(99);
    assert.equal(h.calls, 0);
    h.timers.advance(1);
    assert.equal(h.calls, 1);
    h.pending[0].resolve({});
    await flush();
    h.timers.advance(1000);
    assert.equal(h.calls, 1);
  });

  it("runNow with a scheduled collection collects right away and cancels the deadline", async () => {
    const h = makeHarness();
    h.sync.schedule();
    h.timers.advance(100);
    h.sync.runNow();
    assert.equal(h.calls, 1);
    h.pending[0].resolve({});
    await flush();
    h.timers.advance(500);
    assert.equal(h.calls, 1);
  });

  it("events during collection trigger one further collection 500 ms after it ends", async () => {
    const h = makeHarness();
    h.sync.runNow();
    h.sync.schedule();
    h.sync.schedule();
    h.sync.runNow();
    assert.equal(h.calls, 1);
    h.timers.advance(2000);
    assert.equal(h.calls, 1);
    h.pending[0].resolve({ n: 1 });
    await flush();
    h.timers.advance(499);
    assert.equal(h.calls, 1);
    h.timers.advance(1);
    assert.equal(h.calls, 2);
    h.pending[1].resolve({ n: 2 });
    await flush();
    h.timers.advance(5000);
    assert.equal(h.calls, 2);
    assert.equal(h.maxActive, 1);
    assert.deepEqual(h.sent, [{ n: 1 }, { n: 2 }]);
  });

  it("nothing is collected without a connection", async () => {
    const h = makeHarness({ connected: false });
    h.sync.schedule();
    h.timers.advance(500);
    h.sync.runNow();
    await flush();
    assert.equal(h.calls, 0);
  });

  it("connection lost during collection: nothing is sent", async () => {
    const h = makeHarness();
    h.sync.runNow();
    h.connected = false;
    h.pending[0].resolve({});
    await flush();
    assert.deepEqual(h.sent, []);
  });

  it("start calls runNow every 5 min, a second start changes nothing", async () => {
    const h = makeHarness();
    h.sync.start();
    h.sync.start();
    h.timers.advance(RESYNC_INTERVAL_MS - 1);
    assert.equal(h.calls, 0);
    h.timers.advance(1);
    assert.equal(h.calls, 1);
    h.pending[0].resolve({});
    await flush();
    h.timers.advance(RESYNC_INTERVAL_MS);
    assert.equal(h.calls, 2);
    h.pending[1].resolve({});
    await flush();
    assert.equal(h.sent.length, 2);
  });

  it("stop: no further collections and the in-flight result is not sent", async () => {
    const h = makeHarness();
    h.sync.start();
    h.sync.runNow();
    h.sync.schedule();
    h.sync.stop();
    h.pending[0].resolve({});
    await flush();
    assert.deepEqual(h.sent, []);
    h.sync.schedule();
    h.sync.runNow();
    h.timers.advance(RESYNC_INTERVAL_MS * 3);
    await flush();
    assert.equal(h.calls, 1);
    assert.equal(h.timers.pending, 0);
  });

  it("a rejected collect goes to onError, the next schedule works", async () => {
    const h = makeHarness();
    const error = new Error("x");
    h.sync.runNow();
    h.pending[0].reject(error);
    await flush();
    assert.deepEqual(h.errors, [error]);
    assert.deepEqual(h.sent, []);
    h.sync.schedule();
    h.timers.advance(500);
    assert.equal(h.calls, 2);
    h.pending[1].resolve({ ok: true });
    await flush();
    assert.deepEqual(h.sent, [{ ok: true }]);
  });

  it("a synchronous exception from collect also goes to onError", async () => {
    const timers = new FakeTimers();
    const errors = [];
    const sync = new StateSync({
      collect: () => {
        throw new Error("sync");
      },
      send: () => assert.fail("no sending expected"),
      isConnected: () => true,
      timers,
      onError: (error) => errors.push(error),
    });
    sync.runNow();
    await flush();
    assert.equal(errors.length, 1);
  });
});
