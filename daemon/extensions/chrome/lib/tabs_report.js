// Watched-tab report: filter by `watch` patterns, shape of the `tabs` frame,
// which tab changes matter and the 300 ms batching delay. No browser APIs.

import { isWatched } from "./urls.js";

export const REPORT_DELAY_MS = 300;

// Tab changes that can alter the report: title (counter), URL (pattern), loading state.
const RELEVANT_KEYS = ["title", "url", "status"];

/** Whether `changeInfo` from `tabs.onUpdated` requires a new report. */
export function relevantChange(changeInfo) {
  if (changeInfo === null || typeof changeInfo !== "object") return false;
  return RELEVANT_KEYS.some((key) => key in changeInfo);
}

/** Tab reduced to the report fields (exactly these keys, no favicon etc.). */
export function toReportedTab(tab) {
  return {
    id: tab.id,
    window_id: tab.windowId,
    url: tab.url,
    title: tab.title ?? "",
    active: tab.active,
    group_id: tab.groupId,
  };
}

/** `tabs` frame built only from tabs matching `watch` (defense in depth on the extension side, §12). */
export function buildTabsMessage(tabs, watch) {
  const reported = [];
  for (const tab of tabs) {
    if (typeof tab.url === "string" && isWatched(tab.url, watch)) {
      reported.push(toReportedTab(tab));
    }
  }
  return { type: "tabs", tabs: reported };
}

/**
 * Report batching delay: the first `schedule()` plans a report in `delayMs`,
 * later calls in that time change nothing, after sending the next one plans anew.
 */
export class ReportScheduler {
  #delayMs;
  #timers;
  #report;
  #timer = null;

  constructor({ delayMs = REPORT_DELAY_MS, timers, report }) {
    this.#delayMs = delayMs;
    this.#timers = timers;
    this.#report = report;
  }

  schedule() {
    if (this.#timer !== null) return;
    this.#timer = this.#timers.setTimeout(() => {
      this.#timer = null;
      this.#report();
    }, this.#delayMs);
  }

  cancel() {
    if (this.#timer !== null) {
      this.#timers.clearTimeout(this.#timer);
      this.#timer = null;
    }
  }
}
