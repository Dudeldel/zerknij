// CANONICAL COPY of the extension's daemon connection module (spec §8).
// The copies in `extensions/<ext>/lib/daemon_link.js` must be byte-for-byte identical to it
// (enforced by `tests/test_extensions_shared.py`). Edit only here, then copy.
//
// Pure logic, no browser APIs (`chrome.*`, `browser.*`, `messenger.*`):
// `WebSocket`, timers and settings loading are injected.

export const PROTOCOL_VERSION = 1;
export const PING_INTERVAL_MS = 20000;
export const BACKOFF_MIN_MS = 1000;
export const BACKOFF_MAX_MS = 30000;
export const DEFAULT_DAEMON_URL = "ws://127.0.0.1:8765";
export const SETTINGS_KEYS = { daemonUrl: "daemon_url", token: "token" };
// Close codes set by the daemon: connection replaced by a newer one, bad `hello`.
export const CLOSE_REPLACED = 4002;
export const CLOSE_BAD_HELLO = 4400;

const WS_OPEN = 1;
const CLOSE_NORMAL = 1000;

/** Delay before retrying after `attempt` failed attempts: 1 s, 2 s, ... up to 30 s. */
export function backoffDelay(attempt) {
  return Math.min(BACKOFF_MIN_MS * 2 ** attempt, BACKOFF_MAX_MS);
}

/** Settings from the `storage.local` object (keys from `SETTINGS_KEYS`) with defaults applied. */
export function normalizeSettings(stored) {
  const source = stored ?? {};
  const url = typeof source[SETTINGS_KEYS.daemonUrl] === "string"
    ? source[SETTINGS_KEYS.daemonUrl].trim().replace(/\/+$/, "")
    : "";
  const token = typeof source[SETTINGS_KEYS.token] === "string"
    ? source[SETTINGS_KEYS.token].trim()
    : "";
  return { daemonUrl: url || DEFAULT_DAEMON_URL, token };
}

/** Extension endpoint URL with the token in `?token=`. */
export function endpointUrl(daemonUrl, ext, token) {
  return `${daemonUrl}/ext/${ext}?token=${encodeURIComponent(token)}`;
}

/**
 * Extension connection to the daemon: `hello`, `ping` every 20 s, retries 1 -> 30 s.
 * Status: "stopped" | "no_token" | "bad_url" | "connecting" | "connected" | "waiting".
 * Never two sockets or two scheduled retries at once.
 */
export class DaemonLink {
  #ext;
  #version;
  #loadSettings;
  #onMessage;
  #onStatus;
  #WebSocketImpl;
  #timers;

  #status = "stopped";
  #started = false;
  // Start generation number: invalidates the settings read and timers after restart() or stop().
  #generation = 0;
  #socket = null;
  #retryTimer = null;
  #pingTimer = null;
  #attempt = 0;

  constructor({
    ext,
    version,
    loadSettings,
    onMessage,
    onStatus = () => {},
    WebSocketImpl = globalThis.WebSocket,
    timers = globalThis,
  }) {
    this.#ext = ext;
    this.#version = version;
    this.#loadSettings = loadSettings;
    this.#onMessage = onMessage;
    this.#onStatus = onStatus;
    this.#WebSocketImpl = WebSocketImpl;
    this.#timers = timers;
  }

  get status() {
    return this.#status;
  }

  /** Starts connecting. Idempotent: calls after the first `start()` do nothing. */
  start() {
    if (this.#started) return;
    this.#started = true;
    this.#begin();
  }

  /** After a settings change: drops the current connection and retry, resets attempts, reconnects. */
  restart() {
    this.#teardown();
    this.#attempt = 0;
    this.#started = true;
    this.#setStatus("waiting"); // until settings are read, the old status (e.g. connected) must not linger
    this.#begin();
  }

  stop() {
    this.#started = false;
    this.#teardown();
    this.#setStatus("stopped");
  }

  /** Sends a message with `v: 1`. `false` when the socket is not open. */
  send(message) {
    const socket = this.#socket;
    if (socket === null || socket.readyState !== WS_OPEN) return false;
    socket.send(JSON.stringify({ ...message, v: PROTOCOL_VERSION }));
    return true;
  }

  // Invalidates everything in flight: settings read, retry, ping, socket.
  #teardown() {
    this.#generation += 1;
    if (this.#retryTimer !== null) {
      this.#timers.clearTimeout(this.#retryTimer);
      this.#retryTimer = null;
    }
    this.#stopPing();
    const socket = this.#socket;
    this.#socket = null; // events from the detached socket are ignored
    if (socket !== null) {
      try {
        socket.close(CLOSE_NORMAL);
      } catch {
        // socket already closed
      }
    }
  }

  async #begin() {
    const generation = this.#generation;
    let stored;
    try {
      stored = await this.#loadSettings();
    } catch {
      if (generation === this.#generation && this.#started) this.#scheduleRetry(null);
      return;
    }
    if (generation !== this.#generation || !this.#started) return;

    const { daemonUrl, token } = normalizeSettings(stored);
    if (token === "") {
      this.#setStatus("no_token");
      return;
    }
    if (!/^wss?:\/\//.test(daemonUrl)) {
      this.#setStatus("bad_url");
      return;
    }
    this.#connect(endpointUrl(daemonUrl, this.#ext, token));
  }

  #connect(url) {
    let socket;
    try {
      socket = new this.#WebSocketImpl(url);
    } catch {
      this.#setStatus("bad_url"); // e.g. an address the browser rejects
      return;
    }
    this.#socket = socket;
    this.#setStatus("connecting");
    socket.addEventListener("open", () => this.#onOpen(socket));
    socket.addEventListener("message", (event) => this.#onSocketMessage(socket, event));
    socket.addEventListener("close", (event) => this.#onSocketEnd(socket, event?.code));
    // After `error` the close code (4002/4400) will not arrive, since we treat it as the end of the connection.
    // Per WHATWG a clean close by the server (including with these codes) does not fire `error`,
    // only `close` with the code, so the 30 s backoff is not lost.
    socket.addEventListener("error", () => this.#onSocketEnd(socket, undefined));
  }

  #onOpen(socket) {
    if (socket !== this.#socket) return;
    socket.send(
      JSON.stringify({
        v: PROTOCOL_VERSION,
        type: "hello",
        ext: this.#ext,
        version: this.#version,
      }),
    );
    this.#stopPing();
    this.#pingTimer = this.#timers.setInterval(() => {
      if (this.#socket === socket && socket.readyState === WS_OPEN) {
        socket.send(JSON.stringify({ v: PROTOCOL_VERSION, type: "ping" }));
      }
    }, PING_INTERVAL_MS);
  }

  #onSocketMessage(socket, event) {
    if (socket !== this.#socket) return;
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg === null || typeof msg !== "object" || Array.isArray(msg)) return;
    if (msg.v !== PROTOCOL_VERSION || typeof msg.type !== "string") return;
    if (msg.type === "config") {
      this.#attempt = 0; // reset the backoff only after `config` from the daemon
      this.#setStatus("connected");
    }
    try {
      this.#onMessage(msg);
    } catch {
      // Only the message type goes to the console, without its content or the exception message.
      console.warn("daemon_link: message handler error", msg.type);
    }
  }

  // Socket close or error: only the first of them is handled (afterwards the socket is detached).
  #onSocketEnd(socket, code) {
    if (socket !== this.#socket) return;
    this.#socket = null;
    this.#stopPing();
    try {
      socket.close(CLOSE_NORMAL);
    } catch {
      // socket already closed
    }
    if (this.#started) this.#scheduleRetry(code);
  }

  #scheduleRetry(code) {
    if (this.#retryTimer !== null) return;
    const delay =
      code === CLOSE_REPLACED || code === CLOSE_BAD_HELLO
        ? BACKOFF_MAX_MS
        : backoffDelay(this.#attempt);
    this.#attempt += 1;
    this.#setStatus("waiting");
    const generation = this.#generation;
    this.#retryTimer = this.#timers.setTimeout(() => {
      this.#retryTimer = null;
      if (generation === this.#generation && this.#started) this.#begin();
    }, delay);
  }

  #stopPing() {
    if (this.#pingTimer !== null) {
      this.#timers.clearInterval(this.#pingTimer);
      this.#pingTimer = null;
    }
  }

  #setStatus(status) {
    if (this.#status === status) return;
    this.#status = status;
    try {
      this.#onStatus(status);
    } catch {
      console.warn("daemon_link: status handler error", status);
    }
  }
}
