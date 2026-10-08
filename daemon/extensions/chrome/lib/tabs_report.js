// Raport obserwowanych kart: filtr do wzorców `watch`, kształt ramki `tabs`,
// które zmiany kart są istotne i opóźnienie zbiorcze 300 ms. Bez API przeglądarki.

import { isWatched } from "./urls.js";

export const REPORT_DELAY_MS = 300;

// Zmiany karty, które mogą zmienić raport: tytuł (licznik), adres (wzorzec), stan ładowania.
const RELEVANT_KEYS = ["title", "url", "status"];

/** Czy `changeInfo` z `tabs.onUpdated` wymaga nowego raportu. */
export function relevantChange(changeInfo) {
  if (changeInfo === null || typeof changeInfo !== "object") return false;
  return RELEVANT_KEYS.some((key) => key in changeInfo);
}

/** Karta zredukowana do pól raportu (dokładnie te klucze, bez favicony itp.). */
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

/** Ramka `tabs` wyłącznie z kart pasujących do `watch` (obrona w głąb po stronie rozszerzenia, §12). */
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
 * Opóźnienie zbiorcze raportu: pierwsze `schedule()` planuje raport za `delayMs`,
 * kolejne w tym czasie nic nie zmieniają, po wysłaniu następne planuje od nowa.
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
