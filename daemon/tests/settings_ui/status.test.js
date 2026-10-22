// The status report as the cards show it.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  checkRow,
  coreCard,
  localTime,
  moduleCard,
  moduleState,
  parseReport,
} from "../../src/zerknij/settings_ui/lib/status.js";

const check = (overrides = {}) => ({
  name: "check_name.module",
  name_params: { id: "weather" },
  ok: true,
  code: "check.message",
  params: { message: "ok" },
  hint_code: null,
  hint_params: {},
  ...overrides,
});

const REPORT = {
  checked_at: "2026-10-22T09:05:07+02:00",
  core: [check({ name: "check_name.config", name_params: {} })],
  modules: {
    weather: { enabled: true, reason: null, checks: [check()] },
    discord: {
      enabled: false,
      reason: { code: "disabled.switched_off", params: {} },
      checks: [],
    },
  },
};

test("a check becomes its mark and three messages", () => {
  assert.deepEqual(checkRow(check()), {
    ok: true,
    name: { code: "check_name.module", params: { id: "weather" } },
    detail: { code: "check.message", params: { message: "ok" } },
    hint: null,
  });
  const failed = checkRow(
    check({ ok: false, hint_code: "weather.hint.fix", hint_params: { n: 1 } }),
  );
  assert.equal(failed.ok, false);
  assert.deepEqual(failed.hint, { code: "weather.hint.fix", params: { n: 1 } });
});

test("no report before the first run or for a malformed answer", () => {
  assert.equal(parseReport({ checked_at: null }), null);
  for (const body of [null, [], "x", { checked_at: "t" }, { checked_at: "t", core: [], modules: [] }]) {
    assert.equal(parseReport(body), null, JSON.stringify(body));
  }
  assert.equal(parseReport(REPORT), REPORT);
});

test("a module's card: enabled with rows, or the disable reason", () => {
  assert.deepEqual(moduleCard(REPORT, "weather"), {
    enabled: true,
    reason: null,
    rows: [checkRow(check())],
  });
  assert.deepEqual(moduleCard(REPORT, "discord"), {
    enabled: false,
    reason: { code: "disabled.switched_off", params: {} },
    rows: [],
  });
  assert.equal(moduleCard(REPORT, "missing"), null);
  assert.equal(moduleCard(REPORT, "constructor"), null);
  assert.equal(moduleCard(null, "weather"), null);
});

test("the core card has the core rows", () => {
  assert.deepEqual(coreCard(REPORT), { rows: REPORT.core.map(checkRow) });
  assert.equal(coreCard(null), null);
});

test("the check time in local time", () => {
  const local = new Date(2026, 9, 22, 9, 5, 7);
  assert.equal(localTime(local.toISOString()), "2026-10-22 09:05:07");
  assert.equal(localTime("not a time"), "not a time");
});

test("a module's state: from the report, or from the schema before the first check", () => {
  const off = { id: "discord", runs: false, reason: { code: "disabled.no_section", params: {} } };
  assert.deepEqual(moduleState(null, off), { enabled: false, reason: off.reason });
  assert.deepEqual(moduleState(REPORT, off), {
    enabled: false,
    reason: { code: "disabled.switched_off", params: {} },
  });
  assert.deepEqual(moduleState(null, { id: "weather", runs: true, reason: null }), {
    enabled: true,
    reason: null,
  });
});
