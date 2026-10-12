// Fakes for the Chrome extension tests in node --test: WebSocket, timers and the chrome API.
// No real network, browser or waiting.

const WS_CONNECTING = 0;
const WS_OPEN = 1;
const WS_CLOSED = 3;

/** Fake WebSocket: records sent frames, lets tests trigger open/message/close. */
export class FakeWebSocket {
  static instances = [];
  static reset() {
    FakeWebSocket.instances = [];
  }

  constructor(url) {
    this.url = url;
    this.readyState = WS_CONNECTING;
    this.sent = [];
    this.closes = [];
    this._listeners = { open: [], message: [], close: [], error: [] };
    FakeWebSocket.instances.push(this);
  }

  addEventListener(type, handler) {
    (this._listeners[type] ??= []).push(handler);
  }

  // WHATWG method called by DaemonLink; also emits a close event (DaemonLink's guards tolerate it).
  close(code) {
    if (this.readyState === WS_CLOSED) return;
    this.readyState = WS_CLOSED;
    this.closes.push(code);
    this._emit("close", { code });
  }

  send(data) {
    this.sent.push(data);
  }

  // Test triggers:
  open() {
    this.readyState = WS_OPEN;
    this._emit("open", {});
  }

  message(data) {
    const payload = typeof data === "string" ? data : JSON.stringify(data);
    this._emit("message", { data: payload });
  }

  error() {
    this._emit("error", {});
  }

  _emit(type, event) {
    for (const handler of (this._listeners[type] ?? []).slice()) handler(event);
  }

  /** Sent frames parsed from JSON. */
  get sentJson() {
    return this.sent.map((raw) => JSON.parse(raw));
  }
}

/** Fake timers with controlled time. */
export class FakeTimers {
  constructor() {
    this.now = 0;
    this._seq = 1;
    this._timeouts = new Map();
    this._intervals = new Map();
  }

  setTimeout(fn, ms) {
    const id = this._seq++;
    this._timeouts.set(id, { fn, due: this.now + (ms || 0) });
    return id;
  }

  clearTimeout(id) {
    this._timeouts.delete(id);
  }

  setInterval(fn, ms) {
    const id = this._seq++;
    this._intervals.set(id, { fn, ms: ms || 0, next: this.now + (ms || 0) });
    return id;
  }

  clearInterval(id) {
    this._intervals.delete(id);
  }

  /** Advances time by `ms`, firing due timers in chronological order. */
  advance(ms) {
    const target = this.now + ms;
    for (;;) {
      let bestTime = Infinity;
      let bestKind = null;
      let bestId = null;
      for (const [id, t] of this._timeouts) {
        if (t.due <= target && t.due < bestTime) {
          bestTime = t.due;
          bestKind = "timeout";
          bestId = id;
        }
      }
      for (const [id, t] of this._intervals) {
        if (t.next <= target && t.next < bestTime) {
          bestTime = t.next;
          bestKind = "interval";
          bestId = id;
        }
      }
      if (bestKind === null) break;
      this.now = bestTime;
      if (bestKind === "timeout") {
        const t = this._timeouts.get(bestId);
        this._timeouts.delete(bestId);
        t.fn();
      } else {
        const t = this._intervals.get(bestId);
        if (t.ms <= 0) {
          this._intervals.delete(bestId); // guard against an endless loop
        } else {
          t.next += t.ms;
          t.fn();
        }
      }
    }
    this.now = target;
  }

  get intervalCount() {
    return this._intervals.size;
  }

  get timeoutCount() {
    return this._timeouts.size;
  }
}

function makeEvent() {
  const listeners = [];
  return {
    listeners,
    addListener(fn) {
      listeners.push(fn);
    },
    emit(...args) {
      for (const fn of listeners.slice()) fn(...args);
    },
  };
}

function makeMessageEvent() {
  const listeners = [];
  return {
    listeners,
    addListener(fn) {
      listeners.push(fn);
    },
    // Returns a Promise with the response (sendResponse); when nobody responds, it resolves to undefined.
    emit(message, sender) {
      return new Promise((resolve) => {
        let responded = false;
        let async = false;
        const sendResponse = (value) => {
          responded = true;
          resolve(value);
        };
        for (const fn of listeners.slice()) {
          if (fn(message, sender, sendResponse) === true) async = true;
        }
        if (!async && !responded) resolve(undefined);
      });
    },
  };
}

function makeStorageArea() {
  const store = new Map();
  const area = {
    calls: { get: [], set: [], remove: [], setAccessLevel: [] },
    async get(keys) {
      area.calls.get.push(keys);
      const result = {};
      const list = Array.isArray(keys) ? keys : keys === null || keys === undefined ? [...store.keys()] : [keys];
      for (const key of list) {
        if (store.has(key)) result[key] = store.get(key);
      }
      return result;
    },
    async set(obj) {
      area.calls.set.push(obj);
      for (const [key, value] of Object.entries(obj)) store.set(key, value);
    },
    async remove(keys) {
      area.calls.remove.push(keys);
      for (const key of Array.isArray(keys) ? keys : [keys]) store.delete(key);
    },
    async setAccessLevel(obj) {
      area.calls.setAccessLevel.push(obj);
    },
    _store: store,
  };
  return area;
}

/**
 * State of tabs, windows and groups for the `chrome` fake (task 5). Tabs: `{id, windowId, index, url,
 * pendingUrl?, title?, active?, groupId?, lastAccessed?}`; groups: `{id, windowId, title, color}`.
 * Tab moves imitate Chrome: `index` is the target position, moving to another window
 * removes the tab from its group, `tabs.group` places the group's tabs next to each other, an empty group disappears.
 */
function makeTabsModel(state, calls) {
  const tabs = state.tabs ?? [];
  const groups = (state.groups ?? []).map((group) => ({ ...group }));
  const windowIds = new Set(state.windows ?? tabs.map((tab) => tab.windowId));
  let nextId = 1000;
  let clock = Math.max(0, ...tabs.map((tab) => tab.lastAccessed ?? 0)) + 1;

  const record = (method, ...args) => calls.push({ method, args: structuredClone(args) });
  const inWindow = (windowId) =>
    tabs.filter((tab) => tab.windowId === windowId).sort((a, b) => a.index - b.index);
  const reindex = (windowId) => inWindow(windowId).forEach((tab, i) => (tab.index = i));
  const byId = (id) => {
    const tab = tabs.find((candidate) => candidate.id === id);
    if (!tab) throw new Error(`No tab with id: ${id}.`);
    return tab;
  };
  const dropEmptyGroups = () => {
    for (let i = groups.length - 1; i >= 0; i -= 1) {
      if (!tabs.some((tab) => tab.groupId === groups[i].id)) groups.splice(i, 1);
    }
  };
  const place = (tab, windowId, index) => {
    const before = tab.windowId;
    const rest = inWindow(windowId).filter((other) => other !== tab);
    const at = index < 0 || index > rest.length ? rest.length : index;
    rest.splice(at, 0, tab);
    tab.windowId = windowId;
    rest.forEach((other, i) => (other.index = i));
    if (before !== windowId) {
      tab.groupId = -1;
      reindex(before);
    }
  };
  const newTab = (windowId, url, active) => {
    const tab = {
      id: nextId++,
      windowId,
      index: inWindow(windowId).length,
      url,
      title: "",
      active: Boolean(active),
      groupId: -1,
      lastAccessed: clock++,
    };
    tabs.push(tab);
    if (tab.active) activate(tab);
    return tab;
  };
  const activate = (tab) => {
    for (const other of inWindow(tab.windowId)) other.active = other === tab;
    tab.lastAccessed = clock++;
  };

  const api = {
    tabs: {
      async query(queryInfo) {
        record("tabs.query", queryInfo);
        return [...tabs]
          .sort((a, b) => a.windowId - b.windowId || a.index - b.index)
          .map((tab) => ({ ...tab }));
      },
      async create(props) {
        record("tabs.create", props);
        const windowId = props.windowId ?? state.lastFocusedWindow;
        if (!windowIds.has(windowId)) throw new Error(`No window with id: ${windowId}.`);
        return { ...newTab(windowId, props.url, props.active ?? true) };
      },
      async update(id, props) {
        record("tabs.update", id, props);
        const tab = byId(id);
        if ("url" in props) tab.url = props.url;
        if (props.active === true) activate(tab);
        return { ...tab };
      },
      async move(ids, props) {
        record("tabs.move", ids, props);
        for (const id of Array.isArray(ids) ? ids : [ids]) {
          const tab = byId(id);
          place(tab, props.windowId ?? tab.windowId, props.index);
        }
        dropEmptyGroups();
      },
      async group(options) {
        record("tabs.group", options);
        const members = options.tabIds.map(byId);
        let group;
        if (options.groupId !== undefined) {
          group = groups.find((candidate) => candidate.id === options.groupId);
          if (!group) throw new Error(`No group with id: ${options.groupId}.`);
        } else {
          const windowId = options.createProperties?.windowId ?? members[0].windowId;
          group = { id: nextId++, windowId, title: "", color: "grey" };
          groups.push(group);
        }
        for (const tab of members) {
          if (tab.windowId !== group.windowId) place(tab, group.windowId, -1);
          tab.groupId = group.id;
        }
        // Group tabs next to each other, in window order, starting at the position of the first of them.
        const windowTabs = inWindow(group.windowId);
        const grouped = windowTabs.filter((tab) => tab.groupId === group.id);
        const first = windowTabs.indexOf(grouped[0]);
        const others = windowTabs.filter((tab) => tab.groupId !== group.id);
        const ordered = [...others.slice(0, first), ...grouped, ...others.slice(first)];
        ordered.forEach((tab, i) => (tab.index = i));
        dropEmptyGroups();
        return group.id;
      },
    },
    windows: {
      async getLastFocused(queryOptions) {
        record("windows.getLastFocused", queryOptions);
        const id = state.lastFocusedWindow;
        if (id === undefined || id === null || !windowIds.has(id)) {
          throw new Error("No last-focused window");
        }
        return { id, focused: true, type: "normal" };
      },
      async create(props) {
        record("windows.create", props);
        const id = nextId++;
        windowIds.add(id);
        const created = props.url === undefined ? [] : [newTab(id, props.url, true)];
        return { id, tabs: created.map((tab) => ({ ...tab })) };
      },
      async update(id, props) {
        record("windows.update", id, props);
        if (!windowIds.has(id)) throw new Error(`No window with id: ${id}.`);
        return { id };
      },
    },
    tabGroups: {
      async query(queryInfo) {
        record("tabGroups.query", queryInfo);
        dropEmptyGroups();
        return groups.map((group) => ({ ...group }));
      },
      async update(id, props) {
        record("tabGroups.update", id, props);
        const group = groups.find((candidate) => candidate.id === id);
        if (!group) throw new Error(`No group with id: ${id}.`);
        Object.assign(group, props);
        return { ...group };
      },
    },
  };
  return { api, tabs, groups, windowIds };
}

/**
 * Fake `chrome`. `state.tabs` (tab state), `state.groups`, `state.windows` (window IDs;
 * by default the tabs' windows) and `state.lastFocusedWindow` (missing → `getLastFocused` rejects)
 * feed the tab model; `chrome.calls` is the list of `{method, args}` calls to the tab, window and group APIs.
 * `state.local` / `state.session` are the initial values of the storages.
 */
export function fakeChrome(state = {}) {
  const local = makeStorageArea();
  const session = makeStorageArea();
  for (const [key, value] of Object.entries(state.local ?? {})) local._store.set(key, value);
  for (const [key, value] of Object.entries(state.session ?? {})) session._store.set(key, value);
  const onChanged = makeEvent();
  const calls = [];
  const model = makeTabsModel(state, calls);

  const chrome = {
    calls,
    _tabsState: model.tabs,
    _groupsState: model.groups,
    /** Calls of one method (e.g. "tabs.update") as argument lists. */
    callsOf(method) {
      return calls.filter((call) => call.method === method).map((call) => call.args);
    },
    tabs: {
      ...model.api.tabs,
      onCreated: makeEvent(),
      onUpdated: makeEvent(),
      onRemoved: makeEvent(),
      onReplaced: makeEvent(),
    },
    windows: model.api.windows,
    tabGroups: model.api.tabGroups,
    storage: {
      local,
      session,
      onChanged,
    },
    runtime: {
      id: state.runtimeId ?? "abcdefghijklmnopabcdefghijklmnop",
      _platformInfoCalls: 0,
      getManifest() {
        return { version: state.version ?? "0.1.0" };
      },
      async getPlatformInfo() {
        chrome.runtime._platformInfoCalls += 1;
        return { os: "linux", arch: "x86-64" };
      },
      onMessage: makeMessageEvent(),
      onStartup: makeEvent(),
      onInstalled: makeEvent(),
    },
  };
  return chrome;
}

/** Yields to microtasks (e.g. after FakeTimers.advance, so awaits can finish). */
export async function flush(times = 8) {
  for (let i = 0; i < times; i += 1) await Promise.resolve();
}
