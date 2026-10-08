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

const JIRA = "https://wfirma.atlassian.net/browse/WF-1";
const GMAIL = "https://mail.google.com/mail/u/0/#inbox";
const CHAT = "https://mail.google.com/chat/u/0/";
const MESSENGER = "https://www.messenger.com/";
const WHATSAPP = "https://web.whatsapp.com/";
const COMMS = [GMAIL, CHAT, MESSENGER, WHATSAPP];
const MEET = "https://meet.google.com/abc-defg-hij?authuser=a@example.com";

function tab(id, windowId, index, url, extra = {}) {
  return { id, windowId, index, url, title: "", active: false, groupId: -1, lastAccessed: id, ...extra };
}

/** Z cichą konsolą: komendy wypisują ostrzeżenia przy błędach API. */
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

test("open_or_focus: pasująca karta jest aktywowana, a jej okno dostaje fokus", async () => {
  const api = fakeChrome({ tabs: [tab(7, 2, 0, `${JIRA}?x`)], lastFocusedWindow: 1, windows: [1, 2] });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: false });
  assert.deepEqual(api.callsOf("tabs.update"), [[7, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[2, { focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.create"), []);
});

test("open_or_focus: karta WF-12 nie trafia w WF-1 (nowa karta w ostatnim oknie)", async () => {
  const api = fakeChrome({ tabs: [tab(7, 1, 0, `${JIRA}2`)], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: true });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: JIRA, active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.update"), []);
});

test("open_or_focus: z dwóch pasujących kart wybiera ostatnio używaną", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, JIRA, { lastAccessed: 50 }), tab(2, 1, 1, JIRA, { lastAccessed: 90 }), tab(3, 1, 2, JIRA)],
    lastFocusedWindow: 1,
  });
  await openOrFocus(api, { url: JIRA, match: JIRA });
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
});

test("open_or_focus: przy remisie lastAccessed (albo jego braku) pierwsza karta z listy", async () => {
  const api = fakeChrome({
    tabs: [tab(4, 1, 0, JIRA, { lastAccessed: undefined }), tab(5, 1, 1, JIRA, { lastAccessed: undefined })],
    lastFocusedWindow: 1,
  });
  await openOrFocus(api, { url: JIRA, match: JIRA });
  assert.deepEqual(api.callsOf("tabs.update"), [[4, { active: true }]]);
});

test("open_or_focus: karta w trakcie ładowania pasuje po pendingUrl", async () => {
  const api = fakeChrome({ tabs: [tab(8, 1, 0, "", { pendingUrl: JIRA })], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: false });
  assert.deepEqual(api.callsOf("tabs.update"), [[8, { active: true }]]);
});

test("open_or_focus: bez match dopasowanie po pochodzeniu i ścieżce", async () => {
  const api = fakeChrome({ tabs: [tab(9, 1, 0, `${MESSENGER}t/1`)], lastFocusedWindow: 1 });
  assert.deepEqual(await openOrFocus(api, { url: `${MESSENGER}?a=1` }), { created: false });
});

test("open_or_focus: bez okien otwiera nowe okno z adresem", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await openOrFocus(api, { url: JIRA, match: JIRA }), { created: true });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: JIRA, focused: true }]]);
  assert.deepEqual(api.callsOf("tabs.create"), []);
});

test("open_or_focus: niepoprawny url albo match to bad_params, bez wywołań API kart", async () => {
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

test("meet_join: bez karty spotkania nowa karta ze znacznikiem i autojoin: true", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://meet.google.com/xyz-abcd-efg")], lastFocusedWindow: 1 });
  assert.deepEqual(await meetJoin(api, { url: MEET }), { autojoin: true });
  assert.deepEqual(api.callsOf("tabs.create"), [
    [{ windowId: 1, url: `${MEET}#deskstation-autojoin`, active: true }],
  ]);
  assert.deepEqual(api.callsOf("windows.update"), [[1, { focused: true }]]);
});

test("meet_join: otwarta karta spotkania tylko przełączona, bez zmiany adresu", async () => {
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

test("meet_join: bez okien nowe okno z adresem ze znacznikiem", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await meetJoin(api, { url: MEET }), { autojoin: true });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: `${MEET}#deskstation-autojoin`, focused: true }]]);
});

test("meet_join: niepoprawny url to bad_params", async () => {
  const api = fakeChrome({ tabs: [], lastFocusedWindow: 1, windows: [1] });
  const { value } = await quietly(() => runCommand(api, "meet_join", { url: "javascript:alert(1)" }));
  assert.deepEqual(value, { ok: false, error: { code: "bad_params" } });
});

// --- tab_group ---

const GROUP = { title: "komunikacja", color: "blue", urls: COMMS };

test("tab_group: pusty stan z jednym oknem tworzy cztery karty w jednej grupie", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://example.com/inna")], lastFocusedWindow: 1 });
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

test("tab_group: drugie wywołanie nic nie tworzy i zostawia tę samą grupę i kolejność", async () => {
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

test("tab_group: grupa z dwiema z czterech kart dokłada dwie, inne karty grupy zostają za nimi", async () => {
  const api = fakeChrome({
    tabs: [
      tab(1, 1, 0, "https://example.com/przed"),
      tab(2, 1, 1, "https://example.com/w-grupie", { groupId: 50 }),
      tab(3, 1, 2, `${MESSENGER}t/1`, { groupId: 50 }),
      tab(4, 1, 3, GMAIL, { groupId: 50 }),
    ],
    groups: [{ id: 50, windowId: 1, title: "komunikacja", color: "red" }],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 2 });
  assert.equal(api._groupsState.length, 1);
  assert.deepEqual(api._groupsState[0], { id: 50, windowId: 1, title: "komunikacja", color: "blue" });
  assert.deepEqual(urlsInGroup(api, 50), [GMAIL, CHAT, `${MESSENGER}t/1`, WHATSAPP, "https://example.com/w-grupie"]);
  assert.equal(api._tabsState.find((t) => t.id === 1).groupId, -1);
  assert.deepEqual(api.callsOf("tabs.group")[0], [{ tabIds: [4, api._tabsState.at(-2).id, 3, api._tabsState.at(-1).id], groupId: 50 }]);
});

test("tab_group: karta z innego okna jest przenoszona do grupy zamiast nowej", async () => {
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

test("tab_group: grupa komunikacja* nie jest brana za komunikacja", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, GMAIL, { groupId: 60 })],
    groups: [{ id: 60, windowId: 1, title: "komunikacja-stara", color: "red" }],
    lastFocusedWindow: 1,
  });
  await tabGroup(api, GROUP);
  const created = api.callsOf("tabs.group")[0][0];
  assert.equal("groupId" in created, false);
  assert.deepEqual(created.createProperties, { windowId: 1 });
  assert.equal(api._groupsState.find((g) => g.id === 60), undefined); // karta przejęta, stara grupa pusta
});

test("tab_group: z dwóch grup komunikacja wybiera tę w ostatnim oknie", async () => {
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

test("tab_group: bez okien nowe okno z pierwszym adresem, liczone jako nowa karta", async () => {
  const api = fakeChrome({ tabs: [] });
  assert.deepEqual(await tabGroup(api, GROUP), { created: 4 });
  assert.deepEqual(api.callsOf("windows.create"), [[{ url: GMAIL, focused: true }]]);
  const windowId = api._tabsState[0].windowId;
  for (const [props] of api.callsOf("tabs.create")) assert.equal(props.windowId, windowId);
  assert.deepEqual(urlsInGroup(api, api._groupsState[0].id), COMMS);
});

test("tab_group: zły kształt parametrów to bad_params bez wywołań API", async () => {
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

test("tab_group: kolory zgodne z chrome.tabGroups.Color", () => {
  assert.deepEqual(TAB_GROUP_COLORS, ["grey", "blue", "red", "yellow", "green", "pink", "purple", "cyan", "orange"]);
});

// --- open_tabs ---

const FB = "https://www.facebook.com/messages/";
const GMAIL_A = "https://mail.google.com/mail/u/?authuser=a@example.com";
const GMAIL_B = "https://mail.google.com/mail/u/?authuser=b@example.com";
const OPEN = {
  tabs: [{ url: FB }, { url: GMAIL_A, title: "a@example.com" }, { url: GMAIL_B, title: "b@example.com" }, { url: WHATSAPP }],
};

/** Wywołania API grup i przenoszenia kart: `open_tabs` nie robi żadnego. */
function groupingCalls(api) {
  return api.calls.filter(({ method }) => method.startsWith("tabGroups.") || method === "tabs.group" || method === "tabs.move");
}

test("open_tabs: pusty stan z jednym oknem otwiera wszystkie karty w tle, bez grupy; pierwsza aktywna", async () => {
  const api = fakeChrome({ tabs: [tab(1, 1, 0, "https://example.com/inna", { active: true })], lastFocusedWindow: 1 });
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

test("open_tabs: powtórzenie po załadowaniu kart niczego nie tworzy ani nie przestawia", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  await openTabs(api, OPEN);
  // Gmail po przekierowaniu: adres z numerem konta, e-mail konta w tytule (wielkość liter dowolna).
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

test("open_tabs: dwie karty Gmaila rozróżnia e-mail w tytule, nie lastAccessed", async () => {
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

test("open_tabs: karta pasująca adresem bez e-maila w tytule nie wystarcza", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, "https://mail.google.com/mail/u/0/#inbox", { title: "Gmail" })],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: GMAIL_A, title: "a@example.com" }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: GMAIL_A, active: false }]]);
});

test("open_tabs: ostatnio używana karta wygrywa, a jedna karta nie służy dwóm elementom", async () => {
  const api = fakeChrome({
    tabs: [tab(1, 1, 0, `${FB}t/1`, { lastAccessed: 50 }), tab(2, 1, 1, FB, { lastAccessed: 90 })],
    lastFocusedWindow: 1,
  });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }, { url: FB }, { url: FB }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: FB, active: false }]]);
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
});

test("open_tabs: karta w trakcie ładowania pasuje po pendingUrl", async () => {
  const api = fakeChrome({ tabs: [tab(8, 1, 0, "", { pendingUrl: FB })], lastFocusedWindow: 1 });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }] }), { created: 0 });
  assert.deepEqual(api.callsOf("tabs.update"), [[8, { active: true }]]);
});

test("open_tabs: karta w innym oknie i w grupie zostaje tam, gdzie jest", async () => {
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

test("open_tabs: istniejąca karta pierwszego elementu w innym oknie dostaje fokus tego okna", async () => {
  const api = fakeChrome({ tabs: [tab(2, 2, 0, FB)], windows: [1, 2], lastFocusedWindow: 1 });
  assert.deepEqual(await openTabs(api, { tabs: [{ url: FB }, { url: WHATSAPP }] }), { created: 1 });
  assert.deepEqual(api.callsOf("tabs.create"), [[{ windowId: 1, url: WHATSAPP, active: false }]]);
  assert.deepEqual(api.callsOf("tabs.update"), [[2, { active: true }]]);
  assert.deepEqual(api.callsOf("windows.update"), [[2, { focused: true }]]);
});

test("open_tabs: bez okien nowe okno z pierwszą brakującą kartą, reszta do niego w tle", async () => {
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

test("open_tabs: zły kształt parametrów to bad_params bez wywołań API", async () => {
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

test("open_tabs: tytuł z 200 znaków i 20 kart przechodzą", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  const tabs = Array.from({ length: 20 }, (_, i) => ({ url: `https://example.com/${i}` }));
  tabs[0].title = "x".repeat(200);
  assert.deepEqual(await runCommand(api, "open_tabs", { tabs }), { ok: true, result: { created: 20 } });
});

// --- runCommand ---

test("runCommand: znane komendy zwracają ok z wynikiem", async () => {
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

test("runCommand: nieznana nazwa (także z prototypu) to unknown_command", async () => {
  const api = fakeChrome({ tabs: [] });
  for (const name of ["nieznana", "toString", "__proto__", "constructor"]) {
    assert.deepEqual(await runCommand(api, name, {}), { ok: false, error: { code: "unknown_command" } });
  }
});

test("runCommand: parametry niebędące obiektem to bad_params", async () => {
  const api = fakeChrome({ tabs: [] });
  for (const params of [null, [], "x", 1]) {
    const { value } = await quietly(() => runCommand(api, "open_or_focus", params));
    assert.deepEqual(value, { ok: false, error: { code: "bad_params" } });
  }
});

test("runCommand: wyjątek API Chrome to failed, w konsoli tylko nazwa komendy i klasa błędu", async () => {
  const api = fakeChrome({ tabs: [], windows: [1], lastFocusedWindow: 1 });
  api.tabs.query = async () => {
    throw new TypeError(`SEKRET ${JIRA}`);
  };
  const { value, logs } = await quietly(() => runCommand(api, "open_or_focus", { url: JIRA, match: JIRA }));
  assert.deepEqual(value, { ok: false, error: { code: "failed" } });
  const printed = JSON.stringify(logs);
  assert.equal(printed.includes("SEKRET"), false);
  assert.equal(printed.includes("atlassian"), false);
  assert.match(printed, /open_or_focus/);
  assert.match(printed, /TypeError/);
});
