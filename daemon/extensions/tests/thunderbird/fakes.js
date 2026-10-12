// Fakes for the Thunderbird extension tests: `messenger` with async functions and events
// `{addListener, fire}`, `WebSocket` and timers shaped like in the `daemon_link.js` tests.
// Synthetic data: `@example.invalid` addresses, accounts `account1`...`account5`.

/** WebExtension event: `addListener` counts registrations, `fire` calls the listeners in order. */
export function makeEvent() {
  const listeners = [];
  return {
    listeners,
    addCalls: 0,
    addListener(listener) {
      this.addCalls += 1;
      listeners.push(listener);
    },
    fire(...args) {
      for (const listener of listeners) listener(...args);
    },
  };
}

/** The account's inbox folder (`specialUse: ["inbox"]`). */
export function inboxFolder(accountId) {
  return { id: `${accountId}://INBOX`, accountId, path: "/INBOX", specialUse: ["inbox"] };
}

/** Message header with the `MessageHeader` fields the extension uses. */
export function header(id, { messageId, author = "", subject = "", date, folder } = {}) {
  return {
    id,
    headerMessageId: messageId ?? `${id}@example.invalid`,
    author,
    subject,
    date: date ?? new Date(Date.UTC(2026, 9, 1, 12, 0)),
    folder,
    read: false,
  };
}

/**
 * Fake `messenger`. `scenario`:
 * - `accounts`: result of `accounts.list(false)`;
 * - `inboxes`: `{accountId: folder}` (no entry: an account without an inbox folder);
 * - `folderInfo`: `{folderId: MailFolderInfo object}`;
 * - `pages`: `{folderId: first page}`, `continued`: `{listId: next page}`;
 * - `fail`: `{method name: error}`, rejects its promise.
 * `calls` records the call arguments, `storageData` is the content of `storage.local`.
 */
export function makeMessenger(scenario = standardScenario()) {
  const calls = {
    accountsList: [],
    foldersQuery: [],
    getFolderInfo: [],
    messagesQuery: [],
    continueList: [],
    storageGet: [],
  };
  const fail = scenario.fail ?? {};
  const maybeFail = (name) => {
    if (fail[name]) throw fail[name];
  };
  let active = 0;
  const messenger = {
    calls,
    scenario,
    storageData: { ...(scenario.storage ?? {}) },
    get activeQueries() {
      return active;
    },
    accounts: {
      async list(includeSubFolders) {
        calls.accountsList.push(includeSubFolders);
        maybeFail("accounts.list");
        return scenario.accounts;
      },
    },
    folders: {
      async query(queryInfo) {
        calls.foldersQuery.push(queryInfo);
        maybeFail("folders.query");
        const folder = scenario.inboxes?.[queryInfo.accountId];
        return folder ? [folder] : [];
      },
      async getFolderInfo(folderId) {
        calls.getFolderInfo.push(folderId);
        maybeFail("folders.getFolderInfo");
        return scenario.folderInfo?.[folderId] ?? {};
      },
      onFolderInfoChanged: makeEvent(),
    },
    messages: {
      async query(queryInfo) {
        calls.messagesQuery.push(queryInfo);
        active += 1;
        try {
          maybeFail("messages.query");
          return scenario.pages?.[queryInfo.folderId] ?? { id: null, messages: [] };
        } finally {
          active -= 1;
        }
      },
      async continueList(listId) {
        calls.continueList.push(listId);
        maybeFail("messages.continueList");
        return scenario.continued?.[listId] ?? { id: null, messages: [] };
      },
      onNewMailReceived: makeEvent(),
      onUpdated: makeEvent(),
    },
    storage: {
      local: {
        get: async (keys) => {
          calls.storageGet.push(keys);
          const result = {};
          for (const key of keys) {
            if (key in messenger.storageData) result[key] = messenger.storageData[key];
          }
          return result;
        },
        set: async (items) => {
          Object.assign(messenger.storageData, items);
        },
      },
      onChanged: makeEvent(),
    },
    runtime: {
      getManifest: () => ({ version: "0.1.0" }),
    },
  };
  return messenger;
}

/** Scenario from which `collectMailState` produces `fixtures/mail_state.json`. */
export function standardScenario() {
  const inbox1 = inboxFolder("account1");
  const inbox2 = inboxFolder("account2");
  return {
    accounts: [
      { id: "account1", name: "Praca", type: "imap", identities: [{ email: "praca@example.invalid" }] },
      { id: "account3", name: "Local Folders", type: "none", identities: [] },
      { id: "account2", name: "Poczta", type: "imap", identities: [{ email: " poczta@example.invalid " }] },
    ],
    inboxes: { account1: inbox1, account2: inbox2 },
    folderInfo: {
      [inbox1.id]: { unreadMessageCount: 2, totalMessageCount: 10 },
      [inbox2.id]: { unreadMessageCount: 1, totalMessageCount: 4 },
    },
    pages: {
      [inbox1.id]: {
        id: "list-1",
        messages: [
          header(11, {
            messageId: "md5:Zm9v+YmFy/w==",
            subject: undefined,
            author: "",
            date: new Date("2026-10-01T22:30:00.000Z"),
            folder: inbox1,
          }),
        ],
      },
      [inbox2.id]: {
        id: null,
        messages: [
          header(31, {
            messageId: "20261002.2@example.invalid",
            author: '"Kowalski, Jan" <jan@example.invalid>',
            subject: "Temat testowy 2",
            date: new Date("2026-10-02T07:00:00.000Z"),
            folder: inbox2,
          }),
        ],
      },
    },
    continued: {
      "list-1": {
        id: null,
        messages: [
          header(12, {
            messageId: "<CAF+ab/cd=ef@mail.example.invalid>",
            author: "Nadawca Testowy <nadawca@example.invalid>",
            subject: "Temat testowy 1",
            date: new Date("2026-10-02T08:15:00.000Z"),
            folder: inbox1,
          }),
        ],
      },
    },
    storage: { daemon_url: "ws://127.0.0.1:8765", token: "test-token" },
  };
}

export class FakeWebSocket {
  static instances = [];

  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.sent = [];
    this.closeCalls = [];
    this.listeners = {};
    FakeWebSocket.instances.push(this);
  }

  addEventListener(type, listener) {
    (this.listeners[type] ??= []).push(listener);
  }

  send(data) {
    this.sent.push(data);
  }

  close(code) {
    this.closeCalls.push(code);
    this.readyState = 3;
  }

  emit(type, event = {}) {
    for (const listener of this.listeners[type] ?? []) listener(event);
  }

  open() {
    this.readyState = 1;
    this.emit("open");
  }

  receive(data) {
    this.emit("message", { data: typeof data === "string" ? data : JSON.stringify(data) });
  }

  drop(code = 1006) {
    this.readyState = 3;
    this.emit("close", { code });
  }

  frames() {
    return this.sent.map((data) => JSON.parse(data));
  }
}

export class FakeTimers {
  constructor() {
    this.now = 0;
    this.nextId = 1;
    this.items = new Map();
  }

  setTimeout = (fn, ms) => this.#add(fn, ms, false);
  setInterval = (fn, ms) => this.#add(fn, ms, true);
  clearTimeout = (id) => this.items.delete(id);
  clearInterval = (id) => this.items.delete(id);

  #add(fn, ms, repeat) {
    const id = this.nextId++;
    this.items.set(id, { fn, ms, repeat, due: this.now + ms });
    return id;
  }

  get pending() {
    return this.items.size;
  }

  advance(ms) {
    const target = this.now + ms;
    for (;;) {
      let next = null;
      for (const [id, item] of this.items) {
        if (item.due <= target && (next === null || item.due < next.item.due)) next = { id, item };
      }
      if (next === null) break;
      this.now = next.item.due;
      if (next.item.repeat) next.item.due += next.item.ms;
      else this.items.delete(next.id);
      next.item.fn();
    }
    this.now = target;
  }
}

/** Drains the microtask queue and one loop turn (`await` chains in the fakes). */
export const flush = async () => {
  for (let i = 0; i < 5; i += 1) await new Promise((resolve) => setImmediate(resolve));
};
