import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  MARKER,
  isWebUrl,
  normalizeUrl,
  defaultMatch,
  patternMatches,
  isWatched,
  tabMatches,
  withMarker,
} from "../../chrome/lib/urls.js";

const vectors = JSON.parse(
  readFileSync(new URL("../../../tests/fixtures/chrome/url_vectors.json", import.meta.url), "utf8"),
);

test("watch vectors (patternMatches)", () => {
  for (const { pattern, url, matches } of vectors.watch) {
    assert.equal(patternMatches(url, pattern), matches, `${pattern} vs ${url}`);
  }
});

test("default_match vectors", () => {
  for (const { url, match } of vectors.default_match) {
    assert.equal(defaultMatch(url), match, url);
  }
});

test("match vectors (tabMatches)", () => {
  for (const { match, url, matches } of vectors.match) {
    assert.equal(tabMatches(url, match), matches, `${match} vs ${url}`);
  }
});

test("isWatched", () => {
  assert.equal(
    isWatched("https://www.messenger.com/t/1", {
      messenger: ["https://www.messenger.com/*"],
      whatsapp: [],
    }),
    true,
  );
  assert.equal(
    isWatched("https://example.com/", {
      messenger: ["https://www.messenger.com/*"],
      whatsapp: [],
    }),
    false,
  );
  assert.equal(isWatched("https://www.messenger.com/t/1", { messenger: "wrong type" }), false);
});

test("withMarker", () => {
  assert.equal(
    withMarker("https://meet.google.com/abc-defg-hij?authuser=a@example.com"),
    "https://meet.google.com/abc-defg-hij?authuser=a@example.com#zerknij-autojoin",
  );
  assert.equal(
    withMarker("https://meet.google.com/abc-defg-hij#x"),
    "https://meet.google.com/abc-defg-hij" + MARKER,
  );
  assert.equal(withMarker("not a url"), null);
});

test("isWebUrl accepts http(s), rejects command schemes and garbage", () => {
  assert.equal(isWebUrl("https://example.com/a"), true);
  assert.equal(isWebUrl("HTTPS://Example.com/a"), true);
  for (const bad of [
    "javascript:alert(1)",
    "file:///etc/passwd",
    "--renderer-cmd-prefix=x",
    "https://",
    "",
    "ftp://example.com/",
    " https://example.com/",
    "https://example.com/\n--flag",
  ]) {
    assert.equal(isWebUrl(bad), false, bad);
  }
});

test("normalizeUrl", () => {
  assert.equal(normalizeUrl("https://example.com/a"), "https://example.com/a");
  assert.equal(normalizeUrl("not a url"), null);
});
