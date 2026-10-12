// Service worker entry point (ES module). Woken by any event, it connects
// on its own, without waiting for onStartup. All logic and browser APIs are passed to the background.

import { startBackground } from "./lib/background.js";

startBackground({ api: chrome, WebSocketImpl: WebSocket, timers: globalThis });
