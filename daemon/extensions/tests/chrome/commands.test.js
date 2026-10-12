import test from "node:test";
import assert from "node:assert/strict";

import {
  TAB_GROUP_COLORS,
  meetJoin,
  openOrFocus,
  openTabs,
  runCommand,
  tabGroup,
} from "../../chrome/lib/commands.js";
import { fakeChrome } from "./fakes.js";

const JIRA = "https://demo.atlassian.net/browse/DEMO-1";
const GMAIL = "https://mail.google.com/mail/u/0/#inbox";
const CHAT = "https://mail.google.com/chat/u/0/";
const MESSENGER = "https://www.messenger.com/";
const WHATSAPP = "https://web.whatsapp.com/";
const COMMS = [GMAIL, CHAT, MESSENGER, WHATSAPP];
const MEET = "https://meet.google.com/abc-defg-hij?authuser=a@example.com";

function tab(id, windowId, index, url, extra = {}) {
  return { id, windowId, index, url, title: "", active: false, groupId: -1, lastAccessed: id, ...extra };
}

/** With a silent console: commands print warnings on API errors. */
async function quietly(fn) {
  const warn = console.warn;
  const logs = [];
  console.warn = (...args) => logs.push(args);
  try {
    return { value: await fn(), logs };
  } finally {
    console.warn = warn;
  }
}

function urlsInGroup(api, groupId) {
  return api._tabsState
    .filter((t) => t.groupId === groupId)
    .sort((a, b) => a.windowId - b.windowId || a.index - b.index)
    .map((t) => t.url);
}

// --- open_or_focus ---

test("open_or_focus: a matching tab is activated and its window gets focus", async () => {
  const api = fakeChrome({ tabs: [tab(7, 2, 0, `${JIRA}?x`)], lastFocusedWindow: 1, windows: [1, 2] });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: false });
  assert.deepEqual(api.callsOf("tabs.update"), [[7, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[2, { focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.create"), []);
});

test("open_or_focus: a DEMO-12 tab does not match DEMO-1 (new tab in the last window)", async () => {
  const api = fakeChrome({ tabs: [tab(7, 1, 0, `${JIRA}2`)], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: true });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: JIRA, active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.update"), []);
});

test("open_or_focus: of two matching tabs picks the most recently used", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, JIRA, { lastAccessed: 50 }), tab(2, 1, 1, JIRA, { lastAccessed: 90 }), tab(3, 1, 2, JIRA)],
    lastFocusedWindow: 1,
  });
  await openOrFocus(api, { url: JIRA, match: JIRA });
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
});

test("open_or_focus: on a lastAccessed tie (or its absence) the first tab in the list", async () => {
  const api = fakeChrome({
    tabs: [tab(4, 1, 0, JIRA, { lastAccessed: undefined }), tab(5, 1, 1, JIRA, { lastAccessed: undefined })],
    lastFocusedWindow: 1,
  });
  await openOrFocus(api, { url: JIRA, match: JIRA });
  assert.deepEqual(api.callsOf("tabs.update"), [[4, { active: true }]]);
});

test("open_or_focus: a loading tab matches by pendingUrl", async () => {
  const api = fakeChrome({ tabs: [tab(8, 1, 0, "", { pendingUrl: JIRA })], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: false });
  assert.deepEqual(api.callsOf("tabs.update"), [[8, { active: true }]]);
});

test("open_or_focus: without match, matching is by origin and path", async () => {
  const api = fakeChrome({ tabs: [tab(9, 1, 0, `${MESSENGER}t/1`)], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: `${MESSENGER}?a=1` }), { created: false });
});

test("open_or_focus: with no windows opens a new window with the URL", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: true });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: JIRA, focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.create"), []);
});

test("open_or_focus: an invalid url or match is bad_params, with no tab API calls", async () => {
  for (const params of [
    { url: "javascript:alert(1)" },
    { url: "--renderer-cmd-prefix=x" },
    { url: JIRA, match: "file:///etc/passwd" },
    { url: 5 },
    {},
  ]) {
    const api = fakeChrome({ tabs: [], lastFocusedWindow: 1, windows: [1] });
    const { value } = await quietly(() => runCommand(api, "open_or_focus", params));
    assert.deepEqual(value, { ok: false, error: { code: "bad_params" } }, JSON.stringify(params));
    assert.deepEqual(api.calls, []);
  }
});

// --- meet_join ---

test("meet_join: without a meeting tab, a new tab with the marker and autojoin: true", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://meet.google.com/xyz-abcd-efg")], lastFocusedWindow: 1 });
  assert.deepEqual(await meetJoin(api, { url: MEET }), { autojoin: true });
  assert.deepEqual(api.callsOf("tabs.create"), [
    [{ windowId: 1, url: `${MEET}#zerknij-autojoin`, active: true }],
  ]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
});

test("meet_join: an open meeting tab is only switched to, without changing the URL", async () => {
  const api = fakeChrome({
    tabs: [tab(3, 2, 0, "https://meet.google.com/abc-defg-hij?authuser=0")],
    lastFocusedWindow: 1,
    windows: [1, 2],
  });
  assert.deepEqual(await meetJoin(api, { url: MEET }), { autojoin: false });
  for (const [, props] of api.callsOf("tabs.update")) assert.equal("url" in props, false);
  assert.deepEqual(api.callsOf("tabs.update"), [[3, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[2, { focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.create"), []);
});

test("meet_join: with no windows, a new window with the marked URL", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await meetJoin(api, { url: MEET }), { autojoin: true });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: `${MEET}#zerknij-autojoin`, focused: true }]]);
});

test("meet_join: an invalid url is bad_params", async () => {
  const api = fakeChrome({ tabs: [], lastFocusedWindow: 1, windows: [1] });
  const { value } = await quietly(() => runCommand(api, "meet_join", { url: "javascript:alert(1)" }));
  assert.deepEqual(value, { ok: false, error: { code: "bad_params" } });
});

// --- tab_group ---

const GROUP = { title: "komunikacja", color: "blue", urls: COMMS };

test("tab_group: an empty state with one window creates four tabs in one group", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://example.com/other")], lastFocusedWindow: 1 });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 4 });
  assert.equal(api._groupsState.length, 1);
  const [group] = api._groupsState;
  assert.deepEqual({ title: group.title, color: group.color, windowId: group.windowId }, {
    title: "komunikacja",
    color: "blue",
    windowId: 1,
  });
  assert.deepEqual(urlsInGroup(api, group.id), COMMS);
  for (const [props] of api.callsOf("tabs.create")) assert.equal(props.active, false);
  const gmail = api._tabsState.find((t) => t.url === GMAIL);
  assert.equal(gmail.active, true);
  assert.deepEqual(api.callsOf("tabs.update").at(-1), [gmail.id, { active: true }]);
  assert.deepEqual(api.callsOf("windows.update").at(-1), [1, { focused: true }]);
  assert.deepEqual(api.callsOf("tabGroups.query"), [[{}]]);
});

test("tab_group: a second call creates nothing and keeps the same group and order", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  await tabGroup(api, GROUP);
  const groupId = api._groupsState[0].id;
  const tabIds = api._tabsState.map((t) => t.id);
  assert.deepEqual(await tabGroup(api, GROUP), { created: 0 });
  assert.equal(api._groupsState.length, 1);
  assert.equal(api._groupsState[0].id, groupId);
  assert.deepEqual(urlsInGroup(api, groupId), COMMS);
  assert.deepEqual(api._tabsState.map((t) => t.id), tabIds);
});

test("tab_group: a group with two of the four tabs adds two, other group tabs stay after them", async () => {
  const api = fakeChrome({
    tabs: [
      tab(1, 1, 0, "https://example.com/before"),
      tab(2, 1, 1, "https://example.com/in-group", { groupId: 50 }),
      tab(3, 1, 2, `${MESSENGER}t/1`, { groupId: 50 }),
      tab(4, 1, 3, GMAIL, { groupId: 50 }),
    ],
    groups: [{ id: 50, windowId: 1, title: "komunikacja", color: "red" }],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 2 });
  assert.equal(api._groupsState.length, 1);
  assert.deepEqual(api._groupsState[0], { id: 50, windowId: 1, title: "komunikacja", color: "blue" });
  assert.deepEqual(urlsInGroup(api, 50), [GMAIL, CHAT, `${MESSENGER}t/1`, WHATSAPP, "https://example.com/in-group"]);
  assert.equal(api._tabsState.find((t) => t.id === 1).groupId, -1);
  assert.deepEqual(api.callsOf("tabs.group")[0], [{ tabIds: [4, api._tabsState.at(-2).id, 3, api._tabsState.at(-1).id], groupId: 50 }]);
});

test("tab_group: a tab from another window is moved into the group instead of a new one", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, GMAIL), tab(2, 2, 0, MESSENGER)],
    windows: [1, 2],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 2 });
  assert.deepEqual(api.callsOf("tabs.move")[0], [2, { windowId: 1, index: -1 }]);
  const moved = api._tabsState.find((t) => t.id === 2);
  assert.equal(moved.windowId, 1);
  assert.deepEqual(urlsInGroup(api, api._groupsState[0].id), COMMS);
});

test("tab_group: a group komunikacja* is not mistaken for komunikacja", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, GMAIL, { groupId: 60 })],
    groups: [{ id: 60, windowId: 1, title: "komunikacja-stara", color: "red" }],
    lastFocusedWindow: 1,
  });
  await tabGroup(api, GROUP);
  const created = api.callsOf("tabs.group")[0][0];
  assert.equal("groupId" in created, false);
  assert.deepEqual(created.createProperties, { windowId: 1 });
  assert.equal(api._groupsState.find((g) => g.id === 60), undefined); // tab taken over, old group empty
});

test("tab_group: of two komunikacja groups picks the one in the last window", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, "https://example.com/a", { groupId: 70 }), tab(2, 2, 0, "https://example.com/b", { groupId: 71 })],
    groups: [
      { id: 70, windowId: 1, title: "komunikacja", color: "red" },
      { id: 71, windowId: 2, title: "komunikacja", color: "red" },
    ],
    windows: [1, 2],
    lastFocusedWindow: 2,
  });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 4 });
  assert.equal(api.callsOf("tabs.group")[0][0].groupId, 71);
  for (const [props] of api.callsOf("tabs.create")) assert.equal(props.windowId, 2);
  assert.deepEqual(api.callsOf("windows.update").at(-1), [2, { focused: true }]);
});

test("tab_group: with no windows, a new window with the first URL, counted as a new tab", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 4 });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: GMAIL, focused: true }]]);
  const windowId = api._tabsState[0].windowId;
  for (const [props] of api.callsOf("tabs.create")) assert.equal(props.windowId, windowId);
  assert.deepEqual(urlsInGroup(api, api._groupsState[0].id), COMMS);
});

test("tab_group: a wrong parameter shape is bad_params with no API calls", async () => {
  const cases = [
    { ...GROUP, color: "black" },
    { ...GROUP, title: "" },
    { ...GROUP, title: "x".repeat(65) },
    { ...GROUP, title: 5 },
    { ...GROUP, urls: [] },
    { ...GROUP, urls: Array.from({ length: 21 }, (_, i) => `https://example.com/${i}`) },
    { ...GROUP, urls: [GMAIL, "javascript:alert(1)"] },
    { ...GROUP, urls: GMAIL },
  ];
  for (const params of cases) {
    const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
    const { value } = await quietly(() => runCommand(api, "tab_group", params));
    assert.deepEqual(value, { ok: false, error: { code: "bad_params" } }, JSON.stringify(params).slice(0, 80));
    assert.deepEqual(api.calls, []);
  }
});

test("tab_group: colors match chrome.tabGroups.Color", () => {
  assert.deepEqual(TAB_GROUP_COLORS, ["grey", "blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"]);
});

// --- open_tabs ---

const FB = "https://www.facebook.com/messages/";
const GMAIL_A = "https://mail.google.com/mail/u/?authuser=a@example.com";
const GMAIL_B = "https://mail.google.com/mail/u/?authuser=b@example.com";
const OPEN = {
  tabs: [{ url: FB }, { url: GMAIL_A, title: "a@example.com" }, { url: GMAIL_B, title: "b@example.com" }, { url: WHATSAPP }],
};

/** Group API and tab move calls: `open_tabs` makes none. */
function groupingCalls(api) {
  return api.calls.filter(({ method }) => method.startsWith("tabGroups.") || method === "tabs.group" || method === "tabs.move");
}

test("open_tabs: an empty state with one window opens all tabs in the background, no group; the first one active", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://example.com/other", { active: true })], lastFocusedWindow: 1 });
  assert.deepEqual(await openTabs(api, OPEN), { created: 4 });
  assert.deepEqual(
    api.callsOf("tabs.create"),
    OPEN.tabs.map(({ url }) => [{ windowId: 1, url, active: false }]),
  );
  assert.deepEqual(groupingCalls(api), []);
  for (const t of api._tabsState) assert.equal(t.groupId, -1);
  const fb = api._tabsState.find((t) => t.url === FB);
  assert.equal(fb.active, true);
  assert.deepEqual(api.callsOf("tabs.update"), [[fb.id, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
});

test("open_tabs: a repeat after the tabs have loaded creates and moves nothing", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  await openTabs(api, OPEN);
  // Gmail after a redirect: URL with the account number, account e-mail in the title (any letter case).
  const a = api._tabsState.find((t) => t.url === GMAIL_A);
  Object.assign(a, { url: "https://mail.google.com/mail/u/0/#inbox", title: "Odebrane (3) - a@example.com - Poczta" });
  const b = api._tabsState.find((t) => t.url === GMAIL_B);
  Object.assign(b, { url: "https://mail.google.com/mail/u/1/#inbox", title: "Inbox - B@Example.com - Gmail" });
  const before = api._tabsState.map(({ id, windowId, index }) => ({ id, windowId, index }));
  api.calls.length = 0;
  assert.deepEqual(await openTabs(api, OPEN), { created: 0 });
  assert.deepEqual(api.callsOf("tabs.create"), []);
  assert.deepEqual(api.callsOf("windows.create"), []);
  assert.deepEqual(groupingCalls(api), []);
  assert.deepEqual(api._tabsState.map(({ id, windowId, index }) => ({ id, windowId, index })), before);
  const fb = api._tabsState.find((t) => t.url === FB);
  assert.deepEqual(api.callsOf("tabs.update"), [[fb.id, { active: true }]]);
});

test("open_tabs: two Gmail tabs are told apart by the e-mail in the title, not lastAccessed", async () => {
  const api = fakeChrome({
    tabs: [
      tab(1, 1, 0, "https://mail.google.com/mail/u/0/#inbox", { title: "Odebrane - a@example.com - Poczta", lastAccessed: 10 }),
      tab(2, 1, 1, "https://mail.google.com/mail/u/1/#inbox", { title: "Inbox - b@example.com - Gmail", lastAccessed: 90 }),
    ],
    lastFocusedWindow: 1,
  });
  const params = { tabs: [{ url: GMAIL_A, title: "A@EXAMPLE.COM" }, { url: GMAIL_B, title: "b@example.com" }] };
  assert.deepEqual(await openTabs(api, params), { created: 0 });
  assert.deepEqual(api.callsOf("tabs.update"), [[1, { active: true }]]);
});

test("open_tabs: a tab matching by URL without the e-mail in the title is not enough", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, "https://mail.google.com/mail/u/0/#inbox", { title: "Gmail" })],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: GMAIL_A, title: "a@example.com" }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: GMAIL_A, active: false }]]);
});

test("open_tabs: the most recently used tab wins, and one tab does not serve two items", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, `${FB}t/1`, { lastAccessed: 50 }), tab(2, 1, 1, FB, { lastAccessed: 90 })],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }, { url: FB }, { url: FB }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: FB, active: false }]]);
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
});

test("open_tabs: a loading tab matches by pendingUrl", async () => {
  const api = fakeChrome({ tabs: [tab(8, 1, 0, "", { pendingUrl: FB })], lastFocusedWindow: 1 });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }] }), { created: 0 });
  assert.deepEqual(api.callsOf("tabs.update"), [[8, { active: true }]]);
});

test("open_tabs: a tab in another window and in a group stays where it is", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, "https://example.com/a"), tab(2, 2, 0, `${FB}t/1`, { groupId: 50 })],
    groups: [{ id: 50, windowId: 2, title: "komunikacja", color: "blue" }],
    windows: [1, 2],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: WHATSAPP }, { url: FB }] }), { created: 1 });
  assert.deepEqual(groupingCalls(api), []);
  const fb = api._tabsState.find((t) => t.id === 2);
  assert.deepEqual({ windowId: fb.windowId, groupId: fb.groupId, index: fb.index }, { windowId: 2, groupId: 50, index: 0 });
  const whatsapp = api._tabsState.find((t) => t.url === WHATSAPP);
  assert.equal(whatsapp.windowId, 1);
  assert.deepEqual(api.callsOf("tabs.update"), [[whatsapp.id, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
});

test("open_tabs: an existing tab of the first item in another window gets that window's focus", async () => {
  const api = fakeChrome({ tabs: [tab(2, 2, 0, FB)], windows: [1, 2], lastFocusedWindow: 1 });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }, { url: WHATSAPP }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: WHATSAPP, active: false }]]);
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[2, { focused: true }]]);
});

test("open_tabs: with no windows, a new window with the first missing tab, the rest go into it in the background", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await openTabs(api, OPEN), { created: 4 });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: FB, focused: true }]]);
  const windowId = api._tabsState[0].windowId;
  assert.deepEqual(
    api.callsOf("tabs.create"),
    OPEN.tabs.slice(1).map(({ url }) => [{ windowId, url, active: false }]),
  );
  assert.deepEqual(api.callsOf("windows.update").at(-1), [windowId, { focused: true }]);
  assert.deepEqual(groupingCalls(api), []);
});

test("open_tabs: a wrong parameter shape is bad_params with no API calls", async () => {
  const cases = [
    {},
    { tabs: [] },
    { tabs: { url: FB } },
    { tabs: [FB] },
    { tabs: [null] },
    { tabs: [[FB]] },
    { tabs: [{ url: "javascript:alert(1)" }] },
    { tabs: [{ url: "--renderer-cmd-prefix=x" }] },
    { tabs: [{ title: "a@example.com" }] },
    { tabs: [{ url: FB, title: "" }] },
    { tabs: [{ url: FB, title: "x".repeat(201) }] },
    { tabs: [{ url: FB, title: 5 }] },
    { tabs: [{ url: FB, title: null }] },
    { tabs: Array.from({ length: 21 }, (_, i) => ({ url: `https://example.com/${i}` })) },
  ];
  for (const params of cases) {
    const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
    const { value } = await quietly(() => runCommand(api, "open_tabs", params));
    assert.deepEqual(value, { ok: false, error: { code: "bad_params" } }, JSON.stringify(params).slice(0, 80));
    assert.deepEqual(api.calls, []);
  }
});

test("open_tabs: a 200-character title and 20 tabs pass", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  const tabs = Array.from({ length: 20 }, (_, i) => ({ url: `https://example.com/${i}` }));
  tabs[0].title = "x".repeat(200);
  assert.deepEqual(await runCommand(api, "open_tabs", { tabs }), { ok: true, result: { created: 20 } });
});

// --- runCommand ---

test("runCommand: known commands return ok with a result", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  assert.deepEqual(await runCommand(api, "open_or_focus", { url: JIRA, match: JIRA }), {
    ok: true,
    result: { created: true },
  });
  assert.deepEqual(await runCommand(api, "meet_join", { url: MEET }), { ok: true, result: { autojoin: true } });
  assert.deepEqual(await runCommand(api, "tab_group", GROUP), { ok: true, result: { created: 4 } });
  assert.deepEqual(await runCommand(api, "open_tabs", { tabs: [{ url: JIRA }, { url: FB }] }), {
    ok: true,
    result: { created: 1 },
  });
});

test("runCommand: an unknown name (also from the prototype) is unknown_command", async () => {
  const api = fakeChrome({ tabs: [] });
  for (const name of ["nieznana", "toString", "__proto__", "constructor"]) {
    assert.deepEqual(await runCommand(api, name, {}), { ok: false, error: { code: "unknown_command" } });
  }
});

test("runCommand: non-object parameters are bad_params", async () => {
  const api = fakeChrome({ tabs: [] });
  for (const params of [null, [], "x", 1]) {
    const { value } = await quietly(() => runCommand(api, "open_or_focus", params));
    assert.deepEqual(value, { ok: false, error: { code: "bad_params" } });
  }
});

test("runCommand: a Chrome API exception is failed, only the command name and error class go to the console", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  api.tabs.query = async () => {
    throw new TypeError(`SECRET ${JIRA}`);
  };
  const { value, logs } = await quietly(() => runCommand(api, "open_or_focus", { url: JIRA, match: JIRA }));
  assert.deepEqual(value, { ok: false, error: { code: "failed" } });
  const printed = JSON.stringify(logs);
  assert.equal(printed.includes("SECRET"), false);
  assert.equal(printed.includes("atlassian"), false);
  assert.match(printed, /open_or_focus/);
  assert.match(printed, /TypeError/);
});
