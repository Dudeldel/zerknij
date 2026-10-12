// Options page logic tests: reading and saving the daemon address and token in `storage.local`.
import assert from "node:assert/strict";
import { describe, it } from "node:test";

import { loadOptions, saveOptions } from "../../thunderbird/lib/options_logic.js";

function makeStorage(initial = {}) {
  const data = { ...initial };
  const sets = [];
  return {
    data,
    sets,
    get: async (keys) => Object.fromEntries(keys.filter((k) => k in data).map((k) => [k, data[k]])),
    set: async (items) => {
      sets.push(items);
      Object.assign(data, items);
    },
  };
}

describe("options_logic", () => {
  it("saveOptions saves trimmed values under the settings keys", async () => {
    const storage = makeStorage();
    await saveOptions(storage, { daemonUrl: " ws://x:1/ ", token: " t " });
    assert.deepEqual(storage.sets, [{ daemon_url: "ws://x:1/", token: "t" }]);
  });

  it("loadOptions on empty storage gives the default address and an empty token", async () => {
    assert.deepEqual(await loadOptions(makeStorage()), {
      daemonUrl: "ws://127.0.0.1:8765",
      token: "",
    });
  });

  it("loadOptions reads the saved values", async () => {
    const storage = makeStorage({ daemon_url: "ws://127.0.0.1:9000", token: "abc" });
    assert.deepEqual(await loadOptions(storage), {
      daemonUrl: "ws://127.0.0.1:9000",
      token: "abc",
    });
  });
});
