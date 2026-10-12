import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createHash } from "node:crypto";

// ID derived from the public key (the same one goes into docs/setup.md in task 9).
const EXTENSION_ID = "kbghafdjcclncoplmoeejlofdjoljihl";

const manifest = JSON.parse(
  readFileSync(new URL("../../chrome/manifest.json", import.meta.url), "utf8"),
);

test("manifest has exactly the expected keys and values (except key)", () => {
  const { key, ...rest } = manifest;
  assert.deepEqual(rest, {
    manifest_version: 3,
    name: "Zerknij",
    version: "0.1.0",
    description: "Czujnik kart i wykonawca akcji przeglądarki dla daemona Zerknij.",
    minimum_chrome_version: "116",
    background: { service_worker: "service-worker.js", type: "module" },
    permissions: ["tabs", "tabGroups", "storage"],
    host_permissions: ["http://127.0.0.1/*", "http://localhost/*"],
    options_page: "options.html",
    content_scripts: [
      {
        matches: ["https://meet.google.com/*"],
        js: ["lib/meet_logic.js", "content/meet.js"],
        run_at: "document_start",
        all_frames: false,
      },
    ],
  });
});

test("no unnecessary security keys", () => {
  assert.equal("web_accessible_resources" in manifest, false);
  assert.equal("content_security_policy" in manifest, false);
  assert.equal("externally_connectable" in manifest, false);
});

test("content script files exist, and lib/meet_logic.js is not an ES module", () => {
  for (const file of manifest.content_scripts[0].js) {
    const source = readFileSync(new URL(`../../chrome/${file}`, import.meta.url), "utf8");
    assert.doesNotMatch(source, /^\s*(import|export)\s/m, file);
  }
});

test("key is a long base64 string and the ID matches the computed one", () => {
  assert.equal(typeof manifest.key, "string");
  assert.ok(manifest.key.length > 300);
  const der = Buffer.from(manifest.key, "base64");
  const hex = createHash("sha256").update(der).digest("hex").slice(0, 32);
  const id = [...hex].map((c) => String.fromCharCode(97 + parseInt(c, 16))).join("");
  assert.equal(id, EXTENSION_ID);
});
