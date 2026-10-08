// Złożenie rozszerzenia Thunderbirda (spec §8.2): połączenie z daemonem, nasłuchy zdarzeń
// poczty i wysyłka `mail_state`. Rozszerzenie nie ma komend; do daemona wysyła tylko `hello`,
// `ping` (z `DaemonLink`) i `mail_state`. Treść poczty nie trafia do konsoli ani do `storage`.

import { DaemonLink, SETTINGS_KEYS } from "./daemon_link.js";
import { collectMailState, isInbox } from "./mail_state.js";
import { StateSync } from "./sync.js";

export const EXT_NAME = "thunderbird";

/** Uruchamia rozszerzenie; nasłuchy są rejestrowane synchronicznie, przed pierwszym `await`. */
export function startExtension({ messenger, WebSocketImpl = globalThis.WebSocket, timers = globalThis }) {
  let sync = null;

  const link = new DaemonLink({
    ext: EXT_NAME,
    version: messenger.runtime.getManifest().version,
    loadSettings: () => messenger.storage.local.get([SETTINGS_KEYS.daemonUrl, SETTINGS_KEYS.token]),
    onMessage: (msg) => {
      // `config` od daemona: pełny stan po połączeniu. Innych wiadomości nie obsługujemy.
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
    // Tylko nazwa klasy: komunikat błędu bywa treścią poczty (np. nazwą folderu).
    onError: (error) => console.warn("deskstation: błąd zbierania stanu poczty", error?.name),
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
