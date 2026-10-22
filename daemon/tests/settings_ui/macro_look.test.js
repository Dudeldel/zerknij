// The macro look helpers: colours and the icon SVGs read into path data.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

import {
  DEFAULT_COLOR,
  MACRO_COLOR_HEX,
  macroHex,
  parseIconSvg,
} from "../../src/zerknij/settings_ui/lib/macro_look.js";

const icon = (name) =>
  readFileSync(new URL(`../../src/zerknij/settings_ui/icons/${name}.svg`, import.meta.url), "utf8");

test("parseIconSvg reads the view box and the path of a generated icon", () => {
  const parsed = parseIconSvg(icon("bolt"));
  assert.equal(parsed.viewBox, "0 -960 960 960");
  assert.match(parsed.d, /^M422 -232 /);
});

test("every served icon parses", () => {
  const dir = new URL("../../src/zerknij/settings_ui/icons/", import.meta.url);
  const names = readdirSync(dir).filter((name) => name.endsWith(".svg"));
  assert.equal(names.length, 53);
  for (const name of names) assert.notEqual(parseIconSvg(icon(name.slice(0, -4))), null, name);
});

test("parseIconSvg refuses anything but one plain path", () => {
  assert.equal(parseIconSvg("<svg viewBox='0 0 1 1'><script/></svg>"), null);
  assert.equal(parseIconSvg('<svg viewBox="0 0 1 1"><path d="M0 0" onload="x"/></svg>'), null);
  assert.equal(parseIconSvg('<svg viewBox="0 0 1 1"><path d="url(#x)"/></svg>'), null);
  assert.equal(parseIconSvg(""), null);
});

test("macroHex gives the colour, or the default for none or an unknown name", () => {
  assert.equal(macroHex("cyan"), MACRO_COLOR_HEX.cyan);
  assert.equal(macroHex(undefined), MACRO_COLOR_HEX[DEFAULT_COLOR]);
  assert.equal(macroHex("nope"), MACRO_COLOR_HEX[DEFAULT_COLOR]);
});
