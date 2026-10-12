// Assembly of the Thunderbird extension (spec §8.2): daemon connection, mail event
// listeners and sending `mail_state`. The extension has no commands; it sends only `hello`,
// `ping` (from `DaemonLink`) and `mail_state` to the daemon. Mail content reaches neither the console nor `storage`.

import { DaemonLink, SETTINGS_KEYS } from "./daemon_link.js";
import { collectMailState, isInbox } from "./mail_state.js";
import { StateSync } from "./sync.js";

export const EXT_NAME = "thunderbird";

/** Starts the extension; listeners are registered synchronously, before the first `await`. */
export function startExtension({ messenger, WebSocketImpl = globalThis.WebSocket, timers = globalThis }) {
  let sync = null;

  const link = new DaemonLink({
    ext: EXT_NAME,
    version: messenger.runtime.getManifest().version,
    loadSettings: () => messenger.storage.local.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]),
    onMessage: (msg) => {
      // `config` from the daemon: full state after connecting. Other messages are not handled.
      if (msg.type === "config") sync.runNow();
    },
    WebSocketImpl,
    timers,
  });

  sync = new StateSync({
    collect: () => collectMailState(messenger),
    send: (state) => link.send({ type: "mail_state", ...state }),
    isConnected: () => link.status === "connected",
    timers,
    // Class name only: the error message may contain mail content (e.g. a folder name).
    onError: (error) => console.warn("zerknij: error collecting mail state", error?.name),
  });

  messenger.messages.onNewMailReceived.addListener((folder) => {
    if (isInbox(folder)) sync.schedule();
  });
  messenger.messages.onUpdated.addListener((message, changedProperties) => {
    if (changedProperties && "read" in changedProperties && isInbox(message?.folder)) {
      sync.schedule();
    }
  });
  messenger.folders.onFolderInfoChanged.addListener((folder, folderInfo) => {
    if (isInbox(folder) && folderInfo && "unreadMessageCount" in folderInfo) sync.schedule();
  });
  messenger.storage.onChanged.addListener((changes, areaName) => {
    if (areaName !== "local" || !changes) return;
    if (SETTINGS_KEYS.daemonUrl in changes || SETTINGS_KEYS.token in changes) link.restart();
  });

  link.start();
  sync.start();
  return { link, sync };
}
