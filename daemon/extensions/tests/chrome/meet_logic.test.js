import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

import { FakeTimers } from "./fakes.js";

// lib/meet_logic.js to skrypt klasyczny (decyzja 9): uruchamiamy go w pustym kontekście vm,
// tak jak content script, i bierzemy DeskstationMeet z tego kontekstu.
const SOURCE = readFileSync(new URL("../../chrome/lib/meet_logic.js", import.meta.url), "utf8");
const context = vm.createContext({});
vm.runInContext(SOURCE, context, { filename: "meet_logic.js" });
const M = context.DeskstationMeet;

/** Obiekty z kontekstu vm pochodzą z innego realm-u: porównujemy po JSON. */
const plain = (value) => JSON.parse(JSON.stringify(value));

const fixture = (name) =>
  JSON.parse(readFileSync(new URL(`../../../tests/fixtures/chrome/${name}`, import.meta.url), "utf8"));

/** Opisy elementów z nagrania w kształcie, który daje warstwa DOM content scriptu. */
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

test("stałe modułu", () => {
  assert.equal(M.MARKER, "#deskstation-autojoin");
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

test("normalizeText ściska białe znaki, także twardą spację", () => {
  assert.equal(M.normalizeText("  Dołącz   teraz "), "Dołącz teraz");
  assert.equal(M.normalizeText("Dołącz teraz\n"), "Dołącz teraz");
  assert.equal(M.normalizeText(null), "");
  assert.equal(M.normalizeText(undefined), "");
});

test("findJoinButton: dokładny tekst albo aria-label z listy", () => {
  assert.equal(M.findJoinButton([button("x"), button("Dołącz teraz")]), 1);
  assert.equal(M.findJoinButton([button(""), button("", { ariaLabel: "Ask to join" })]), 1);
  assert.equal(M.findJoinButton([button(" Chcę  dołączyć ")]), 0);
  assert.equal(M.findJoinButton([button("Join now")]), 0);
  assert.equal(M.findJoinButton([button("Poproś o dołączenie")]), 0);
  assert.equal(M.findJoinButton([button(" Dołącz ")]), 0);
});

test("findJoinButton: bez częściowego dopasowania", () => {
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

test("findJoinButton: pomija wyłączony przycisk", () => {
  assert.equal(
    M.findJoinButton([button("Dołącz teraz", { disabled: true }), button("x"), button("Dołącz teraz")]),
    2,
  );
  assert.equal(M.findJoinButton([button("Ask to join", { disabled: true })]), -1);
});

test("readToggles i plannedClicks", () => {
  const off = { microphone: false, camera: false };
  const on = { microphone: true, camera: true };

  const t1 = M.readToggles([button("x"), mic("false"), camera("true")]);
  assert.deepEqual(plain(t1), { mic: { index: 1, muted: false }, camera: { index: 2, muted: true } });
  assert.deepEqual(plain(M.plannedClicks(t1, off)), ["mic"]);

  const t2 = M.readToggles([mic("true"), camera("true")]);
  assert.deepEqual(plain(M.plannedClicks(t2, off)), []);
  assert.deepEqual(plain(M.plannedClicks(t2, on)), ["mic", "camera"]);
});

test("readToggles: bez data-is-muted przełącznik nie jest rozpoznany (Review Focus 4)", () => {
  const toggles = M.readToggles([
    mic("true"),
    { text: "videocam", ariaLabel: "Wyłącz kamerę", muted: null, disabled: false },
    { text: "", ariaLabel: "Kamera: domyślna", muted: "", disabled: false },
  ]);
  assert.deepEqual(plain(toggles), { mic: { index: 0, muted: true }, camera: null });
  assert.deepEqual(plain(M.readToggles([])), { mic: null, camera: null });
});

test("readToggles: stan niezgodny z etykietą → przełącznik nierozpoznany (decyzja 21)", () => {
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
  // pierwszy kandydat niezgodny: bez szukania dalej
  assert.equal(M.readToggles([bad("Włącz mikrofon", "false"), mic("true")]).mic, null);
  assert.deepEqual(plain(M.readToggles([bad("Turn off microphone", "false")]).mic), { index: 0, muted: false });
  assert.deepEqual(plain(M.readToggles([bad("Turn on camera", "true")]).camera), { index: 0, muted: true });
});

// --- automat runAutojoin ---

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

/** Przesuwa czas krokami POLL_MS, z obsługą mikrozadań po każdym kroku. */
async function run(h, ms) {
  await flush();
  for (let elapsed = 0; elapsed < ms; elapsed += M.POLL_MS) {
    h.timers.advance(M.POLL_MS);
    await flush();
  }
}

/** Kliknięcie przełącznika zmienia jego stan (jak w nagraniu). */
function toggleOnClick(index, state) {
  const el = state.elements[index];
  if (el.muted === "true" || el.muted === "false") {
    const muted = el.muted === "true" ? "false" : "true";
    state.elements[index] = el.ariaLabel.includes("mikrofon") ? mic(muted) : camera(muted);
  }
}

test("runAutojoin: poprawny przebieg klika przełączniki z planu, potem dołączenie", async () => {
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

test("runAutojoin: przycisk pojawia się później, ustawienia zgodne, od razu dołączenie", async () => {
  const h = harness({ elements: [], settings: { microphone: false, camera: true } });
  await run(h, 3000);
  assert.deepEqual(h.state.results, []);
  h.state.elements = [mic("true"), camera("false"), button("", { ariaLabel: "Join now" })];
  await run(h, 1000);
  assert.deepEqual(h.state.clicks, [2]);
  assert.deepEqual(h.state.results, [["meet_joined"]]);
});

test("runAutojoin: stan przełącznika bez zmiany po kliknięciu → toggle_failed bez dołączenia (Review Focus 4)", async () => {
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

test("runAutojoin: stan niezgodny z etykietą → toggle_failed bez żadnego kliknięcia (decyzja 21)", async () => {
  const h = harness({
    elements: [
      { text: "mic", ariaLabel: "Microphone problem. Show more info", muted: "false", disabled: false },
      camera("true"),
      button("Dołącz teraz"),
    ],
  });
  await run(h, 5000);
  assert.deepEqual(h.state.results, []); // przełączniki mogą pojawić się później
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: przełączniki rozpoznane później niż przycisk dołączenia → czekanie, potem dołączenie", async () => {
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

test("runAutojoin: brak kamery → toggle_failed bez żadnego kliknięcia", async () => {
  const h = harness({ elements: [mic("true"), button("Dołącz teraz")] });
  await run(h, 1000);
  assert.deepEqual(h.state.results, []); // przełączniki mogą pojawić się później
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("runAutojoin: przełącznik wrócił do złego stanu przed dołączeniem → toggle_failed", async () => {
  let sideEffects = 0;
  const h = harness({
    elements: [mic("true"), camera("false"), button("Dołącz teraz")],
    onClick: (index, state) => {
      toggleOnClick(index, state);
      if (index === 1) {
        // po potwierdzeniu kamery strona sama włącza mikrofon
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

test("runAutojoin: brak przycisku przez AUTOJOIN_WAIT_MS", async () => {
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

test("runAutojoin: loadSettings odrzucone albo bez odpowiedzi → oba wyłączone", async () => {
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

test("runAutojoin: ustawienia przychodzą chwilę po starcie i są użyte", async () => {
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

test("runAutojoin: wyjątek z click albo describe kończy się porażką, raz", async () => {
  const h = harness({
    elements: [mic("false"), camera("true"), button("Dołącz teraz")],
    onClick: () => {
      throw new Error("element zniknął");
    },
  });
  await run(h, 5000);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
  assert.deepEqual(h.state.clicks, [0]);
});

// --- nagranie z K2 (tests/fixtures/chrome/meet-*.json) ---

const prejoin = fixture("meet-prejoin.json");
const guest = fixture("meet-guest.json");
const LABEL_ON = /^(Włącz|Turn on) /; // muted == "true": etykieta mówi „włącz”
const LABEL_OFF = /^(Wyłącz|Turn off) /;

test("nagranie: ekran przed dołączeniem ma znacznik i jest na meet.google.com", () => {
  for (const rec of [prejoin, guest]) {
    const url = new URL(rec.href);
    assert.equal(url.hostname, "meet.google.com");
    assert.equal(url.hash, M.MARKER);
  }
});

test("nagranie (zalogowany): przełączniki rozpoznane, stan zgodny z etykietą i ze zmianami", () => {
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
  // przełączniki klikane w nagraniu dwa razy wracają do stanu początkowego
  assert.deepEqual(plain(M.readToggles(fromRecording(prejoin.elements_end))), plain(toggles));
});

test("nagranie (zalogowany): żaden przycisk poza dołączeniem nie pasuje", () => {
  const elements = fromRecording(prejoin.elements);
  const index = M.findJoinButton(elements);
  if (index !== -1) assert.equal(M.normalizeText(elements[index].text), "Dołącz");
});

test("nagranie (zalogowany): przycisk dołączenia rozpoznany (decyzja 20)", () => {
  for (const recorded of [prejoin.elements, prejoin.elements_end]) {
    const elements = fromRecording(recorded);
    const index = M.findJoinButton(elements);
    assert.notEqual(index, -1);
    assert.equal(M.normalizeText(elements[index].text), "Dołącz");
  }
});

test("nagranie (zalogowany): automat ustawia urządzenia według ustawień i dołącza", async () => {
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

test("nagranie (gość): „Ask to join” rozpoznany, gdy przestaje być wyłączony", () => {
  const elements = fromRecording(guest.elements);
  // w nagraniu przycisk jest wyłączony do końca (puste pole imienia)
  assert.equal(M.findJoinButton(elements), -1);
  const askIndex = elements.findIndex((e) => e.text === "Ask to join");
  assert.notEqual(askIndex, -1);
  const enabled = elements.map((e, i) => (i === askIndex ? { ...e, disabled: false } : e));
  assert.equal(M.findJoinButton(enabled), askIndex);
  // przed zgodą na urządzenia stan nie zgadza się z etykietą (decyzja 21), po zgodzie tak
  assert.deepEqual(plain(M.readToggles(elements)), { mic: null, camera: null });
  const end = M.readToggles(fromRecording(guest.elements_end));
  assert.notEqual(end.mic, null);
  assert.notEqual(end.camera, null);
});

test("nagranie (gość): przycisk prośby włączony przed zgodą → toggle_failed bez kliknięcia (decyzja 21)", async () => {
  const elements = fromRecording(guest.elements).map((e) => (e.text === "Ask to join" ? { ...e, disabled: false } : e));
  const h = harness({ elements });
  await run(h, 5000);
  assert.deepEqual(h.state.results, []); // przełączniki mogą pojawić się później
  await run(h, M.AUTOJOIN_WAIT_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "toggle_failed"]]);
});

test("nagranie (gość): przełączniki po zgodzie na urządzenia mają etykiety zgodne ze stanem", () => {
  for (const change of guest.changes.filter((c) => c.attr === "data-is-muted")) {
    const label = guest.changes.find((c) => c.attr === "aria-label" && c.i === change.i && c.t_ms === change.t_ms);
    assert.ok(label);
    assert.match(label.new, change.new === "true" ? LABEL_ON : LABEL_OFF);
  }
});

test("nagranie (gość): automat nie klika nic, gdy przycisk prośby jest wyłączony", async () => {
  const h = harness({ elements: fromRecording(guest.elements) });
  await run(h, M.AUTOJOIN_WAIT_MS + M.POLL_MS);
  assert.deepEqual(h.state.clicks, []);
  assert.deepEqual(h.state.results, [["meet_autojoin_failed", "no_join_button"]]);
});

// --- warstwa DOM: content/meet.js w kontekście vm z atrapą dokumentu ---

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
  const el = new FakeElement({ text: "SEKRET_ikona", attrs: { role: "button", "data-is-muted": muted, "aria-label": label(muted === "true") } });
  el.onclick = () => {
    const next = el.attrs["data-is-muted"] === "true" ? "false" : "true";
    el.attrs["data-is-muted"] = next;
    el.attrs["aria-label"] = label(next === "true");
  };
  return el;
}

test("content/meet.js: bez znacznika nic nie robi", async () => {
  const join = new FakeElement({ text: "Dołącz teraz" });
  const h = contentHarness({ hash: "", elements: [domToggle("mic", "true"), domToggle("camera", "true"), join] });
  await advance(h, 30000);
  assert.deepEqual(h.sent, []);
  assert.equal(join.clicks, 0);
  assert.equal(h.timers.timeoutCount, 0);
});

test("content/meet.js: ze znacznikiem ustawia urządzenia, dołącza i wysyła tylko stałe", async () => {
  const mic = domToggle("mic", "false");
  const cam = domToggle("camera", "false");
  const join = new FakeElement({ text: "Dołącz\u00a0teraz", attrs: { "aria-describedby": "SEKRET" } });
  const other = new FakeElement({ text: "SEKRET Przełącz tutaj" });
  const h = contentHarness({ hash: M.MARKER, elements: [other, mic, cam, join] });
  await advance(h, 5000);
  assert.equal(mic.clicks, 1);
  assert.equal(cam.clicks, 1);
  assert.equal(join.clicks, 1);
  assert.equal(other.clicks, 0);
  assert.deepEqual(h.sent, [{ type: "meet_settings" }, { type: "meet_result", kind: "meet_joined" }]);
  assert.deepEqual(h.replaced, [[{ s: 1 }, "/abc-defg-hij?authuser=a@example.com"]]);
  assert.deepEqual(h.logs, []);
  assert.ok(!JSON.stringify(h.sent).includes("SEKRET"));
});

test("content/meet.js: porażka wysyła reason, raz, i zdejmuje znacznik", async () => {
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

test("content/meet.js: element zniknął przed kliknięciem → porażka bez kliknięcia", async () => {
  const mic = domToggle("mic", "false");
  const cam = domToggle("camera", "true");
  const join = new FakeElement({ text: "Dołącz teraz" });
  const elements = [mic, cam, join];
  const h = contentHarness({ hash: M.MARKER, elements });
  // przed pierwszym kliknięciem (po odczekaniu na ustawienia) przełącznik znika z dokumentu
  mic.isConnected = false;
  await advance(h, M.AUTOJOIN_WAIT_MS + 5000);
  assert.equal(mic.clicks, 0);
  assert.equal(join.clicks, 0);
  assert.equal(h.sent.at(-1).kind, "meet_autojoin_failed");
});
