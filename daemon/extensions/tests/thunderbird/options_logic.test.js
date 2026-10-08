// Testy logiki strony opcji: odczyt i zapis adresu daemona i tokenu w `storage.local`.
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
  it("saveOptions zapisuje przycięte wartości pod kluczami ustawień", async () => {
    const storage = makeStorage();
    await saveOptions(storage, { daemonUrl: " ws://x:1/ ", token: " t " });
    assert.deepEqual(storage.sets, [{ daemon_url: "ws://x:1/", token: "t" }]);
  });

  it("loadOptions na pustym storage daje adres domyślny i pusty token", async () => {
    assert.deepEqual(await loadOptions(makeStorage()), {
      daemonUrl: "ws://127.0.0.1:8765",
      token: "",
    });
  });

  it("loadOptions czyta zapisane wartości", async () => {
    const storage = makeStorage({ daemon_url: "ws://127.0.0.1:9000", token: "abc" });
    assert.deepEqual(await loadOptions(storage), {
      daemonUrl: "ws://127.0.0.1:9000",
      token: "abc",
    });
  });
});
