import test from "node:test";
import assert from "node:assert/strict";

import { settingsFromForm } from "../../chrome/lib/options_logic.js";

test("empty address removes daemon_url, token is trimmed", () => {
  assert.deepEqual(settingsFromForm({ token: " t ", daemonUrl: "" }), {
    set: { token: "t" },
    remove: ["daemon_url"],
  });
});

test("empty token is an error", () => {
  assert.deepEqual(settingsFromForm({ token: "", daemonUrl: "" }), {
    error: "Token nie może być pusty",
  });
});

test("address without ws:// is an error", () => {
  assert.deepEqual(settingsFromForm({ token: "t", daemonUrl: "http://x" }), {
    error: "Adres musi zaczynać się od ws:// albo wss://",
  });
});

test("valid ws:// address saved after trimming", () => {
  assert.deepEqual(settingsFromForm({ token: "t", daemonUrl: " ws://127.0.0.1:9000/ " }), {
    set: { token: "t", daemon_url: "ws://127.0.0.1:9000/" },
  });
});
