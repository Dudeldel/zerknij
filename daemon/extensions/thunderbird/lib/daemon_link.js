// KOPIA KANONICZNA modułu połączenia rozszerzenia z daemonem (spec §8).
// Kopie w `extensions/<ext>/lib/daemon_link.js` muszą być z nią identyczne bajt w bajt
// (pilnuje tego `tests/test_extensions_shared.py`). Zmiany wyłącznie tutaj, potem kopiowanie.
//
// Czysta logika, bez API przeglądarki (`chrome.*`, `browser.*`, `messenger.*`):
// `WebSocket`, timery i odczyt ustawień są wstrzykiwane.

export const PROTOCOL_VERSION = 1;
export const PING_INTERVAL_MS = 20000;
export const BACKOFF_MIN_MS = 1000;
export const BACKOFF_MAX_MS = 30000;
export const DEFAULT_DAEMON_URL = "ws://127.0.0.1:8765";
export const SETTINGS_KEYS = { daemonUrl: "daemon_url", token: "token" };
// Kody zamknięcia ustalane przez daemona: połączenie zastąpione nowszym, zły `hello`.
export const CLOSE_REPLACED = 4002;
export const CLOSE_BAD_HELLO = 4400;

const WS_OPEN = 1;
const CLOSE_NORMAL = 1000;

/** Opóźnienie przed ponowieniem po `attempt` nieudanych próbach: 1 s, 2 s, ... do 30 s. */
export function backoffDelay(attempt) {
  return Math.min(BACKOFF_MIN_MS * 2 ** attempt, BACKOFF_MAX_MS);
}

/** Ustawienia z obiektu `storage.local` (klucze z `SETTINGS_KEYS`) z wartościami domyślnymi. */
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

/** Adres endpointu rozszerzenia z tokenem w `?token=`. */
export function endpointUrl(daemonUrl, ext, token) {
  return `${daemonUrl}/ext/${ext}?token=${encodeURIComponent(token)}`;
}

/**
 * Połączenie rozszerzenia z daemonem: `hello`, `ping` co 20 s, ponawianie 1 -> 30 s.
 * Status: "stopped" | "no_token" | "bad_url" | "connecting" | "connected" | "waiting".
 * Nigdy dwa gniazda ani dwa zaplanowane ponowienia naraz.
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
  // Numer rozruchu: unieważnia odczyt ustawień i timery po restart() albo stop().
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

  /** Rozpoczyna łączenie. Idempotentne: po `start()` kolejne wywołania nic nie robią. */
  start() {
    if (this.#started) return;
    this.#started = true;
    this.#begin();
  }

  /** Po zmianie ustawień: porzuca bieżące połączenie i ponowienie, zeruje próby, łączy od nowa. */
  restart() {
    this.#teardown();
    this.#attempt = 0;
    this.#started = true;
    this.#setStatus("waiting"); // do końca odczytu ustawień nie zostaje stary status (np. connected)
    this.#begin();
  }

  stop() {
    this.#started = false;
    this.#teardown();
    this.#setStatus("stopped");
  }

  /** Wysyła wiadomość z `v: 1`. `false`, gdy gniazdo nie jest otwarte. */
  send(message) {
    const socket = this.#socket;
    if (socket === null || socket.readyState !== WS_OPEN) return false;
    socket.send(JSON.stringify({ ...message, v: PROTOCOL_VERSION }));
    return true;
  }

  // Unieważnia wszystko, co w toku: odczyt ustawień, ponowienie, ping, gniazdo.
  #teardown() {
    this.#generation += 1;
    if (this.#retryTimer !== null) {
      this.#timers.clearTimeout(this.#retryTimer);
      this.#retryTimer = null;
    }
    this.#stopPing();
    const socket = this.#socket;
    this.#socket = null; // zdarzenia odłączonego gniazda są ignorowane
    if (socket !== null) {
      try {
        socket.close(CLOSE_NORMAL);
      } catch {
        // gniazdo już zamknięte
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
      this.#setStatus("bad_url"); // np. adres, którego przeglądarka nie przyjmuje
      return;
    }
    this.#socket = socket;
    this.#setStatus("connecting");
    socket.addEventListener("open", () => this.#onOpen(socket));
    socket.addEventListener("message", (event) => this.#onSocketMessage(socket, event));
    socket.addEventListener("close", (event) => this.#onSocketEnd(socket, event?.code));
    // Po `error` kod zamknięcia (4002/4400) nie dotrze, bo traktujemy go jak koniec połączenia.
    // Zgodnie z WHATWG czyste zamknięcie przez serwer (także tymi kodami) nie wywołuje `error`,
    // tylko `close` z kodem, więc nie traci się backoffu 30 s.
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
      this.#attempt = 0; // backoff zerujemy dopiero po config od daemona
      this.#setStatus("connected");
    }
    try {
      this.#onMessage(msg);
    } catch {
      // Do konsoli tylko typ wiadomości, bez treści i bez komunikatu wyjątku.
      console.warn("daemon_link: błąd obsługi wiadomości", msg.type);
    }
  }

  // Zamknięcie albo błąd gniazda: obsługujemy tylko pierwsze z nich (potem gniazdo jest odłączone).
  #onSocketEnd(socket, code) {
    if (socket !== this.#socket) return;
    this.#socket = null;
    this.#stopPing();
    try {
      socket.close(CLOSE_NORMAL);
    } catch {
      // gniazdo już zamknięte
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
      console.warn("daemon_link: błąd obsługi statusu", status);
    }
  }
}
