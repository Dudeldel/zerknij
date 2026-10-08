// Punkt wejścia service workera (moduł ES). Wybudzony dowolnym zdarzeniem łączy się
// sam, bez czekania na onStartup. Całą logikę i API przeglądarki przekazujemy do tła.

import { startBackground } from "./lib/background.js";

startBackground({ api: chrome, WebSocketImpl: WebSocket, timers: globalThis });
