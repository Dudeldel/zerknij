// Content script na https://meet.google.com/* (§8.1, zadanie 8), skrypt klasyczny ładowany
// przy `document_start` po `lib/meet_logic.js`. Cienka warstwa DOM: działa tylko w karcie
// otwartej przez `meet_join` (znacznik w adresie sprawdzony raz, przy starcie dokumentu),
// opisuje przyciski dla `runAutojoin`, klika wskazane elementy i wysyła wynik.
//
// Prywatność: DOM jest czytany tylko lokalnie. Do service workera idą wyłącznie stałe
// (`type`, `kind`, `reason`), a do konsoli nic.
(() => {
  const M = globalThis.DeskstationMeet;
  if (!M || location.hash !== M.MARKER) return;

  const SELECTOR = 'button, [role="button"]';
  let current = []; // elementy z ostatniego opisu: `click(index)` wskazuje na nie
  let finished = false;

  function describe() {
    current = Array.from(document.querySelectorAll(SELECTOR));
    return current.map((element) => ({
      text: element.innerText ?? "",
      ariaLabel: element.getAttribute("aria-label"),
      muted: element.getAttribute("data-is-muted"),
      disabled: element.hasAttribute("disabled") || element.getAttribute("aria-disabled") === "true",
    }));
  }

  function click(index) {
    const element = current[index];
    if (!element || !element.isConnected) throw new Error("element zniknął");
    element.click();
  }

  function loadSettings() {
    return chrome.runtime.sendMessage({ type: "meet_settings" });
  }

  function finish(kind, reason) {
    if (finished) return;
    finished = true;
    try {
      // Bez znacznika przeładowanie przez użytkownika nie dołącza ponownie.
      history.replaceState(history.state, "", location.pathname + location.search);
    } catch {
      // adres zostaje; wynik i tak idzie do service workera
    }
    const message = { type: "meet_result", kind };
    if (reason !== undefined) message.reason = reason;
    try {
      Promise.resolve(chrome.runtime.sendMessage(message)).catch(() => {});
    } catch {
      // service worker niedostępny: daemon zgłosi no_result po limicie (decyzja 16)
    }
  }

  M.runAutojoin({
    describe,
    click,
    loadSettings,
    timers: { setTimeout: (fn, ms) => setTimeout(fn, ms), clearTimeout: (id) => clearTimeout(id) },
    finish,
  });
})();
