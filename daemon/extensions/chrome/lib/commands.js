// Commands from the daemon executed in the service worker (spec §8.1): `open_or_focus`,
// `meet_join`, `tab_group`, `open_tabs`. No global `chrome` — the API is passed in `api`.
// At most the command name and the error class name go to the console (no URLs).

import { defaultMatch, isWebUrl, tabMatches, withMarker } from "./urls.js";

export const TAB_GROUP_COLORS = ["grey", "blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"];

const TITLE_MAX = 64;
const URLS_MAX = 20;
const TABS_MAX = 20;
const TAB_TITLE_MAX = 200;

/** Wrong shape of the command parameters (code `bad_params`). */
class BadParams extends Error {}

function ensure(condition) {
  if (!condition) throw new BadParams();
}

/** ID of the last focused normal window, or `null` when there is none. */
async function lastWindowId(api) {
  try {
    const win = await api.windows.getLastFocused({ windowTypes: ["normal"] });
    return Number.isInteger(win?.id) ? win.id : null;
  } catch {
    return null;
  }
}

/** Of the tabs matching `match`, the one with the largest `lastAccessed` (tie: first in the list). */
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

/** New active tab in the last window, or a new window when there is none. */
async function openTab(api, url) {
  const windowId = await lastWindowId(api);
  if (windowId === null) {
    await api.windows.create({ url, focused: true });
    return;
  }
  await api.tabs.create({ windowId, url, active: true });
  await api.windows.update(windowId, { focused: true });
}

/** `open_or_focus {url, match}` → `{created}`; without `match`, matching is by origin and path. */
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
 * `meet_join {url}` → `{autojoin}` (decision 4). An already open tab of this meeting is only
 * switched to, without changing its URL (an ongoing call is not reloaded).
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
 * `tab_group {title, color, urls}` → `{created}` (decision 13). The group is found by exact title
 * (if several, the one in the last window); tabs matching the URLs are taken over, also from other windows;
 * missing ones are added; tabs from `urls` go at the start of the group in `urls` order, other group tabs
 * after them. Idempotent.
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

/** Whether the tab title contains `title`, case-insensitively (without `title` always true). */
function titleMatches(tab, title) {
  if (title === undefined) return true;
  return typeof tab.title === "string" && tab.title.toLowerCase().includes(title.toLowerCase());
}

/**
 * `open_tabs {tabs: [{url, title?}]}` → `{created}` (macro step `browser.tabs`). Tabs without a group,
 * in order: a tab matching the URL (and with `title` in its title, if given), not used by
 * earlier items, stays where it is (of several, the one with the largest `lastAccessed`);
 * a missing one becomes a new background tab in the last window (with no windows: a new window, which
 * also receives the following ones). At the end the first item's tab becomes active and its window gets focus.
 * Idempotent.
 */
export async function openTabs(api, params) {
  checkTabsParams(params);
  const tabs = await api.tabs.query({});
  const used = new Set();
  let windowId; // checked only at the first missing tab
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
 * Runs command `name` with parameters `params` on `api` (a chrome fake in tests).
 * Returns `{ok: true, result}` or `{ok: false, error: {code}}` with code `unknown_command`,
 * `bad_params` or `failed`.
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
    console.warn("commands: command error", name, err?.constructor?.name ?? typeof err);
    return { ok: false, error: { code: "failed" } };
  }
}
