import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

import { FakeTimers } from "./fakes.js";

// lib/meet_logic.js is a classic script (decision 9): we run it in an empty vm context,
// like a content script, and take ZerknijMeet from that context.
const SOURCE = readFileSync(new URL("../../chrome/lib/meet_logic.js", import.meta.url), "utf8");
const context = vm.createContext({});
vm.runInContext(SOURCE, context, { filename: "meet_logic.js" });
const M = context.ZerknijMeet;

/** Objects from the vm context come from another realm: we compare via JSON. */
const plain = (value) => JSON.parse(JSON.stringify(value));

const fixture = (name) =>
  JSON.parse(readFileSync(new URL(`../../../tests/fixtures/chrome/${name}`, import.meta.url), "utf8"));

/** Element descriptions from the recording in the shape the content script's DOM layer produces. */
const fromRecording = (elements) =>
  elements.map((e) => ({ text: e.text, ariaLabel: e.aria_label, muted: e.muted, disabled: e.disabled }));

const button = (text, extra = {}) => ({ text, ariaLabel: null, muted: null, disabled: false, ...extra });
const mic = (muted) => ({
  text: "mic",
  ariaLabel: muted === "true" ? "Włącz mikrofon" : "Wyłącz mikrofon",
  muted,
  disabled: false,
});
const camera = (muted) => ({
  text: "videocam",
  ariaLabel: muted === "true" ? "Włącz kamerę" : "Wyłącz kamerę",
  muted,
  disabled: false,
});

test("module constants", () => {
  assert.equal(M.MARKER, "#zerknij-autojoin");
  assert.equal(M.AUTOJOIN_WAIT_MS, 20000);
  assert.equal(M.POLL_MS, 250);
  assert.equal(M.TOGGLE_CONFIRM_MS, 2000);
  assert.deepEqual(plain(M.JOIN_TEXTS), [
    "Dołącz teraz",
    "Join now",
    "Poproś o dołączenie",
    "Ask to join",
    "Chcę dołączyć",
    "Dołącz",
  ]);
  assert.deepEqual(plain(M.REASONS), {
    noPrejoin: "no_prejoin",
    noJoinButton: "no_join_button",
    toggleFailed: "toggle_failed",
  });
  assert.ok(Object.isFrozen(M));
});

test("normalizeText collapses whitespace, including non-breaking space", () => {
  assert.equal(M.normalizeText("  Dołącz   teraz "), "Dołącz teraz");
  assert.equal(M.normalizeText("Dołącz teraz\n"), "Dołącz teraz");
  assert.equal(M.normalizeText(null), "");
  assert.equal(M.normalizeText(undefined), "");
});

test("findJoinButton: exact text or aria-label from the list", () => {
  assert.equal(M.findJoinButton([button("x"), button("Dołącz teraz")]), 1);
  assert.equal(M.findJoinButton([button(""), button("", { ariaLabel: "Ask to join" })]), 1);
  assert.equal(M.findJoinButton([button(" Chcę  dołączyć ")]), 0);
  assert.equal(M.findJoinButton([button("Join now")]), 0);
  assert.equal(M.findJoinButton([button("Poproś o dołączenie")]), 0);
  assert.equal(M.findJoinButton([button(" Dołącz ")]), 0);
});

test("findJoinButton: no partial matching", () => {
  assert.equal(
    M.findJoinButton([
      button("Inne sposoby dołączenia"),
      button("Join by phone"),
      button("Przełącz tutaj"),
      button("Switch here"),
      button("Dołącz teraz przez telefon"),
      button("Dołącz przez telefon"),
      button("Dołączono"),
    ]),
    -1,
  );
  assert.equal(M.findJoinButton([]), -1);
});

test("findJoinButton: skips a disabled button", () => {
  assert.equal(
    M.findJoinButton([button("Dołącz teraz", { disabled: true }), button("x"), button("Dołącz teraz")]),
    2,
  );
  assert.equal(M.findJoinButton([button("Ask to join", { disabled: true })]), -1);
});

test("readToggles and plannedClicks", () => {
  const off = { microphone: false, camera: false };
  const on = { microphone: true, camera: true };

  const t1 = M.readToggles([button("x"), mic("false"), camera("true")]);
  assert.deepEqual(plain(t1), { mic: { index: 1, muted: false }, camera: { index: 2, muted: true } });
  assert.deepEqual(plain(M.plannedClicks(t1, off)), ["mic"]);

  const t2 = M.readToggles([mic("true"), camera("true")]);
  assert.deepEqual(plain(M.plannedClicks(t2, off)), []);
  assert.deepEqual(plain(M.plannedClicks(t2, on)), ["mic", "camera"]);
});

test("readToggles: without data-is-muted a toggle is not recognized (Review Focus 4)", () => {
  const toggles = M.readToggles([
    mic("true"),
    { text: "videocam", ariaLabel: "Wyłącz kamerę", muted: null, disabled: false },
    { text: "", ariaLabel: "Kamera: domyślna", muted: "", disabled: false },
  ]);
  assert.deepEqual(plain(toggles), { mic: { index: 0, muted: true }, camera: null });
  assert.deepEqual(plain(M.readToggles([])), { mic: null, camera: null });
});

test("readToggles: state inconsistent with the label → toggle not recognized (decision 21)", () => {
  const bad = (ariaLabel, muted) => ({ text: "", ariaLabel, muted, disabled: false });
  for (const elements of [
    [bad("Włącz mikrofon", "false"), camera("true")],
    [bad("Wyłącz mikrofon", "true"), camera("true")],
    [bad("Microphone problem. Show more info", "false"), camera("true")],
    [bad("Mikrofon", "true"), camera("true")],
  ]) {
    const toggles = M.readToggles(elements);
    assert.equal(toggles.mic, null);
    assert.deepEqual(plain(toggles.camera), { index: 1, muted: true });
  }
  // the first candidate is inconsistent: no searching further
  assert.equal(M.readToggles([bad("Włącz mikrofon", "false"), mic("true")]).mic, null);
  assert.deepEqual(plain(M.readToggles([bad("Turn off microphone", "false")]).mic), { index: 0, muted: false });
  assert.deepEqual(plain(M.readToggles([bad("Turn on camera", "true")]).camera), { index: 0, muted: true });
});

// --- runAutojoin state machine ---

function harness({ elements, settings = { microphone: false, camera: false }, onClick } = {}) {
  const timers = new FakeTimers();
  const state = { elements: elements ?? [], clicks: [], results: [] };
  const loadSettings =
    typeof settings === "function" ? settings : () => Promise.resolve(settings);
  const done = M.runAutojoin({
    describe: () => state.elements.map((e) => ({ ...e })),
    click: (index) => {
      state.clicks.push(index);
      if (onClick) onClick(index, state);
    },
    loadSettings,
    timers: { setTimeout: (fn, ms) => timers.setTimeout(fn, ms), clearTimeout: (id) => timers.clearTimeout(id) },
    finish: (kind, reason) => state.results.push(reason === undefined ? [kind] : [kind, reason]),
  });
  return { timers, state, done };
}

const flush = () => new Promise((resolve) => setImmediate(resolve));

/** Advances time in POLL_MS steps, handling microtasks after each step. */
async function run(h, ms) {
  await flush();
  for (let elapsed = 0; elapsed < ms; elapsed += M.POLL_MS) {
    h.timers.advance(M.POLL_MS);
    await flush();
  }
}

/** Clicking a toggle changes its state (as in the recording). */
function toggleOnClick(index, state) {
  const el = state.elements[index];
  if (el.muted === "true" || el.muted === "false") {
    const muted = el.muted === "true" ? "false" : "true";
    state.elements[index] = el.ariaLabel.includes("mikrofon") ? mic(muted) : camera(muted);
  }
}

test("runAutojoin: the correct flow clicks the planned toggles, then join", async () => {
  const h = harness({
    elements: [mic("false"), camera("false"), button("Dołącz teraz")],
    onClick: toggleOnClick,
  });
  await run(h, 5000);
  assert.deepEqual(h.state.clicks, [0, 1, 2]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
  await run(h, 30000);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
  assert.equal(h.timers.timeoutCount, 0);
  await h.done;
});

test("runAutojoin: the button appears later, settings match, join right away", async () => {
  const h = harness({ elements: [], settings: { microphone: false, camera: true } });
  await run(h, 3000);
  assert.deepEqual(h.state.results, []);
  h.state.elements = [mic("true"), camera("false"), button("", { ariaLabel: "Join now" })];
  await run(h, 1000);
  assert.deepEqual(h.state.clicks, [2]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
});

test("runAutojoin: toggle state unchanged after a click → toggle_failed without joining (Review Focus 4)", async () => {
  const h = harness({ elements: [mic("false"), camera("true"), button("Dołącz teraz")] });
  await run(h, M.TOGGLE_CONFIRM_MS - M.POLL_MS);
  assert.deepEqual(h.state.clicks, [0]);
  assert.deepEqual(h.state.results, []);
  await run(h, 2 * M.POLL_MS);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
  await run(h, 30000);
  assert.deepEqual(h.state.clicks, [0]);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: state inconsistent with the label → toggle_failed without any click (decision 21)", async () => {
  const h = harness({
    elements: [
      { text: "mic", ariaLabel: "Microphone problem. Show more info", muted: "false", disabled: false },
      camera("true"),
      button("Dołącz teraz"),
    ],
  });
  await run(h, 5000);
  assert.deepEqual(h.state.results, []); // the toggles may appear later
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: toggles recognized later than the join button → waiting, then join", async () => {
  const h = harness({
    elements: [
      { text: "mic", ariaLabel: "Microphone problem. Show more info", muted: "false", disabled: false },
      button("Dołącz"),
    ],
    settings: { microphone: true, camera: true },
    onClick: toggleOnClick,
  });
  await run(h, 3000);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, []);
  h.state.elements = [mic("true"), camera("true"), button("Dołącz")];
  await run(h, 5000);
  assert.deepEqual(h.state.clicks, [0, 1, 2]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
});

test("runAutojoin: no camera → toggle_failed without any click", async () => {
  const h = harness({ elements: [mic("true"), button("Dołącz teraz")] });
  await run(h, 1000);
  assert.deepEqual(h.state.results, []); // the toggles may appear later
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: a toggle returned to the wrong state before joining → toggle_failed", async () => {
  let sideEffects = 0;
  const h = harness({
    elements: [mic("true"), camera("false"), button("Dołącz teraz")],
    onClick: (index, state) => {
      toggleOnClick(index, state);
      if (index === 1) {
        // after the camera is confirmed, the page turns the microphone on by itself
        sideEffects += 1;
        state.elements[0] = mic("false");
      }
    },
  });
  await run(h, 5000);
  assert.equal(sideEffects, 1);
  assert.deepEqual(h.state.clicks, [1]);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: no button for AUTOJOIN_WAIT_MS", async () => {
  const withToggles = harness({ elements: [mic("true"), camera("true"), button("Ask to join", { disabled: true })] });
  await run(withToggles, M.AUTOJOIN_WAIT_MS - M.POLL_MS);
  assert.deepEqual(withToggles.state.results, []);
  await run(withToggles, 2 * M.POLL_MS);
  assert.deepEqual(withToggles.state.results, [["meet_autojoin_failed", "no_join_button"]]);
  assert.deepEqual(withToggles.state.clicks, []);

  const empty = harness({ elements: [button("Zaloguj się")] });
  await run(empty, M.AUTOJOIN_WAIT_MS + M.POLL_MS);
  assert.deepEqual(empty.state.results, [["meet_autojoin_failed", "no_prejoin"]]);
  assert.deepEqual(empty.state.clicks, []);
  await run(empty, 30000);
  assert.deepEqual(empty.state.results, [["meet_autojoin_failed", "no_prejoin"]]);
});

test("runAutojoin: loadSettings rejected or unanswered → both off", async () => {
  for (const settings of [
    () => Promise.reject(new Error("brak service workera")),
    () => new Promise(() => {}),
    () => Promise.resolve(undefined),
    () => Promise.resolve({ microphone: "true", camera: 1 }),
    () => {
      throw new Error("synchronicznie");
    },
  ]) {
    const h = harness({
      elements: [mic("false"), camera("false"), button("Dołącz teraz")],
      settings,
      onClick: toggleOnClick,
    });
    await run(h, 10000);
    assert.deepEqual(h.state.clicks, [0, 1, 2]);
    assert.deepEqual(h.state.results, [["meet_joined"]]);
  }
});

test("runAutojoin: settings arrive shortly after the start and are used", async () => {
  let resolveSettings;
  const h = harness({
    elements: [mic("true"), camera("true"), button("Dołącz teraz")],
    settings: () => new Promise((resolve) => (resolveSettings = resolve)),
    onClick: toggleOnClick,
  });
  await run(h, 2 * M.POLL_MS);
  assert.deepEqual(h.state.clicks, []);
  resolveSettings({ microphone: true, camera: false });
  await run(h, 3000);
  assert.deepEqual(h.state.clicks, [0, 2]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
});

test("runAutojoin: an exception from click or describe ends in failure, once", async () => {
  const h = harness({
    elements: [mic("false"), camera("true"), button("Dołącz teraz")],
    onClick: () => {
      throw new Error("element disappeared");
    },
  });
  await run(h, 5000);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
  assert.deepEqual(h.state.clicks, [0]);
});

// --- K2 recording (tests/fixtures/chrome/meet-*.json) ---

const prejoin = fixture("meet-prejoin.json");
const guest = fixture("meet-guest.json");
const LABEL_ON = /^(Włącz|Turn on) /; // muted == "true": the label says "włącz"
const LABEL_OFF = /^(Wyłącz|Turn off) /;

test("recording: the pre-join screen has the marker and is on meet.google.com", () => {
  for (const rec of [prejoin, guest]) {
    const url = new URL(rec.href);
    assert.equal(url.hostname, "meet.google.com");
    assert.equal(url.hash, M.MARKER);
  }
});

test("recording (signed in): toggles recognized, state consistent with the label and with the changes", () => {
  for (const elements of [prejoin.elements, prejoin.elements_end]) {
    const toggles = M.readToggles(fromRecording(elements));
    assert.notEqual(toggles.mic, null);
    assert.notEqual(toggles.camera, null);
    for (const [key, re] of [["mic", /mikrofon/], ["camera", /kamer/]]) {
      const el = elements[toggles[key].index];
      assert.match(el.aria_label, re);
      assert.match(el.aria_label, toggles[key].muted ? LABEL_ON : LABEL_OFF);
    }
  }
  const toggles = M.readToggles(fromRecording(prejoin.elements));
  const toggled = new Set(prejoin.changes.filter((c) => c.attr === "data-is-muted").map((c) => c.i));
  assert.deepEqual([...toggled].sort(), [prejoin.elements[toggles.mic.index].i, prejoin.elements[toggles.camera.index].i].sort());
  for (const change of prejoin.changes.filter((c) => c.attr === "data-is-muted")) {
    const label = prejoin.changes.find((c) => c.attr === "aria-label" && c.i === change.i && c.t_ms === change.t_ms);
    assert.ok(label, `zmiana etykiety razem z data-is-muted (i=${change.i})`);
    assert.match(label.new, change.new === "true" ? LABEL_ON : LABEL_OFF);
  }
  // toggles clicked twice in the recording return to the initial state
  assert.deepEqual(plain(M.readToggles(fromRecording(prejoin.elements_end))), plain(toggles));
});

test("recording (signed in): no button other than join matches", () => {
  const elements = fromRecording(prejoin.elements);
  const index = M.findJoinButton(elements);
  if (index !== -1) assert.equal(M.normalizeText(elements[index].text), "Dołącz");
});

test("recording (signed in): join button recognized (decision 20)", () => {
  for (const recorded of [prejoin.elements, prejoin.elements_end]) {
    const elements = fromRecording(recorded);
    const index = M.findJoinButton(elements);
    assert.notEqual(index, -1);
    assert.equal(M.normalizeText(elements[index].text), "Dołącz");
  }
});

test("recording (signed in): the state machine sets devices per the settings and joins", async () => {
  const h = harness({ elements: fromRecording(prejoin.elements), onClick: (index, state) => {
    const el = state.elements[index];
    if (el.muted === "false") state.elements[index] = { ...el, muted: "true", ariaLabel: el.ariaLabel.replace(/^Wyłącz/, "Włącz") };
  } });
  await run(h, 5000);
  const elements = fromRecording(prejoin.elements);
  const toggles = M.readToggles(elements);
  assert.deepEqual(h.state.clicks, [toggles.mic.index, toggles.camera.index, M.findJoinButton(elements)]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
});

test("recording (guest): \"Ask to join\" recognized once it stops being disabled", () => {
  const elements = fromRecording(guest.elements);
  // in the recording the button stays disabled to the end (empty name field)
  assert.equal(M.findJoinButton(elements), -1);
  const askIndex = elements.findIndex((e) => e.text === "Ask to join");
  assert.notEqual(askIndex, -1);
  const enabled = elements.map((e, i) => (i === askIndex ? { ...e, disabled: false } : e));
  assert.equal(M.findJoinButton(enabled), askIndex);
  // before the device permission the state does not match the label (decision 21), after it it does
  assert.deepEqual(plain(M.readToggles(elements)), { mic: null, camera: null });
  const end = M.readToggles(fromRecording(guest.elements_end));
  assert.notEqual(end.mic, null);
  assert.notEqual(end.camera, null);
});

test("recording (guest): the ask button enabled before permission → toggle_failed without a click (decision 21)", async () => {
  const elements = fromRecording(guest.elements).map((e) => (e.text === "Ask to join" ? { ...e, disabled: false } : e));
  const h = harness({ elements });
  await run(h, 5000);
  assert.deepEqual(h.state.results, []); // the toggles may appear later
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("recording (guest): toggles after the device permission have labels consistent with the state", () => {
  for (const change of guest.changes.filter((c) => c.attr === "data-is-muted")) {
    const label = guest.changes.find((c) => c.attr === "aria-label" && c.i === change.i && c.t_ms === change.t_ms);
    assert.ok(label);
    assert.match(label.new, change.new === "true" ? LABEL_ON : LABEL_OFF);
  }
});

test("recording (guest): the state machine clicks nothing when the ask button is disabled", async () => {
  const h = harness({ elements: fromRecording(guest.elements) });
  await run(h, M.AUTOJOIN_WAIT_MS + M.POLL_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "no_join_button"]]);
});

// --- DOM layer: content/meet.js in a vm context with a fake document ---

const CONTENT = readFileSync(new URL("../../chrome/content/meet.js", import.meta.url), "utf8");

class FakeElement {
  constructor({ text = "", attrs = {} }) {
    this.innerText = text;
    this.attrs = { ...attrs };
    this.isConnected = true;
    this.clicks = 0;
    this.onclick = null;
  }
  getAttribute(name) {
    return name in this.attrs ? this.attrs[name] : null;
  }
  hasAttribute(name) {
    return name in this.attrs;
  }
  click() {
    this.clicks += 1;
    if (this.onclick) this.onclick();
  }
}

function contentHarness({ hash, elements, settings = { microphone: false, camera: false } }) {
  const timers = new FakeTimers();
  const sent = [];
  const replaced = [];
  const logs = [];
  const location = { hash, pathname: "/abc-defg-hij", search: "?authuser=a@example.com" };
  const sandbox = {
    location,
    history: {
      state: { s: 1 },
      replaceState: (state, unused, url) => {
        replaced.push([state, url]);
        location.hash = "";
      },
    },
    document: {
      querySelectorAll: (selector) => {
        assert.equal(selector, 'button, [role="button"]');
        return elements.filter((e) => e.isConnected);
      },
    },
    chrome: {
      runtime: {
        sendMessage: (message) => {
          sent.push(JSON.parse(JSON.stringify(message)));
          return Promise.resolve(message.type === "meet_settings" ? settings : undefined);
        },
      },
    },
    setTimeout: (fn, ms) => timers.setTimeout(fn, ms),
    clearTimeout: (id) => timers.clearTimeout(id),
    console: { log: (...a) => logs.push(a), warn: (...a) => logs.push(a), error: (...a) => logs.push(a) },
  };
  const ctx = vm.createContext(sandbox);
  vm.runInContext(SOURCE, ctx, { filename: "meet_logic.js" });
  vm.runInContext(CONTENT, ctx, { filename: "meet.js" });
  return { timers, sent, replaced, logs, location };
}

async function advance(h, ms) {
  await flush();
  for (let elapsed = 0; elapsed < ms; elapsed += M.POLL_MS) {
    h.timers.advance(M.POLL_MS);
    await flush();
  }
}

function domToggle(kind, muted) {
  const label = (on) => (kind === "mic" ? (on ? "Włącz mikrofon" : "Wyłącz mikrofon") : on ? "Włącz kamerę" : "Wyłącz kamerę");
  const el = new FakeElement({ text: "SECRET_icon", attrs: { role: "button", "data-is-muted": muted, "aria-label": label(muted === "true") } });
  el.onclick = () => {
    const next = el.attrs["data-is-muted"] === "true" ? "false" : "true";
    el.attrs["data-is-muted"] = next;
    el.attrs["aria-label"] = label(next === "true");
  };
  return el;
}

test("content/meet.js: does nothing without the marker", async () => {
  const join = new FakeElement({ text: "Dołącz teraz" });
  const h = contentHarness({ hash: "", elements: [domToggle("mic", "true"), domToggle("camera", "true"), join] });
  await advance(h, 30000);
  assert.deepEqual(h.sent, []);
  assert.equal(join.clicks, 0);
  assert.equal(h.timers.timeoutCount, 0);
});

test("content/meet.js: with the marker sets devices, joins and sends constants only", async () => {
  const mic = domToggle("mic", "false");
  const cam = domToggle("camera", "false");
  const join = new FakeElement({ text: "Dołącz\u00a0teraz", attrs: { "aria-describedby": "SECRET" } });
  const other = new FakeElement({ text: "SECRET Przełącz tutaj" });
  const h = contentHarness({ hash: M.MARKER, elements: [other, mic, cam, join] });
  await advance(h, 5000);
  assert.equal(mic.clicks, 1);
  assert.equal(cam.clicks, 1);
  assert.equal(join.clicks, 1);
  assert.equal(other.clicks, 0);
  assert.deepEqual(h.sent, [{ type: "meet_settings" }, { type: "meet_result", kind: "meet_joined" }]);
  assert.deepEqual(h.replaced, [[{ s: 1 }, "/abc-defg-hij?authuser=a@example.com"]]);
  assert.deepEqual(h.logs, []);
  assert.ok(!JSON.stringify(h.sent).includes("SECRET"));
});

test("content/meet.js: failure sends reason, once, and removes the marker", async () => {
  const join = new FakeElement({ text: "Dołącz teraz" });
  const h = contentHarness({ hash: M.MARKER, elements: [domToggle("mic", "true"), join] });
  await advance(h, 30000);
  assert.equal(join.clicks, 0);
  assert.deepEqual(h.sent, [
    { type: "meet_settings" },
    { type: "meet_result", kind: "meet_autojoin_failed", reason: "toggle_failed" },
  ]);
  assert.equal(h.replaced.length, 1);
  assert.deepEqual(h.logs, []);
});

test("content/meet.js: element disappeared before the click → failure without a click", async () => {
  const mic = domToggle("mic", "false");
  const cam = domToggle("camera", "true");
  const join = new FakeElement({ text: "Dołącz teraz" });
  const elements = [mic, cam, join];
  const h = contentHarness({ hash: M.MARKER, elements });
  // before the first click (after waiting for the settings) the toggle disappears from the document
  mic.isConnected = false;
  await advance(h, M.AUTOJOIN_WAIT_MS + 5000);
  assert.equal(mic.clicks, 0);
  assert.equal(join.clicks, 0);
  assert.equal(h.sent.at(-1).kind, "meet_autojoin_failed");
});
