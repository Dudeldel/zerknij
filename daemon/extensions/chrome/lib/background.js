// Tło service workera: połączenie z daemonem (DaemonLink), odbiór `config`,
// raport obserwowanych kart, wykonywanie komend, wiadomości content scriptu Meet
// i podtrzymanie service workera. API przeglądarki wstrzykiwane (testowalne w node --test).
//
// Prywatność (§12, Review Focus 1): do daemona i do konsoli nie trafia żadna treść
// karty (adres, tytuł) ani token. Raport zawiera wyłącznie karty pasujące do `watch`.

import { DaemonLink, SETTINGS_KEYS } from "./daemon_link.js";
import { buildTabsMessage, relevantChange, ReportScheduler } from "./tabs_report.js";
import { runCommand as defaultRunCommand } from "./commands.js";

export const KEEPALIVE_MS = 20000;
export const EVENT_QUEUE_MAX = 10;
export const MEET_DEFAULTS = { microphone: false, camera: false };

const MEET_PREFIX = "https://meet.google.com/";
// Powód porażki auto-dołączenia: tylko stała z kodu content scriptu, nigdy treść.
const REASON_RE = /^[a-z_]{1,40}$/;

/**
 * Uruchamia tło. Rejestruje nasłuchy synchronicznie (przed pierwszym await),
 * tworzy DaemonLink i zaczyna łączenie. Zwraca `{link}`.
 */
export function startBackground({ api, WebSocketImpl, timers, runCommand = defaultRunCommand }) {
  let watch = {};
  let meet = { ...MEET_DEFAULTS };
  let meetFromConfig = false;
  const eventQueue = [];

  const link = new DaemonLink({
    ext: "chrome",
    version: api.runtime.getManifest().version,
    loadSettings: () => api.storage.local.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]),
    onMessage: handleMessage,
    WebSocketImpl,
    timers,
  });

  const scheduler = new ReportScheduler({ timers, report: sendTabs });

  // Nasłuchy synchronicznie, zanim cokolwiek await.
  api.tabs.onCreated.addListener(() => scheduler.schedule());
  api.tabs.onUpdated.addListener((_tabId, changeInfo) => {
    if (relevantChange(changeInfo)) scheduler.schedule();
  });
  api.tabs.onRemoved.addListener(() => scheduler.schedule());
  api.tabs.onReplaced.addListener(() => scheduler.schedule());
  api.storage.onChanged.addListener(onStorageChanged);
  api.runtime.onMessage.addListener(onRuntimeMessage);
  api.runtime.onStartup.addListener(() => link.start());
  api.runtime.onInstalled.addListener(() => link.start());

  // Token w storage.local niedostępny dla content scriptu na meet.google.com.
  ignoreRejection(callSafe(() => api.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" }), "setAccessLevel"));

  // Jeden stały interwał podtrzymania (decyzja 12), tworzony raz.
  timers.setInterval(() => {
    const status = link.status;
    if (status === "connecting" || status === "waiting") {
      ignoreRejection(callSafe(() => api.runtime.getPlatformInfo(), "getPlatformInfo"));
    }
  }, KEEPALIVE_MS);

  link.start();

  return { link };

  function handleMessage(message) {
    if (message.type === "config") {
      void onConfig(message);
    } else if (message.type === "cmd") {
      onCmd(message);
    }
    // Inne typy pomijane.
  }

  async function onConfig(message) {
    watch = normalizeWatch(message.watch);
    meet = normalizeMeet(message.meet);
    meetFromConfig = true;
    ignoreRejection(callSafe(() => api.storage.session.set({ meet }), "storage.session"));
    await sendTabs();
    flushEventQueue();
  }

  async function sendTabs() {
    // "connected" w DaemonLink oznacza, że na tym połączeniu przyszedł już `config`.
    if (link.status !== "connected") return;
    let tabs;
    try {
      tabs = await api.tabs.query({});
    } catch {
      return;
    }
    if (link.status !== "connected") return;
    link.send(buildTabsMessage(tabs, watch));
  }

  function onCmd(message) {
    if (typeof message.id !== "string") return;
    const id = message.id;
    const name = message.name;
    Promise.resolve()
      .then(() => runCommand(api, name, message.params ?? {}))
      .then((outcome) => {
        if (outcome && outcome.ok) {
          link.send({ type: "cmd_result", id, ok: true, result: outcome.result });
        } else {
          link.send({ type: "cmd_result", id, ok: false, error: outcome.error });
        }
      })
      .catch((error) => {
        console.warn("cmd", name, errorName(error));
        link.send({ type: "cmd_result", id, ok: false, error: { code: "failed" } });
      });
  }

  function onStorageChanged(changes, areaName) {
    if (areaName !== "local") return;
    if (SETTINGS_KEYS.token in changes || SETTINGS_KEYS.daemonUrl in changes) {
      link.restart();
    }
  }

  function onRuntimeMessage(message, sender, sendResponse) {
    if (
      !sender ||
      sender.id !== api.runtime.id ||
      !sender.tab ||
      typeof sender.url !== "string" ||
      !sender.url.startsWith(MEET_PREFIX)
    ) {
      return undefined;
    }
    if (message && message.type === "meet_settings") {
      currentMeet().then((value) => sendResponse(value));
      return true; // odpowiadamy asynchronicznie
    }
    if (message && message.type === "meet_result") {
      onMeetResult(message, sender);
      return undefined;
    }
    return undefined;
  }

  async function currentMeet() {
    if (meetFromConfig) return meet;
    try {
      const stored = await api.storage.session.get("meet");
      if (stored && typeof stored.meet === "object" && stored.meet !== null) {
        return normalizeMeet(stored.meet);
      }
    } catch {
      // brak dostępu do storage.session: wartości domyślne
    }
    return { ...MEET_DEFAULTS };
  }

  function onMeetResult(message, sender) {
    const kind = message.kind;
    if (kind !== "meet_joined" && kind !== "meet_autojoin_failed") return;
    let path;
    try {
      path = new URL(sender.url).pathname;
    } catch {
      return;
    }
    const data = { path };
    if (kind === "meet_autojoin_failed" && typeof message.reason === "string" && REASON_RE.test(message.reason)) {
      data.reason = message.reason;
    }
    const frame = { type: "event", kind, data };
    if (!link.send(frame)) enqueueEvent(frame);
  }

  function enqueueEvent(frame) {
    eventQueue.push(frame);
    while (eventQueue.length > EVENT_QUEUE_MAX) eventQueue.shift();
  }

  function flushEventQueue() {
    while (eventQueue.length > 0) {
      if (!link.send(eventQueue[0])) break;
      eventQueue.shift();
    }
  }
}

/** `watch` tylko jako obiekt z tablicami napisów; inaczej `{}` (żadna karta), bez treści w logu. */
function normalizeWatch(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    console.warn("config: zły watch");
    return {};
  }
  const result = {};
  let dropped = false;
  for (const [key, patterns] of Object.entries(value)) {
    if (Array.isArray(patterns) && patterns.every((p) => typeof p === "string")) {
      result[key] = patterns;
    } else {
      dropped = true;
    }
  }
  if (dropped) console.warn("config: zły watch");
  return result;
}

/** `meet` jako obiekt z polami boolean; brak albo zły typ → wartość domyślna. */
function normalizeMeet(value) {
  const source = value !== null && typeof value === "object" && !Array.isArray(value) ? value : {};
  return {
    microphone: typeof source.microphone === "boolean" ? source.microphone : MEET_DEFAULTS.microphone,
    camera: typeof source.camera === "boolean" ? source.camera : MEET_DEFAULTS.camera,
  };
}

// Wywołuje `fn()` i zwraca jego wynik; wyjątek synchroniczny loguje samą nazwą klasy.
function callSafe(fn, label) {
  try {
    return fn();
  } catch (error) {
    console.warn(label, errorName(error));
    return undefined;
  }
}

// Gasi odrzucenie Promise'a od API przeglądarki (do konsoli tylko nazwa klasy, bez treści).
function ignoreRejection(maybePromise) {
  if (maybePromise && typeof maybePromise.catch === "function") {
    maybePromise.catch((error) => console.warn("api", errorName(error)));
  }
}

function errorName(error) {
  return error && error.constructor ? error.constructor.name : "Error";
}
