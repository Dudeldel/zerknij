// Komendy od daemona wykonywane w service workerze (spec §8.1): `open_or_focus`,
// `meet_join`, `tab_group`, `open_tabs`. Bez globalnego `chrome` — API dostaje w `api`.
// Do konsoli trafia najwyżej nazwa komendy i nazwa klasy błędu (bez adresów).

import { defaultMatch, isWebUrl, tabMatches, withMarker } from "./urls.js";

export const TAB_GROUP_COLORS = ["grey", "blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"];

const TITLE_MAX = 64;
const URLS_MAX = 20;
const TABS_MAX = 20;
const TAB_TITLE_MAX = 200;

/** Zły kształt parametrów komendy (kod `bad_params`). */
class BadParams extends Error {}

function ensure(condition) {
  if (!condition) throw new BadParams();
}

/** Identyfikator ostatnio aktywnego zwykłego okna albo `null`, gdy żadnego nie ma. */
async function lastWindowId(api) {
  try {
    const win = await api.windows.getLastFocused({ windowTypes: ["normal"] });
    return Number.isInteger(win?.id) ? win.id : null;
  } catch {
    return null;
  }
}

/** Z kart pasujących do `match` ta z największym `lastAccessed` (remis: pierwsza z listy). */
function bestTab(tabs, match) {
  let best = null;
  for (const tab of tabs) {
    if (!tabMatches(tab.url || tab.pendingUrl, match)) continue;
    if (best === null || (tab.lastAccessed ?? 0) > (best.lastAccessed ?? 0)) best = tab;
  }
  return best;
}

async function focusTab(api, tab) {
  await api.tabs.update(tab.id, { active: true });
  await api.windows.update(tab.windowId, { focused: true });
}

/** Nowa aktywna karta w ostatnim oknie albo nowe okno, gdy żadnego nie ma. */
async function openTab(api, url) {
  const windowId = await lastWindowId(api);
  if (windowId === null) {
    await api.windows.create({ url, focused: true });
    return;
  }
  await api.tabs.create({ windowId, url, active: true });
  await api.windows.update(windowId, { focused: true });
}

/** `open_or_focus {url, match}` → `{created}`; bez `match` dopasowanie po pochodzeniu i ścieżce. */
export async function openOrFocus(api, { url, match }) {
  const hasMatch = match !== undefined && match !== null;
  ensure(isWebUrl(url) && (!hasMatch || isWebUrl(match)));
  const tab = bestTab(await api.tabs.query({}), hasMatch ? match : defaultMatch(url));
  if (tab !== null) {
    await focusTab(api, tab);
    return { created: false };
  }
  await openTab(api, url);
  return { created: true };
}

/**
 * `meet_join {url}` → `{autojoin}` (decyzja 4). Otwarta karta tego spotkania jest tylko
 * przełączana, bez zmiany adresu (trwająca rozmowa nie jest przeładowywana).
 */
export async function meetJoin(api, { url }) {
  ensure(isWebUrl(url));
  const tab = bestTab(await api.tabs.query({}), defaultMatch(url));
  if (tab !== null) {
    await focusTab(api, tab);
    return { autojoin: false };
  }
  await openTab(api, withMarker(url));
  return { autojoin: true };
}

function checkGroupParams({ title, color, urls }) {
  ensure(typeof title === "string" && title.length >= 1 && title.length <= TITLE_MAX);
  ensure(TAB_GROUP_COLORS.includes(color));
  ensure(Array.isArray(urls) && urls.length >= 1 && urls.length <= URLS_MAX && urls.every(isWebUrl));
}

/**
 * `tab_group {title, color, urls}` → `{created}` (decyzja 13). Grupa po dokładnym tytule
 * (przy kilku ta w ostatnim oknie); karty pasujące do adresów przejmowane, także z innych okien;
 * brakujące dokładane; karty z `urls` na początku grupy w kolejności `urls`, inne karty grupy za
 * nimi. Idempotentna.
 */
export async function tabGroup(api, params) {
  checkGroupParams(params);
  const { title, color, urls } = params;
  const lastId = await lastWindowId(api);
  const named = (await api.tabGroups.query({})).filter((group) => group.title === title);
  const group = named.find((candidate) => candidate.windowId === lastId) ?? named[0] ?? null;
  let windowId = group?.windowId ?? lastId;

  const tabs = await api.tabs.query({});
  const used = new Set();
  const assigned = [];
  let created = 0;
  let pending = urls;
  if (windowId === null) {
    const win = await api.windows.create({ url: urls[0], focused: true });
    const first = win?.tabs?.[0];
    if (!Number.isInteger(win?.id) || !Number.isInteger(first?.id)) throw new Error("window_without_tab");
    windowId = win.id;
    assigned.push(first.id);
    used.add(first.id);
    created += 1;
    pending = urls.slice(1);
  }

  for (const url of pending) {
    const match = defaultMatch(url);
    const free = tabs.filter((tab) => !used.has(tab.id));
    const inGroup = group === null ? [] : free.filter((tab) => tab.groupId === group.id);
    const tab = bestTab(inGroup, match) ?? bestTab(free, match);
    if (tab !== null) {
      if (tab.windowId !== windowId) await api.tabs.move(tab.id, { windowId, index: -1 });
      used.add(tab.id);
      assigned.push(tab.id);
    } else {
      const fresh = await api.tabs.create({ windowId, url, active: false });
      used.add(fresh.id);
      assigned.push(fresh.id);
      created += 1;
    }
  }

  const groupId =
    group !== null
      ? await api.tabs.group({ tabIds: assigned, groupId: group.id })
      : await api.tabs.group({ tabIds: assigned, createProperties: { windowId } });
  await api.tabGroups.update(groupId, { title, color });

  const grouped = (await api.tabs.query({})).filter((tab) => tab.groupId === groupId);
  const start = Math.min(...grouped.map((tab) => tab.index));
  for (const [offset, id] of assigned.entries()) {
    await api.tabs.move(id, { index: start + offset });
  }
  await api.tabs.update(assigned[0], { active: true });
  await api.windows.update(windowId, { focused: true });
  return { created };
}

function checkTabsParams({ tabs }) {
  ensure(Array.isArray(tabs) && tabs.length >= 1 && tabs.length <= TABS_MAX);
  for (const item of tabs) {
    ensure(item !== null && typeof item === "object" && !Array.isArray(item) && isWebUrl(item.url));
    const { title } = item;
    ensure(title === undefined || (typeof title === "string" && title.length >= 1 && title.length <= TAB_TITLE_MAX));
  }
}

/** Czy tytuł karty zawiera `title` bez rozróżniania wielkości liter (bez `title` zawsze tak). */
function titleMatches(tab, title) {
  if (title === undefined) return true;
  return typeof tab.title === "string" && tab.title.toLowerCase().includes(title.toLowerCase());
}

/**
 * `open_tabs {tabs: [{url, title?}]}` → `{created}` (krok makra `browser.tabs`). Karty bez grupy,
 * po kolei: karta pasująca do adresu (a przy `title` także z `title` w tytule), nieużyta przez
 * wcześniejsze elementy, zostaje tam, gdzie jest (z kilku ta z największym `lastAccessed`);
 * brakująca to nowa karta w tle w ostatnim oknie (bez okien: nowe okno, do którego trafiają też
 * kolejne). Na końcu karta pierwszego elementu staje się aktywna, a jej okno dostaje fokus.
 * Idempotentna.
 */
export async function openTabs(api, params) {
  checkTabsParams(params);
  const tabs = await api.tabs.query({});
  const used = new Set();
  let windowId; // sprawdzane dopiero przy pierwszej brakującej karcie
  let created = 0;
  let first = null;
  for (const { url, title } of params.tabs) {
    const free = tabs.filter((tab) => !used.has(tab.id) && titleMatches(tab, title));
    let tab = bestTab(free, defaultMatch(url));
    if (tab === null) {
      if (windowId === undefined) windowId = await lastWindowId(api);
      if (windowId === null) {
        const win = await api.windows.create({ url, focused: true });
        tab = win?.tabs?.[0];
        if (!Number.isInteger(win?.id) || !Number.isInteger(tab?.id)) throw new Error("window_without_tab");
        windowId = win.id;
      } else {
        tab = await api.tabs.create({ windowId, url, active: false });
      }
      created += 1;
    }
    used.add(tab.id);
    first ??= tab;
  }
  await focusTab(api, first);
  return { created };
}

const COMMANDS = new Map([
  ["open_or_focus", openOrFocus],
  ["meet_join", meetJoin],
  ["tab_group", tabGroup],
  ["open_tabs", openTabs],
]);

/**
 * Wykonuje komendę `name` z parametrami `params` na `api` (atrapa chrome w testach).
 * Zwraca `{ok: true, result}` albo `{ok: false, error: {code}}` z kodem `unknown_command`,
 * `bad_params` albo `failed`.
 */
export async function runCommand(api, name, params) {
  const command = COMMANDS.get(name);
  if (command === undefined) return { ok: false, error: { code: "unknown_command" } };
  if (params === null || typeof params !== "object" || Array.isArray(params)) {
    return { ok: false, error: { code: "bad_params" } };
  }
  try {
    return { ok: true, result: await command(api, params) };
  } catch (err) {
    if (err instanceof BadParams) return { ok: false, error: { code: "bad_params" } };
    console.warn("commands: błąd komendy", name, err?.constructor?.name ?? typeof err);
    return { ok: false, error: { code: "failed" } };
  }
}
