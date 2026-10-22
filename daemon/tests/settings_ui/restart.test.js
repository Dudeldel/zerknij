// Waiting for the restarted daemon: poll the schema until its instance changes.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  RESTART_POLL_MS,
  RESTART_TIMEOUT_MS,
  waitForRestart,
} from "../../src/zerknij/settings_ui/ui/restart.js";

// A clock that only moves when the poll loop sleeps.
function fakeTime() {
  let now = 0;
  const sleeps = [];
  return {
    now: () => now,
    sleep: async (ms) => {
      sleeps.push(ms);
      now += ms;
    },
    sleeps,
  };
}

test("the defaults are 1 s and 60 s", () => {
  assert.equal(RESTART_POLL_MS, 1000);
  assert.equal(RESTART_TIMEOUT_MS, 60000);
});

test("resolves once the instance changes, polling every second", async () => {
  const time = fakeTime();
  const answers = ["old", null, "old", "new"];
  let calls = 0;
  const fetchInstance = async () => {
    calls += 1;
    const next = answers.shift();
    if (next === null) throw new TypeError("connection refused");
    return next;
  };
  const result = await waitForRestart({ instance: "old", fetchInstance, ...time });
  assert.equal(result, "restarted");
  assert.equal(calls, 4);
  assert.deepEqual(time.sleeps, [1000, 1000, 1000, 1000]);
});

test("a missing instance (an error body) is not a restart", async () => {
  const time = fakeTime();
  const answers = [undefined, "", "next"];
  const fetchInstance = async () => answers.shift();
  assert.equal(await waitForRestart({ instance: "old", fetchInstance, ...time }), "restarted");
  assert.equal(time.sleeps.length, 3);
});

test("gives up after 60 s", async () => {
  const time = fakeTime();
  let calls = 0;
  const fetchInstance = async () => {
    calls += 1;
    return "old";
  };
  assert.equal(await waitForRestart({ instance: "old", fetchInstance, ...time }), "timeout");
  assert.equal(time.now(), 60000);
  assert.equal(calls, 60);
});

test("interval and timeout can be given", async () => {
  const time = fakeTime();
  const fetchInstance = async () => "old";
  const result = await waitForRestart({
    instance: "old",
    fetchInstance,
    ...time,
    interval: 10,
    timeout: 25,
  });
  assert.equal(result, "timeout");
  assert.deepEqual(time.sleeps, [10, 10, 10]);
});
