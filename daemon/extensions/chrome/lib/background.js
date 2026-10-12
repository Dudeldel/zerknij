// Service worker background: connection to the daemon (DaemonLink), receiving `config`,
// watched-tab report, running commands, Meet content script messages
// and keeping the service worker alive. Browser API injected (testable with node --test).
//
// Privacy (§12, Review Focus 1): no tab content (URL, title) and no token
// reaches the daemon or the console. The report contains only tabs matching `watch`.

import { DaemonLink, SETTINGS_KEYS } from "./daemon_link.js";
import { buildTabsMessage, relevantChange, ReportScheduler } from "./tabs_report.js";
import { runCommand as defaultRunCommand } from "./commands.js";

export const KEEPALIVE_MS = 20000;
export const EVENT_QUEUE_MAX = 10;
export const MEET_DEFAULTS = { microphone: false, camera: false };

const MEET_PREFIX = "https://meet.google.com/";
// Auto-join failure reason: only a constant from the content script code, never content.
const REASON_RE = /^[a-z_]{1,40}$/;

/**
 * Starts the background. Registers listeners synchronously (before the first await),
 * creates the DaemonLink and starts connecting. Returns `{link}`.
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

  // Listeners synchronously, before anything is awaited.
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

  // Make the token in storage.local unavailable to the content script on meet.google.com.
  ignoreRejection(callSafe(() => api.storage.local.setAccessLevel({ accessLevel: "TRUSTED_CONTEXTS" }), "setAccessLevel"));

  // One fixed keepalive interval (decision 12), created once.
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
    // Other types are ignored.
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
    // "connected" in DaemonLink means `config` has already arrived on this connection.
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
      return true; // we respond asynchronously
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
      // no access to storage.session: defaults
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

/** `watch` only as an object of string arrays; otherwise `{}` (no tabs), with no content in the log. */
function normalizeWatch(value) {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    console.warn("config: bad watch");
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
  if (dropped) console.warn("config: bad watch");
  return result;
}

/** `meet` as an object with boolean fields; missing or wrong type -> default value. */
function normalizeMeet(value) {
  const source = value !== null && typeof value === "object" && !Array.isArray(value) ? value : {};
  return {
    microphone: typeof source.microphone === "boolean" ? source.microphone : MEET_DEFAULTS.microphone,
    camera: typeof source.camera === "boolean" ? source.camera : MEET_DEFAULTS.camera,
  };
}

// Calls `fn()` and returns its result; a synchronous exception is logged by class name only.
function callSafe(fn, label) {
  try {
    return fn();
  } catch (error) {
    console.warn(label, errorName(error));
    return undefined;
  }
}

// Swallows a Promise rejection from the browser API (only the class name goes to the console, no content).
function ignoreRejection(maybePromise) {
  if (maybePromise && typeof maybePromise.catch === "function") {
    maybePromise.catch((error) => console.warn("api", errorName(error)));
  }
}

function errorName(error) {
  return error && error.constructor ? error.constructor.name : "Error";
}
