import test from "node:test";
import assert from "node:assert/strict";

import {
  REPORT_DELAY_MS,
  relevantChange,
  toReportedTab,
  buildTabsMessage,
  ReportScheduler,
} from "../../chrome/lib/tabs_report.js";
import { FakeTimers } from "./fakes.js";

const WATCH = {
  messenger: ["https://www.messenger.com/*"],
  whatsapp: ["https://web.whatsapp.com/*"],
};

test("relevantChange", () => {
  assert.equal(relevantChange({ title: "x" }), true);
  assert.equal(relevantChange({ url: "x" }), true);
  assert.equal(relevantChange({ status: "loading" }), true);
  assert.equal(relevantChange({ favIconUrl: "x" }), false);
  assert.equal(relevantChange({ audible: true }), false);
  assert.equal(relevantChange({}), false);
});

test("toReportedTab keeps only the report fields", () => {
  const reported = toReportedTab({
    id: 5,
    windowId: 2,
    url: "https://www.messenger.com/",
    title: "(3) Messenger",
    active: true,
    groupId: -1,
    favIconUrl: "x",
    pendingUrl: "y",
  });
  assert.deepEqual(reported, {
    id: 5,
    window_id: 2,
    url: "https://www.messenger.com/",
    title: "(3) Messenger",
    active: true,
    group_id: -1,
  });
  assert.equal(toReportedTab({ id: 1, windowId: 1, url: "https://www.messenger.com/", active: false, groupId: -1 }).title, "");
});

test("buildTabsMessage skips tabs outside watch and does not leak content", () => {
  const message = buildTabsMessage(
    [
      { id: 1, windowId: 1, url: "https://www.messenger.com/", title: "(3) Messenger", active: true, groupId: -1 },
      { id: 2, windowId: 1, url: "https://example.com/SECRET", title: "SECRET", active: false, groupId: -1 },
    ],
    WATCH,
  );
  assert.equal(message.type, "tabs");
  assert.equal(message.tabs.length, 1);
  assert.equal(message.tabs[0].id, 1);
  assert.ok(!JSON.stringify(message).includes("SECRET"));
});

test("ReportScheduler merges requests into one report every 300 ms", () => {
  const timers = new FakeTimers();
  let reports = 0;
  const scheduler = new ReportScheduler({ timers, report: () => (reports += 1) });

  for (let i = 0; i < 5; i += 1) scheduler.schedule();
  timers.advance(REPORT_DELAY_MS - 1);
  assert.equal(reports, 0);
  timers.advance(1);
  assert.equal(reports, 1);

  scheduler.schedule();
  timers.advance(REPORT_DELAY_MS);
  assert.equal(reports, 2);
});

test("ReportScheduler.cancel cancels a scheduled report", () => {
  const timers = new FakeTimers();
  let reports = 0;
  const scheduler = new ReportScheduler({ timers, report: () => (reports += 1) });
  scheduler.schedule();
  scheduler.cancel();
  timers.advance(REPORT_DELAY_MS);
  assert.equal(reports, 0);
});
